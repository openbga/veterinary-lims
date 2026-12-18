"""Upgrade real prior rows without backfilling a mark, and protect retained history."""

from decimal import Decimal

import pytest
from django.db import DatabaseError, IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.test import modify_settings
from django.utils import timezone

from accessions.tests.test_order_upgrade import migrate
from catalog.interval_models import ReferenceInterval
from catalog.tests.migration_helpers import predecessor_orders
from catalog.tests.titre_migrations import before_titre_settings
from core.models import AuditEvent
from results import calls
from results.call_selectors import uncalled_results
from results.intervals import age_days_on
from results.models import Result, ResultCall, ResultRevision
from results.review_selectors import returned_orders, review_queue
from results.tests.conftest import complete, enter, review
from results.tests.test_critical_results import call_data
from results.tests.test_intervals import interval  # noqa: F401
from results.tests.titre_migrations import before_titre_results

pytestmark = pytest.mark.django_db(transaction=True)
CATALOG = ("catalog", "0010_calculation_settings")
RESULTS = ("results", "0006_calculated_results")


def test_preexisting_numbers_keep_their_interval_and_history_without_a_new_mark(
    request,
    tech,
    reviewer,
    value,
    interval,  # noqa: F811
):
    (order,) = predecessor_orders(request, "order")
    migrate([RESULTS, CATALOG])
    old = MigrationExecutor(connection).loader.project_state([RESULTS, CATALOG]).apps
    previous = [
        old.get_model("catalog", "ReferenceInterval"),
        old.get_model("results", "Result"),
        old.get_model("results", "ResultRevision"),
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
        interval("RATIO", high="2.00")
        enter(tech, order, {"RATIO": "3"})
        enter(tech, order, {"RATIO": "4"}, reason="Check the number.")
    saved = rows()
    assert all(saved) and len(saved[2]) == 2
    assert all("critical_high" not in copies[0] for copies in saved[:3])
    migrate()
    assert rows() == saved
    assert ReferenceInterval.objects.get().critical_high is None
    for model in (Result, ResultRevision):
        assert not model.objects.exclude(
            flag="high", critical_flag="", critical_low=None, critical_high=None
        ).exists()
    assert not uncalled_results(tech).exists() and not ResultCall.objects.exists()
    # The original ordinary flag still counts in both queues after migration.
    enter(tech, order, {"ALB": "4", "GLU": "3", "HW": value("NEG").pk, "NOTE": "Example"})
    complete(tech, order)
    assert review_queue(reviewer, mine=True).get().flagged == 1
    review(reviewer, order, "returned", "Check the saved example.")
    assert returned_orders(entrant=tech).get().flagged == 1


def test_a_critical_limit_prevents_a_lossy_catalog_downgrade(request, interval):  # noqa: F811
    predecessor_orders(request, "order")
    original = interval("RATIO", low="1", critical_low="0.100")
    with pytest.raises(DatabaseError, match="0011_critical_limits cannot be unapplied"):
        migrate([CATALOG])
    migrate()
    original.refresh_from_db()
    assert str(original.critical_low) == "0.100"


@pytest.mark.parametrize("ordinary_call", [True, False])
def test_a_call_or_only_a_historical_limit_prevents_a_lossy_results_downgrade(
    order,
    tech,
    interval,  # noqa: F811
    ordinary_call,  # noqa: F811
):
    if ordinary_call:
        enter(tech, order, {"NOTE": "Example."})
        revision = ResultRevision.objects.get()
        saved = calls.record_call(**call_data(tech, revision))
    else:
        interval("RATIO", low="1", critical_high="10")
        enter(tech, order, {"RATIO": "12"})
        enter(tech, order, {"RATIO": ("not done", "Correction.")}, reason="No value.")
        assert Result.objects.get().critical_high is None
    with pytest.raises(DatabaseError, match="0007_critical_results cannot be unapplied"):
        migrate([RESULTS])
    # The later findings migration reversed first. Read the retained 0007 columns.
    with before_titre_results():
        if ordinary_call:
            assert saved.lines.get().revision == revision
        else:
            assert ResultRevision.objects.get(number=1).critical_flag == "high"


def test_prior_writer_on_the_upgraded_tables_before_and_after_activation(
    order,
    tech,
    interval,  # noqa: F811
):
    """Use the actual 0006 insert columns against 0007, without changing the live models."""
    previous = MigrationExecutor(connection).loader.project_state([RESULTS, CATALOG]).apps
    old_value = previous.get_model("results", "Result")
    old_revision = previous.get_model("results", "ResultRevision")
    for model in (old_value, old_revision):
        assert "critical_high" not in {f.column for f in model._meta.concrete_fields}

    @transaction.atomic
    def prior_write(limits, number, flag):
        at = timezone.now()
        specimen = order.specimen
        unit = limits.unit.symbol
        values = dict(
            kind="numeric",
            value_text=number,
            value_decimal=Decimal(number),
            unit_id=limits.unit_id,
            unit_symbol=unit,
            collected_on=specimen.collection_date,
            age_days=age_days_on(specimen.subject, specimen.collection_date),
            judgement="judged",
            interval_id=limits.pk,
            interval_revision=limits.revision,
            interval_low=limits.low,
            interval_high=limits.high,
            interval_unit_symbol=unit,
            flag=flag,
            changed_by_id=tech.pk,
            changed_at=at,
        )
        value = old_value.objects.create(
            order_id=order.pk,
            component_id=limits.component_id,
            entered_at=at,
            entered_by_id=tech.pk,
            **values,
        )
        old_revision.objects.create(result_id=value.pk, number=1, **values)
        return value.pk

    ordinary = interval("GLU", low="1", high="9")
    prior = prior_write(ordinary, "4", "")
    assert Result.objects.get(pk=prior).revisions.get().critical_high is None
    configured = interval("ALB", low="1", high="9", critical_high="10.00")
    for number, flag in (("4", ""), ("12", "high")):
        with pytest.raises(IntegrityError, match="exact critical limits"):
            prior_write(configured, number, flag)
    assert Result.objects.count() == ResultRevision.objects.count() == 1
    enter(tech, order, {"ALB": "4"})
    enter(tech, order, {"ALB": "12"}, reason="Correct the saved example.")
    first, second = order.results.get(component__code="ALB").revisions.all()
    assert (first.flag, first.critical_flag) == ("", "")
    assert (second.flag, second.critical_flag) == ("high", "high")
    assert str(first.critical_high) == str(second.critical_high) == "10.00"
