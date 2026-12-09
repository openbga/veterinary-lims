"""Second integration check of feature/specimen-labels on premises (b2fe7c9): an order
cancellation against a print, the print count on the accession and specimen pages (queries,
roles, names). Synthetic data only."""

import threading
from concurrent.futures import ThreadPoolExecutor
from functools import partial

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import DatabaseError, connection, connections
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from accessions.order_models import OrderedTest, OrderStatus
from accessions.tests.order_fixtures import cancel, place
from accounts.roles import ROLES
from core.models import AuditEvent
from labels.models import LabelPrint, PrintedSpecimen
from labels.tests.test_concurrency import claim_of, printing

pytest_plugins = ["accessions.tests.order_fixtures"]

WAIT = 15


# --- 3. An order cancellation against a print -----------------------------------------------------


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("first", ["cancel", "print"])
def test_an_order_cancellation_and_a_print_wait_for_each_other_then_both_commit(
    first, add, accession, cs, tech, chem
):
    from accessions.tests.test_order_concurrency import race

    specimen = add(decision="accepted")
    (order,) = place(cs, specimen, chem)
    shown = claim_of(accession)

    def cancelling():
        return cancel(cs, order)

    def print_it():
        return printing(tech, accession, [specimen], shown)

    results = race(cancelling, print_it) if first == "cancel" else race(print_it, cancelling)
    assert not any(isinstance(r, (ValidationError, PermissionDenied)) for r in results), results
    assert OrderedTest.objects.get(pk=order.pk).status == OrderStatus.CANCELLED
    assert PrintedSpecimen.objects.filter(specimen=specimen).count() == 1
    actions = list(
        AuditEvent.objects.filter(action__in=["orderedtest.cancelled", "labels.printed"])
        .order_by("occurred_at", "pk")
        .values_list("action", flat=True)
    )
    expected = ["orderedtest.cancelled", "labels.printed"]
    assert actions == (expected if first == "cancel" else expected[::-1])


@pytest.mark.django_db(transaction=True)
def test_prints_orders_and_cancellations_at_once_never_deadlock(add, accession, cs, tech, chem):
    one = add(decision="accepted")
    two = add(decision="accepted")
    errors, refused, done = [], [], []
    for _round in range(8):
        (open_order,) = place(cs, one, chem)
        shown = claim_of(accession)
        barrier = threading.Barrier(4)

        def run(work, name, barrier=barrier):
            def go():
                barrier.wait(WAIT)
                try:
                    work()
                    done.append(name)
                except (ValidationError, PermissionDenied) as error:
                    refused.append((name, error.messages))
                except DatabaseError as error:
                    errors.append((name, str(error)))
                finally:
                    connections.close_all()

            return go

        works = [
            run(partial(printing, tech, accession, [one, two], shown), "print both"),
            run(partial(printing, cs, accession, [one], shown, copies=2), "print one"),
            run(partial(cancel, cs, open_order), "cancel"),
            run(partial(place, tech, two, chem), "place"),
        ]
        with ThreadPoolExecutor(4) as pool:
            for future in [pool.submit(work) for work in works]:
                future.result(WAIT * 2)
        for order in OrderedTest.objects.filter(specimen=two).exclude(status=OrderStatus.CANCELLED):
            cancel(cs, order)
    assert errors == []
    assert refused == []
    assert LabelPrint.objects.count() == done.count("print both") + done.count("print one") == 16


# --- 1. The print count on the accession and specimen pages ---------------------------------------


def _queries(client, url):
    with CaptureQueriesContext(connection) as captured:
        assert client.get(url).status_code == 200
    return len(captured)


@pytest.mark.django_db
def test_the_accession_page_omits_print_counts_without_a_query_per_specimen(
    client, add, accession, cs, print_now
):
    first = [add(decision="accepted") for _ in range(2)]
    print_now(first)
    client.force_login(cs)
    url = reverse("accessions:detail", args=[accession.pk])
    client.get(url)
    few = _queries(client, url)
    more = [add(decision="accepted") for _ in range(10)]
    print_now(first + more)
    print_now(more[:3], copies=3)
    page = client.get(url).content.decode()
    # Ruled (F1: the count is removed)
    assert "Label prints" not in page
    assert _queries(client, url) == few


@pytest.mark.django_db
@pytest.mark.parametrize("role", ROLES)
def test_no_staff_role_sees_a_print_count_on_either_detail_page(
    client, make_user, add, accession, print_now, role
):
    specimen = add(decision="accepted")
    print_now([specimen])
    client.force_login(make_user("reader", role))
    accession_page = client.get(reverse("accessions:detail", args=[accession.pk]))
    specimen_page = client.get(reverse("accessions:specimen-detail", args=[specimen.pk]))
    assert accession_page.status_code == specimen_page.status_code == 200
    # Ruled (F1: the count is removed)
    assert b"Label prints" not in accession_page.content
    assert b"Label prints" not in specimen_page.content


@pytest.mark.django_db
def test_the_specimen_page_has_one_print_link_and_no_count(
    client, add, accession, cs, print_now, chem
):
    specimen = add(decision="accepted")
    place(cs, specimen, chem)
    print_now([specimen])
    client.force_login(cs)
    page = client.get(reverse("accessions:specimen-detail", args=[specimen.pk])).content.decode()
    # The page help is a <template> (not in the document until opened): leave it out.
    page = page[: page.index("<template data-vr-documentation-source>")]
    # Ruled (F1: the count is removed)
    assert "Label prints" not in page
    assert page.count("Print labels</a>") == 1
