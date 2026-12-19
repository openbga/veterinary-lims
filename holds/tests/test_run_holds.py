"""A run hold pauses review and release for the orders on one run, and the affected reports page
finds the versions released with them."""

import re
from unittest.mock import patch

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.urls import reverse

from accessions.days import laboratory_date
from core.models import AuditEvent
from holds import rules, services
from holds.models import Hold
from holds.selectors import AFFECTED, totals
from holds.tests.examples import place
from reports.models import ReportedOrder
from reports.tests.conftest import finish, release
from reports.tests.test_amendments import amend, line
from reports.tests.test_database import insert, next_row
from results.models import Review
from results.tests.conftest import review
from runs.models import Decision
from runs.tests.conftest import add_to, decide, more_orders, new_run, take_off  # noqa: F401

pytestmark = pytest.mark.django_db


@pytest.fixture
def bench(make_result_user):
    """A technologist who accepts the runs `tech` operates."""
    return make_result_user("bench", "technologist")


@pytest.fixture
def accepted(tech, bench, order, panel, complete_order_of):
    """The panel run holding `order`, entered whole, completed and accepted."""
    run = new_run(tech, panel)
    complete_order_of(order)
    decide(bench, run, Decision.ACCEPTED)
    return run


def lift(user, hold):
    return services.lift_hold(actor=user, hold_id=hold.pk, reason="Calibration verified.")


def period(**fields):
    today = laboratory_date(rules.clock()).isoformat()
    return {"starts_on": today, "ends_on": today, "reason": "Calibrator lot recalled.", **fields}


def test_a_run_hold_pauses_review_of_its_orders_until_lifted(sup, releaser, order, accepted):
    hold = place(sup, run_id=accepted.pk, reference="NC-EXAMPLE-7")
    assert (hold.run, hold.test, hold.accession, hold.order_count) == (accepted, None, None, 0)
    assert hold.scope == accepted.number
    assert totals(sup) == {"count": 1, "parts": {"orders": 1}}
    with pytest.raises(ValidationError, match="on hold"):
        review(releaser, order)
    assert not Review.objects.exists()
    event = AuditEvent.objects.get(action="hold.placed")
    assert event.after["run"] == accepted.pk and event.after["orders"] == []
    lift(sup, hold)
    assert totals(sup) == {"count": 0, "parts": {"orders": 0}}
    review(releaser, order)
    assert Review.objects.get().order_id == order.pk


def test_a_run_hold_follows_the_orders_on_the_run(sup, tech, order, panel, more_orders):  # noqa: F811
    run = new_run(tech, panel)
    (later,) = more_orders(1)
    hold = place(sup, run_id=run.pk)
    # An order added while the hold lasts is covered; one taken off the run is not.
    add_to(tech, run, [later])
    assert set(rules.held_orders(type(order).objects.all()).values_list("pk", flat=True)) == {
        order.pk,
        later.pk,
    }
    take_off(tech, run, run.positions.get(order=order))
    assert not rules.blocked([order.pk]) and rules.blocked([later.pk])
    assert totals(sup)["parts"] == {"orders": 1}
    lift(sup, hold)
    assert not rules.blocked([later.pk])


def test_the_database_refuses_review_and_report_for_a_held_run(
    sup, releaser, order, accession, accepted
):
    hold = place(sup, run_id=accepted.pk)
    with pytest.raises(IntegrityError, match="on hold"), transaction.atomic():
        Review.objects.create(
            order=order,
            number=1,
            reviewed_by=releaser,
            order_revision=order.revision,
            decision="accepted",
        )
    with (
        patch("holds.rules.blocked", return_value=False),
        pytest.raises(ValidationError, match="on hold"),
    ):
        review(releaser, order)
    lift(sup, hold)
    accepted_review = review(releaser, order).review
    version = release(releaser, accession).version
    place(sup, run_id=accepted.pk)
    with pytest.raises(IntegrityError, match="on hold"), transaction.atomic():
        later = insert(next_row(version))
        ReportedOrder.objects.create(
            version_id=later, order=order, state="reviewed", review=accepted_review
        )


def test_a_hold_names_exactly_one_scope_and_an_existing_run(
    sup, tech, bench, panel, order, accepted
):
    for scope in (
        {"run_id": accepted.pk, "test_id": order.test_id},
        {"run_id": accepted.pk, "order_ids": [order.pk]},
    ):
        with pytest.raises(ValidationError, match="test, specific orders or a run"):
            place(sup, **scope)
    for bad in (0, "1", 2**63, accepted.pk + 1000):
        with pytest.raises(ValidationError) as caught:
            place(sup, run_id=bad)
        assert caught.value.message_dict == {"run": ["Select a run from the list."]}
    with pytest.raises(PermissionDenied):
        place(tech, run_id=accepted.pk)
    # Rejecting a run takes every order off it, and a decided run never changes again.
    rejected = new_run(tech, panel, gather=False)
    decide(bench, rejected, Decision.REJECTED, reason="Calibration failed; repeat tomorrow.")
    with pytest.raises(ValidationError) as caught:
        place(sup, run_id=rejected.pk)
    assert caught.value.message_dict == {"run": [services.RUN_EMPTY]}
    with pytest.raises(IntegrityError, match="hold_one_scope"), transaction.atomic():
        Hold.objects.create(
            run=accepted,
            test_id=order.test_id,
            order_count=0,
            starts_on=laboratory_date(rules.clock()),
            ends_on=laboratory_date(rules.clock()),
            zone="UTC",
            reason="Both scopes.",
            placed_by=sup,
            placed_at=rules.clock(),
        )
    assert not Hold.objects.exists()


def test_affected_reports_find_the_versions_released_with_the_runs_orders(
    sup, tech, releaser, order, second, accession, accepted
):
    finish(second, tech, releaser)
    earlier = release(releaser, accession).version  # the titre only; the panel is not reviewed
    review(releaser, order)
    later = release(releaser, accession).version
    everything = AFFECTED.filtered(sup, {})
    assert set(everything) == {earlier, later}
    assert list(AFFECTED.filtered(sup, {"run": str(accepted.pk)})) == [later]
    # The test and run name the same reviewed order.
    assert not AFFECTED.filtered(sup, {"run": str(accepted.pk), "test": str(second.test_id)})
    assert list(AFFECTED.filtered(sup, {"run": str(accepted.pk), "test": str(order.test_id)})) == [
        later
    ]


def test_supervisor_places_a_run_hold_from_the_run_page(
    client, sup, tech, order, accepted, releaser, accession
):
    client.force_login(tech)
    page = client.get(reverse("runs:detail", args=[accepted.pk]))
    assert page.status_code == 200 and b"run-holds-heading" not in page.content
    for url in (reverse("holds:place-run"), reverse("lookup", args=["hold-runs"])):
        assert client.get(url).status_code == 403
    assert client.post(reverse("holds:place-run"), period(run=accepted.pk)).status_code == 403
    client.force_login(sup)
    page = client.get(reverse("runs:detail", args=[accepted.pk])).content.decode()
    assert "No holds on this run" in page
    start = f"{reverse('holds:place-run')}?run={accepted.pk}"
    assert start in page and f"{reverse('holds:affected')}?run={accepted.pk}" in page
    form = client.get(start).content.decode()
    assert re.search(rf'<option value="{accepted.pk}"\s+selected\s*>{accepted.number} ', form)
    choices = client.get(reverse("lookup", args=["hold-runs"]), {"q": accepted.number}).json()
    assert [row["value"] for row in choices["results"]] == [str(accepted.pk)]
    response = client.post(reverse("holds:place-run"), period(run=accepted.pk))
    hold = Hold.objects.get()
    assert response.url == reverse("holds:detail", args=[hold.pk]) and hold.run == accepted
    detail = client.get(response.url).content.decode()
    assert "Each order while it stays on the run" in detail and order.specimen.code in detail
    assert f"{reverse('holds:affected')}?run={accepted.pk}" in detail
    register = client.get(reverse("holds:register"), {"q": accepted.number}).content.decode()
    assert f'Run <span class="vr-id">{accepted.number}</span>' in register
    page = client.get(reverse("runs:detail", args=[accepted.pk])).content.decode()
    assert reverse("holds:detail", args=[hold.pk]) in page and "In force" in page


def test_an_order_taken_off_a_held_run_is_reviewed_and_not_traced_to_it(
    sup, tech, releaser, order, accession, panel, complete_order_of
):
    run = new_run(tech, panel)
    hold = place(sup, run_id=run.pk)
    take_off(tech, run, run.positions.get(order=order))
    # Entered after leaving the run: the database guard lets its review through.
    review(releaser, complete_order_of(order))
    version = release(releaser, accession).version
    assert list(AFFECTED.filtered(sup, {})) == [version]
    assert not AFFECTED.filtered(sup, {"run": str(run.pk)})
    # Amended and then put on another run: the earlier review did not come from that run.
    amend(sup, accession, line(order))
    later = new_run(tech, panel)
    assert later.positions.filter(order=order, removed_at__isnull=True).exists()
    assert not AFFECTED.filtered(sup, {"run": str(later.pk)})
    lift(sup, hold)
