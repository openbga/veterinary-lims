"""The independent review item's migrations on a populated demonstration: a demonstration seeded by
the release before (results at 0002, no review) upgrades with its records unchanged and its
complete orders given their completion from the history; seed_demo then adds nothing to it (no
review, no capability for accounts it did not create); reversing is refused while a completion is
kept and leaves every migration applied; reset_demo then gives the review examples. An empty
database reverses the item's migrations cleanly and upgrades again."""

from io import StringIO

import pytest
from django.contrib.auth.models import Permission
from django.core.management import call_command
from django.db import DatabaseError, connection
from django.db.migrations.executor import MigrationExecutor
from django.test import modify_settings

from accessions.order_models import OrderedTest, OrderStatus
from accessions.tests.conftest import PASSWORD
from accessions.tests.test_order_upgrade import migrate
from core.models import AuditEvent
from results.models import OrderCompletion, Result, Review

pytestmark = pytest.mark.django_db(transaction=True)

BEFORE_REVIEW = ("results", "0002_result_database_rules")
REVIEW_TABLES = {"results_review", "results_ordercompletion"}


def applied():
    with connection.cursor() as cursor:
        cursor.execute("SELECT name FROM django_migrations WHERE app = 'results' ORDER BY name")
        return [row[0] for row in cursor.fetchall()]


def review_triggers():
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT tgname FROM pg_trigger WHERE NOT tgisinternal AND tgname IN "
            "('results_review_rules', 'results_reviewed_order_is_locked', "
            "'results_order_review_state', 'results_ordercompletion_rules')"
        )
        return {row[0] for row in cursor.fetchall()}


@pytest.fixture
def restore():
    yield
    migrate()


@pytest.fixture
def demo_env(monkeypatch):
    monkeypatch.setenv("DEMO_PASSWORD", PASSWORD)
    monkeypatch.delenv("DEMO_ADMIN_PASSWORD", raising=False)


def test_an_empty_database_reverses_the_review_migrations_and_upgrades_again(restore):
    assert applied()[-12:] == [
        "0003_review_and_completion",
        "0004_review_database_rules",
        "0005_titre_results",
        "0006_calculated_results",
        "0007_critical_results",
        "0008_culture_findings",
        "0009_narrative",
        "0010_order_images",
        "0011_necropsy_cases",
        "0012_pathology_assignments",
        "0013_susceptibility",
        "0014_merge_0012_pathology_assignments_0013_susceptibility",
    ]
    migrate([BEFORE_REVIEW])
    assert applied()[-1] == BEFORE_REVIEW[1]
    assert not REVIEW_TABLES & set(connection.introspection.table_names())
    assert not review_triggers()
    migrate()
    assert REVIEW_TABLES <= set(connection.introspection.table_names())
    assert len(review_triggers()) == 4


@pytest.mark.usefixtures("seed_before_reports")  # Ruled (26): reports
def test_a_demonstration_from_before_review_upgrades_and_keeps_its_records(
    restore, demo_env, monkeypatch
):
    # The release before: its seed has no review examples and grants no capability, and it
    # records no completion (those rows are this item's: emptied as reset_demo empties them, before
    # the item's migrations are taken down). Its audit trail is the one the upgrade reads.
    with monkeypatch.context() as before, modify_settings(INSTALLED_APPS={"remove": "billing"}):
        before.setattr("catalog.demo_intervals.DEMO_CRITICAL", {})
        # This predecessor had no report exports. A later target blocks the downgrade.
        before.setattr("exports.seed.seed_records", lambda ctx: None)
        before.setattr("results.review_seed.seed_reviews", lambda ctx: 0)
        before.setattr("results.titre_seed.seed_titre", lambda ctx, **actors: None)
        before.setattr("results.calculation_seed.seed_calculation", lambda ctx, **actors: None)
        before.setattr("results.narrative_seed.seed_narrative", lambda ctx, **actors: None)
        before.setattr("results.pathology_seed.seed_pathology", lambda ctx, **actors: None)
        before.setattr("results.finding_seed.seed_findings", lambda ctx, **actors: None)
        before.setattr(
            "results.susceptibility_seed.seed_susceptibility", lambda ctx, **actors: None
        )
        before.setattr("core.management.commands.seed_demo.DEMO_CAPABILITIES", {})
        from authorizations.seed import EXAMPLES

        for name in ("demo_supervisor", "demo_pathologist"):
            before.setitem(EXAMPLES, name, ("entry", EXAMPLES[name][1]))
        call_command("seed_demo", verbosity=0, stdout=StringIO())
    with connection.cursor() as cursor:
        cursor.execute("TRUNCATE results_ordercompletion")
    migrate([BEFORE_REVIEW])
    complete = list(
        OrderedTest.objects.filter(status=OrderStatus.COMPLETE)
        .order_by("pk")
        .values_list("pk", flat=True)
    )
    assert len(complete) == 2  # the chemistry profile and the heartworm antigen
    # This release predates the nullable/defaulted titre fields.
    old = MigrationExecutor(connection).loader.project_state([BEFORE_REVIEW]).apps
    prior_result = old.get_model("results", "Result")
    results_before = list(prior_result.objects.order_by("pk").values())
    orders_before = list(OrderedTest.objects.order_by("pk").values())
    events_before = AuditEvent.objects.count()

    migrate()

    assert list(prior_result.objects.order_by("pk").values()) == results_before
    assert not Result.objects.exclude(
        titre_reciprocal=None, titre_interpretation="", titre_species="", titre_is_demo=False
    ).exists()
    assert list(OrderedTest.objects.order_by("pk").values()) == orders_before
    assert AuditEvent.objects.count() == events_before
    for pk in complete:
        (completion,) = OrderCompletion.objects.filter(order_id=pk)
        event = AuditEvent.objects.get(
            object_type="accessions.orderedtest", object_id=str(pk), action="orderedtest.completed"
        )
        assert (completion.number, completion.completed_by_id) == (1, event.actor_id)
        assert completion.completed_at == event.occurred_at
    assert not Review.objects.exists()

    # seed_demo on the upgraded demonstration adds nothing: its accounts keep what they hold.
    call_command("seed_demo", verbosity=0, stdout=StringIO())
    assert not Review.objects.exists()
    permission = Permission.objects.get(
        content_type__app_label="accounts", codename="review_results"
    )
    assert not permission.user_set.exists()

    # Reversing is refused while a completion is kept, and every migration stays applied.
    # Take down the later titre migration first so this targets the review guard.
    migrate([("results", "0004_review_database_rules")])
    kept = applied()
    with pytest.raises(DatabaseError, match="manage.py migrate"):
        migrate([BEFORE_REVIEW])
    assert applied() == kept and len(review_triggers()) == 4
    # Ruled (26): the release reports item's migrations, which stand on these and hold nothing
    # here, were unapplied first; as the refusal says, "manage.py migrate" applies them again.
    migrate()

    # The next reset gives the review examples.
    monkeypatch.setenv("ALLOW_DEMO_RESET", "true")
    call_command("reset_demo", interactive=False, verbosity=0, stdout=StringIO())
    assert Review.objects.filter(decision="accepted").count() == 1
    assert Review.objects.filter(decision="returned").count() == 1
    assert permission.user_set.count() == 2
    assert Result.objects.filter(kind="titre", is_demo=True).count() == 1
    assert Result.objects.filter(calculation__isnull=False, is_demo=True).count() == 1
    # The supplied finding, and the culture that identifies the susceptibility example's isolate.
    assert Result.objects.filter(kind="culture", is_demo=True).count() == 2
    assert Result.objects.filter(kind="mic", is_demo=True).count() == 1
