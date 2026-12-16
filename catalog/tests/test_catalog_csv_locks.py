"""Whole-file preview decisions, including dependencies and apparently unchanged rows."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connections, transaction

from accounts.models import User
from animals.models import Species
from catalog import importing, services
from catalog.models import Test, Unit
from core.models import AuditEvent

from .test_catalog_csv import example, export, file_rows, pack

pytestmark = pytest.mark.django_db(transaction=True)


def _thread(fn):
    try:
        return fn()
    finally:
        connections.close_all()


def test_simultaneous_creation_and_replay_only_one_import_wins(keeper):
    data = pack([example("species")])
    token = importing.preview_file(actor=keeper, kind="species", data=data).token
    start = Barrier(2)

    def commit():
        start.wait(10)
        try:
            importing.commit_file(actor=keeper, kind="species", data=data, token=token)
        except ValidationError as exc:
            assert exc.messages == [importing.STALE]
            return False
        return True

    with ThreadPoolExecutor(2) as pool:
        jobs = [pool.submit(_thread, commit) for _ in range(2)]
        assert sum(job.result(20) for job in jobs) == 1
    assert Species.objects.count() == 1
    assert AuditEvent.objects.filter(action=importing.SUMMARY_ACTION).count() == 1


@pytest.mark.parametrize("kind", ["tests", "units"])
def test_commit_rechecks_a_held_dependency_or_unchanged_row(
    keeper, antibody_test, mmol, kind, monkeypatch
):
    rows = file_rows(export(keeper, kind))
    if kind == "tests":
        rows[0]["name"] = "Revised example"
    else:
        rows.append(example("units", file_source=rows[0]["file_source"]))
    data = pack(rows)
    token = importing.preview_file(actor=keeper, kind=kind, data=data).token
    assert token
    reading = Event()
    state = importing.State

    def mark(preview):
        reading.set()
        return state(preview)

    monkeypatch.setattr(importing, "State", mark)

    def commit():
        importing.commit_file(actor=keeper, kind=kind, data=data, token=token, reason="Revised")

    with ThreadPoolExecutor(1) as pool:
        with transaction.atomic():
            services.update_unit(
                actor=keeper,
                unit_id=mmol.pk,
                expected_revision=mmol.revision,
                reason="Rename",
                description="Concurrent correction",
            )
            job = pool.submit(_thread, commit)
            assert reading.wait(10)
        with pytest.raises(ValidationError, match="preview"):
            job.result(20)
    assert not Unit.objects.filter(code="EX-U").exists()
    assert not Test.objects.filter(name="Revised example").exists()
    assert not AuditEvent.objects.filter(action=importing.SUMMARY_ACTION).exists()


def test_file_cannot_use_a_stale_active_account(keeper):
    data = pack([example("species")])
    token = importing.preview_file(actor=keeper, kind="species", data=data).token
    other_reading = User.objects.get(pk=keeper.pk)
    other_reading.is_active = False
    other_reading.save(update_fields=["is_active"])
    assert keeper.is_active
    with pytest.raises(PermissionDenied):
        importing.commit_file(actor=keeper, kind="species", data=data, token=token)
    with pytest.raises(PermissionDenied):
        importing.download(actor=keeper, kind="species")
    assert not Species.objects.exists()
