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
