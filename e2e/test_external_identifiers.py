"""External identifiers: a supervisor adds a system, client services adds an identifier
to an accession from its page, corrects it with a reason, ends it and gives the number to another
accession, a duplicate is refused with its holder named and the typing kept, a technologist adds
one to an animal, and staff find a record by another system's number (Find by identifier, the
Accessions list). Run at a desktop and a phone width in both themes (the `view` fixture)."""

import re

import pytest
from conftest import View
from helpers import described_text, field, grid_search, pick, sign_in
from playwright.sync_api import Page, expect
from test_phone_layout import open_filter_sheet

# Ruled (26): seeded as before result entry; the mark runs before the demo fixture seeds.
pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.usefixtures("seed_before_results"),
]

CORRECTION = "Two digits were swapped on the requisition."
ENDING = "Written on the wrong accession."


def fits(page: Page, view: View) -> None:
    assert page.evaluate("document.documentElement.scrollWidth") <= view.viewport["width"]


def accession_named(reference: str):
    from accessions.models import Accession

    return Accession.objects.get(client_reference=reference, status="received")


def system_label(code: str) -> str:
    from external_ids.models import ExternalSystem

    return str(ExternalSystem.objects.get(code=code))


def open_record(page: Page, accession) -> None:
    page.goto(f"/accessions/{accession.pk}/")
    expect(page.get_by_role("heading", level=1, name=accession.number)).to_be_visible()


def panel(page: Page):
    return page.get_by_role("region", name="External identifiers", exact=True)


def open_form(page: Page, link, title: str):
    """Open a form from the page's own link: it opens in the shared dialog, headed by its title."""
    link.click()
    dialog = page.locator("#vr-form-dialog")
    expect(dialog).to_be_visible()
    expect(dialog.locator("#vr-form-title")).to_have_text(title)
    return dialog


def discard(page: Page, dialog) -> None:
    """Cancel a form with typing in it: the dialog asks before it discards the typing."""
    dialog.get_by_role("link", name="Cancel", exact=True).click()
    confirm = page.get_by_role("dialog", name="Discard unsaved changes?")
    confirm.get_by_role("button", name="Discard changes", exact=True).click()
    expect(dialog).to_be_hidden()


def row_action(page: Page, row, title: str, value: str):
    """Open the named action for the external identifier in this row."""
    row.get_by_role("button", name="External identifier actions", exact=True).click()
    link = page.locator(".dropdown-menu.show").get_by_role(
        "link", name=f"{title} {value}", exact=True
    )
    return open_form(page, link, title)


def add_identifier(page: Page, accession, system: str, value: str):
    """Fill the accession's Add external identifier dialog and leave it open."""
    open_record(page, accession)
    dialog = open_form(
        page,
        page.get_by_role("link", name="Add external identifier", exact=True),
        f"Add external identifier to Accession {accession.number}",
    )
    pick(field(dialog, "System"), label=system)
    field(dialog, "Identifier").fill(value)
    return dialog


def test_a_supervisor_adds_a_system_and_client_services_uses_it(page: Page, demo, view: View):
    from external_ids.models import ExternalIdentifier, ExternalSystem

    accession = accession_named("AMB-2207")
    sign_in(page, "demo_supervisor", demo.password)
    page.goto("/external-identifiers/systems/")
    expect(page.get_by_role("heading", level=1, name="External systems")).to_be_visible()
    rows = page.locator("table.vr-table tbody tr")
    expect(rows).to_have_count(5)
    expect(rows.filter(has_text="Paper requisition number")).to_contain_text("Retired")
    fits(page, view)
    dialog = open_form(
        page, page.get_by_role("link", name="New system", exact=True).first, "New system"
    )
    field(dialog, "Name").fill("Example Valley Large Animal Clinic")
    field(dialog, "Code").fill("vlac-req")
    field(dialog, "Scheme").fill("Requisition number")
    fits(page, view)
    dialog.get_by_role("button", name="Create system", exact=True).click()
    expect(dialog).to_be_hidden()
    expect(
        page.get_by_text("Example Valley Large Animal Clinic · Requisition number added.")
    ).to_be_visible()
    facts = page.get_by_role("region", name="System", exact=True)
    expect(facts).to_contain_text("VLAC-REQ")  # capitals are applied for the person
    expect(facts).to_contain_text("Current identifiers it gives")
    assert ExternalSystem.objects.get(code="VLAC-REQ").is_active
    fits(page, view)

    # The same code again is refused beside the field, and what was typed stays.
    page.goto("/external-identifiers/systems/new/")
    dialog = page.locator("#vr-form-dialog")
    expect(dialog).to_be_visible()
    field(dialog, "Name").fill("Example Other Clinic")
    field(dialog, "Code").fill("VLAC-REQ")
    field(dialog, "Scheme").fill("Visit number")
    dialog.get_by_role("button", name="Create system", exact=True).click()
    expect(field(dialog, "Code")).to_have_attribute("aria-invalid", "true")
    assert "Another system already uses this code." in described_text(page, "id_code")
    expect(field(dialog, "Name")).to_have_value("Example Other Clinic")
    assert ExternalSystem.objects.count() == 6
    discard(page, dialog)

    # Client services then adds a number of that system to an accession from its page.
    page.context.clear_cookies()
    sign_in(page, "demo_client_services", demo.password)
    label = "Example Valley Large Animal Clinic · Requisition number"
    dialog = add_identifier(page, accession, label, "REQ-7731")
    fits(page, view)
    dialog.get_by_role("button", name="Add external identifier", exact=True).click()
    expect(dialog).to_be_hidden()
    expect(page).to_have_url(re.compile(rf"/accessions/{accession.pk}/$"))
    expect(
        page.get_by_text(f"Identifier of {label} added to Accession {accession.number}.")
    ).to_be_visible()
    row = panel(page).locator("tbody tr")
    expect(row).to_have_count(1)
    expect(row).to_contain_text("REQ-7731")
    expect(row).to_contain_text("Example Valley Large Animal Clinic")
    expect(row).to_contain_text("Requisition number")
    expect(row).to_contain_text("Current")
    fits(page, view)
    identifier = ExternalIdentifier.objects.get(value="REQ-7731")
    assert identifier.accession_id == accession.pk and identifier.created_by.username == (
        "demo_client_services"
    )
    assert page.console_errors == []


def test_client_services_corrects_ends_and_moves_a_number_and_a_duplicate_is_refused(
    page: Page, demo, view: View
):
    from external_ids.models import ExternalIdentifier

    first, second = accession_named("AMB-2207"), accession_named("EXP-MAPLE-1")
    label = system_label("CAH-VISIT")
    sign_in(page, "demo_client_services", demo.password)

    # Add: surrounding spaces go, the rest is kept as written.
    dialog = add_identifier(page, first, label, "  W-5501 ")
    dialog.get_by_role("button", name="Add external identifier", exact=True).click()
    expect(dialog).to_be_hidden()
    row = panel(page).locator("tbody tr")
    expect(row).to_have_count(1)
    expect(row.get_by_role("link", name="W-5501 (external identifier)", exact=True)).to_be_visible()
    stored = ExternalIdentifier.objects.get(accession=first)
    assert stored.value == "W-5501"

    # Correct it with a reason: the panel shows the new value, the history keeps the earlier one.
    dialog = row_action(page, row, "Correct external identifier", "W-5501")
    expect(field(dialog, "Identifier")).to_have_value("W-5501")
    field(dialog, "Reason for correction").fill(CORRECTION)
    dialog.get_by_role("button", name="Correct external identifier", exact=True).click()
    expect(dialog.get_by_text("Change at least one detail before saving.").first).to_be_visible()
    field(dialog, "Identifier").fill("W-5510")
    field(dialog, "Reason for correction").fill("")
    dialog.get_by_role("button", name="Correct external identifier", exact=True).click()
    expect(field(dialog, "Reason for correction")).to_have_attribute("aria-invalid", "true")
    expect(field(dialog, "Identifier")).to_have_value("W-5510")
    assert ExternalIdentifier.objects.get(pk=stored.pk).value == "W-5501"
    field(dialog, "Reason for correction").fill(CORRECTION)
    fits(page, view)
    dialog.get_by_role("button", name="Correct external identifier", exact=True).click()
    expect(dialog).to_be_hidden()
    expect(
        page.get_by_text("Identifier corrected; the history keeps the earlier one.")
    ).to_be_visible()
    row = panel(page).locator("tbody tr")
    expect(row.get_by_role("link", name="W-5510 (external identifier)", exact=True)).to_be_visible()
    row.get_by_role("link", name="W-5510 (external identifier)", exact=True).click()
    expect(page).to_have_url(re.compile(rf"/external-identifiers/{stored.pk}/$"))
    history = page.get_by_role("region", name="History", exact=True)
    expect(history.get_by_text("Identifier corrected")).to_have_count(1)
    expect(history).to_contain_text(CORRECTION)
    expect(history).to_contain_text("W-5501")  # the earlier value is kept ...
    expect(history).to_contain_text("W-5510")  # ... beside the new one
    fits(page, view)

    # The same number, typed another way, is refused on another accession: the holder is named
    # and what was typed is kept.
    dialog = add_identifier(page, second, label, "w - 5510")
    dialog.get_by_role("button", name="Add external identifier", exact=True).click()
    value = field(dialog, "Identifier")
    expect(value).to_have_attribute("aria-invalid", "true")
    refusal = described_text(page, "id_value")
    assert f"Accession {first.number} already carries this identifier of this system" in refusal
    assert label in refusal
    expect(dialog).to_be_visible()
    expect(dialog.locator("#vr-form-title")).to_have_text(
        f"Add external identifier to Accession {second.number}"
    )
    expect(value).to_have_value("w - 5510")
    expect(field(dialog, "System")).to_be_visible()
    fits(page, view)
    assert ExternalIdentifier.objects.filter(accession=second).count() == 0
    discard(page, dialog)

    # End it on the first accession, with a reason; it stays listed as ended.
    open_record(page, first)
    row = panel(page).locator("tbody tr")
    dialog = row_action(page, row, "End external identifier", "W-5510")
    dialog.get_by_role("button", name="End external identifier", exact=True).click()
    expect(field(dialog, "Reason for ending")).to_have_attribute("aria-invalid", "true")
    field(dialog, "Reason for ending").fill(ENDING)
    dialog.get_by_role("button", name="End external identifier", exact=True).click()
    expect(dialog).to_be_hidden()
    expect(page.get_by_text("Identifier ended; it stays on the record as ended.")).to_be_visible()
    row = panel(page).locator("tbody tr")
    expect(row).to_have_count(1)
    expect(row).to_contain_text("W-5510")
    expect(row).to_contain_text("Ended")
    expect(row.get_by_role("button", name="External identifier actions", exact=True)).to_have_count(
        0
    )
    fits(page, view)
    row.get_by_role("link", name="W-5510 (external identifier)", exact=True).click()
    expect(page.get_by_text("This identifier has ended.")).to_be_visible()
    expect(page.get_by_role("link", name="Correct external identifier", exact=True)).to_have_count(
        0
    )
    expect(page.get_by_role("link", name="End external identifier", exact=True)).to_have_count(0)
    facts = page.get_by_role("region", name="Identifier", exact=True)
    expect(facts).to_contain_text(ENDING)
    expect(page.get_by_role("region", name="History", exact=True)).to_contain_text(ENDING)
    fits(page, view)

    # Ended, the number is free: the same typing now saves on the other accession.
    dialog = add_identifier(page, second, label, "w - 5510")
    dialog.get_by_role("button", name="Add external identifier", exact=True).click()
    expect(dialog).to_be_hidden()
    row = panel(page).locator("tbody tr")
    expect(row).to_have_count(1)
    expect(row).to_contain_text("w - 5510")
    expect(row).to_contain_text("Current")
    fits(page, view)
    held = ExternalIdentifier.objects.get(accession=second)
    assert held.value == "w - 5510" and held.ended_at is None
    assert ExternalIdentifier.objects.get(pk=stored.pk).ended_at is not None
    assert page.console_errors == []


def test_a_technologist_adds_an_identifier_to_an_animal(page: Page, demo, view: View):
    from animals.models import Animal
    from external_ids.models import ExternalIdentifier

    animal = Animal.objects.filter(external_identifiers__isnull=True, is_active=True).order_by(
        "number"
    )[0]
    label = system_label("CAH-PATIENT")
    sign_in(page, "demo_technologist", demo.password)
    page.goto(f"/animals/{animal.pk}/")
    expect(page.get_by_role("heading", level=1, name=animal.name, exact=True)).to_be_visible()
    # The panel says these are not the animal's own identifiers.
    expect(panel(page)).to_contain_text("The animal's own ear tags, microchips and tattoos")
    dialog = open_form(
        page,
        page.get_by_role("link", name="Add external identifier", exact=True),
        f"Add external identifier to Animal {animal.number}",
    )
    pick(field(dialog, "System"), label=label)
    field(dialog, "Identifier").fill("P-9001")
    fits(page, view)
    dialog.get_by_role("button", name="Add external identifier", exact=True).click()
    expect(dialog).to_be_hidden()
    expect(page).to_have_url(re.compile(rf"/animals/{animal.pk}/$"))
    expect(
        page.get_by_text(f"Identifier of {label} added to Animal {animal.number}.")
    ).to_be_visible()
    row = panel(page).locator("tbody tr")
    expect(row).to_have_count(1)
    expect(row).to_contain_text("P-9001")
    expect(row).to_contain_text("Current")
    fits(page, view)
    assert ExternalIdentifier.objects.get(value="P-9001").animal_id == animal.pk

    # A technologist keeps animals, not accessions: the accession's panel offers no change.
    accession = accession_named("AMB-2207")
    open_record(page, accession)
    expect(panel(page)).to_be_visible()
    expect(panel(page).get_by_role("link", name="Add external identifier")).to_have_count(0)
    assert page.console_errors == []
    # The 403 of the address itself logs a failed load: nothing is asserted on the log after it.
    assert page.goto(f"/external-identifiers/add/accession/{accession.pk}/").status == 403


def test_staff_find_a_record_by_another_systems_number(page: Page, demo, view: View):
    from accessions.specimen_models import Specimen

    survey = accession_named("SURV-26-031")
    specimen = Specimen.objects.filter(accession=survey, external_identifiers__isnull=False).get()
    visit = accession_named("CAH-8830")
    sign_in(page, "demo_pathologist", demo.password)  # a role that reads, and changes nothing
    page.goto("/external-identifiers/")
    expect(page.get_by_role("heading", level=1, name="Find by identifier")).to_be_visible()
    expect(page.get_by_text("Type an identifier to search")).to_be_visible()
    rows = page.locator("table.vr-table tbody tr")
    expect(rows).to_have_count(0)

    # The referral laboratory's number, in other capitals and spaces: it is on the specimen now
    # and was on the accession before it was ended there.
    scope = open_filter_sheet(page) if view.phone else page
    grid_search(scope, re.compile("^Find by identifier")).fill("rl-778 120")
    scope.get_by_role("button", name="Apply").click()
    expect(page).to_have_url(re.compile(r"q="))
    expect(rows).to_have_count(2)
    current = rows.filter(has_text="Specimen")
    expect(current).to_have_count(1)
    expect(current).to_contain_text("RL-778120")
    expect(current).to_contain_text("Example Referral Laboratory")
    expect(current).to_contain_text("Current")
    expect(rows.filter(has_text="Ended")).to_contain_text(survey.number)
    fits(page, view)
    current.get_by_role("link", name=specimen.display_code, exact=True).click()
    expect(page.get_by_role("heading", level=1, name=specimen.display_code)).to_be_visible()
    expect(panel(page)).to_contain_text("RL-778120")
    expect(panel(page).get_by_role("link", name="Add external identifier")).to_have_count(0)
    fits(page, view)

    # Punctuation counts: the number without its hyphen is not found.
    page.goto("/external-identifiers/?q=RL778120")
    expect(page.get_by_text("No identifiers match")).to_be_visible()

    # The Accessions list finds an accession by its visit number.
    page.goto("/accessions/")
    scope = open_filter_sheet(page) if view.phone else page
    grid_search(scope, re.compile("^Filter")).fill("v-20944")
    scope.get_by_role("button", name="Apply").click()
    expect(page).to_have_url(re.compile(r"q="))
    rows = page.locator("table.vr-table tbody tr")
    expect(rows).to_have_count(1)
    expect(rows.first).to_contain_text(visit.number)
    fits(page, view)
    assert page.console_errors == []
