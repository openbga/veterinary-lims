"""Order tests on specimens: client services orders a STAT test on an accepted specimen and finds it
first on the section's worklist, a technologist orders outside the catalog's rule with a reason and
the order's page says so, a supervisor cancels an order with a reason, a technologist is not
offered Cancel order, and the worklist stacks into cards on a phone. The demonstration laboratory
supplies the accessions, specimens and example orders. Run at a desktop and a phone width in both
themes where a person does the work (the `view` fixture)."""

import re

import pytest
from conftest import NARROW, View
from helpers import field, native_select, pick, sign_in
from playwright.sync_api import Page, expect

# Ruled (26): seeded as before result entry; the mark runs before the demo fixture seeds.
pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.usefixtures("seed_before_results"),
]

BILE_ACIDS = "Bile acids, before and after a meal (BILE-ACIDS) · Clinical pathology"
BVDV = "Bovine viral diarrhea virus PCR (BVDV-PCR) · Molecular diagnostics"
OUTSIDE = "Other tests, outside the catalog's rule"
OUTSIDE_REASON = "Reason for ordering outside the catalog's rule"
WHY = "Synthetic reason: the practice asked for a screen alongside the chemistry."
CANCEL_WHY = "Synthetic reason: the practice withdrew the request."


def fits(page: Page, view: View) -> None:
    assert page.evaluate("document.documentElement.scrollWidth") <= view.viewport["width"]


def dog_accession():
    from accessions.models import Accession

    return Accession.objects.get(client_reference="CAH-8821", status="received")


def serum_of(accession):
    return accession.specimens.get(specimen_type__code="SERUM")


def open_accession(page: Page, accession) -> None:
    page.goto(f"/accessions/{accession.pk}/")
    expect(page.get_by_role("heading", level=1, name=accession.number)).to_be_visible()


def orders_rows(page: Page):
    panel = page.get_by_role("region", name=re.compile("^Orders"))
    return panel, panel.locator("tbody tr")


def open_form(page: Page, link, title: str):
    """Open a form from the page's own link: it opens in the shared dialog, headed by its title."""
    link.click()
    dialog = page.locator("#vr-form-dialog")
    expect(dialog).to_be_visible()
    expect(dialog.locator("#vr-form-title")).to_have_text(title)
    return dialog


def test_client_services_orders_a_stat_test_and_it_leads_the_worklist(page: Page, demo, view: View):
    from accessions.order_models import OrderedTest

    accession = dog_accession()
    serum = serum_of(accession)
    placed = accession.orders.count()
    sign_in(page, "demo_client_services", demo.password)
    open_accession(page, accession)
    panel, rows = orders_rows(page)
    expect(rows).to_have_count(placed)
    dialog = open_form(
        page,
        panel.get_by_role("link", name=f"Order tests on {serum.display_code}", exact=True),
        f"Order tests on {serum.display_code}",
    )
    fits(page, view)
    # A test already ordered on the specimen is not offered again; one the catalog offers is.
    expect(dialog.get_by_label(re.compile("^Chemistry profile"))).to_have_count(0)
    dialog.get_by_label(BILE_ACIDS, exact=True).check()
    dialog.get_by_label("STAT", exact=True).check()
    fits(page, view)
    dialog.get_by_role("button", name="Order tests", exact=True).click()
    expect(dialog).to_be_hidden()

    expect(page).to_have_url(re.compile(rf"/accessions/{accession.pk}/"))
    expect(page.get_by_text(f"Ordered on {serum.display_code}: BILE-ACIDS.")).to_be_visible()
    panel, rows = orders_rows(page)
    expect(rows).to_have_count(placed + 1)
    row = rows.filter(has_text="BILE-ACIDS")
    expect(row).to_have_count(1)
    expect(row).to_contain_text("STAT")
    expect(row).to_contain_text("Ordered")
    fits(page, view)
    order = OrderedTest.objects.get(test__code="BILE-ACIDS")
    assert (order.priority, order.specimen_id, order.outside_rule) == ("stat", serum.pk, False)
    assert order.ordered_by.username == "demo_client_services"

    # The section's worklist lists it first: STAT before routine, the oldest received first.
    page.goto("/accessions/worklists/")
    expect(page.get_by_role("heading", level=1, name="Worklists")).to_be_visible()
    page.get_by_role("link", name="Clinical pathology", exact=True).click()
    expect(page.get_by_role("heading", level=1, name="Clinical pathology worklist")).to_be_visible()
    worklist = page.locator("table.vr-table tbody tr")
    first = worklist.first
    expect(first).to_contain_text("BILE-ACIDS")
    expect(first).to_contain_text(accession.number)
    expect(first).to_contain_text("STAT")
    expect(worklist.nth(1)).to_contain_text("CBC")  # the demonstration's STAT order follows
    fits(page, view)
    assert page.console_errors == []


def test_a_technologist_orders_outside_the_rule_with_a_reason(page: Page, demo):
    from accessions.order_models import OrderedTest

    accession = dog_accession()
    serum = serum_of(accession)
    sign_in(page, "demo_technologist", demo.password)
    page.goto(f"/accessions/specimens/{serum.pk}/orders/new/")
    dialog = page.locator("#vr-form-dialog")
    expect(dialog.locator("#vr-form-title")).to_have_text(f"Order tests on {serum.display_code}")
    pick(field(dialog, OUTSIDE), label=BVDV)
    dialog.get_by_role("button", name="Order tests", exact=True).click()

    # Refused beside the field it concerns; what was chosen is kept; nothing is ordered.
    reason = field(dialog, OUTSIDE_REASON)
    expect(reason).to_have_attribute("aria-invalid", "true")
    expect(dialog).to_be_visible()
    expect(native_select(field(dialog, OUTSIDE))).to_have_values([str(bvdv_pk())])
    assert not OrderedTest.objects.filter(test__code="BVDV-PCR", specimen=serum).exists()

    reason.fill(WHY)
    dialog.get_by_role("button", name="Order tests", exact=True).click()
    expect(dialog).to_be_hidden()
    expect(page.get_by_text(f"Ordered on {serum.display_code}: BVDV-PCR.")).to_be_visible()
    _panel, rows = orders_rows(page)
    row = rows.filter(has_text="BVDV-PCR")
    expect(row).to_contain_text("Outside the catalog's rule")
    row.get_by_role("link", name="Bovine viral diarrhea virus PCR").click()
    expect(
        page.get_by_role(
            "heading", level=1, name=f"Bovine viral diarrhea virus PCR on {serum.display_code}"
        )
    ).to_be_visible()
    notice = page.get_by_role("main").get_by_text("Reason given:")
    expect(notice).to_contain_text(WHY)
    expect(page.get_by_role("region", name="History", exact=True)).to_contain_text("Test ordered")
    order = OrderedTest.objects.get(test__code="BVDV-PCR", specimen=serum)
    assert order.outside_rule and order.outside_reason == WHY
    assert page.console_errors == []


def bvdv_pk():
    from catalog.models import Test

    return Test.objects.get(code="BVDV-PCR").pk


def test_a_supervisor_cancels_an_order_with_a_reason(page: Page, demo, view: View):
    from accessions.order_models import OrderedTest

    accession = dog_accession()
    order = OrderedTest.objects.get(accession=accession, test__code="CHEM")
    code = order.specimen.display_code
    sign_in(page, "demo_supervisor", demo.password)
    open_accession(page, accession)
    _panel, rows = orders_rows(page)
    rows.filter(has_text="CHEM").get_by_role("link", name="Chemistry profile").click()
    expect(
        page.get_by_role("heading", level=1, name=f"Chemistry profile on {code}")
    ).to_be_visible()
    dialog = open_form(
        page,
        page.get_by_role("link", name="Cancel order", exact=True),
        f"Cancel CHEM on {code}",
    )
    # A cancellation needs its reason.
    dialog.get_by_role("button", name="Cancel order", exact=True).click()
    reason = field(dialog, "Reason for cancelling")
    expect(reason).to_have_attribute("aria-invalid", "true")
    assert OrderedTest.objects.get(pk=order.pk).status == "ordered"
    reason.fill(CANCEL_WHY)
    fits(page, view)
    dialog.get_by_role("button", name="Cancel order", exact=True).click()
    expect(dialog).to_be_hidden()

    expect(page).to_have_url(re.compile(rf"/accessions/orders/{order.pk}/$"))
    expect(page.get_by_text(f"CHEM on {code} cancelled.")).to_be_visible()
    expect(page.get_by_role("main")).to_contain_text(CANCEL_WHY)
    expect(page.get_by_role("link", name="Cancel order", exact=True)).to_have_count(0)
    history = page.get_by_role("region", name="History", exact=True)
    expect(history).to_contain_text("Order cancelled")
    expect(history).to_contain_text(CANCEL_WHY)
    fits(page, view)
    changed = OrderedTest.objects.get(pk=order.pk)
    assert changed.status == "cancelled" and changed.cancel_reason == CANCEL_WHY
    assert changed.cancelled_by.username == "demo_supervisor"

    # A cancelled order leaves the worklist and stays on the accession's page.
    page.goto("/accessions/worklists/")
    page.get_by_role("link", name="Clinical pathology", exact=True).click()
    expect(page.locator("table.vr-table tbody tr").filter(has_text="CHEM")).to_have_count(0)
    open_accession(page, accession)
    _panel, rows = orders_rows(page)
    expect(rows.filter(has_text="CHEM")).to_contain_text("Cancelled")
    assert page.console_errors == []


def test_a_technologist_orders_but_is_not_offered_cancel_order(page: Page, demo):
    from accessions.order_models import OrderedTest

    accession = dog_accession()
    order = OrderedTest.objects.get(accession=accession, test__code="CHEM")
    sign_in(page, "demo_technologist", demo.password)
    open_accession(page, accession)
    expect(
        page.get_by_role(
            "link", name=f"Order tests on {serum_of(accession).display_code}", exact=True
        )
    ).to_have_count(1)
    page.goto(f"/accessions/orders/{order.pk}/")
    expect(
        page.get_by_role("heading", level=1, name=re.compile("^Chemistry profile"))
    ).to_be_visible()
    expect(page.get_by_role("link", name="Cancel order", exact=True)).to_have_count(0)
    assert page.goto(f"/accessions/orders/{order.pk}/cancel/").status == 403
    assert OrderedTest.objects.get(pk=order.pk).status == "ordered"


def test_the_worklist_stacks_into_cards_on_a_phone(page: Page, sign_in_as):
    from accessions.order_models import OrderedTest
    from catalog.models import Section

    section = Section.objects.get(code="CLINPATH")
    open_orders = OrderedTest.objects.filter(test__section=section, status="ordered").count()
    assert open_orders >= 3
    page.set_viewport_size(NARROW)
    sign_in_as("pathologist")  # every staff role reads the worklists
    page.goto("/accessions/worklists/")
    expect(page.get_by_role("link", name="Clinical pathology", exact=True)).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth") <= NARROW["width"]
    page.goto(f"/accessions/worklists/{section.pk}/")
    expect(page.get_by_role("heading", level=1, name="Clinical pathology worklist")).to_be_visible()
    rows = page.locator("table.vr-table tbody tr")
    expect(rows).to_have_count(open_orders)
    # The header row gives way to labelled cells stacked in each row.
    expect(page.locator("table.vr-table > thead")).to_be_hidden()
    first = rows.first
    for label in ("Test", "Priority", "Days since receipt", "Status"):
        expect(first.locator(f"[data-vr-label='{label}']")).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth") <= NARROW["width"]
    assert page.console_errors == []
