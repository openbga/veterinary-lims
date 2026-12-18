"""Local report files are created once, only with their release."""

import hashlib
import json

import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction

from accessions.days import laboratory_today
from core.concurrency import record_token
from core.models import AuditEvent
from exports import services
from exports.models import Dispatch, Export, Handoff, State, Target
from exports.outbox import attempt
from reports import report_data
from reports.models import ReportedOrder, ReportVersion
from reports.tests.conftest import finish, release
from terminology.services import create_map, update_map


def test_no_targets_and_disabled_targets_never_backfill(
    reviewed_order, releaser, accession, administrator, second, tech
):
    first = release(releaser, accession).version
    assert not Export.objects.exists()
    target = services.create_target(actor=administrator, code="west", system="Example codes")
    assert target.code == "WEST" and target.enabled is False
    finish(second, tech, releaser)
    release(releaser, accession)
    assert not Export.objects.exists()
    services.revise_target(
        actor=administrator,
        pk=target.pk,
        original_state=record_token(target),
        system=target.system,
        enabled=True,
        reason="Activate for future releases",
    )
    with pytest.raises(IntegrityError, match="only at release"), transaction.atomic():
        services.record_release(first)
    assert not Export.objects.exists() and not Dispatch.objects.exists()


def test_frozen_projection_code_snapshot_and_audit(
    administrator, enabled, reviewed_order, releaser, accession, second, tech
):
    other = services.create_target(
        actor=administrator, code="EAST", system="Other local codes", enabled=True
    )
    services.create_target(actor=administrator, code="QUIET", system=enabled.system)
    mapping = create_map(
        actor=administrator,
        local_kind="component",
        local_code="BIOPANEL/GLU",
        system="EXAMPLE codes",
        code="G-12",
        display="Example test",
        system_release="Example edition",
        valid_from=laboratory_today(),
    )
    version = release(releaser, accession).version
    services.record_release(version)  # a duplicate handler registration changes nothing
    assert Export.objects.count() == Dispatch.objects.count() == 2
    assert Handoff.objects.count() == 0
    original = Export.objects.get(version=version, target=enabled)
    dispatch = original.dispatches.get()
    assert dispatch.requested_by == releaser and dispatch.status == State.WAITING
    assert dispatch.attempts == 0 and dispatch.previous_id is None
    assert original.schema == report_data.SCHEMA
    expected = report_data.json_bytes(
        report_data.project(json.loads(version.content), json.loads(version.release))
    )
    assert original.payload == expected and original.size == len(expected)
    assert original.sha256 == hashlib.sha256(expected).hexdigest()
    assert original.maps_sha256 == hashlib.sha256(original.maps).hexdigest()
    assert original.payload == Export.objects.get(target=other).payload
    assert original.maps != Export.objects.get(target=other).maps
    rows = {r["local_code"]: r["mapping"] for r in json.loads(original.maps)["codes"]}
    assert rows["BIOPANEL/GLU"] == {
        "id": mapping.pk,
        "revision": 1,
        "code": "G-12",
        "display": "Example test",
        "system_release": "Example edition",
        "demonstration": False,
    }
    assert rows["TITRE"] is None and rows["BIOPANEL"] is None
    assert "TITRE/RESULT" not in rows
    assert all(
        row["mapping"] is None for row in json.loads(Export.objects.get(target=other).maps)["codes"]
    )
    event = AuditEvent.objects.get(
        object_type="exports.dispatch", object_id=str(dispatch.pk), action="export.queued"
    )
    assert event.actor == releaser
    assert event.after["sha256"] == original.sha256 and event.after["target"] == enabled.code
    assert event.after["maps_sha256"] == original.maps_sha256
    assert not {"payload", "maps", "owner", "submitter", "laboratory"} & event.after.keys()
    update_map(
        actor=administrator,
        map_id=mapping.pk,
        expected_revision=1,
        code="G-13",
        reason="Correct the synthetic mapping",
    )
    finish(second, tech, releaser)
    final = release(releaser, accession).version
    assert b"G-13" in Export.objects.get(target=enabled, version=final).maps
    assert attempt(dispatch.pk) == "handed_off"
    original.refresh_from_db()
    assert original.payload == expected and b"G-12" in original.maps
    assert b"G-13" not in original.maps
    assert Handoff.objects.get().dispatch == dispatch


def test_releasing_one_version_for_an_enabled_target(queued):
    assert attempt(queued.pk) == "handed_off"
    assert attempt(queued.pk) == "skipped"
    assert Handoff.objects.count() == 1
    queued.refresh_from_db()
    assert queued.status == State.HANDED_OFF and queued.attempts == 1
    assert queued.last_attempt_at == queued.receipt.handed_off_at
    assert queued.next_attempt_at is None and not queued.last_error


def test_rollback_of_second_target_audit_undoes_release_and_all_effects(
    monkeypatch, administrator, enabled, reviewed_order, releaser, accession
):
    services.create_target(actor=administrator, code="Z", system="Other", enabled=True)
    before = AuditEvent.objects.count()
    record = services.record_event

    def fail(**kw):
        assert ReportedOrder.objects.exists()
        if kw["after"]["target"] == "Z":
            raise RuntimeError("Synthetic failure")
        return record(**kw)

    monkeypatch.setattr(services, "record_event", fail)
    with pytest.raises(RuntimeError, match="Synthetic failure"):
        release(releaser, accession)
    assert AuditEvent.objects.count() == before
    assert not Export.objects.exists() and not Dispatch.objects.exists()
    assert not ReportVersion.objects.exists() and not ReportedOrder.objects.exists()
    assert Target.objects.count() == 2


def test_refuse_bad_or_repeated_configuration(administrator, enabled):
    with pytest.raises(ValidationError):
        services.create_target(actor=administrator, code=" west ", system="Example")
    for kwargs in ({"code": "  "}, {"code": "ẞ"}, {"system": " "}, {"enabled": "true"}):
        fields = {"code": "SOLO", "system": "Example", **kwargs}
        with pytest.raises(ValidationError):
            services.create_target(actor=administrator, **fields)
    assert Target.objects.count() == 1


def test_one_map_query_per_distinct_system_on_release(
    administrator, enabled, reviewed_order, releaser, accession
):
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    services.create_target(
        actor=administrator, code="N", system="  EXAMPLE    CODES ", enabled=True
    )
    services.create_target(actor=administrator, code="S", system="Other codes", enabled=True)
    create_map(
        actor=administrator,
        local_kind="test",
        local_code="BIOPANEL",
        system="Example codes",
        code="G-12",
        valid_from=laboratory_today(),
    )
    with CaptureQueriesContext(connection) as queries:
        release(releaser, accession)
    assert len([q for q in queries if 'FROM "terminology_codemap"' in q["sql"]]) == 2
    snapshots = {
        e.target.code: json.loads(e.maps)["codes"] for e in Export.objects.select_related("target")
    }
    assert snapshots[enabled.code] == snapshots["N"] != snapshots["S"]
