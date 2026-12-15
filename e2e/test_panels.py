"""Panels: a supervisor adds a panel, changes it with a reason and sees two revisions, then retires
it; client services orders a panel on a specimen where its tests are open nowhere, sees each order
with its panel, opens an order that names the panel and cancels one test of it while the other
stays ordered; a panel whose test is already open on the specimen is refused and nothing is
ordered; a role that only orders sees no control to change a panel. The demonstration supplies the
panels (WELLNESS, LIVER and the retired FELINE) and the practice's dog. Run at a desktop and a
phone width in both themes where a person does the work (the `view` fixture)."""

import re

import pytest
from conftest import View
from helpers import field, pick, sign_in
from playwright.sync_api import Page, expect
from test_catalog import no_sideways_scroll, open_catalog, submit

from accessions.days import laboratory_today

# Ruled (26): seeded as before result entry; the mark runs before the demo fixture seeds.
pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.usefixtures("seed_before_results"),
]

CBC = "Complete blood count (CBC)"
UA = "Urinalysis (UA)"
CHEM = "Chemistry profile (CHEM)"
LIVER = "Liver profile (LIVER)"
WELLNESS = "Canine wellness screen (WELLNESS)"
FELINE = "Feline screen (FELINE)"
CHANGE_WHY = "Synthetic reason: the practice also wants the chemistry profile."
RETIRE_WHY = "Synthetic reason: the screen is replaced by the liver profile."
CANCEL_WHY = "Synthetic reason: the practice withdrew the bile acids."


def serum_of_the_dog():
    from accessions.specimen_models import Specimen

    return Specimen.objects.get(
        accession__client_reference="CAH-8821", parent__isnull=True, specimen_type__code="SERUM"
    )


def aliquot_of_the_dog():
    """A new aliquot of the dog's serum: its own specimen, with nothing ordered on it."""
    from accessions.derived import add_derived_specimen
    from accounts.models import User

    root = serum_of_the_dog()
    return add_derived_specimen(
        actor=User.objects.get(username="demo_client_services"),
        parent_id=root.pk,
        expected_revision=root.revision,
        specimen_type=root.specimen_type_id,
        type_shown=root.specimen_type.name,
        kind="aliquot",
        made_on=laboratory_today(),
    )


def orders_region(page: Page):
    return page.get_by_role("region", name=re.compile("^Orders"))


def open_order_form(page: Page, specimen):
    """Open Order a panel from the specimen's page: the form opens in the shared dialog."""
    page.goto(f"/accessions/specimens/{specimen.pk}/")
    expect(page.get_by_role("heading", level=1, name=specimen.display_code)).to_be_visible()
    link = orders_region(page).get_by_role("link", name="Order a panel", exact=True)
    expect(link).to_have_count(1)
    link.click()
    dialog = page.locator("#vr-form-dialog")
    expect(dialog).to_be_visible()
    expect(dialog.locator("#vr-form-title")).to_have_text(
        f"Order a panel on {specimen.display_code}"
    )
    return dialog


def test_supervisor_keeps_a_panel_and_its_revisions(page: Page, demo, view: View):
    from catalog.models import Panel

    sign_in(page, "demo_supervisor", demo.password)
    open_catalog(page, view, "Panels")
    rows = page.locator("table.vr-table tbody tr")
    expect(rows.filter(has_text="Canine wellness screen")).to_have_count(1)
    expect(rows.filter(has_text="Feline screen")).to_contain_text("Retired")
    expect(rows.filter(has_text="Liver profile")).to_contain_text("Cat, Dog")
    no_sideways_scroll(page, view)

    # A panel orders at least one test; the dialog says what is missing and keeps what was typed.
    dialog = page.locator("#vr-form-dialog")
    page.get_by_role("link", name="New panel").first.click()
    expect(dialog).to_be_visible()
    field(dialog, "Name").fill("E2E Urine screen")
    field(dialog, "Code").fill("e2e-urine")
    dialog.get_by_role("button", name="Create panel", exact=True).click()
    expect(dialog).to_be_visible()
    expect(dialog.get_by_text("Choose at least one test the panel orders.")).to_be_visible()
    expect(field(dialog, "Name")).to_have_value("E2E Urine screen")
    assert not Panel.objects.filter(code="E2E-URINE").exists()

    pick(field(dialog, "Tests it orders"), label=[CBC, UA])
    dialog.get_by_label("Dog", exact=True).check()
    no_sideways_scroll(page, view)
    submit(page, "Create panel")
    expect(page.get_by_role("heading", level=1, name="E2E Urine screen")).to_be_visible()
    expect(page.get_by_text("E2E Urine screen added.")).to_be_visible()
    facts = page.get_by_role("region", name="Panel", exact=True)
    expect(facts).to_contain_text("E2E-URINE")
    expect(facts).to_contain_text("Dog")
    tests = page.get_by_role("region", name=re.compile("^Tests it orders"))
    expect(tests.locator("tbody tr")).to_have_count(2)
    expect(tests).to_contain_text("Urinalysis")
    revisions = page.get_by_role("region", name=re.compile("^Revisions"))
    expect(revisions.locator("tbody tr")).to_have_count(1)
    expect(revisions.get_by_text("In force", exact=True)).to_have_count(1)
    stored = Panel.objects.get(code="E2E-URINE")
    assert sorted(stored.tests.values_list("code", flat=True)) == ["CBC", "UA"]
    assert list(stored.species.values_list("code", flat=True)) == ["DOG"]
    assert stored.current_revision.number == 1

    # A change needs its reason; with it a second revision is in force and the first is kept.
    page.get_by_role("link", name="Edit panel").click()
    expect(dialog).to_be_visible()
    expect(field(dialog, "Name")).to_have_value("E2E Urine screen")
    pick(field(dialog, "Tests it orders"), label=CHEM)
    dialog.get_by_role("button", name="Save changes", exact=True).click()
    expect(dialog).to_be_visible()  # the reason is required
    assert Panel.objects.get(pk=stored.pk).tests.count() == 2
    field(dialog, "Reason for change").fill(CHANGE_WHY)
    submit(page, "Save changes")
    expect(page.get_by_text("Changes recorded with their reason.")).to_be_visible()
    expect(tests.locator("tbody tr")).to_have_count(3)
    expect(revisions.locator("tbody tr")).to_have_count(2)
    expect(revisions).to_contain_text(CHANGE_WHY)
    expect(revisions.get_by_text("In force", exact=True)).to_have_count(1)
    expect(page.get_by_text("Revision 2 in force", exact=True)).to_be_visible()
    history = page.get_by_role("region", name=re.compile("History"))
    expect(history).to_contain_text("Panel changed")
    expect(history).to_contain_text(CHANGE_WHY)
    assert Panel.objects.get(pk=stored.pk).current_revision.number == 2

    # The first revision is kept as it was.
    revisions.get_by_role("link", name="Revision 1", exact=True).click()
    expect(page.get_by_text("Earlier revision", exact=True).first).to_be_visible()
    shown = page.get_by_role("region", name="Tests as they were")
    expect(shown.locator("tbody tr")).to_have_count(2)
    expect(shown).not_to_contain_text("Chemistry profile")
    no_sideways_scroll(page, view)
    page.get_by_role("navigation", name="Breadcrumb").get_by_role(
        "link", name="E2E Urine screen"
    ).click()

    # Retired with a reason: it stays, marked, and makes no revision.
    page.get_by_role("link", name="Edit panel").click()
    expect(dialog).to_be_visible()
    field(dialog, "Active").uncheck()
    field(dialog, "Reason for change").fill(RETIRE_WHY)
    submit(page, "Save changes")
    expect(page.get_by_text("This panel is retired.")).to_be_visible()
    expect(revisions.locator("tbody tr")).to_have_count(2)
    expect(history).to_contain_text(RETIRE_WHY)
    retired = Panel.objects.get(pk=stored.pk)
    assert not retired.is_active and retired.current_revision.number == 2
    no_sideways_scroll(page, view)


def test_client_services_orders_a_panel_and_cancels_one_of_its_tests(
    page: Page, sign_in_as, view: View
):
    from accessions.order_models import OrderedTest

    aliquot = aliquot_of_the_dog()
    code = aliquot.display_code
    sign_in_as("client_services")
    dialog = open_order_form(page, aliquot)
    no_sideways_scroll(page, view)

    # The dog is offered the dog panels, each with the tests it orders; the retired cat panel is
    # not offered. Every panel has a name of its own.
    expect(dialog.get_by_role("radio", name=re.compile(r"\([A-Z]+\)$"))).to_have_count(2)
    wellness = dialog.get_by_role("radio", name=WELLNESS, exact=True)
    liver = dialog.get_by_role("radio", name=LIVER, exact=True)
    expect(wellness).to_have_count(1)
    expect(liver).to_have_count(1)
    expect(dialog.get_by_role("radio", name=FELINE, exact=True)).to_have_count(0)
    expect(dialog).to_contain_text("Bile acids, before and after a meal (BILE-ACIDS)")

    # Nothing is chosen at first; a save without a panel says so.
    expect(liver).not_to_be_checked()
    dialog.get_by_role("button", name="Order panel", exact=True).click()
    expect(dialog.get_by_text("Choose a panel.")).to_be_visible()
    assert not OrderedTest.objects.filter(specimen=aliquot).exists()

    # By keyboard: focus the panel and choose it.
    expect(dialog.locator(":focus")).to_have_count(1)  # the dialog has placed focus on the error
    liver.focus()
    expect(liver).to_be_focused()
    page.keyboard.press("Space")
    expect(liver).to_be_checked()
    dialog.get_by_label("STAT", exact=True).check()
    no_sideways_scroll(page, view)
    dialog.get_by_role("button", name="Order panel", exact=True).click()
    expect(dialog).to_be_hidden()

    expect(
        page.get_by_text(re.compile(rf"Ordered Liver profile \(LIVER\) on {re.escape(code)}:"))
    ).to_be_visible()
    placed = OrderedTest.objects.filter(specimen=aliquot)
    assert sorted(placed.values_list("test__code", flat=True)) == ["BILE-ACIDS", "CHEM"]
    assert {order.panel_code for order in placed} == {"LIVER"}
    assert {order.priority for order in placed} == {"stat"}
    assert len({order.panel_revision_id for order in placed}) == 1
    assert placed.first().panel_revision.number == 2  # the demonstration's second revision

    # Each order shows its panel, on the accession and on the specimen; the dog's own serum shows
    # the demonstration's wellness screen.
    accession_rows = orders_region(page).locator("tbody tr")
    expect(accession_rows.filter(has_text=code).filter(has_text="Panel LIVER")).to_have_count(2)
    expect(accession_rows.filter(has_text="Panel WELLNESS")).to_have_count(2)
    expect(orders_region(page).get_by_role("link", name="Order a panel")).to_have_count(0)
    no_sideways_scroll(page, view)
    page.goto(f"/accessions/specimens/{aliquot.pk}/")
    rows = orders_region(page).locator("tbody tr")
    expect(rows).to_have_count(2)
    expect(rows.filter(has_text="Panel LIVER")).to_have_count(2)
    expect(rows.filter(has_text="STAT")).to_have_count(2)
    no_sideways_scroll(page, view)

    # An order's page names the panel and links to the revision it came from.
    rows.filter(has_text="BILE-ACIDS").get_by_role("link", name="Bile acids").click()
    expect(
        page.get_by_role("heading", level=1, name=re.compile(r"^Bile acids, before and after"))
    ).to_be_visible()
    facts = page.get_by_role("region", name="Order", exact=True)
    expect(facts).to_contain_text("Panel")
    expect(facts).to_contain_text("Liver profile")
    expect(facts).to_contain_text("LIVER")
    link = facts.get_by_role("link", name="Liver profile", exact=True)
    expect(link).to_have_attribute("href", re.compile(r"/panels/\d+/revisions/2/$"))
    no_sideways_scroll(page, view)
    order = OrderedTest.objects.get(specimen=aliquot, test__code="BILE-ACIDS")

    # Cancelling one test of the panel says that the other orders stay, and they do.
    page.get_by_role("link", name="Cancel order", exact=True).click()
    dialog = page.locator("#vr-form-dialog")
    expect(dialog).to_be_visible()
    expect(dialog.locator("#vr-form-title")).to_have_text(f"Cancel BILE-ACIDS on {code}")
    expect(dialog).to_contain_text("Cancelling one test of a panel leaves the panel's other orders")
    field(dialog, "Reason for cancelling").fill(CANCEL_WHY)
    dialog.get_by_role("button", name="Cancel order", exact=True).click()
    expect(dialog).to_be_hidden()
    expect(page.get_by_text(f"BILE-ACIDS on {code} cancelled.")).to_be_visible()
    assert OrderedTest.objects.get(pk=order.pk).status == "cancelled"
    assert OrderedTest.objects.get(specimen=aliquot, test__code="CHEM").status == "ordered"

    page.goto(f"/accessions/specimens/{aliquot.pk}/")
    rows = orders_region(page).locator("tbody tr")
    expect(rows).to_have_count(2)
    expect(rows.filter(has_text="BILE-ACIDS")).to_contain_text("Cancelled")
    expect(rows.filter(has_text="CHEM")).to_contain_text("Ordered")
    expect(rows.filter(has_text="Panel LIVER")).to_have_count(2)  # the cancelled one keeps it
    no_sideways_scroll(page, view)
    assert page.console_errors == []


def test_a_panel_with_a_test_already_open_on_the_specimen_is_refused(
    page: Page, sign_in_as, view: View
):
    from accessions.order_models import OrderedTest

    serum = serum_of_the_dog()
    placed = OrderedTest.objects.filter(specimen=serum).count()
    sign_in_as("client_services")
    dialog = open_order_form(page, serum)

    # The form says which test holds the panel back, before anything is chosen.
    expect(dialog).to_contain_text(
        "Already ordered on this specimen and not cancelled: the panel is refused while it is."
    )
    liver = dialog.get_by_role("radio", name=LIVER, exact=True)
    liver.check()
    dialog.get_by_role("button", name="Order panel", exact=True).click()

    # Refused as a whole, beside the panel, with what was chosen kept; nothing is ordered.
    message = dialog.get_by_text(re.compile(r"Already ordered on this specimen: "))
    expect(message.first).to_be_visible()
    expect(dialog).to_contain_text("cancel the open order first")
    expect(dialog).to_be_visible()
    expect(dialog.get_by_role("radio", name=LIVER, exact=True)).to_be_checked()
    no_sideways_scroll(page, view)
    assert OrderedTest.objects.filter(specimen=serum).count() == placed
    assert not OrderedTest.objects.filter(specimen=serum, test__code="BILE-ACIDS").exists()

    # A choice was made, so leaving asks first.
    dialog.get_by_role("link", name="Cancel", exact=True).click()
    confirm = page.get_by_role("dialog", name="Discard unsaved changes?")
    expect(confirm).to_be_visible()
    confirm.get_by_role("button", name="Discard changes", exact=True).click()
    expect(dialog).to_be_hidden()
    expect(page).to_have_url(re.compile(rf"/accessions/specimens/{serum.pk}/$"))
    rows = orders_region(page).locator("tbody tr")
    expect(rows).to_have_count(placed)
    expect(rows.filter(has_text="BILE-ACIDS")).to_have_count(0)
    assert page.console_errors == []


def test_a_technologist_orders_a_panel_but_is_not_offered_to_change_one(page: Page, sign_in_as):
    from catalog.models import Panel

    panel = Panel.objects.get(code="LIVER")
    aliquot = aliquot_of_the_dog()
    sign_in_as("technologist")
    page.goto("/panels/")
    expect(page.get_by_role("heading", level=1, name="Panels")).to_be_visible()
    expect(page.locator("table.vr-table tbody tr").first).to_be_visible()
    expect(page.get_by_role("link", name="New panel")).to_have_count(0)
    page.get_by_role("link", name="Liver profile", exact=True).click()
    expect(page.get_by_role("heading", level=1, name="Liver profile")).to_be_visible()
    expect(page.get_by_role("link", name="Edit panel")).to_have_count(0)
    expect(page.get_by_role("region", name=re.compile("^Revisions"))).to_contain_text("Revision 2")
    for path in ("/panels/new/", f"/panels/{panel.pk}/edit/"):
        assert page.goto(path).status == 403, path

    page.goto(f"/accessions/specimens/{aliquot.pk}/")
    expect(orders_region(page).get_by_role("link", name="Order a panel", exact=True)).to_have_count(
        1
    )
    expect(
        orders_region(page).get_by_role("link", name="Order tests", exact=True).first
    ).to_be_visible()
