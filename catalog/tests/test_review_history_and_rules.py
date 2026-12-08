"""Independent review of sections, specimen types and units (candidate b113872): the audit history
of each change, and the database rules of migration 0002 against every path that could change a
code or delete a record: queryset.update, bulk_update, raw SQL, upserts and MERGE.

Synthetic data only. Each test states what it tries.
"""

import pytest
from django.db import DatabaseError, IntegrityError, connection, transaction

import catalog.services as services
from catalog.models import Section, SpecimenType, Unit
from catalog.services import (
    create_section,
    create_specimen_type,
    create_unit,
    update_section,
    update_specimen_type,
    update_unit,
)
from core.models import AuditEvent

pytestmark = pytest.mark.django_db
TABLES = {
    "catalog_section": Section,
    "catalog_specimentype": SpecimenType,
    "catalog_unit": Unit,
}


def refused(sql, params=(), match=None):
    with pytest.raises(IntegrityError, match=match), transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute(sql, params)


def codes():
    return {
        table: sorted(model.objects.values_list("pk", "code")) for table, model in TABLES.items()
    }


# History ----------------------------------------------------------------------------------------


def test_each_change_records_one_attributed_event_with_before_after_and_reason(make_user):
    keeper = make_user("keeper", "supervisor")
    lead = make_user("lead", "supervisor")
    section = create_section(actor=keeper, code="sero", name="Serology", lead=lead, reason=" r0 ")
    kind = create_specimen_type(actor=keeper, code="serum", name="Serum", coolant="cold_packs")
    unit = create_unit(actor=keeper, code="mg", symbol="mg")
    update_section(
        actor=keeper, section_id=section.pk, expected_revision=1, reason=" R1 ", lead=None
    )
    update_specimen_type(
        actor=keeper, specimen_type_id=kind.pk, expected_revision=1, reason="R2", divisible=True
    )
    update_unit(actor=keeper, unit_id=unit.pk, expected_revision=1, reason="R3", symbol="Mg")
    order = [
        "section.created", "specimentype.created", "unit.created",
        "section.updated", "specimentype.updated", "unit.updated",
    ]  # fmt: skip
    by_action = {e.action: e for e in AuditEvent.objects.all()}
    assert sorted(by_action) == sorted(order) and AuditEvent.objects.count() == 6
    events = [by_action[action] for action in order]
    assert [(e.action, e.object_type, e.object_id, e.actor_id) for e in events] == [
        ("section.created", "catalog.section", str(section.pk), keeper.pk),
        ("specimentype.created", "catalog.specimentype", str(kind.pk), keeper.pk),
        ("unit.created", "catalog.unit", str(unit.pk), keeper.pk),
        ("section.updated", "catalog.section", str(section.pk), keeper.pk),
        ("specimentype.updated", "catalog.specimentype", str(kind.pk), keeper.pk),
        ("unit.updated", "catalog.unit", str(unit.pk), keeper.pk),
    ]
    assert [e.reason for e in events] == ["r0", "", "", "R1", "R2", "R3"]
    assert (events[3].before["lead"], events[3].after["lead"]) == (lead.pk, None)
    assert (events[3].before["revision"], events[3].after["revision"]) == (1, 2)
    assert (events[4].before["divisible"], events[4].after["divisible"]) == (False, True)
    assert (events[5].before["symbol"], events[5].after["symbol"]) == ("mg", "Mg")
    keys = set().union(*(set(e.before) | set(e.after) for e in events))
    assert keys <= {
        "id", "code", "name", "lead", "is_active", "revision", "container", "coolant",
        "divisible", "symbol", "ucum_code", "description",
    }  # fmt: skip
    assert lead.email not in str([(e.before, e.after, e.reason) for e in events])


def test_a_failed_audit_write_leaves_no_change(make_user, serology, mmol, monkeypatch):
    keeper = make_user("keeper", "supervisor")

    def broken(**kwargs):
        raise RuntimeError("audit unavailable")

    monkeypatch.setattr(services, "record_event", broken)
    with pytest.raises(RuntimeError):
        update_section(
            actor=keeper, section_id=serology.pk, expected_revision=1, reason="x", name="New"
        )
    with pytest.raises(RuntimeError):
        create_unit(actor=keeper, code="NEW", symbol="new")
    serology.refresh_from_db()
    assert (serology.name, serology.revision) == ("Serology", 1)
    assert list(Unit.objects.values_list("code", flat=True)) == ["MMOL-L"]


def test_a_catalog_event_cannot_be_rewritten_or_removed(make_user):
    keeper = make_user("keeper", "supervisor")
    create_unit(actor=keeper, code="MG", symbol="mg")
    event = AuditEvent.objects.get()
    with pytest.raises(DatabaseError, match="cannot be updated or deleted"), transaction.atomic():
        AuditEvent.objects.filter(pk=event.pk).update(reason="rewritten")
    with pytest.raises(DatabaseError, match="cannot be updated or deleted"), transaction.atomic():
        AuditEvent.objects.filter(pk=event.pk).delete()
    assert AuditEvent.objects.get().reason == ""


# Database rules ---------------------------------------------------------------------------------


@pytest.mark.parametrize("table", TABLES)
def test_an_upsert_cannot_change_a_code(table, serology, serum, mmol):
    model = TABLES[table]
    obj = model.objects.get()
    before = codes()
    columns = [f.column for f in model._meta.concrete_fields]
    cols = ", ".join(columns)
    changed = ", ".join("'CHANGED'" if c == "code" else c for c in columns)
    refused(
        f"INSERT INTO {table} ({cols}) SELECT {changed} "
        f"FROM {table} WHERE id = %s ON CONFLICT (id) DO UPDATE SET code = EXCLUDED.code",
        [obj.pk],
        match="code never changes once saved",
    )
    # An upsert that keeps the code (conflict on the code itself) is allowed.
    with connection.cursor() as cursor:
        cursor.execute(
            f"INSERT INTO {table} ({cols}) SELECT {cols} FROM {table} WHERE id = %s "
            f"ON CONFLICT (code) DO UPDATE SET revision = {table}.revision + 1",
            [obj.pk],
        )
    assert codes() == before


@pytest.mark.parametrize("table", TABLES)
def test_merge_cannot_change_a_code_or_delete(table, serology, serum, mmol):
    before = codes()
    refused(
        f"MERGE INTO {table} t USING (SELECT id FROM {table}) s ON t.id = s.id "
        "WHEN MATCHED THEN UPDATE SET code = 'MERGED'",
        match="code never changes once saved",
    )
    refused(
        f"MERGE INTO {table} t USING (SELECT id FROM {table}) s ON t.id = s.id "
        "WHEN MATCHED THEN DELETE",
        match="retired, never deleted",
    )
    assert codes() == before


def test_bulk_update_queryset_delete_and_cte_paths_are_refused(serology, serum, mmol):
    before = codes()
    for model in TABLES.values():
        obj = model.objects.get()
        obj.code = "BULK"
        with pytest.raises(IntegrityError), transaction.atomic():
            model.objects.bulk_update([obj], ["code"])
        with pytest.raises(IntegrityError), transaction.atomic():
            model.objects.all().delete()
        table = model._meta.db_table
        refused(
            f"WITH gone AS (DELETE FROM {table} RETURNING id) SELECT count(*) FROM gone",
            match="retired, never deleted",
        )
        refused(f"UPDATE {table} SET code = code || 'X'", match="code never changes")
    assert codes() == before


def test_a_lead_account_cannot_be_deleted_from_under_a_section(make_user, serology):
    from django.db.models import ProtectedError

    lead = make_user("lead", "supervisor")
    Section.objects.filter(pk=serology.pk).update(lead=lead)
    with pytest.raises(ProtectedError), transaction.atomic():
        lead.delete()
    with pytest.raises(IntegrityError), transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
            cursor.execute("DELETE FROM accounts_user_groups WHERE user_id = %s", [lead.pk])
            cursor.execute("DELETE FROM accounts_user WHERE id = %s", [lead.pk])
    assert Section.objects.get().lead_id == lead.pk
