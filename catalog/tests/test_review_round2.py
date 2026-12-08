"""Independent review, round 2 (c1a7ef3): the guard on unapplying catalog.0001_initial, the state
a refused unapply leaves, the fixed id, and the printable-symbol rule, with the cases next to each
change. Tests named test_finding_* assert the intended behaviour and fail on c1a7ef3; tests named
test_question_* record what happens now.

Synthetic data only. Tests that migrate the test database always migrate it forward again.
"""

import pytest
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import DatabaseError, IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.db.migrations.recorder import MigrationRecorder
from django.urls import reverse

from catalog.models import Section, SpecimenType, Unit
from catalog.services import create_unit, update_section, update_unit
from core.models import AuditEvent

REFUSED = "catalog.0001_initial cannot be unapplied"
CATALOG_TABLES = {"catalog_section", "catalog_specimentype", "catalog_unit"}
OBJECT_TYPES = ("catalog.section", "catalog.specimentype", "catalog.unit")


def migrate(targets=None):
    executor = MigrationExecutor(connection)
    executor.loader.build_graph()
    executor.migrate(targets or executor.loader.graph.leaf_nodes())


def triggers():
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT tgname FROM pg_trigger WHERE NOT tgisinternal "
            "AND tgrelid::regclass::text LIKE 'catalog_%%' ORDER BY tgname"
        )
        return [row[0] for row in cursor.fetchall()]


def applied():
    return sorted(
        MigrationRecorder(connection)
        .migration_qs.filter(app="catalog")
        .values_list("name", flat=True)
    )


def tables():
    return CATALOG_TABLES & set(connection.introspection.table_names())


def history_event(object_type, object_id="1"):
    from accounts.models import User

    actor, _ = User.objects.get_or_create(username="history-actor")
    AuditEvent.objects.create(
        actor=actor,
        action=object_type.split(".")[1] + ".created",
        object_type=object_type,
        object_id=object_id,
        after={"code": "SYNTH"},
        reason="review round 2",
    )


ROWS = {
    "section": lambda: Section.objects.create(code="S1", name="Serology"),
    "specimentype": lambda: SpecimenType.objects.create(code="T1", name="Serum", coolant="ambient"),
    "unit": lambda: Unit.objects.create(code="U1", symbol="mg"),
}


# 1. The guard, by every way of reaching zero ----------------------------------------------------


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("steps", ["zero", "0001-then-zero"])
def test_an_empty_catalog_unapplies_and_applies_again_cleanly(steps):
    """No catalog row and no catalog event; other apps' events do not count."""
    history_event("animals.species")
    try:
        if steps == "0001-then-zero":
            migrate([("catalog", "0001_initial")])
            assert applied() == ["0001_initial"] and triggers() == []
        migrate([("catalog", None)])
        assert applied() == [] and tables() == set()
        migrate()
        assert applied() == ["0001_initial", "0002_database_rules"] and len(triggers()) == 6
    finally:
        migrate()


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("kind", ROWS)
@pytest.mark.parametrize("steps", ["zero", "0001-then-zero"])
def test_one_row_of_any_one_kind_refuses_the_reverse_and_keeps_it(kind, steps):
    ROWS[kind]()
    try:
        if steps == "0001-then-zero":
            migrate([("catalog", "0001_initial")])
        with pytest.raises(DatabaseError, match=REFUSED):
            migrate([("catalog", None)])
        assert tables() == CATALOG_TABLES
        assert applied() == ["0001_initial"]
        total = Section.objects.count() + SpecimenType.objects.count() + Unit.objects.count()
        assert total == 1
    finally:
        migrate()
    assert len(triggers()) == 6


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("object_type", OBJECT_TYPES)
def test_history_of_only_one_kind_with_every_row_truncated_refuses_the_reverse(object_type):
    ROWS["section"]()
    ROWS["unit"]()
    history_event(object_type)
    with connection.cursor() as cursor:
        cursor.execute("TRUNCATE catalog_section, catalog_specimentype, catalog_unit")
    try:
        with pytest.raises(DatabaseError, match=REFUSED):
            migrate([("catalog", None)])
        assert tables() == CATALOG_TABLES
        assert AuditEvent.objects.filter(object_type=object_type).count() == 1
    finally:
        migrate()


@pytest.mark.django_db(transaction=True)
def test_unapplying_core_which_catalog_now_depends_on_reaches_the_guard_first():
    """catalog.0001 now depends on core.0001: unapplying core plans catalog's reverse, and the
    guard runs before any catalog table is dropped. The plan order is recorded: anything
    planned before catalog.0001 is unapplied and committed before the refusal."""
    ROWS["unit"]()
    executor = MigrationExecutor(connection)
    plan = [
        (migration.app_label, migration.name)
        for migration, backwards in executor.migration_plan([("core", None)])
    ]
    assert ("catalog", "0001_initial") in plan
    position = plan.index(("catalog", "0001_initial"))
    assert plan.index(("catalog", "0002_database_rules")) < position
    before = plan[:position]
    # Recorded for the report: what a refused `migrate core zero` would already have undone.
    print("PLAN-BEFORE-CATALOG-0001", before)


# 2. The state a refused unapply leaves ----------------------------------------------------------


@pytest.mark.django_db(transaction=True)
def test_question_the_window_after_a_refused_unapply_and_migrate_restoring_it(
    make_user, monkeypatch
):
    """Recorded behaviour: a refused `migrate catalog zero` has already unapplied 0002, so until
    `migrate` runs again the database is at 0001 with no catalog trigger. In that window a code,
    an id and a deletion are all accepted by any path other than the services; the services still
    refuse a code change and never delete; reset_demo refuses (a migration is missing).
    `migrate` restores the triggers and every rule holds again."""
    section = Section.objects.create(code="S1", name="Serology")
    unit = Unit.objects.create(code="U1", symbol="mg")
    keeper = make_user("keeper", "supervisor")
    try:
        with pytest.raises(DatabaseError, match=REFUSED):
            migrate([("catalog", None)])
        assert applied() == ["0001_initial"] and triggers() == []
        with connection.cursor() as cursor:
            cursor.execute(
                "UPDATE catalog_section SET code = 'CHANGED' WHERE id = %s", [section.pk]
            )
            cursor.execute("UPDATE catalog_unit SET id = id + 1000 WHERE id = %s", [unit.pk])
            cursor.execute("DELETE FROM catalog_unit")
        assert Section.objects.get(pk=section.pk).code == "CHANGED"
        assert not Unit.objects.exists()
        # The services still refuse a code change (their own check, not the trigger's).
        with pytest.raises(ValidationError):
            update_section(
                actor=keeper, section_id=section.pk, expected_revision=1, reason="x", code="S9"
            )
        monkeypatch.setenv("ALLOW_DEMO_RESET", "true")
        with pytest.raises(CommandError, match="migrations the database lacks"):
            call_command("reset_demo", interactive=False, verbosity=0)
        migrate()
        assert applied() == ["0001_initial", "0002_database_rules"] and len(triggers()) == 6
        with pytest.raises(IntegrityError), transaction.atomic():
            Section.objects.filter(pk=section.pk).update(code="AGAIN")
        with pytest.raises(IntegrityError), transaction.atomic():
            Section.objects.filter(pk=section.pk).delete()
    finally:
        migrate()


@pytest.mark.django_db(transaction=True)
def test_finding_a_refused_unapply_leaves_the_database_rules_in_place():
    """Intended (docs/architecture.md, catalog/migrations/0002_database_rules.py: the database
    refuses a code change, an id change and a deletion whatever path makes it): a refused
    `migrate catalog zero` should leave the database as it was, its rules included. On c1a7ef3
    the reverse of 0002 has already been committed when 0001 refuses."""
    Section.objects.create(code="S1", name="Serology")
    try:
        with pytest.raises(DatabaseError, match=REFUSED):
            migrate([("catalog", None)])
        assert applied() == ["0001_initial", "0002_database_rules"]
        assert len(triggers()) == 6
    finally:
        migrate()


# 3. The fixed id ----------------------------------------------------------------------------------


def refused(sql, params=(), match="id of a .* never changes"):
    with pytest.raises(IntegrityError, match=match), transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute(sql, params)


@pytest.mark.django_db
@pytest.mark.parametrize("model", [Section, SpecimenType, Unit])
def test_an_id_change_is_refused_by_every_path_and_ordinary_saves_still_work(
    model, serology, serum, mmol
):
    table = model._meta.db_table
    obj = model.objects.get()
    refused(f"UPDATE {table} SET id = DEFAULT")
    refused(f"UPDATE {table} SET (id, revision) = (id + 1, revision)")
    refused(
        f"INSERT INTO {table} SELECT * FROM {table} ON CONFLICT (code) DO UPDATE SET id = 777777"
    )
    refused(
        f"MERGE INTO {table} t USING (SELECT id FROM {table}) s ON t.id = s.id "
        "WHEN MATCHED THEN UPDATE SET id = s.id + 5"
    )
    refused(f"WITH moved AS (UPDATE {table} SET id = -id RETURNING id) SELECT count(*) FROM moved")
    with pytest.raises(IntegrityError), transaction.atomic():
        model.objects.filter(pk=obj.pk).update(id=obj.pk + 1)
    # bulk_update cannot name the primary key at all (Django refuses before SQL).
    with pytest.raises(ValueError, match="primary key"):
        model.objects.bulk_update([obj], ["id"])
    # Ordinary saves: a full save (code in the SET list, the trigger fires and passes), a save of
    # one field, queryset.update of other columns, bulk_update of other columns.
    obj.revision += 1
    obj.save()
    obj.revision += 1
    obj.save(update_fields=["revision"])
    model.objects.filter(pk=obj.pk).update(revision=10)
    obj.refresh_from_db()
    obj.revision = 11
    model.objects.bulk_update([obj], ["revision"])
    obj.refresh_from_db()
    assert (obj.pk, obj.revision) == (model.objects.get().pk, 11)
    # A save with a new pk is a new row, not a changed id: refused here by the unique code.
    original = obj.pk
    obj.pk = None
    with pytest.raises(IntegrityError), transaction.atomic():
        obj.save()
    assert list(model.objects.values_list("pk", flat=True)) == [original]


@pytest.mark.django_db
def test_services_still_save_after_the_trigger_change(keeper, serology, mmol):
    update_section(actor=keeper, section_id=serology.pk, expected_revision=1, reason="x", name="N")
    update_unit(actor=keeper, unit_id=mmol.pk, expected_revision=1, reason="x", symbol="mmol/l")
    serology.refresh_from_db()
    mmol.refresh_from_db()
    assert (serology.name, serology.revision, mmol.symbol, mmol.revision) == ("N", 2, "mmol/l", 2)


# 4. The printable symbol --------------------------------------------------------------------------

UNPRINTED = {  # Cc and Cf, inside and alone
    "tab": "m\x09g",
    "newline": "m\x0ag",
    "del": "mg\x7f",
    "c1-nel-inside": "m\x85g",
    "zwsp-alone": "\u200b",
    "zwnj": "m\u200cg",
    "bom": "\ufeffmg",
    "rlo": "\u202emg",
    "mongolian-vowel-separator": "mg\u180e",
    "language-tag": "mg\U000e0001",
    "word-joiner": "m\u2060g",
}
KEPT = {  # printed characters, and characters outside Cc and Cf, kept as typed
    "micro": "\xb5g",
    "mu": "\u03bcg",
    "superscript": "\xd710\u2079/L",
    "combining-acute": "me\u0301g",
    "nbsp-inside": "m\xa0g",
    "thin-space-inside": "10\u2009g",
}
INVISIBLE_NOT_REFUSED = {  # print nothing, yet outside Cc and Cf
    "hangul-filler-Lo": "\u3164",
    "halfwidth-hangul-filler-Lo": "\uffa0",
    "braille-blank-So": "\u2800",
    "grapheme-joiner-Mn": "mg\u034f",
    "variation-selector-Mn": "mg\ufe0f",
}


@pytest.mark.django_db
@pytest.mark.parametrize("name", UNPRINTED)
def test_a_control_or_format_character_is_refused_by_form_service_and_model(
    client, keeper, mmol, name
):
    symbol = UNPRINTED[name]
    with pytest.raises(ValidationError) as model_error:
        Unit(code="NEW", symbol=symbol).full_clean()
    assert "symbol" in model_error.value.message_dict
    with pytest.raises(ValidationError):
        create_unit(actor=keeper, code="NEW", symbol=symbol)
    with pytest.raises(ValidationError):
        update_unit(actor=keeper, unit_id=mmol.pk, expected_revision=1, reason="x", symbol=symbol)
    client.force_login(keeper)
    response = client.post(reverse("catalog:unit-create"), {"code": "NEW", "symbol": symbol})
    assert response.status_code == 200
    assert "Remove the characters that do not print" in response.content.decode()
    edit = client.post(
        reverse("catalog:unit-edit", args=[mmol.pk]),
        {"expected_revision": 1, "reason": "x", "is_active": "on", "symbol": symbol,
         "ucum_code": "", "description": ""},
    )  # fmt: skip
    assert edit.status_code == 200
    assert "Remove the characters that do not print" in edit.content.decode()
    assert edit.context["form"].data["symbol"] == symbol
    mmol.refresh_from_db()
    assert (mmol.symbol, mmol.revision) == ("mmol/L", 1)
    assert list(Unit.objects.values_list("code", flat=True)) == ["MMOL-L"]


@pytest.mark.django_db
def test_printed_characters_and_inner_unicode_spaces_are_kept_exactly(client, keeper):
    client.force_login(keeper)
    for n, symbol in enumerate(KEPT.values()):
        response = client.post(reverse("catalog:unit-create"), {"code": f"K{n}", "symbol": symbol})
        assert response.status_code == 302, symbol
    assert sorted(Unit.objects.values_list("symbol", flat=True)) == sorted(KEPT.values())


@pytest.mark.django_db
@pytest.mark.parametrize(
    "spaces",
    ["\u00a0", "\u2009\u202f", "\u3000", "\u2028", "\u2029", "\u00a0\u2028\u3000"],
)
def test_a_symbol_of_only_unicode_spaces_or_separators_is_refused_as_blank(client, keeper, spaces):
    """Zs, Zl and Zp are not refused as such, but every one of them is a space to Python's strip(),
    which the form and the service apply first: a symbol of only such characters is empty."""
    with pytest.raises(ValidationError) as refused_:
        create_unit(actor=keeper, code="BLANK", symbol=spaces)
    assert "symbol" in refused_.value.message_dict
    client.force_login(keeper)
    response = client.post(reverse("catalog:unit-create"), {"code": "BLANK", "symbol": spaces})
    assert response.status_code == 200 and response.context["form"].errors.get("symbol")
    assert not Unit.objects.exists()


@pytest.mark.django_db
def test_question_a_line_or_paragraph_separator_inside_a_symbol_is_kept(keeper):
    """Recorded behaviour: Zl and Zp are kept inside a symbol, where a report would break the
    line; the ruling refuses Cc and Cf only."""
    unit = create_unit(actor=keeper, code="SEP", symbol="mg\u2028dL")
    assert unit.symbol == "mg\u2028dL"


@pytest.mark.django_db
@pytest.mark.parametrize("name", INVISIBLE_NOT_REFUSED)
def test_finding_a_symbol_that_prints_nothing_is_refused_as_the_release_note_says(
    client, keeper, name
):
    """Intended, as changelog.d/2026-12-08-sections-specimen-types-and-units.md states it ("a
    symbol must print, so tabs and invisible characters are refused") and docs/architecture.md
    ("must print something"): a symbol made only of a character that prints nothing, or mg
    followed by one, is refused. On c1a7ef3 these are outside Unicode Cc and Cf and are saved;
    with mg already present, mg followed by U+034F or U+FE0F is a second unit printing as mg."""
    Unit.objects.create(code="MG", symbol="mg")
    client.force_login(keeper)
    symbol = INVISIBLE_NOT_REFUSED[name]
    response = client.post(reverse("catalog:unit-create"), {"code": "INVIS", "symbol": symbol})
    assert response.status_code == 200, f"{name} was saved as a symbol"
    assert not Unit.objects.filter(code="INVIS").exists()


@pytest.mark.django_db
def test_question_the_rule_is_not_in_the_database(keeper):
    """Recorded behaviour: printable_symbol is a model validator only (no check constraint), so a
    write that skips full_clean (a raw insert, Model.objects.create) still stores one."""
    unit = Unit.objects.create(code="RAW", symbol="mg\u200b")
    assert unit.symbol == "mg\u200b"
    with connection.cursor() as cursor:
        cursor.execute(
            "INSERT INTO catalog_unit (code, symbol, ucum_code, description, is_active, revision)"
            " VALUES ('RAW2', %s, '', '', true, 1)",
            ["\u00ad"],
        )
    # Such a unit cannot then be retired or corrected in anything but its symbol.
    with pytest.raises(ValidationError):
        update_unit(actor=keeper, unit_id=unit.pk, expected_revision=1, reason="x", is_active=False)


@pytest.mark.django_db(transaction=True)
def test_question_a_refused_migrate_core_zero_leaves_the_history_rewritable(make_user):
    """Recorded behaviour: catalog.0001 now depends on core.0001, so `migrate core zero` reaches
    the catalog guard, but only after core.0002 (the audit history's immutability trigger) and
    catalog.0002 have been unapplied and committed. Until `migrate` runs again an audit event can
    be rewritten. `migrate` restores both."""
    keeper = make_user("keeper", "supervisor")
    create_unit(actor=keeper, code="MG", symbol="mg")
    try:
        with pytest.raises(DatabaseError, match=REFUSED):
            migrate([("core", None)])
        with connection.cursor() as cursor:
            cursor.execute("UPDATE core_auditevent SET reason = 'rewritten'")
        assert set(AuditEvent.objects.values_list("reason", flat=True)) == {"rewritten"}
        assert triggers() == []
        migrate()
        assert len(triggers()) == 6
        with pytest.raises(DatabaseError), transaction.atomic():
            AuditEvent.objects.update(reason="again")
    finally:
        migrate()
