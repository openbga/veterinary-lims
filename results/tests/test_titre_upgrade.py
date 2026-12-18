"""Round trips over the populated pre-titre schema and refusal to lose history."""

import pytest
from django.db import DatabaseError, connection
from django.db.migrations.executor import MigrationExecutor
from django.test import modify_settings

from accessions.tests.test_order_upgrade import migrate
from authorizations.tests.helpers import authorize
from catalog.lab_tests import add_component
from catalog.models import Component, ResultKind
from catalog.tests.migration_helpers import predecessor_orders
from core.models import AuditEvent
from results.models import Result, ResultRevision
from results.tests.conftest import enter
from results.tests.test_titres import endpoint, ordered  # noqa: F401
from results.tests.titre_migrations import before_titre_results

pytestmark = pytest.mark.django_db(transaction=True)

BEFORE_CATALOG = ("catalog", "0008_panel_rules")
BEFORE_RESULTS = ("results", "0004_review_database_rules")


@pytest.fixture
def tech(tech, sup, serology):
    """The titre belongs to serology, beyond the shared team's Clinical pathology grants: the
    technologist who enters it here is granted that section too."""
    authorize(sup, tech, serology)
    return tech


def migrate_before_titres():
    """Reverse the titre migrations and the migrations that follow them, and nothing else.

    Catalog 0008 is also the parent of the official forms rules (catalog 0014). Reversing to it
    would reverse those as well, and the accessions guard that follows them refuses while this
    test's accession exists. Titres reached main before official forms, so the upgrade under
    test never crossed them.
    """
    executor = MigrationExecutor(connection)
    graph = executor.loader.graph
    applied = executor.loader.applied_migrations
    titres = graph.backwards_plan(("catalog", "0009_titre_settings"))
    executor.migrate(None, plan=[(graph.nodes[key], True) for key in titres if key in applied])


def test_pre_titre_order_and_every_value_survive_the_upgrade(request, tech):
    (order,) = predecessor_orders(request, "order")
    enter(tech, order, {"ALB": "< 3.0", "NOTE": "Earlier report"})
    enter(tech, order, {"NOTE": "Corrected report"}, reason="Checked the earlier record.")
    migrate_before_titres()
    old = MigrationExecutor(connection).loader.project_state([BEFORE_RESULTS, BEFORE_CATALOG]).apps
    previous = [
        old.get_model("catalog", "Component"),
        old.get_model("results", "Result"),
        old.get_model("results", "ResultRevision"),
        old.get_model("catalog", "TestRevision"),
        AuditEvent,
    ]

    def rows():
        return [list(model.objects.order_by("pk").values()) for model in previous]

    saved = rows()
    assert all(saved) and len(saved[2]) == 3
    assert "titre" not in saved[0][0] and "titre_reciprocal" not in saved[1][0]
    migrate()
    assert rows() == saved
    assert not Component.objects.filter(titre__isnull=False).exists()
    for model in (Result, ResultRevision):
        assert not model.objects.exclude(
            titre_reciprocal=None, titre_interpretation="", titre_species="", titre_is_demo=False
        ).exists()
    enter(tech, order, {"ALB": "3.1"}, reason="Checked against the correction.")
    assert order.results.get(kind="numeric").revisions.count() == 2


def test_a_kept_result_stops_reversal_before_the_rules_change(ordered, tech):  # noqa: F811
    enter(tech, ordered, {"END": ">1:83"})
    with pytest.raises(DatabaseError, match="0005_titre_results cannot be unapplied"):
        migrate([BEFORE_RESULTS])
    # The later calculation migration and the referral register reversed first. Exercise the
    # titre rules as installed.
    with modify_settings(INSTALLED_APPS={"remove": ["referrals"]}), before_titre_results():
        saved = ordered.results.get()
        assert saved.titre_reciprocal == 83
        assert saved.revisions.get().titre_interpretation == "positive"
        enter(tech, ordered, {"END": "1:37"}, reason="Check after refusal.")
        assert saved.revisions.get(number=2).titre_interpretation == "suspect"


@pytest.mark.parametrize("history_only", [False, True])
def test_settings_or_their_history_stop_catalog_reversal(sup, request, history_only):
    (order,) = predecessor_orders(request, "order")
    if history_only:
        AuditEvent.objects.create(
            actor=sup,
            action="component.created",
            object_type="catalog.component",
            object_id="999999",
            after={"kind": "titre"},
        )
    else:
        add_component(
            actor=sup,
            test_id=order.test_id,
            name="Invented titre",
            code="EXTRA",
            kind=ResultKind.TITRE,
            titre_series="1:11 1:37",
        )
    with pytest.raises(DatabaseError, match="0009_titre_settings cannot be unapplied"):
        migrate([BEFORE_CATALOG])
    migrate()
    assert Component.objects.filter(kind="titre").exists() is not history_only
    assert AuditEvent.objects.filter(object_type="catalog.component", after__kind="titre").exists()
