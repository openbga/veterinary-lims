"""The database refuses a change of a code and any deletion, whatever path makes it: a save,
queryset.update, raw SQL. The constraints refuse a malformed code, a coolant outside the list and
a UCUM code with spaces or characters outside ASCII."""

import pytest
from django.db import IntegrityError, connection, transaction

from catalog.models import Section, SpecimenType, Unit

pytestmark = pytest.mark.django_db
TABLES = ("catalog_section", "catalog_specimentype", "catalog_unit")


def refused(sql, params=(), match=None):
    with pytest.raises(IntegrityError, match=match), transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute(sql, params)


@pytest.mark.parametrize("table", TABLES)
def test_a_code_never_changes_through_raw_sql(table, serology, serum, mmol):
    refused(f"UPDATE {table} SET code = 'CHANGED'", match="code never changes once saved")
    refused(f"UPDATE {table} SET code = lower(code)", match="code never changes once saved")
    # Changing other columns, and writing the same code again, is allowed.
    with connection.cursor() as cursor:
        cursor.execute(f"UPDATE {table} SET code = code, revision = revision + 1")
    assert {obj.code for obj in (*Section.objects.all(), *SpecimenType.objects.all())} == {
        "SEROLOGY",
        "SERUM",
    }


@pytest.mark.parametrize("table", TABLES)
def test_no_record_is_ever_deleted(table, serology, serum, mmol):
    refused(f"DELETE FROM {table}", match="retired, never deleted")


def test_the_orm_paths_are_refused_too(serology, serum, mmol):
    for obj in (serology, serum, mmol):
        with pytest.raises(IntegrityError), transaction.atomic():
            type(obj).objects.filter(pk=obj.pk).update(code="OTHER")
        with pytest.raises(IntegrityError), transaction.atomic():
            obj.delete()
    assert Section.objects.count() == SpecimenType.objects.count() == Unit.objects.count() == 1


def test_the_constraints_refuse_malformed_values(serology, serum, mmol):
    refused(
        "INSERT INTO catalog_section (code, name, is_active, revision)"
        " VALUES ('bad code', 'X', true, 1)"
    )
    refused(
        "INSERT INTO catalog_specimentype (code, name, container, coolant, divisible, is_active,"
        " revision) VALUES ('NEW', 'X', '', 'wet_ice', false, true, 1)"
    )
    refused(
        "INSERT INTO catalog_unit (code, symbol, ucum_code, description, is_active, revision)"
        " VALUES ('NEW', 'x', 'mmol L', '', true, 1)"
    )
    refused(
        "INSERT INTO catalog_unit (code, symbol, ucum_code, description, is_active, revision)"
        " VALUES ('NEW', 'x', 'µmol/L', '', true, 1)"
    )
    refused(
        "INSERT INTO catalog_unit (code, symbol, ucum_code, description, is_active, revision)"
        " VALUES ('NEW', '', '', '', true, 1)"
    )
    # A second unit with the symbol in another case is a different unit.
    Unit.objects.create(code="MMOL-L2", symbol="MMOL/L")
    refused(
        "INSERT INTO catalog_unit (code, symbol, ucum_code, description, is_active, revision)"
        " VALUES ('MMOL-L3', 'mmol/L', '', '', true, 1)"
    )


MODELS = (Section, SpecimenType, Unit)


@pytest.mark.parametrize("table", TABLES)
def test_an_id_never_changes_through_raw_sql_or_merge(table, serology, serum, mmol):
    """A record's audit events name it by its id: the database refuses to change one, so a
    record's page keeps finding its history."""
    refused(f"UPDATE {table} SET id = id + 1000", match="id of a .* never changes")
    refused(
        f"MERGE INTO {table} AS t USING (SELECT id FROM {table}) AS s ON t.id = s.id "
        "WHEN MATCHED THEN UPDATE SET id = s.id + 1000",
        match="id of a .* never changes",
    )
    refused(
        f"INSERT INTO {table} SELECT * FROM {table} ON CONFLICT (id) DO UPDATE SET id = 999999",
        match="id of a .* never changes",
    )
    # Writing the same id again is no change.
    with connection.cursor() as cursor:
        cursor.execute(f"UPDATE {table} SET id = id, revision = revision + 1")


@pytest.mark.parametrize("model", MODELS)
def test_an_id_never_changes_through_the_orm(model, serology, serum, mmol):
    obj = model.objects.get()
    with pytest.raises(IntegrityError, match="never changes"), transaction.atomic():
        model.objects.filter(pk=obj.pk).update(id=obj.pk + 1000)
    assert list(model.objects.values_list("pk", flat=True)) == [obj.pk]
