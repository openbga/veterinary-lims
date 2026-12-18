"""Independent review of sections, specimen types and units (candidate b113872): upgrade paths.
Migrating a sealed, seeded demonstration of the previous release; unapplying and reapplying the
two migrations; seed_demo on an empty and on a seeded database; reset_demo's eligibility and
erase with the new tables and their triggers.

Synthetic data only. Each test states what it tries. These tests migrate the test database and
always migrate it forward again.
"""

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import DatabaseError, connection
from django.db.migrations.executor import MigrationExecutor
from django.urls import reverse

import core.seeding as seeding
from accounts.models import User
from catalog.models import Section, SpecimenType, Unit
from catalog.seed import DEMO_SECTIONS, DEMO_SPECIMEN_TYPES, DEMO_UNITS
from catalog.services import create_unit, update_section
from core import demo
from core.models import AuditEvent, Lab


@pytest.fixture(autouse=True)
def seed_before_panels(monkeypatch):
    """Rule 26: these releases' demonstrations had no panels (the panels item); seed without them,
    so the order seed orders the panel's tests one by one as before."""
    monkeypatch.setattr("catalog.demo_panels.seed_demo_panels", lambda ctx: None)
    monkeypatch.setattr("accessions.order_seed.seed_panel_order", lambda *args, **kwargs: None)


SHARED = "synthetic-review-password-only"
ADMIN_ONLY = "separate-review-admin-password"
CATALOG_TABLES = {"catalog_section", "catalog_specimentype", "catalog_unit"}


@pytest.fixture
def demo_env(monkeypatch, settings, tmp_path):
    monkeypatch.setenv("DEMO_PASSWORD", SHARED)
    monkeypatch.setenv("DEMO_ADMIN_PASSWORD", ADMIN_ONLY)
    monkeypatch.setenv("ALLOW_DEMO_RESET", "true")
    settings.MEDIA_ROOT = str(tmp_path)


def migrate(targets=None):
    executor = MigrationExecutor(connection)
    executor.loader.build_graph()
    executor.migrate(targets or executor.loader.graph.leaf_nodes())


def triggers():
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT tgname FROM pg_trigger WHERE NOT tgisinternal "
            "AND tgrelid::regclass::text = ANY(%s) ORDER BY tgname",
            [sorted(CATALOG_TABLES)],  # this item's tables; the test catalog's have their own
        )
        return [row[0] for row in cursor.fetchall()]


def catalog_state():
    return {
        "sections": sorted(
            Section.objects.values_list("code", "name", "is_active", "lead__username")
        ),
        "types": sorted(SpecimenType.objects.values_list("code", "name", "is_active")),
        "units": sorted(Unit.objects.values_list("code", "symbol", "ucum_code", "is_active")),
        # Each event by the code of the record it names now, so that the history is shown on the
        # record it was recorded for.
        "events": sorted(
            (action, object_type, code_of(object_type, object_id), actor, reason)
            for action, object_type, object_id, actor, reason in AuditEvent.objects.filter(
                object_type__in=MODELS  # this item's records; the test catalog's are its own
            ).values_list("action", "object_type", "object_id", "actor__username", "reason")
        ),
    }


MODELS = {"catalog.section": Section, "catalog.specimentype": SpecimenType, "catalog.unit": Unit}


def code_of(object_type, object_id):
    return MODELS[object_type].objects.filter(pk=object_id).values_list("code", flat=True).first()


def seeded_counts():
    return (
        Section.objects.count(),
        SpecimenType.objects.count(),
        Unit.objects.count(),
        Section.objects.filter(is_active=False).count(),
        SpecimenType.objects.filter(is_active=False).count(),
        Unit.objects.filter(is_active=False).count(),
        Unit.objects.exclude(ucum_code="").count(),
    )


SEEDED = (len(DEMO_SECTIONS), len(DEMO_SPECIMEN_TYPES), len(DEMO_UNITS), 1, 1, 1, 0)


@pytest.mark.django_db(transaction=True)
def test_a_sealed_demo_of_the_previous_release_migrates_seeds_and_resets(demo_env, monkeypatch):
    """The hosted demonstration: every earlier migration applied, seeded and sealed, no catalog
    tables. Migrating adds the tables and triggers; seed_demo then adds the catalog as the
    demonstration's supervisor; the laboratory stays sealed, so reset_demo still erases it and
    seeds it again."""
    try:
        migrate([("catalog", None)])
        assert not CATALOG_TABLES & set(connection.introspection.table_names())
        monkeypatch.setattr(seeding, "SEED_APPS", ("clients", "animals"))
        call_command("seed_demo", verbosity=0)
        assert demo.is_sealed(Lab.objects.get())
        monkeypatch.setattr(seeding, "SEED_APPS", ("clients", "animals", "catalog"))

        migrate()  # the upgrade, on a database that is not empty
        assert CATALOG_TABLES <= set(connection.introspection.table_names())
        assert len(triggers()) == 6
        assert seeded_counts() == (0, 0, 0, 0, 0, 0, 0)

        call_command("seed_demo", verbosity=0)  # the new release's seed on a seeded database
        assert seeded_counts() == SEEDED
        assert demo.is_sealed(Lab.objects.get())
        events = AuditEvent.objects.filter(object_type__startswith="catalog.")
        decisions = events.filter(action__in=["method.approved", "method.retired"])
        assert set(decisions.values_list("actor__username", flat=True)) == {
            "demo_pathologist",
            "demo_supervisor",
        }
        assert set(
            events.filter(action="method.approved").values_list("actor__username", flat=True)
        ) == {"demo_pathologist"}
        assert set(events.exclude(pk__in=decisions).values_list("actor__username", flat=True)) == {
            "demo_supervisor"
        }
        after_upgrade = catalog_state()

        call_command("seed_demo", verbosity=0)  # once more: nothing added
        assert catalog_state() == after_upgrade

        call_command("reset_demo", interactive=False, verbosity=0)
        assert seeded_counts() == SEEDED
        assert Section.objects.order_by("pk").first().pk == 1
        assert demo.is_sealed(Lab.objects.get())
    finally:
        migrate()


# 0001's refusal, or, when the test catalog holds records, the refusal of its later migrations
# (unapplied first), which guards the same way.
REFUSED = r"catalog\.000[134]_\w+ cannot be unapplied"


@pytest.mark.django_db(transaction=True)
def test_unapplying_and_reapplying_the_two_migrations_on_a_sealed_seeded_demo(
    demo_env, monkeypatch
):
    """Ruled (review Q1): with no catalog record and no history of one, the two migrations
    unapply and apply again cleanly. On a seeded demonstration both refuse, with a message, before
    any trigger or table is removed, and keep every table, row and event; seed_demo and
    reset_demo work afterwards. The demonstration's test catalog is left out, so that 0004 and
    0003 (which refuse the same way while it has records) unapply first."""
    monkeypatch.setattr("catalog.seed.seed_records", lambda ctx: None)
    # These later apps depend on the catalog. Their reverse guards would refuse first
    # if the seed created records, including the demonstration export target and the
    # staff grants.
    from core import seeding

    monkeypatch.setattr(
        seeding,
        "SEED_APPS",
        tuple(
            app
            for app in seeding.SEED_APPS
            if app not in ("accessions", "external_ids", "turnaround", "exports", "authorizations")
        ),
    )
    try:
        # Empty: a clean round trip.
        migrate([("catalog", "0001_initial")])
        assert triggers() == []
        migrate([("catalog", None)])
        assert not CATALOG_TABLES & set(connection.introspection.table_names())
        migrate()
        assert len(triggers()) == 6

        # Seeded: refused before any table is dropped.
        call_command("seed_demo", verbosity=0)
        assert seeded_counts() == SEEDED and len(triggers()) == 6
        seeded = catalog_state()
        # Ruled (R2-F1): 0002 refuses too, so its triggers stay.
        with pytest.raises(DatabaseError, match=REFUSED):
            migrate([("catalog", "0001_initial")])
        assert len(triggers()) == 6
        with pytest.raises(DatabaseError, match=REFUSED):
            migrate([("catalog", None)])
        assert len(triggers()) == 6
        assert CATALOG_TABLES <= set(connection.introspection.table_names())
        assert catalog_state() == seeded
        migrate()
        assert len(triggers()) == 6
        assert catalog_state() == seeded
        assert demo.is_sealed(Lab.objects.get())
        call_command("seed_demo", verbosity=0)
        assert catalog_state() == seeded
        call_command("reset_demo", interactive=False, verbosity=0)
        assert seeded_counts() == SEEDED
    finally:
        migrate()


@pytest.mark.django_db(transaction=True)
def test_reset_demo_returns_a_visited_catalog_to_the_seed_state(demo_env):
    call_command("seed_demo", verbosity=0)
    seeded = catalog_state()
    keeper = User.objects.get(username="demo_supervisor")
    clinpath = Section.objects.get(code="CLINPATH")
    update_section(
        actor=keeper, section_id=clinpath.pk, expected_revision=1, reason="v", is_active=False
    )
    create_unit(actor=keeper, code="VISIT", symbol="visit/L")
    call_command("seed_demo", verbosity=0)  # a visited demonstration: the seed changes nothing
    assert Unit.objects.filter(code="VISIT").exists()
    assert not Section.objects.get(code="CLINPATH").is_active
    call_command("reset_demo", interactive=False, verbosity=0)  # TRUNCATE passes the triggers
    assert catalog_state() == seeded


@pytest.mark.django_db(transaction=True)
def test_catalog_rows_make_a_database_without_a_demonstration_ineligible_for_reset(demo_env):
    Section.objects.create(code="LEFT", name="Left behind")
    assert "catalog_section" in demo.nonempty_tables()
    with pytest.raises(CommandError, match="not empty"):
        call_command("reset_demo", interactive=False, verbosity=0)
    assert Section.objects.filter(code="LEFT").exists()


@pytest.mark.django_db(transaction=True)
def test_question_q1_events_of_dropped_records_attach_to_reseeded_ones(demo_env, client):
    """Review question Q1, ruled: unapplying 0001 would drop the tables but not their audit
    events (append-only), and tables made again number from 1, so a dropped record's history
    would show on a reseeded record. The reverse of 0001 therefore refuses while any catalog
    record or any audit event of one exists, and nothing is dropped. Audit events alone are
    enough: here every catalog row is gone (TRUNCATE, as reset_demo erases) but the history is
    kept, and the reverse still refuses.

    Seeded without the demonstration's reference intervals and results (later items, whose own
    guards would refuse first): this test is about the guards of the items before them."""
    import catalog.demo_intervals
    import results.seed

    patch = pytest.MonkeyPatch()
    patch.setattr("catalog.demo_methods.seed_methods", lambda ctx: None)
    patch.setattr(catalog.demo_intervals, "seed_reference_intervals", lambda ctx: None)
    # The catalog's guard must receive the reversal; later, populated apps refuse their own.
    patch.setattr(seeding, "SEED_APPS", ("clients", "animals", "catalog", "terminology"))
    patch.setattr(results.seed, "seed_records", lambda ctx: None)
    try:
        call_command("seed_demo", verbosity=0)
        # As the hosted demonstration stands after a scheduled reset: every id numbered from 1.
        call_command("reset_demo", interactive=False, verbosity=0)
        assert Section.objects.order_by("pk").first().pk == 1
        events = AuditEvent.objects.filter(object_type__startswith="catalog.").count()
        with pytest.raises(DatabaseError, match=REFUSED):
            migrate([("catalog", None)])
        assert CATALOG_TABLES <= set(connection.introspection.table_names())
        assert seeded_counts() == SEEDED
        migrate()

        # The rows emptied, their history kept: still refused.
        with connection.cursor() as cursor:
            # CASCADE: the test catalog's tables point at these.
            cursor.execute("TRUNCATE catalog_section, catalog_specimentype, catalog_unit CASCADE")
        assert AuditEvent.objects.filter(object_type__startswith="catalog.").count() == events
        with pytest.raises(DatabaseError, match=REFUSED):
            migrate([("catalog", None)])
        migrate()

        # Nothing attached to the wrong record: each reseeded section shows only its own events.
        call_command("reset_demo", interactive=False, verbosity=0)
        endo = Section.objects.get(code="ENDO")
        mine = AuditEvent.objects.filter(object_type="catalog.section", object_id=str(endo.pk))
        assert mine.filter(action="section.created").count() == 1
        assert mine.filter(action="section.updated").count() == 1
        client.force_login(User.objects.get(username="demo_supervisor"))
        page = client.get(reverse("catalog:section-detail", args=[endo.pk])).content.decode()
        assert page.count("Section added") == 1
    finally:
        migrate()
        patch.undo()
