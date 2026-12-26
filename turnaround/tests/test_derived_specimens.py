"""Turnaround work on derived specimens: an open order on an aliquot, slide or other derived
specimen counts, is overdue or due today and is on the worklist exactly as an order on the received
specimen of its accession (the receipt time is the accession's), the counts by test include it, the
worklist names a demonstration specimen as such and sorts specimens in print order."""

import datetime

import pytest
from django.urls import reverse
from django.utils import timezone

from accessions.days import laboratory_date, laboratory_today
from accessions.derived import add_derived_specimen
from accessions.models import Accession
from accessions.services import cancel_accession
from accessions.specimen_models import DerivedKind
from accessions.tests.conftest import *  # noqa: F403  the accessions fixtures
from accessions.tests.language_fixtures import shown as words_of
from accessions.tests.order_fixtures import *  # noqa: F403  their order fixtures
from accessions.tests.order_fixtures import cancel, place
from turnaround.models import Target, WorkingWeek
from turnaround.selectors import (
    monthly_counts,
    order_deadline,
    scheduled_orders,
    section_deadlines,
)

pytestmark = pytest.mark.django_db


@pytest.fixture
def derive(cs, serum):
    def make(parent, kind=DerivedKind.ALIQUOT):
        return add_derived_specimen(
            actor=cs,
            parent_id=parent.pk,
            expected_revision=parent.revision,
            kind=kind,
            made_on=laboratory_today(),
            specimen_type=serum,
            type_shown=serum.name,
        )

    return make


@pytest.fixture
def every_day(db):
    """Every day of the week works, so a due day does not depend on the weekday of the run."""
    return WorkingWeek.objects.create(mask=127)


@pytest.fixture
def family(cs, receive, rex, add, derive, chem, every_day):
    """Receive an accession `days` ago (now by default) and order the test on its accepted
    specimen, on one made from it and on one made from that: (accession, [orders])."""

    def make(days=0, **specimen):
        moment = timezone.now() - datetime.timedelta(days=days)
        accession = receive(animals=[rex], received_at=moment, collected_on=laboratory_date(moment))
        received = add(
            accession_id=accession.pk,
            subject=accession.subjects.get().pk,
            decision="accepted",
            **specimen,
        )
        child = derive(received)
        leaf = derive(child, DerivedKind.SLIDE)
        return accession, [place(cs, s, chem)[0] for s in (received, child, leaf)]

    return make


def test_derived_orders_are_overdue_with_the_accessions_receipt_and_due_day(
    cs, family, chem, clinpath
):
    accession, orders = family(days=10)
    Target.objects.create(test=chem, business_days=2)
    deadlines = [order_deadline(cs, order) for order in orders]
    received_due = deadlines[0].due_day
    assert received_due == laboratory_date(accession.received_at) + datetime.timedelta(days=2)
    # The derived orders have the received order's due day and days waiting, not the day made.
    assert [row.due_day for row in deadlines] == [received_due] * 3
    queue = list(scheduled_orders(cs, deadline="overdue"))
    assert {row.pk for row in queue} == {order.pk for order in orders}
    assert {row.days_waiting for row in queue} == {10}
    assert not scheduled_orders(cs, deadline="today").exists()
    assert not scheduled_orders(cs, deadline="unscheduled").exists()
    assert {row.pk for row in scheduled_orders(cs, section=clinpath)} == {o.pk for o in orders}
    totals = section_deadlines(cs)
    assert totals["overdue"] == 3 and totals["due_today"] == 0
    assert {s.pk: s.overdue for s in totals["sections"]}[clinpath.pk] == 3


def test_derived_orders_are_due_today_with_the_received_order(cs, family, chem, clinpath):
    _, orders = family()
    Target.objects.create(test=chem, business_days=0)
    today = laboratory_today()
    assert [order_deadline(cs, order).due_day for order in orders] == [today] * 3
    queue = scheduled_orders(cs, deadline="today")
    assert {row.pk for row in queue} == {order.pk for order in orders}
    assert not scheduled_orders(cs, deadline="overdue").exists()
    totals = section_deadlines(cs)
    assert totals["due_today"] == 3 and totals["overdue"] == 0
    assert {s.pk: s.due_today for s in totals["sections"]}[clinpath.pk] == 3


def test_the_counts_by_test_include_derived_orders(cs, family, chem):
    accession, orders = family(days=3)
    Target.objects.create(test=chem, business_days=30)
    month = laboratory_date(accession.received_at)
    (row,) = monthly_counts(cs, month)
    assert row["test_code"] == chem.code
    assert (row["total"], row["open_count"], row["no_target"]) == (3, 3, 0)
    assert row["on_time"] == row["late"] == 0
    # A cancelled derived order leaves the open count and the queue as a received one would.
    cancel(cs, orders[2])
    (row,) = monthly_counts(cs, month)
    assert (row["total"], row["open_count"]) == (2, 2)
    assert orders[2].pk not in {r.pk for r in scheduled_orders(cs)}


def test_a_cancelled_accession_takes_its_derived_orders_off_the_queue(cs, family, chem):
    accession, orders = family(days=10)
    Target.objects.create(test=chem, business_days=1)
    assert len(scheduled_orders(cs, deadline="overdue")) == 3
    revision = Accession.objects.get(pk=accession.pk).revision
    cancel_accession(
        actor=cs, accession_id=accession.pk, expected_revision=revision, reason="Duplicate"
    )
    assert not scheduled_orders(cs).exists()
    assert all(order_deadline(cs, order) is None for order in orders)
    assert section_deadlines(cs)["overdue"] == 0


def test_the_worklist_page_lists_derived_orders_like_received_ones(client, cs, family, chem):
    _, orders = family(days=10)
    Target.objects.create(test=chem, business_days=1)
    client.force_login(cs)
    url = reverse("turnaround:worklist")
    due = order_deadline(cs, orders[0]).due_day
    for query in ({}, {"deadline": "overdue"}, {"q": orders[2].specimen.code}):
        response = client.get(url, query)
        assert response.status_code == 200
        shown = {o.pk: o for o in response.context["page_obj"]}
        wanted = {orders[2].pk} if "q" in query else {o.pk for o in orders}
        assert wanted <= set(shown), query
        for pk in wanted:
            assert shown[pk].due_day == due
    page = client.get(url).content.decode()
    for order in orders:
        assert order.specimen.code in page
        assert reverse("accessions:order-detail", args=[order.pk]) in page


def test_the_worklist_shows_the_demonstration_label_of_a_derived_specimen(client, cs, family, chem):
    _, orders = family(days=1, is_demonstration=True)
    Target.objects.create(test=chem, business_days=5)
    child, leaf = orders[1].specimen, orders[2].specimen
    assert child.is_demonstration and leaf.is_demonstration
    client.force_login(cs)
    page = words_of(client.get(reverse("turnaround:worklist")).content.decode())
    for specimen in (child, leaf):
        assert specimen.display_code in page, specimen.code
    # The search takes the plain identifier that is printed on the specimen's label.
    found = client.get(reverse("turnaround:worklist"), {"q": leaf.code})
    assert [o.pk for o in found.context["page_obj"]] == [orders[2].pk]


def test_sorting_the_worklist_by_specimen_gives_print_order(client, cs, add, derive, chem):
    first = add(decision="accepted")
    children = [derive(first) for _ in range(10)]
    wanted = [children[0], children[8], children[9]]  # -1.1, -1.9, -1.10
    for specimen in reversed(wanted):
        place(cs, specimen, chem)
    client.force_login(cs)
    url = reverse("turnaround:worklist")
    for sort, expected in (("specimen", wanted), ("-specimen", wanted[::-1])):
        shown = client.get(url, {"sort": sort}).context["page_obj"]
        assert [o.specimen.code for o in shown] == [s.code for s in expected]
