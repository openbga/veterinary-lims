"""Upgrade actual pre-calculation entries and refuse a downgrade that would lose a copy."""

import pytest
from django.db import DatabaseError, connection
from django.db.migrations.executor import MigrationExecutor
from django.test import modify_settings

from accessions.tests.test_order_upgrade import migrate
from authorizations.tests.helpers import authorize
from catalog.lab_tests import update_component
from catalog.models import Component
from catalog.tests.migration_helpers import predecessor_orders
from catalog.tests.titre_migrations import before_titre_settings
from core.models import AuditEvent
from results.models import Result, ResultRevision
from results.tests.conftest import enter
from results.tests.test_calculations import calculated  # noqa: F401
from results.tests.test_titres import endpoint, ordered  # noqa: F401
from results.tests.titre_migrations import before_titre_results

pytestmark = pytest.mark.django_db(transaction=True)

CATALOG = ("catalog", "0009_titre_settings")
RESULTS = ("results", "0005_titre_results")


@pytest.fixture
def tech(tech, sup, serology):
    """The titre and the calculated test belong to serology, beyond the shared team's Clinical
    pathology grants: the technologist who enters them here is granted that section too."""
    authorize(sup, tech, serology)
    return tech


def test_numeric_and_titre_history_survive_calculation_upgrade(request, tech):
    order, ordered = predecessor_orders(request, "order", "ordered")  # noqa: F811
    migrate([RESULTS, CATALOG])
    old = MigrationExecutor(connection).loader.project_state([RESULTS, CATALOG]).apps
    previous = [
        old.get_model("catalog", "Component"),
        old.get_model("results", "Result"),
        old.get_model("results", "ResultRevision"),
        old.get_model("catalog", "TestRevision"),
        AuditEvent,
    ]

    def rows():
        return [list(model.objects.order_by("pk").values()) for model in previous]

    # The predecessor has no referral register: enter results there without its evidence.
    with (
        modify_settings(INSTALLED_APPS={"remove": ["referrals"]}),
        before_titre_settings(),
        before_titre_results(),
    ):
        enter(tech, order, {"ALB": "<3.0"})
        enter(tech, order, {"ALB": "3.1"}, reason="Check the invented input.")
        enter(tech, ordered, {"END": ">1:83"})
    saved = rows()
    assert all(saved) and len(saved[2]) == 3
    assert "titre" in saved[0][0] and "titre_reciprocal" in saved[1][0]
    assert all("calculation" not in copies[0] for copies in saved[:3])
    migrate()
    assert rows() == saved
    for model in (Component, Result, ResultRevision):
        assert not model.objects.filter(calculation__isnull=False).exists()
    enter(tech, ordered, {"END": "1:37"}, reason="Check after the upgrade.")
    assert ordered.results.get().revisions.get(number=2).titre_interpretation == "suspect"


def test_kept_calculation_stops_reversal_before_rules_change(calculated, tech):  # noqa: F811
    enter(tech, calculated, {"A": "5", "B": "8"})
    with pytest.raises(DatabaseError, match="0006_calculated_results cannot be unapplied"):
        migrate([RESULTS])
    # The referral register reversed before the refusal.
    with modify_settings(INSTALLED_APPS={"remove": ["referrals"]}), before_titre_results():
        enter(tech, calculated, {"A": "7"}, reason="Check after refusal.")
        answer = calculated.results.get(component__code="R")
        assert [v.value_text for v in answer.revisions.order_by("number")] == ["0.62", "0.88"]
        assert answer.calculation["inputs"][0]["revision"] == 2


@pytest.mark.parametrize("history_only", [False, True])
def test_ordered_settings_stop_catalog_reversal(request, sup, history_only):
    (calculated,) = predecessor_orders(request, "calculated")  # noqa: F811
    # Clear every current calculation. The ordered copy alone still needs its rules.
    if history_only:
        for component in calculated.test.components.filter(calculation__isnull=False):
            update_component(
                actor=sup,
                component_id=component.pk,
                expected_revision=component.revision,
                reason="Return to manual entry.",
                operation="",
                first_input=None,
                second_input=None,
                rounding="",
            )
    with pytest.raises(DatabaseError, match="0010_calculation_settings cannot be unapplied"):
        migrate([CATALOG])
    migrate()
    assert calculated.test.components.filter(calculation__isnull=False).exists() is not history_only
    assert (
        calculated.test_revision.content["components"][0]["calculation"]["operation"] == "product"
    )
