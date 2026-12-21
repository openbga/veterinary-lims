"""The Scan page's specimen card (labels.scan_cards.specimen_card): its state in words and the
next steps the reader may take. Decide for those who record receipt decisions while the specimen
waits; Enter results when exactly one open order takes results and the reader holds a current
entry authorization for it (always the card first, never straight to the entry page); Open
specimen always. Each step's page checks access again."""

import html as htmllib
import re

import pytest
from django.urls import reverse

from accessions.tests.order_fixtures import place
from catalog.lab_tests import add_component, create_test
from catalog.models import ResultKind
from catalog.tests.method_helpers import approve_for_orders

pytestmark = pytest.mark.django_db

SCAN = reverse("labels:scan")


def steps(client, code):
    """The card's buttons as (label, address)."""
    response = client.get(SCAN, {"code": code, "part": "card"})
    assert response.status_code == 200
    found = re.findall(
        r'<a class="btn[^"]*" href="([^"]*)">(.*?)</a>', response.content.decode(), re.S
    )
    return [
        (" ".join(re.sub(r"<[^>]+>", " ", htmllib.unescape(label)).split()), url)
        for url, label in found
    ]


def words(client, code):
    page = client.get(SCAN, {"code": code, "part": "card"}).content.decode()
    return " ".join(re.sub(r"<[^>]+>", " ", htmllib.unescape(page)).split())


def detail(specimen):
    return reverse("accessions:specimen-detail", args=[specimen.pk])


def test_a_waiting_specimen_offers_decide_to_those_who_record_receipt(client, cs, make_user, add):
    waiting = add()
    assert waiting.is_pending
    receipt = reverse("accessions:specimen-receipt", args=[waiting.accession_id])
    client.force_login(cs)
    assert steps(client, waiting.code) == [
        ("Decide", f"{receipt}#specimen-{waiting.pk}"),
        ("Open specimen", detail(waiting)),
    ]
    assert "Waiting for a decision" in words(client, waiting.code)
    assert client.get(receipt).status_code == 200
    for role in ("pathologist", "billing"):
        client.force_login(make_user(f"u-{role}", role))
        assert steps(client, waiting.code) == [("Open specimen", detail(waiting))]
        assert client.get(receipt).status_code == 403  # the page refuses them as well


def test_one_open_order_the_reader_may_enter_offers_enter_results(client, tech, specimen, order):
    client.force_login(tech)
    enter = reverse("results:enter", args=[order.pk])
    assert steps(client, specimen.code) == [
        ("Enter results · BIOPANEL", enter),
        ("Open specimen", detail(specimen)),
    ]
    assert "Accepted" in words(client, specimen.code)
    assert client.get(enter).status_code == 200


def test_no_enter_results_without_an_entry_role_or_a_current_authorization(
    client, make_user, cs, specimen, order
):
    unauthorized = make_user("tech-new", "technologist")  # the role, but no personal grant
    for account in (cs, unauthorized):
        client.force_login(account)
        assert steps(client, specimen.code) == [("Open specimen", detail(specimen))]
    assert client.get(reverse("results:enter", args=[order.pk])).status_code == 403


def test_several_open_orders_say_how_many_and_leave_the_choice_to_the_specimen_page(
    client, sup, tech, clinpath, dog, serum, grams, specimen, order
):
    second = create_test(
        actor=sup,
        code="TP",
        name="Total protein",
        section=clinpath,
        species=[dog],
        specimen_types=[serum],
    )
    add_component(
        actor=sup,
        test_id=second.pk,
        code="TP",
        name="Total protein",
        kind=ResultKind.NUMERIC,
        order=1,
        unit=grams.pk,
        decimals=1,
    )
    place(tech, specimen, approve_for_orders(sup, second))
    client.force_login(tech)
    assert steps(client, specimen.code) == [("Open specimen", detail(specimen))]
    assert "2 open orders you may enter" in words(client, specimen.code)


def test_a_cancelled_accession_offers_only_its_specimen(client, cs, tech, specimen, order):
    from accessions.models import Accession
    from accessions.services import cancel_accession

    accession = Accession.objects.get(pk=specimen.accession_id)
    cancel_accession(
        actor=cs, accession_id=accession.pk, expected_revision=accession.revision, reason="Twice"
    )
    client.force_login(tech)
    assert steps(client, specimen.code) == [("Open specimen", detail(specimen))]
    assert "Accession cancelled" in words(client, specimen.code)


def test_the_card_reads_a_bounded_number_of_queries(
    client, tech, specimen, order, django_assert_max_num_queries
):
    client.force_login(tech)
    with django_assert_max_num_queries(25):
        client.get(SCAN, {"code": specimen.code, "part": "card"})
