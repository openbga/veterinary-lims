"""The database's own rules for panels (catalog migration 0008), tried with SQL that skips
catalog.panels: a code and an id never change, a panel is never deleted, a panel revision is
append-only, a panel's current revision is one of its own that never goes back or to none and is
the newest when the transaction commits; and the migrations' way down (0008 and 0007): refused
while a panel or the history of one exists, clean on an empty database.

The tests that migrate the test database always migrate it forward again."""

import pytest
from django.db import DatabaseError, IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor

from catalog.lab_tests import create_test
from catalog.models import Panel, PanelRevision
from catalog.panels import create_panel, update_panel
from core.models import AuditEvent

BEFORE_RULES = [("catalog", "0007_panels")]
BEFORE_PANELS = [("catalog", "0006_reference_interval_rules")]
PANEL_TABLES = {
    "catalog_panel",
    "catalog_panel_tests",
    "catalog_panel_species",
    "catalog_panelrevision",
}
PANEL_TRIGGERS = {
    "catalog_panel_identity_is_fixed",
    "catalog_panel_is_kept",
    "catalog_panelrevision_is_kept",
    "catalog_panel_current_revision",
    "catalog_panel_points_at_newest",
    "catalog_panelrevision_points_at_newest",
}
PANEL_FUNCTIONS = {
    "catalog_panelrevision_is_kept",
    "catalog_panel_points_at_newest",
    "catalog_panel_current_revision",
}
NEWEST = "current revision is its newest revision"

pytestmark = pytest.mark.django_db


def execute(sql, params=()):
    with connection.cursor() as cursor:
        cursor.execute(sql, params)
        return cursor.fetchone() if cursor.description else cursor.rowcount


def refused(sql, params=(), match=None):
    """Run `sql` in its own savepoint and expect the database to refuse it."""
    with pytest.raises(IntegrityError, match=match), transaction.atomic():
        execute(sql, params)


def migrate(targets=None):
    executor = MigrationExecutor(connection)
    executor.loader.build_graph()
    executor.migrate(targets or executor.loader.graph.leaf_nodes())


def applied(app="catalog"):
    with connection.cursor() as cursor:
        cursor.execute("SELECT name FROM django_migrations WHERE app = %s ORDER BY name", [app])
        return [row[0] for row in cursor.fetchall()]


def tables():
    return set(connection.introspection.table_names()) & PANEL_TABLES


def triggers():
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT tgname FROM pg_trigger WHERE NOT tgisinternal "
            "AND tgrelid::regclass::text = ANY(%s)",
            [["catalog_panel", "catalog_panelrevision"]],
        )
        return {row[0] for row in cursor.fetchall()}


def functions(pattern="catalog_panel%"):
    with connection.cursor() as cursor:
        cursor.execute("SELECT proname FROM pg_proc WHERE proname LIKE %s", [pattern])
        return {row[0] for row in cursor.fetchall()}


@pytest.fixture
def restore():
    yield
    migrate()


@pytest.fixture
def make_lab_test(keeper, serology, serum):
    def make(code, name):
        return create_test(
            actor=keeper, code=code, name=name, section=serology, specimen_types=[serum]
        )

    return make


@pytest.fixture
def glucose(make_lab_test):
    return make_lab_test("GLU", "Glucose")


@pytest.fixture
def wellness(keeper, glucose, dog):
    return create_panel(
        actor=keeper, code="WELLNESS", name="Wellness", tests=[glucose], species=[dog]
    )


@pytest.fixture
def other(keeper, glucose):
    return create_panel(actor=keeper, code="OTHER", name="Other panel", tests=[glucose])


def add_revision(panel, number, keeper):
    """A revision of `panel` written straight to the table, without moving the pointer."""
    return PanelRevision.objects.create(
        panel=panel,
        number=number,
        content=Panel.objects.get(pk=panel.pk).current_revision.content,
        created_by=keeper,
    )


# --- A code and an id never change; a panel is never deleted -------------------------------------


@pytest.mark.parametrize(
    ("assignment", "message"),
    [
        ("code = 'RENAMED'", "panel code never changes"),
        ("code = lower(code)", "panel code never changes"),
        ("id = id + 1000", "id of a panel never changes"),
        ("id = id + 1000, code = 'RENAMED'", "never changes"),
    ],
)
def test_a_panels_code_and_id_never_change(wellness, assignment, message):
    refused(f"UPDATE catalog_panel SET {assignment} WHERE id = %s", [wellness.pk], message)
    stored = Panel.objects.get(pk=wellness.pk)
    assert stored.code == "WELLNESS"


def test_the_other_columns_of_a_panel_do_change(wellness):
    execute(
        "UPDATE catalog_panel SET name = 'Renamed', is_active = false, revision = 7 WHERE id = %s",
        [wellness.pk],
    )
    stored = Panel.objects.get(pk=wellness.pk)
    assert (stored.name, stored.is_active, stored.revision) == ("Renamed", False, 7)
    assert stored.current_revision_id == wellness.current_revision_id


def test_a_panel_is_never_deleted(wellness):
    refused("DELETE FROM catalog_panel WHERE id = %s", [wellness.pk], "retired, never deleted")
    # Not even one that has no revision and no list.
    execute(
        "INSERT INTO catalog_panel (code, name, is_active, revision) "
        "VALUES ('BARE', 'Bare', true, 1)"
    )
    refused("DELETE FROM catalog_panel WHERE code = 'BARE'", match="retired, never deleted")
    with pytest.raises(IntegrityError, match="retired, never deleted"), transaction.atomic():
        Panel.objects.get(code="BARE").delete()
    refused("DELETE FROM catalog_panel", match="retired, never deleted")
    assert Panel.objects.count() == 2


def test_the_lists_of_a_panel_may_be_replaced(wellness, glucose, dog):
    """A panel's tests and species change with it: what an order keeps is its revision."""
    execute("DELETE FROM catalog_panel_tests WHERE panel_id = %s", [wellness.pk])
    execute("DELETE FROM catalog_panel_species WHERE panel_id = %s", [wellness.pk])
    assert not wellness.tests.exists() and not wellness.species.exists()
    wellness.tests.add(glucose)
    wellness.species.add(dog)
    assert wellness.tests.count() == 1 and wellness.species.count() == 1


# --- A revision is append-only -----------------------------------------------------------------


@pytest.mark.parametrize(
    "assignment",
    [
        "reason = 'Rewritten'",
        "number = number + 1",
        "content = '{}'::jsonb",
        "panel_id = %(other)s",
        "created_at = '2001-01-01T00:00:00Z'",
        "created_by_id = created_by_id",
        "id = id + 1000",
    ],
)
def test_a_panel_revision_never_changes(wellness, other, assignment):
    revision = wellness.current_revision
    refused(
        f"UPDATE catalog_panelrevision SET {assignment} WHERE id = %(id)s",
        {"id": revision.pk, "other": other.pk},
        "never changes and is never deleted",
    )
    stored = PanelRevision.objects.get(pk=revision.pk)
    assert (stored.number, stored.reason, stored.content) == (
        revision.number,
        revision.reason,
        revision.content,
    )


def test_a_panel_revision_is_never_deleted(wellness):
    revision = wellness.current_revision
    refused(
        "DELETE FROM catalog_panelrevision WHERE id = %s",
        [revision.pk],
        "never changes and is never deleted",
    )
    refused("DELETE FROM catalog_panelrevision", match="never changes and is never deleted")
    assert PanelRevision.objects.filter(pk=revision.pk).exists()


def test_a_panels_revisions_are_numbered_once_from_one(wellness, keeper):
    with pytest.raises(IntegrityError, match="panelrevision_panel_number"), transaction.atomic():
        add_revision(wellness, 1, keeper)
    with pytest.raises(IntegrityError, match="panelrevision_number"), transaction.atomic():
        add_revision(wellness, 0, keeper)
    assert PanelRevision.objects.filter(panel=wellness).count() == 1


# --- The current revision ----------------------------------------------------------------------


def test_the_current_revision_is_one_of_the_panels_own(wellness, other):
    refused(
        "UPDATE catalog_panel SET current_revision_id = %s WHERE id = %s",
        [other.current_revision_id, wellness.pk],
        "one of its own revisions",
    )
    refused(
        "INSERT INTO catalog_panel (code, name, is_active, revision, current_revision_id) "
        "VALUES ('COPY', 'Copy', true, 1, %s)",
        [other.current_revision_id],
        "one of its own revisions",
    )
    assert Panel.objects.get(pk=wellness.pk).current_revision_id == wellness.current_revision_id
    assert not Panel.objects.filter(code="COPY").exists()


def test_the_current_revision_never_goes_back(wellness, keeper):
    first = wellness.current_revision
    update_panel(
        actor=keeper,
        panel_id=wellness.pk,
        expected_revision=wellness.revision,
        reason="Renamed",
        name="Renamed",
    )
    second = Panel.objects.get(pk=wellness.pk).current_revision
    assert second.number == 2
    refused(
        "UPDATE catalog_panel SET current_revision_id = %s WHERE id = %s",
        [first.pk, wellness.pk],
        "never goes back to an earlier one",
    )
    # Naming the one it has is no change of it.
    execute(
        "UPDATE catalog_panel SET current_revision_id = %s WHERE id = %s", [second.pk, wellness.pk]
    )
    assert Panel.objects.get(pk=wellness.pk).current_revision_id == second.pk


def test_a_panel_keeps_a_current_revision_once_it_has_one(wellness):
    refused(
        "UPDATE catalog_panel SET current_revision_id = NULL WHERE id = %s",
        [wellness.pk],
        "keeps a current revision",
    )
    assert Panel.objects.get(pk=wellness.pk).current_revision_id == wellness.current_revision_id


def test_a_panel_may_be_saved_before_its_first_revision():
    """The service saves the panel, then writes revision 1, then points at it."""
    execute(
        "INSERT INTO catalog_panel (code, name, is_active, revision) VALUES ('NEW', 'New', true, 1)"
    )
    assert Panel.objects.get(code="NEW").current_revision_id is None


@pytest.mark.django_db(transaction=True)
def test_at_commit_a_newer_revision_the_pointer_does_not_name_is_refused(wellness, keeper):
    first = wellness.current_revision
    with pytest.raises(IntegrityError, match=NEWEST), transaction.atomic():
        add_revision(wellness, 2, keeper)  # the pointer not moved
    numbers = PanelRevision.objects.filter(panel=wellness).values_list("number", flat=True)
    assert list(numbers) == [1]
    assert Panel.objects.get(pk=wellness.pk).current_revision_id == first.pk


@pytest.mark.django_db(transaction=True)
def test_at_commit_a_pointer_that_skips_the_newest_revision_is_refused(wellness, keeper):
    with pytest.raises(IntegrityError, match=NEWEST), transaction.atomic():
        second = add_revision(wellness, 2, keeper)
        add_revision(wellness, 3, keeper)
        Panel.objects.filter(pk=wellness.pk).update(current_revision=second)
    assert PanelRevision.objects.filter(panel=wellness).count() == 1
    assert Panel.objects.get(pk=wellness.pk).current_revision.number == 1


@pytest.mark.django_db(transaction=True)
def test_at_commit_a_pointer_that_names_the_newest_revision_is_kept(wellness, keeper):
    with transaction.atomic():  # the revisions first, the pointer after, as the service does
        add_revision(wellness, 2, keeper)
        third = add_revision(wellness, 3, keeper)
        Panel.objects.filter(pk=wellness.pk).update(current_revision=third)
    assert Panel.objects.get(pk=wellness.pk).current_revision_id == third.pk


@pytest.mark.django_db(transaction=True)
def test_the_service_commits_under_the_rule_and_a_stray_revision_beside_it_is_refused(
    wellness, keeper
):
    changed = update_panel(
        actor=keeper,
        panel_id=wellness.pk,
        expected_revision=wellness.revision,
        reason="Renamed",
        name="Renamed",
    )
    assert changed.current_revision.number == 2
    with pytest.raises(IntegrityError, match=NEWEST), transaction.atomic():
        update_panel(
            actor=keeper,
            panel_id=wellness.pk,
            expected_revision=changed.revision,
            reason="Renamed again",
            name="Renamed again",
        )
        add_revision(wellness, 4, keeper)  # newer than the one the service pointed at
    stored = Panel.objects.get(pk=wellness.pk)
    assert (stored.name, stored.current_revision.number) == ("Renamed", 2)


# --- Unapplying 0008 and 0007 ------------------------------------------------------------------


@pytest.mark.django_db(transaction=True)
def test_an_empty_database_reverses_both_migrations_and_applies_them_again(restore):
    assert applied()[-16:] == [
        "0007_panels",
        "0008_panel_rules",
        "0009_titre_settings",
        "0010_calculation_settings",
        "0011_critical_limits",
        "0012_culture_lists",
        "0013_narrative",
        "0014_official_forms",
        "0015_merge_0009_titre_settings_0014_official_forms",  # joins the two catalog leaves
        "0016_merge_0010_calculation_settings_0015_merge",  # joins calculations to them
        "0017_merge_0011_critical_limits_0016_merge",  # joins critical limits to them
        "0018_merge_0012_culture_lists_0017_merge",  # joins culture lists to them
        "0019_merge_0013_narrative_0018_merge",  # joins the narrative item to them
        "0020_susceptibility",  # the antimicrobial susceptibility item
        "0021_method_register",
        "0022_method_register_rules",
    ]
    assert tables() == PANEL_TABLES and PANEL_TRIGGERS <= triggers()
    assert PANEL_FUNCTIONS <= functions()

    migrate(BEFORE_RULES)  # 0008 down: the tables stay, the rules go
    assert applied()[-1] == "0007_panels"
    assert tables() == PANEL_TABLES
    assert not PANEL_TRIGGERS & triggers() and not PANEL_FUNCTIONS & functions()
    # The two rules every catalog record shares (0002) stay for the others.
    assert {"catalog_identity_is_fixed", "catalog_record_is_kept"} <= functions("catalog_%")

    migrate(BEFORE_PANELS)  # and 0007: the tables go too
    assert applied()[-1] == "0006_reference_interval_rules"
    assert not tables()
    assert "catalog_test" in connection.introspection.table_names()  # nothing earlier went

    migrate()
    assert applied()[-16:] == [
        "0007_panels",
        "0008_panel_rules",
        "0009_titre_settings",
        "0010_calculation_settings",
        "0011_critical_limits",
        "0012_culture_lists",
        "0013_narrative",
        "0014_official_forms",
        "0015_merge_0009_titre_settings_0014_official_forms",  # joins the two catalog leaves
        "0016_merge_0010_calculation_settings_0015_merge",  # joins calculations to them
        "0017_merge_0011_critical_limits_0016_merge",  # joins critical limits to them
        "0018_merge_0012_culture_lists_0017_merge",  # joins culture lists to them
        "0019_merge_0013_narrative_0018_merge",  # joins the narrative item to them
        "0020_susceptibility",  # the antimicrobial susceptibility item
        "0021_method_register",
        "0022_method_register_rules",
    ]
    assert tables() == PANEL_TABLES and PANEL_TRIGGERS <= triggers()
    assert PANEL_FUNCTIONS <= functions()


@pytest.mark.django_db(transaction=True)
def test_the_rules_hold_again_after_a_reverse_and_an_apply(restore, keeper, glucose):
    migrate(BEFORE_PANELS)
    migrate()
    panel = create_panel(actor=keeper, code="AGAIN", name="Again", tests=[glucose])
    refused(
        "UPDATE catalog_panel SET code = 'CHANGED' WHERE id = %s", [panel.pk], "code never changes"
    )
    refused("DELETE FROM catalog_panel WHERE id = %s", [panel.pk], "retired, never deleted")
    refused(
        "UPDATE catalog_panelrevision SET reason = 'x' WHERE id = %s",
        [panel.current_revision_id],
        "never changes and is never deleted",
    )


@pytest.mark.django_db(transaction=True)
def test_reversing_0008_is_refused_while_a_panel_exists(restore, wellness):
    # Exercise 0008 itself: isolate the panel guard from the later catalog migrations (titres,
    # calculations, critical limits and official forms).
    migrate([("catalog", "0008_panel_rules")])
    before = applied()
    with pytest.raises(DatabaseError, match="0008_panel_rules cannot be unapplied") as error:
        migrate(BEFORE_RULES)
    assert "manage.py migrate catalog" in str(error.value)
    assert applied() == before
    # Nothing was left part-way down: the rules still hold, the panel and its history are there.
    assert PANEL_TRIGGERS <= triggers() and PANEL_FUNCTIONS <= functions()
    assert Panel.objects.filter(pk=wellness.pk).exists()
    assert AuditEvent.objects.filter(action="panel.created").exists()
    refused("UPDATE catalog_panel SET code = 'CHANGED' WHERE id = %s", [wellness.pk], "code never")
    # The same going further down: 0008's guard is the first to run.
    with pytest.raises(DatabaseError, match="manage.py migrate"):
        migrate(BEFORE_PANELS)
    assert applied() == before


@pytest.mark.django_db(transaction=True)
def test_reversing_is_refused_while_only_the_history_of_a_panel_exists(restore, keeper):
    migrate([("catalog", "0008_panel_rules")])  # isolate the panel guard after titres
    AuditEvent.objects.create(
        actor=keeper, action="panel.created", object_type="catalog.panel", object_id="1"
    )
    assert not Panel.objects.exists()
    migrate([("catalog", "0008_panel_rules")])  # Exercise 0008 itself.
    before = applied()
    with pytest.raises(DatabaseError, match="0008_panel_rules cannot be unapplied"):
        migrate(BEFORE_RULES)
    with pytest.raises(DatabaseError, match="manage.py migrate"):
        migrate(BEFORE_PANELS)
    assert applied() == before and PANEL_TRIGGERS <= triggers()


@pytest.mark.django_db(transaction=True)
def test_an_event_of_another_record_does_not_keep_the_panels_migrations(restore, keeper):
    AuditEvent.objects.create(
        actor=keeper, action="test.created", object_type="catalog.test", object_id="1"
    )
    migrate(BEFORE_PANELS)
    assert not tables()
    migrate()
    assert tables() == PANEL_TABLES


@pytest.mark.django_db(transaction=True)
def test_reversing_0007_is_refused_while_a_panel_exists_even_with_0008_already_down(
    restore, glucose
):
    migrate(BEFORE_RULES)  # the rules are gone: a panel goes in as written
    panel = Panel.objects.create(code="LOOSE", name="Loose")
    panel.tests.add(glucose)
    before = applied()
    with pytest.raises(DatabaseError, match="0007_panels cannot be unapplied") as error:
        migrate(BEFORE_PANELS)
    assert "manage.py migrate catalog" in str(error.value)
    assert applied() == before
    assert tables() == PANEL_TABLES and Panel.objects.filter(code="LOOSE").exists()


@pytest.mark.django_db(transaction=True)
def test_reversing_0007_is_refused_while_only_the_history_of_a_panel_exists(restore, keeper):
    migrate(BEFORE_RULES)
    AuditEvent.objects.create(
        actor=keeper, action="panel.updated", object_type="catalog.panel", object_id="9"
    )
    before = applied()
    with pytest.raises(DatabaseError, match="0007_panels cannot be unapplied"):
        migrate(BEFORE_PANELS)
    assert applied() == before and tables() == PANEL_TABLES
