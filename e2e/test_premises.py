"""Premises numbers on client sites and the collection premises of an accession: client services
adds a premises site with its premises identification number (typed in lowercase) and location
identifier, is refused a wrong check character with what was typed kept, and sees the numbers on
the organization's Sites panel; receives an accession choosing the collection premises, sees it on
the record, corrects it to another premises and then to none with a reason, and reads the history.
Run at a desktop and a phone width in both themes (the `view` fixture), with no sideways scroll and
no control under 44 px on a phone. Every number is invented (ZZ is no State or Tribal code)."""

import re

import pytest
from conftest import View
from helpers import field, native_select, pick, sign_in
from playwright.sync_api import Page, expect
from test_accessions import fill_details
from test_phone_layout import check

pytestmark = pytest.mark.django_db(transaction=True)

DAIRY = "Example Dairy Farm"
CLINIC = "Example Companion Animal Hospital"
SITE = "West paddock"
LID = "ZZ1003"
REASON = "Specimens were collected at the north barn, not the west paddock"


def pin(base: str = "ZZ0003") -> str:
    from clients.premises import demonstration_number

    return demonstration_number(base)


NORTH_LABEL = f"North barn · PIN {pin('ZZ0001')} · LID ZZ1001 (demonstration values)"
SOUTH_LABEL = f"South heifer facility · PIN {pin('ZZ0002')} (demonstration values)"


def fits(page: Page, view: View, where: str) -> None:
    """No sideways scroll; on a phone also no control under 44 px outside running text."""
    problems: list[str] = []
    check(page, where, problems)
    if not view.phone:
        problems = [problem for problem in problems if "scrolls sideways" in problem]
    assert not problems, "\n".join(problems)


def dairy():
    from clients.models import Client

    return Client.objects.get(account_number="EXDAIRY")


def sites_panel(page: Page):
    return page.get_by_role("region", name=re.compile("^Sites"))


def site_row(page: Page, name: str):
    return sites_panel(page).locator("tbody tr").filter(has_text=name)


def add_premises_site(page: Page, view: View) -> None:
    """The Sites panel, Add site: a bad check character is refused with what was typed kept, then
    the number typed in lowercase is saved in capitals."""
    from clients.models import ClientSite

    page.goto(f"/clients/{dairy().pk}/")
    expect(page.get_by_role("heading", level=1, name=DAIRY)).to_be_visible()
    # The panel's new column, on the seeded premises: invented numbers carry their mark.
    expect(sites_panel(page).get_by_role("columnheader", name="Premises numbers")).to_be_visible()
    north = site_row(page, "North barn")
    expect(north).to_contain_text(f"PIN {pin('ZZ0001')}")
    expect(north).to_contain_text("LID ZZ1001")
    expect(north).to_contain_text("Demonstration values")
    fits(page, view, "the dairy's page")

    page.get_by_role("link", name="Add site").click()
    expect(page.get_by_role("group", name="Premises numbers")).to_be_visible()
    field(page, "Site name").fill(SITE)
    field(page, "Site code").fill("WEST")
    pick(field(page, "Kind"), label="Farm, ranch or premises")
    wrong = pin()[:-1] + ("A" if pin()[-1] != "A" else "B")
    field(page, "Premises identification number (PIN)").fill(wrong.lower())
    field(page, "Location identifier (LID)").fill(LID.lower())
    fits(page, view, "the site form")
    page.get_by_role("button", name="Add site").click()
    expect(
        page.get_by_text("The last character is not the check character of the first six")
    ).to_be_visible()
    expect(field(page, "Premises identification number (PIN)")).to_have_attribute(
        "aria-invalid", "true"
    )
    # What was typed is kept; nothing was saved.
    expect(field(page, "Premises identification number (PIN)")).to_have_value(wrong.lower())
    expect(field(page, "Location identifier (LID)")).to_have_value(LID.lower())
    expect(field(page, "Site name")).to_have_value(SITE)
    assert not ClientSite.objects.filter(name=SITE).exists()
    fits(page, view, "the site form with its refusal")

    field(page, "Premises identification number (PIN)").fill(pin().lower())
    page.get_by_role("button", name="Add site").click()
    expect(page.get_by_text("Site saved.")).to_be_visible()
    site = ClientSite.objects.get(name=SITE)
    assert (site.premises_number, site.location_identifier) == (pin(), LID)
    assert not site.premises_demo
    row = site_row(page, SITE)
    expect(row).to_contain_text(f"PIN {pin()}")
    expect(row).to_contain_text(f"LID {LID}")
    expect(row).not_to_contain_text("Demonstration values")
    fits(page, view, "the Sites panel")


def test_client_services_adds_a_premises_site_and_numbers_are_checked(page: Page, demo, view: View):
    sign_in(page, "demo_client_services", demo.password)
    add_premises_site(page, view)

    # Numbers belong to a site of kind premises.
    page.get_by_role("link", name=SITE).click()
    dialog = page.locator("#vr-form-dialog")
    expect(dialog).to_be_visible()
    expect(field(dialog, "Premises identification number (PIN)")).to_have_value(pin())
    expect(dialog.get_by_text("Demonstration values")).to_have_count(0)
    pick(field(dialog, "Kind"), label="Office")
    field(dialog, "Reason for change").fill("Trying the wrong kind")
    dialog.get_by_role("button", name="Save changes").click()
    expect(
        dialog.get_by_text("Premises numbers belong to a site of kind Farm, ranch or premises")
    ).to_have_count(2)
    expect(field(dialog, "Location identifier (LID)")).to_have_value(LID)
    fits(page, view, "the site form refusing the kind")
    assert page.console_errors == []


def test_the_edit_form_of_a_demonstration_site_says_so_and_changing_its_numbers_clears_it(
    page: Page, demo, view: View
):
    from clients.models import ClientSite

    sign_in(page, "demo_client_services", demo.password)
    north = ClientSite.objects.get(client=dairy(), code="NORTH")
    page.goto(f"/clients/{dairy().pk}/sites/{north.pk}/")
    expect(page.get_by_text("Demonstration values").first).to_be_visible()
    expect(page.get_by_text("invented for the demonstration")).to_be_visible()
    expect(field(page, "Premises identification number (PIN)")).to_have_value(pin("ZZ0001"))
    fits(page, view, "the demonstration site's form")
    field(page, "Location identifier (LID)").fill("zz1009")
    field(page, "Reason for change").fill("The barn was given a new location number")
    page.get_by_role("button", name="Save changes").click()
    expect(page.get_by_text("Site saved.")).to_be_visible()
    # Ruled (P06): the PIN the demonstration wrote is still stored, so the site stays marked.
    row = site_row(page, "North barn")
    expect(row).to_contain_text("LID ZZ1009")
    expect(row).to_contain_text("Demonstration values")
    assert ClientSite.objects.get(pk=north.pk).premises_demo

    page.goto(f"/clients/{dairy().pk}/sites/{north.pk}/")
    expect(
        page.get_by_text("The premises identification number of this site is invented")
    ).to_be_visible()
    # The history shows the previous and the new number (P08).
    history = page.locator('section[aria-labelledby="site-history-heading"]')
    expect(history).to_contain_text("ZZ1001")
    expect(history).to_contain_text("ZZ1009")
    field(page, "Premises identification number (PIN)").fill(pin("ZZ0009").lower())
    field(page, "Reason for change").fill("The barn was registered again")
    page.get_by_role("button", name="Save changes").click()
    expect(page.get_by_text("Site saved.")).to_be_visible()
    row = site_row(page, "North barn")
    expect(row).to_contain_text(f"PIN {pin('ZZ0009')}")
    expect(row).not_to_contain_text("Demonstration values")
    assert not ClientSite.objects.get(pk=north.pk).premises_demo
    assert page.console_errors == []


def test_receive_choose_see_and_correct_the_collection_premises(page: Page, demo, view: View):
    from accessions.models import Accession
    from clients.models import ClientSite

    sign_in(page, "demo_client_services", demo.password)
    add_premises_site(page, view)
    west = ClientSite.objects.get(name=SITE)
    north = ClientSite.objects.get(client=dairy(), code="NORTH")

    # Receive for the dairy: its premises are offered, with their numbers.
    page.goto("/accessions/")
    page.get_by_role("link", name="Receive accession", exact=True).first.click()
    dialog = page.locator("#vr-form-dialog")
    expect(dialog).to_be_visible()
    pick(field(dialog, "Submitting organization"), label=DAIRY)
    dialog.get_by_role("button", name="Continue", exact=True).click()
    expect(dialog.get_by_role("button", name="Receive accession", exact=True)).to_be_visible()
    fill_details(dialog, reference="E2E-PREM-1")
    premises = field(dialog, "Collection premises")
    expect(premises).to_be_visible()
    premises.click()
    menu = dialog.locator(".ts-dropdown-content")
    expect(
        menu.get_by_role("option", name=f"{SITE} · PIN {pin()} · LID {LID}", exact=True)
    ).to_be_visible()
    expect(menu.get_by_role("option", name="No collection premises named")).to_be_visible()
    expect(menu.get_by_role("option", name=NORTH_LABEL, exact=True)).to_be_visible()
    # A site that is not premises is never offered.
    expect(menu.get_by_role("option", name=re.compile(r"Synthetic|Office"))).to_have_count(0)
    premises.press("Escape")
    pick(premises, label=f"{SITE} · PIN {pin()} · LID {LID}")
    dialog.get_by_role("button", name="Add new animal", exact=True).click()
    row = dialog.get_by_role("group", name="New animal 1")
    field(row, "Animal name").fill("Premises Calf")
    pick(field(row, "Species"), label="Dog")
    pick(field(row, "Sex"), label="Spayed female")
    fits(page, view, "the receipt form")
    dialog.get_by_role("button", name="Receive accession", exact=True).click()
    expect(dialog).to_be_hidden()

    accession = Accession.objects.get(client_reference="E2E-PREM-1")
    assert accession.collection_premises_id == west.pk
    facts = page.get_by_role("region", name="Accession", exact=True)
    expect(facts).to_contain_text("Collection premises")
    expect(facts).to_contain_text(SITE)
    expect(facts).to_contain_text(f"PIN {pin()}")
    expect(facts).to_contain_text(f"LID {LID}")
    expect(facts).not_to_contain_text("Demonstration values")
    fits(page, view, "the accession page")

    # Correct it to the seeded (demonstration) premises, with a reason.
    page.get_by_role("link", name="Correct details", exact=True).click()
    dialog = page.locator("#vr-form-dialog")
    expect(dialog).to_be_visible()
    expect(native_select(field(dialog, "Collection premises"))).to_have_value(str(west.pk))
    pick(field(dialog, "Collection premises"), label=NORTH_LABEL)
    fits(page, view, "the correction form")
    dialog.get_by_role("button", name="Save corrections", exact=True).click()
    expect(dialog.get_by_text("This field is required.")).to_be_visible()
    field(dialog, "Reason for correction").fill(REASON)
    dialog.get_by_role("button", name="Save corrections", exact=True).click()
    expect(dialog).to_be_hidden()
    expect(page.get_by_text("Corrections recorded with their reason.")).to_be_visible()
    assert Accession.objects.get(pk=accession.pk).collection_premises_id == north.pk
    facts = page.get_by_role("region", name="Accession", exact=True)
    expect(facts).to_contain_text("North barn")
    expect(facts).to_contain_text(f"PIN {pin('ZZ0001')}")
    expect(facts).to_contain_text("LID ZZ1001")
    expect(facts).to_contain_text("Demonstration values")
    history = page.get_by_role("region", name="History", exact=True)
    expect(history.get_by_text("Details corrected")).to_have_count(1)
    expect(history).to_contain_text(REASON)
    expect(history).to_contain_text("Collection premises")
    expect(history).to_contain_text(SITE)  # the first value is kept ...
    expect(history).to_contain_text("North barn")  # ... beside the new one
    fits(page, view, "the history")

    # Then to none.
    page.get_by_role("link", name="Correct details", exact=True).click()
    dialog = page.locator("#vr-form-dialog")
    expect(dialog).to_be_visible()
    pick(field(dialog, "Collection premises"), label="No collection premises named")
    field(dialog, "Reason for correction").fill("No premises was named on the form")
    dialog.get_by_role("button", name="Save corrections", exact=True).click()
    expect(dialog).to_be_hidden()
    assert Accession.objects.get(pk=accession.pk).collection_premises_id is None
    facts = page.get_by_role("region", name="Accession", exact=True)
    expect(facts).to_contain_text("Not named")
    history = page.get_by_role("region", name="History", exact=True)
    expect(history.get_by_text("Details corrected")).to_have_count(2)
    expect(history).to_contain_text("No premises was named on the form")
    fits(page, view, "the accession page without premises")
    assert page.console_errors == []


def test_two_organizations_name_whose_premises_each_is(page: Page, demo, view: View):
    """A veterinarian submitting for a dairy: the premises of both organizations are offered and
    each is told by its organization's name."""
    from accessions.models import Accession

    sign_in(page, "demo_client_services", demo.password)
    page.goto("/accessions/")
    page.get_by_role("link", name="Receive accession", exact=True).first.click()
    dialog = page.locator("#vr-form-dialog")
    expect(dialog).to_be_visible()
    pick(field(dialog, "Submitting organization"), label=CLINIC)
    pick(field(dialog, "Owner or producer organization"), label=DAIRY)
    dialog.get_by_role("button", name="Continue", exact=True).click()
    expect(dialog.get_by_role("button", name="Receive accession", exact=True)).to_be_visible()
    fill_details(dialog, reference="E2E-PREM-2")
    premises = field(dialog, "Collection premises")
    premises.click()
    menu = dialog.locator(".ts-dropdown-content")
    expect(menu.get_by_role("option", name=f"{SOUTH_LABEL} — {DAIRY}", exact=True)).to_be_visible()
    premises.press("Escape")
    pick(premises, label=f"{SOUTH_LABEL} — {DAIRY}")
    dialog.get_by_role("button", name="Add new animal", exact=True).click()
    row = dialog.get_by_role("group", name="New animal 1")
    field(row, "Animal name").fill("Premises Pup")
    pick(field(row, "Species"), label="Dog")
    pick(field(row, "Sex"), label="Spayed female")
    fits(page, view, "the receipt form for two organizations")
    dialog.get_by_role("button", name="Receive accession", exact=True).click()
    expect(dialog).to_be_hidden()
    accession = Accession.objects.get(client_reference="E2E-PREM-2")
    assert accession.collection_premises.code == "SOUTH"
    facts = page.get_by_role("region", name="Accession", exact=True)
    expect(facts).to_contain_text("South heifer facility")
    expect(facts).to_contain_text(f"PIN {pin('ZZ0002')}")
    expect(facts).not_to_contain_text("LID")
    expect(facts).to_contain_text("Demonstration values")
    fits(page, view, "the accession page")
    assert page.console_errors == []
