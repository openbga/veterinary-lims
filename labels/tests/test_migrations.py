"""Labels migrations 0001 and 0002 on the way up and down: an empty database reverses and upgrades
again; reversing is refused while any record of the labels app (the label size, a print) or any
audit event of one exists, and the refusal leaves the tables, the rules and every migration of the
app as they were; the guard is the last operation of each migration, so the first to run on the way
down; reversing a migration the labels app depends on goes through the labels guard first."""

import pytest
from django.db import DatabaseError, connection, transaction
from django.db.migrations import RunSQL
from django.db.migrations.executor import MigrationExecutor

from core.audit import record_event
from labels.models import LabelPrint, LabelSettings

pytestmark = pytest.mark.django_db(transaction=True)

FIRST = "0001_label_size_and_prints"
SECOND = "0002_label_database_rules"
TABLES = {"labels_labelsettings", "labels_labelprint", "labels_printedspecimen"}
TRIGGERS = {
    "labels_labelprint_rules",
    "labels_printedspecimen_rules",
    "labels_labelsettings_is_kept",
}
FUNCTIONS = {"labels_print_rules", "labels_settings_is_kept"}
ACCESSIONS_REVERSE = ("accessions", "0003_specimens_and_rejection_reasons")


def migrate(targets=None):
    executor = MigrationExecutor(connection)
    executor.loader.build_graph()
    executor.migrate(targets or executor.loader.graph.leaf_nodes())


def plan(targets):
    executor = MigrationExecutor(connection)
    return [
        (migration.app_label, migration.name, backwards)
        for migration, backwards in executor.migration_plan(targets)
    ]


def applied(app="labels"):
    with connection.cursor() as cursor:
        cursor.execute("SELECT name FROM django_migrations WHERE app = %s ORDER BY name", [app])
        return [row[0] for row in cursor.fetchall()]


def tables():
    return TABLES & set(connection.introspection.table_names())


def triggers():
    with connection.cursor() as cursor:
        cursor.execute("SELECT tgname FROM pg_trigger WHERE NOT tgisinternal")
        return TRIGGERS & {row[0] for row in cursor.fetchall()}


def functions():
    with connection.cursor() as cursor:
        cursor.execute("SELECT proname FROM pg_proc")
        return FUNCTIONS & {row[0] for row in cursor.fetchall()}


def intact():
    return (
        tables() == TABLES
        and triggers() == TRIGGERS
        and functions() == FUNCTIONS
        and applied() == [FIRST, SECOND]
    )


@pytest.fixture
def restore():
    yield
    migrate()


def keep(kind, print_now=None, add=None, sup=None):
    """Keep one record of the labels app (or only its history)."""
    if kind == "size":
        # A saved size: the row labels.0001 made (the default at revision 1) alone is no record.
        LabelSettings.objects.filter(pk=1).update(width_mm="57", revision=2)
    elif kind == "print":
        print_now([add()])
    else:
        with transaction.atomic():
            record_event(
                actor=sup,
                action="labels.size_set",
                obj=LabelSettings(pk=1),
                after={"width_mm": "57.0", "height_mm": "25.4"},
                reason="Gone",
            )


# --- An empty database --------------------------------------------------------------------------


def test_the_unapply_plan_is_the_two_migrations_newest_first():
    assert plan([("labels", None)]) == [("labels", SECOND, True), ("labels", FIRST, True)]


def test_an_empty_database_reverses_to_zero_and_upgrades_again(restore):
    assert intact()
    migrate([("labels", None)])
    assert applied() == []
    assert tables() == set() and triggers() == set() and functions() == set()
    migrate()
    assert intact()
    assert not LabelPrint.objects.exists()


def test_an_empty_database_reverses_one_migration_at_a_time(restore):
    migrate([("labels", FIRST)])
    assert applied() == [FIRST]
    assert tables() == TABLES  # 0001 made the tables
    assert triggers() == set() and functions() == set()  # 0002 made the rules
    migrate([("labels", None)])
    assert tables() == set() and applied() == []
    migrate([("labels", FIRST)])
    assert applied() == [FIRST] and triggers() == set()
    migrate()
    assert intact()


def test_the_rules_work_again_after_a_reverse_and_upgrade(restore, add, print_now):
    migrate([("labels", None)])
    migrate()
    label_print, _ = print_now([add()])
    assert LabelPrint.objects.get().pk == label_print.pk
    with pytest.raises(DatabaseError, match="never changed or deleted"), transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute("UPDATE labels_labelprint SET copies = 2")


# --- Records kept -------------------------------------------------------------------------------


@pytest.mark.parametrize("kind", ["size", "print", "event"])
@pytest.mark.parametrize("target", [None, FIRST])
def test_reversing_is_refused_while_a_record_or_its_history_is_kept(
    restore, kind, target, add, print_now, sup
):
    keep(kind, print_now, add, sup)
    with pytest.raises(DatabaseError, match="manage.py migrate"):
        migrate([("labels", target)])
    assert intact()  # nothing was dropped and no migration was unapplied
    with pytest.raises(DatabaseError, match="Label records or their history exist"):
        migrate([("labels", None)])
    assert intact()
    assert (LabelSettings.objects.get().revision > 1) == (kind == "size")
    assert LabelPrint.objects.exists() == (kind == "print")


def test_a_print_alone_refuses_with_the_size_row_as_the_migration_made_it(restore, add, print_now):
    print_now([add()])
    assert LabelSettings.objects.get().revision == 1
    with pytest.raises(DatabaseError, match="manage.py migrate"):
        migrate([("labels", None)])
    assert intact()


def test_only_an_audit_event_of_the_labels_app_counts(restore, add, sup, leaked):
    from core.models import AuditEvent

    # An event of another app is no reason to refuse.
    with transaction.atomic():
        record_event(actor=sup, action="rejectionreason.created", obj=leaked, after={})
    migrate([("labels", None)])
    assert tables() == set()
    migrate()
    # A `labels.` event is.
    AuditEvent.objects.create(
        actor=sup, action="labels.printed", object_type="labels.labelprint", object_id="1"
    )
    with pytest.raises(DatabaseError, match="manage.py migrate"):
        migrate([("labels", None)])
    assert intact()


@pytest.mark.parametrize("kind", ["size", "event"])
def test_the_first_migrations_guard_refuses_on_its_own(restore, kind, sup):
    """With the rules gone (0002 reversed on an empty database), a record written without them is
    still kept by 0001's guard."""
    migrate([("labels", FIRST)])
    if kind == "size":
        with connection.cursor() as cursor:
            cursor.execute(
                "UPDATE labels_labelsettings SET width_mm = 57, revision = 2 WHERE id = 1"
            )
    else:
        keep("event", sup=sup)
    with pytest.raises(DatabaseError, match="manage.py migrate"):
        migrate([("labels", None)])
    assert tables() == TABLES
    assert applied() == [FIRST]


def test_the_message_says_what_stays_and_where_to_go(restore, add, print_now):
    print_now([add()])
    with pytest.raises(DatabaseError) as exc:
        migrate([("labels", None)])
    text = str(exc.value)
    assert "manage.py migrate" in text
    assert "Nothing of the labels app was changed" in text


# --- The guard is the last operation of each migration ------------------------------------------


@pytest.mark.parametrize("name", [FIRST, SECOND])
def test_the_guard_is_the_last_operation_and_does_nothing_going_up(name):
    executor = MigrationExecutor(connection)
    operations = executor.loader.get_migration("labels", name).operations
    guard = operations[-1]
    assert isinstance(guard, RunSQL)
    assert guard.sql == RunSQL.noop  # forward: nothing
    reverse = " ".join(guard.reverse_sql.split())
    # First hold every table of the app, then look.
    lock = reverse.index(
        "LOCK TABLE labels_labelsettings, labels_labelprint, labels_printedspecimen "
        "IN ACCESS EXCLUSIVE MODE"
    )
    assert lock < reverse.index("EXISTS")
    for needle in (
        "FROM labels_labelsettings",
        "FROM labels_labelprint",
        "FROM labels_printedspecimen",
        "FROM core_auditevent WHERE object_type LIKE 'labels.%'",
        "manage.py migrate",
    ):
        assert needle in reverse
    assert reverse.startswith("DO $$")  # plain SQL, self-contained
    # Nothing else of the migration runs a reverse statement after it, and nothing of the other
    # operations is a second guard.
    assert sum("LOCK TABLE" in str(getattr(op, "reverse_sql", "")) for op in operations) == 1


# --- A migration the labels app depends on --------------------------------------------------------


def test_reversing_accessions_0003_plans_the_labels_migrations_first():
    steps = plan([ACCESSIONS_REVERSE])
    assert steps[:2] == [("labels", SECOND, True), ("labels", FIRST, True)]
    assert ("accessions", "0004_specimen_database_rules", True) in steps
    assert all(backwards for _app, _name, backwards in steps)


def test_reversing_accessions_0003_on_an_empty_database_reverses_labels_first(restore):
    migrate([ACCESSIONS_REVERSE])
    assert applied() == []
    assert tables() == set()
    assert applied("accessions")[-1] == ACCESSIONS_REVERSE[1]
    migrate()
    assert intact()


def test_reversing_accessions_0003_is_refused_by_the_labels_guard_first(restore, add, print_now):
    print_now([add()])
    before = applied("accessions")
    with pytest.raises(DatabaseError, match="manage.py migrate"):
        migrate([ACCESSIONS_REVERSE])
    assert intact()
    assert applied("accessions") == before  # nothing of the accessions app was unapplied
