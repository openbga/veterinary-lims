"""Portability, validation and history of synthetic catalog files."""

import csv
import io
import json
from datetime import timedelta
from decimal import Decimal

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import DatabaseError, transaction

from animals.models import Breed, Species
from catalog import csv_format, importing, intervals, lab_tests, services
from catalog.csv_format import FORMATS
from catalog.models import Panel, ReferenceInterval, Section, Test, Unit
from core.models import AuditEvent

pytestmark = pytest.mark.django_db


def file_rows(data):
    return list(csv.DictReader(io.StringIO(data.decode("utf-8-sig"), newline="")))


def pack(rows):
    stream = io.StringIO(newline="")
    out = csv.DictWriter(stream, list(rows[0]))
    out.writeheader()
    out.writerows(rows)
    return stream.getvalue().encode("utf-8-sig")


def example(kind, **changes):
    return {**file_rows(csv_format.write_file(kind, starter=True))[0], **changes}


def apply(keeper, kind, data, reason=""):
    preview = importing.preview_file(actor=keeper, kind=kind, data=data)
    assert preview.ready, (preview.file_errors, preview.rows)
    return importing.commit_file(
        actor=keeper, kind=kind, data=data, token=preview.token, reason=reason
    )


def export(keeper, kind):
    return importing.download(actor=keeper, kind=kind)


@pytest.fixture
def setup(keeper):
    services.create_section(actor=keeper, code="EXAMPLE", name="Example section")
    for kind in FORMATS:
        apply(keeper, kind, csv_format.write_file(kind, starter=True))
    return Test.objects.get(code="EX-TEST")


def test_starters_are_named_and_restore_in_dependency_order_across_different_ids(keeper):
    services.create_section(actor=keeper, code="EXAMPLE", name="Example section")
    with transaction.atomic():
        for kind in FORMATS:
            data = importing.download(actor=keeper, kind=kind, starter=True)
            assert csv_format.STARTER_SOURCE.encode() in data
            assert FORMATS[kind].schema.encode() in data
            count = AuditEvent.objects.count()
            preview = importing.preview_file(actor=keeper, kind=kind, data=data)
            assert preview.ready and preview.counts["created"] == 1
            assert AuditEvent.objects.count() == count
            importing.commit_file(actor=keeper, kind=kind, data=data, token=preview.token)
        before = ReferenceInterval.objects.get().component_id
        files = {kind: export(keeper, kind) for kind in FORMATS}
        transaction.set_rollback(True)
    assert not Species.objects.exists()
    for kind, data in files.items():
        done = apply(keeper, kind, data)
        assert done.counts == {"created": 1, "updated": 0, "unchanged": 0, "refused": 0}
        assert export(keeper, kind) == data
        count = AuditEvent.objects.count()
        again = importing.preview_file(actor=keeper, kind=kind, data=data)
        assert again.ok and not again.ready and not again.token
        assert again.counts["unchanged"] == 1
        assert count == AuditEvent.objects.count()
        event = AuditEvent.objects.get(action=importing.SUMMARY_ACTION, object_id=done.sha256)
        assert event.actor == keeper and event.object_id == done.sha256
        assert event.after["file_sha256"] == done.sha256
        assert event.after["file_bytes"] == len(data)
        assert event.after["schema"] == FORMATS[kind].schema
    restored = ReferenceInterval.objects.get()
    assert restored.component_id != before
    assert restored.component.test == Panel.objects.get().tests.get()
    assert restored.unit.symbol == "exU"
    assert restored.breed == Breed.objects.get()
    assert str(restored.low) == "0.50" and restored.high is None
    assert restored.state_label == "Never in use" and restored.is_demo
    assert Test.objects.get().revisions.count() == 1


@pytest.mark.parametrize(
    ("kind", "field", "value", "action"),
    [
        ("species", "common_name", "Updated species", "species.updated"),
        ("breeds", "code", "EX-B", "breed.updated"),
        ("specimen-types", "name", "Revised example", "specimentype.updated"),
        ("units", "description", "New spelling", "unit.updated"),
        ("tests", "submitter_note", "Revised\nexample", "test.updated"),
        ("panels", "name", "New panel", "panel.updated"),
        ("intervals", "source", "Updated attribution", "referenceinterval.updated"),
    ],
)
def test_corrections_require_reason_and_leave_idempotent_history(
    keeper,
    setup,
    kind,
    field,
    value,
    action,
):
    before = export(keeper, kind)
    data = pack([{**file_rows(before)[0], field: value}])
    preview = importing.preview_file(actor=keeper, kind=kind, data=data)
    assert preview.ok and preview.counts["updated"] == 1
    assert preview.rows[0].changes[0][0] == field
    with pytest.raises(ValidationError, match="reason"):
        importing.commit_file(actor=keeper, kind=kind, data=data, token=preview.token)
    assert export(keeper, kind) == before and not AuditEvent.objects.filter(action=action).exists()
    importing.commit_file(actor=keeper, kind=kind, data=data, token=preview.token, reason="Revised")
    event = AuditEvent.objects.get(action=action)
    assert event.reason == "Revised" and event.actor == keeper
    assert event.after[field] == value
    assert export(keeper, kind) == data
    with pytest.raises(ValidationError, match="preview"):
        importing.commit_file(actor=keeper, kind=kind, data=data, token=preview.token, reason="Old")
    assert importing.preview_file(actor=keeper, kind=kind, data=data).counts["unchanged"] == 1


def test_components_are_complete_ordered_and_revisions_frozen(keeper, antibody_test):
    orig = antibody_test.current_revision
    content = orig.content
    row = file_rows(export(keeper, "tests"))[0]
    lines = json.loads(row["components"])
    assert {line["kind"] for line in lines} == {"choice", "text", "numeric"}
    for invalid, message in [
        (lines[:-1], "Include every"),
        ([*lines, lines[0]], "repeats"),
        ([{**lines[0], "unit": lines[0]["unit"].upper()}, *lines[1:]], "Unknown"),
        ([{**lines[0], "kind": "text"}, *lines[1:]], "never changes"),
        ([{**lines[0], "order": True}, *lines[1:]], "whole"),
        ([{**lines[0], "decimals": 8}, *lines[1:]], "decimal"),
    ]:
        data = pack([{**row, "components": json.dumps(invalid)}])
        preview = importing.preview_file(actor=keeper, kind="tests", data=data)
        assert not preview.ready and message in str(preview.rows[0].errors)
    lines[0]["name"] = "Edited line"
    lines[1]["is_active"] = False
    data = pack([{**row, "components": json.dumps(lines)}])
    apply(keeper, "tests", data, "Updated examples")
    orig.refresh_from_db()
    antibody_test.refresh_from_db()
    assert orig.content == content
    assert len(antibody_test.current_revision.content["components"]) == 2
    assert len(json.loads(file_rows(export(keeper, "tests"))[0]["components"])) == 3
    assert importing.preview_file(actor=keeper, kind="tests", data=data).counts["unchanged"] == 1


def test_a_row_can_add_a_component_and_retire_its_test(keeper, antibody_test):
    row = file_rows(export(keeper, "tests"))[0]
    lines = json.loads(row["components"])
    added = {**lines[0], "code": "ADDED", "name": "Added line", "order": len(lines) + 1}
    data = pack([{**row, "is_active": "false", "components": json.dumps([*lines, added])}])
    preview = importing.preview_file(actor=keeper, kind="tests", data=data)
    assert preview.ready, preview.rows[0].errors
    assert preview.rows[0].changes[0] == ("is_active", "Yes", "No")
    apply(keeper, "tests", data, "Copied from the source")
    antibody_test.refresh_from_db()
    assert not antibody_test.is_active
    assert antibody_test.components.filter(code="ADDED", is_active=True).exists()
    content = antibody_test.current_revision.content
    assert "ADDED" in {line["code"] for line in content["components"]}


def test_same_names_breed_key_and_spreadsheet_text_roundtrip(keeper):
    data = pack(
        [
            example("species", code="OLD", common_name="Same name", is_active="false"),
            example("species", code="NEW", common_name="Same name"),
        ]
    )
    apply(keeper, "species", data)
    rows = [example("breeds", species="NEW", name=name) for name in ("One", "oNE")]
    preview = importing.preview_file(actor=keeper, kind="breeds", data=pack(rows))
    assert "Duplicate of line 2" in preview.rows[1].errors[0]
    assert not Breed.objects.exists()
    with transaction.atomic():
        for n, text in enumerate(["=Example", "'=Example", "@Example", "'Plain", "+line\nnext"]):
            services.create_unit(actor=keeper, code=f"U{n}", symbol=f"µ{n}", description=text)
        exported = export(keeper, "units")
        assert all(r["description"].startswith("'") for r in file_rows(exported))
        transaction.set_rollback(True)
    apply(keeper, "units", exported)
    assert export(keeper, "units") == exported


def test_withdrawals_and_multiple_generations_never_lose_scale_or_demo_marker(keeper, setup):
    values = [
        example("intervals", occurrence=2, low="-12.340000", high="0.000", age_from=""),
        example("intervals", occurrence=3, low="1.2500", valid_to="", age_from=""),
        example(
            "intervals",
            occurrence=1,
            valid_to="",
            high="1.5",
            age_from="0.5",
            age_from_unit="months",
            age_under="1",
            age_under_unit="years",
        ),
    ]
    apply(keeper, "intervals", pack(values))
    assert ReferenceInterval.objects.count() == 4
    data = export(keeper, "intervals")
    assert b"-12.340000" in data and b"1.2500" in data
    assert ReferenceInterval.objects.get(age_from_unit="months").age_from_days == Decimal(
        "15.21875"
    )
    assert (
        importing.preview_file(actor=keeper, kind="intervals", data=data).counts["unchanged"] == 4
    )
    for changes in ({"low": "0.5"}, {"is_demo": "false"}, {"unit": "exu"}):
        bad = pack([example("intervals", **changes)])
        preview = importing.preview_file(actor=keeper, kind="intervals", data=bad)
        assert not preview.ready and "never change" in str(preview.rows[0].errors)


def test_export_keeps_former_unit_even_if_an_installation_cannot_restore_it(keeper, setup):
    line = setup.components.get()
    lab_tests.update_component(
        actor=keeper,
        component_id=line.pk,
        expected_revision=line.revision,
        unit=None,
        reason="Revised example",
    )
    data = export(keeper, "intervals")
    assert file_rows(data)[0]["unit"] == "exU"
    assert importing.preview_file(actor=keeper, kind="intervals", data=data).ok
    bad = pack([example("intervals", valid_from="1998-01-01", valid_to="1998-01-02")])
    preview = importing.preview_file(actor=keeper, kind="intervals", data=bad)
    assert not preview.ok and "unit" in str(preview.rows[0].errors)


def test_retired_copy_preserves_dependencies_and_inactive_lines(keeper):
    Section.objects.create(code="EXAMPLE", name="Old section", is_active=False)
    for kind in FORMATS:
        values = example(kind)
        if "is_active" in values:
            values["is_active"] = "false"
        if kind == "tests":
            lines = json.loads(values["components"])
            lines.append({**lines[0], "code": "OLD", "is_active": False})
            values["components"] = json.dumps(lines)
        apply(keeper, kind, pack([values]))
    assert not Test.objects.get().is_active and Test.objects.get().components.count() == 2
    assert ReferenceInterval.objects.get().has_ended
    assert not Panel.objects.get().is_active
    for kind in FORMATS:
        data = export(keeper, kind)
        assert importing.preview_file(actor=keeper, kind=kind, data=data).counts["unchanged"] == 1


def test_conflicting_rows_and_failure_to_audit_leave_nothing(keeper, monkeypatch):
    bad = pack([example("units"), example("units", code="U2")])
    preview = importing.preview_file(actor=keeper, kind="units", data=bad)
    assert not preview.token and preview.rows[1].errors and not Unit.objects.exists()
    data = pack([example("units"), example("units", code="U2", symbol="u2")])
    token = importing.preview_file(actor=keeper, kind="units", data=data).token
    record = AuditEvent.objects.create

    def fail(**values):
        if values["action"] == importing.SUMMARY_ACTION:
            raise DatabaseError
        return record(**values)

    monkeypatch.setattr(AuditEvent.objects, "create", fail)
    with pytest.raises(ValidationError, match="Nothing was imported"):
        importing.commit_file(actor=keeper, kind="units", data=data, token=token)
    assert not Unit.objects.exists() and not AuditEvent.objects.exists()


def test_claim_covers_identity_expiration_and_live_permissions(keeper, make_user, monkeypatch):
    data = pack([example("species")])
    token = importing.preview_file(actor=keeper, kind="species", data=data).token
    other = make_user("B", "admin")
    for actor, kind, file, claim in [
        (other, "species", data, token),
        (keeper, "units", data, token),
        (keeper, "species", data + b"\n", token),
        (keeper, "species", data, token + "x"),
    ]:
        with pytest.raises(ValidationError, match="preview"):
            importing.commit_file(actor=actor, kind=kind, data=file, token=claim)
    monkeypatch.setattr(importing, "TOKEN_MAX_AGE", -1)
    with pytest.raises(ValidationError, match="preview"):
        importing.commit_file(actor=keeper, kind="species", data=data, token=token)
    keeper.groups.clear()
    with pytest.raises(PermissionDenied):
        importing.commit_file(actor=keeper, kind="species", data=data, token=token)
    assert not Species.objects.exists()


@pytest.mark.parametrize(
    "data",
    [
        b"\xff",
        b"bad\0text",
        b"",
        b"x" * (csv_format.MAX_BYTES + 1),
        b"code,code\nX,X",
        pack([example("units", schema="vl.catalog.units/2")]),
        pack([example("units", is_active="1")]),
        pack([example("units", file_source="")]),
        pack([example("units")]) + b'"unclosed',
    ],
)
def test_bad_input_has_messages_and_no_claim(keeper, data):
    preview = importing.preview_file(actor=keeper, kind="units", data=data)
    assert not preview.ok and not preview.token
    assert preview.file_errors or preview.rows[0].errors


def test_names_and_exact_symbols_can_be_freed_later_in_a_file(keeper):
    for code, symbol in (("A", "x"), ("B", "y"), ("C", "z")):
        services.create_unit(actor=keeper, code=code, symbol=symbol)
    data = pack(
        [
            example("units", code=code, symbol=symbol)
            for code, symbol in (("A", "y"), ("B", "z"), ("C", "x2"))
        ]
    )
    done = apply(keeper, "units", data, "Update wording")
    assert done.counts["updated"] == 3
    assert list(Unit.objects.order_by("code").values_list("symbol", flat=True)) == ["y", "z", "x2"]
    cycle = pack([example("units", code="A", symbol="z"), example("units", code="B", symbol="y")])
    preview = importing.preview_file(actor=keeper, kind="units", data=cycle)
    assert not preview.token and "separate correction" in preview.file_errors[0]
    apply(
        keeper,
        "species",
        pack(
            [
                example("species", code="A", common_name="Name A"),
                example("species", code="B", common_name="Name B"),
            ]
        ),
    )
    data = pack(
        [
            example("species", code="A", common_name="NAME B"),
            example("species", code="B", common_name="Name C"),
        ]
    )
    apply(keeper, "species", data, "Change names")
    assert Species.objects.get(code="A").common_name == "NAME B"


def test_withdrawal_frees_a_period_before_any_new_subject_is_added(keeper, setup):
    day = (intervals.today() + timedelta(days=31)).isoformat()
    withdrawn = example(
        "intervals", age_from="1", age_from_unit="days", valid_from=day, valid_to=day
    )
    scheduled = {**withdrawn, "occurrence": 2, "valid_to": ""}
    apply(keeper, "intervals", pack([scheduled, withdrawn]))
    change = {**scheduled, "valid_to": day}
    replacement = {**withdrawn, "age_from": "2", "valid_to": ""}
    data = pack([replacement, change])
    result = apply(keeper, "intervals", data, "Correct the example dates")
    assert result.counts["updated"] == 1 and result.counts["created"] == 1
    assert ReferenceInterval.objects.get(valid_to__isnull=True).age_from_days == 2
    assert (
        importing.preview_file(actor=keeper, kind="intervals", data=data).counts["unchanged"] == 2
    )


def test_only_historical_intervals_can_restore_a_known_former_species_option(keeper, setup):
    old = example("intervals", sex="female_spayed")
    assert not Species.objects.get().neutered_sex_values
    apply(keeper, "intervals", pack([old]))
    assert ReferenceInterval.objects.get(sex="female_spayed").has_ended
    for change in (
        {"sex": "unknown-option"},
        {"occurrence": 2, "valid_to": ""},
        {"age_from": "4", "age_from_unit": "days", "age_under": "3", "age_under_unit": "days"},
    ):
        preview = importing.preview_file(
            actor=keeper, kind="intervals", data=pack([{**old, **change}])
        )
        assert not preview.token and preview.rows[0].errors
