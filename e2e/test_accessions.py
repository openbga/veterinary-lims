"""Accession pages: client services receives a submission (choosing the organizations, then the
details, an animal the laboratory knows and one recorded on the same page), adds and removes
new-animal rows without saving, corrects details with a reason and cancels with a reason; the list
finds accessions by number, reference and animal and filters by priority; an administrator sets
the number prefix; and each role reaches only the pages it may. Run at a desktop and a phone width
in both themes where a person does the work (the `view` fixture)."""

import re
from datetime import timedelta

import pytest
from conftest import View
from helpers import field, grid_search, native_select, pick, sign_in
from playwright.sync_api import Page, expect
from test_phone_layout import open_filter_sheet

pytestmark = pytest.mark.django_db(transaction=True)

CLINIC = "Example Companion Animal Hospital"
HISTORY = "Dog, off food since Monday; received with a sample of the water bowl."
PREFIX = "VD"


def fits(page: Page, view: View) -> None:
    assert page.evaluate("document.documentElement.scrollWidth") <= view.viewport["width"]


def today():
    from django.utils import timezone

    return timezone.localdate()


def option_of(name: str) -> str:
    """How the animals field words the choice of the seeded animal `name`."""
    from accessions.selectors import animal_option
    from animals.models import Animal

    return animal_option(Animal.objects.select_related("species", "breed").get(name=name))


def accession_named(reference: str):
    from accessions.models import Accession

    return Accession.objects.get(client_reference=reference)


def start_receipt(page: Page, *, submitter: str = CLINIC):
    """Open Receive accession from the list, choose the submitter and go on to the details."""
    page.goto("/accessions/")
    page.get_by_role("link", name="Receive accession", exact=True).first.click()
    dialog = page.locator("#vr-form-dialog")
    expect(dialog).to_be_visible()
    expect(dialog.locator("#vr-form-title")).to_have_text("Receive accession")
    pick(field(dialog, "Submitting organization"), label=submitter)
    dialog.get_by_role("button", name="Continue", exact=True).click()
    expect(dialog.get_by_role("button", name="Receive accession", exact=True)).to_be_visible()
    return dialog


def fill_details(dialog, *, reference: str, collected=None):
    field(dialog, "Client's reference").fill(reference)
    field(dialog, "Collection date").fill((collected or today() - timedelta(days=1)).isoformat())
    field(dialog, "Client's reference").click()  # leave the date field: it commits on change
    pick(field(dialog, "How it came"), label="Courier")
    field(dialog, "Clinical history").fill(HISTORY)


def fill_new_animal(dialog, *, name: str, index: int = 0):
    row = dialog.get_by_role("group", name=f"New animal {index + 1}")
    field(row, "Animal name").fill(name)
    pick(field(row, "Species"), label="Dog")
    pick(field(row, "Sex"), label="Spayed female")
    return row


def check_new_receipt(page: Page, view: View, reference: str, names: tuple, count: int):
    """The record page of the accession just received: its number, organization, route, each
    animal with its age at collection, and the clinical history; nothing scrolls sideways."""
    accession = accession_named(reference)
    assert re.fullmatch(r"\d{2}-\d{6,}", accession.number), accession.number
    expect(page).to_have_url(re.compile(rf"/accessions/{accession.pk}/$"))
    expect(page.get_by_role("heading", level=1, name=accession.number)).to_be_visible()
    expect(
        page.get_by_text(f"Accession {accession.number} received with {count} animals.")
    ).to_be_visible()
    facts = page.get_by_role("region", name="Accession", exact=True)
    expect(facts).to_contain_text("Courier")
    expect(facts).to_contain_text(reference)
    animals = page.get_by_role("region", name=re.compile("^Animals"))
    rows = animals.locator("tbody tr")
    expect(rows).to_have_count(count)
    for name in names:
        expect(rows.filter(has_text=name)).to_have_count(1)
    expect(page.get_by_role("region", name="Clinical history", exact=True)).to_contain_text(HISTORY)
    assert accession.subjects.count() == count
    fits(page, view)
    return accession, rows


def test_client_services_receives_an_accession_with_a_known_and_a_new_animal(
    page: Page, demo, view: View
):
    sign_in(page, "demo_client_services", demo.password)
    dialog = start_receipt(page)
    # The submitter's own animals are offered; Juniper has no accession yet.
    fill_details(dialog, reference="E2E-REC-1")
    pick(field(dialog, "Animals"), label=option_of("Juniper"))
    dialog.get_by_role("button", name="Add new animal", exact=True).click()
    fill_new_animal(dialog, name="Fixture Newcomer")
    dialog.get_by_role("button", name="Receive accession", exact=True).click()
    expect(dialog).to_be_hidden()

    accession, rows = check_new_receipt(page, view, "E2E-REC-1", ("Juniper", "Fixture Newcomer"), 2)
    expect(page.get_by_role("region", name="Accession", exact=True)).to_contain_text(CLINIC)
    # Juniper's age is an estimate at collection ("about"); the new animal was given none.
    expect(rows.filter(has_text="Juniper")).to_contain_text(re.compile(r"about \d+ months?"))
    expect(rows.filter(has_text="Fixture Newcomer")).to_contain_text("Not recorded")
    assert page.console_errors == []


def test_receiving_for_an_owner_organization_with_a_known_and_a_new_animal(
    page: Page, demo, view: View
):
    """The same journey for a veterinarian submitting for a dairy: the owner organization's
    animals are offered too, and the new animal's organization is chosen on its row."""
    from accessions.selectors import animal_option
    from animals.models import Animal, Species
    from clients.models import Client

    clinic = Client.objects.get(account_number="EXMAC")
    dairy = Client.objects.get(account_number="EXDAIRY")
    sign_in(page, "demo_client_services", demo.password)
    page.goto("/accessions/")
    page.get_by_role("link", name="Receive accession", exact=True).first.click()
    dialog = page.locator("#vr-form-dialog")
    expect(dialog).to_be_visible()
    pick(field(dialog, "Submitting organization"), label=clinic.name)
    pick(field(dialog, "Owner or producer organization"), label=dairy.name)
    dialog.get_by_role("button", name="Continue", exact=True).click()
    expect(dialog.get_by_role("button", name="Receive accession", exact=True)).to_be_visible()
    expect(dialog).to_contain_text(clinic.name)
    expect(dialog).to_contain_text(dairy.name)
    fill_details(dialog, reference="E2E-REC-2")
    heifer = Animal.objects.get(client=dairy, identifiers__value="Barn 117")  # a Holstein, unnamed
    pick(field(dialog, "Animals"), label=animal_option(heifer))
    dialog.get_by_role("button", name="Add new animal", exact=True).click()
    row = dialog.get_by_role("group", name="New animal 1", exact=True)
    pick(field(row, "Organization"), label=dairy.name)
    field(row, "Animal name").fill("Fixture Heifer")
    pick(field(row, "Species"), label=Species.objects.get(code="CATTLE").common_name)
    pick(field(row, "Sex"), label="Female")
    field(row, "Estimated age").fill("14")
    pick(field(row, "Age unit"), label="Months")
    dialog.get_by_role("button", name="Receive accession", exact=True).click()
    expect(dialog).to_be_hidden()

    accession, rows = check_new_receipt(
        page, view, "E2E-REC-2", (heifer.number, "Fixture Heifer"), 2
    )
    facts = page.get_by_role("region", name="Accession", exact=True)
    expect(facts).to_contain_text(clinic.name)
    expect(facts).to_contain_text(dairy.name)
    expect(rows.filter(has_text="Fixture Heifer")).to_contain_text(
        re.compile(r"about 1[34] months")
    )
    assert accession.owner_id == dairy.pk
    assert page.console_errors == []


def test_add_new_animal_then_remove_works_without_saving(page: Page, demo, view: View):
    from accessions.models import Accession

    sign_in(page, "demo_client_services", demo.password)
    dialog = start_receipt(page)
    saved = Accession.objects.count()
    fill_details(dialog, reference="E2E-ROWS")
    groups = dialog.get_by_role("group", name=re.compile(r"^New animal \d+$"))
    expect(groups).to_have_count(0)
    add = dialog.get_by_role("button", name="Add new animal", exact=True)
    add.click()
    expect(groups).to_have_count(1)
    field(dialog.get_by_role("group", name="New animal 1", exact=True), "Animal name").fill("Row A")
    add.click()
    expect(groups).to_have_count(2)
    # What was typed before is kept when a row is added.
    first = dialog.get_by_role("group", name="New animal 1", exact=True)
    second = dialog.get_by_role("group", name="New animal 2", exact=True)
    expect(field(first, "Animal name")).to_have_value("Row A")
    field(second, "Animal name").fill("Row B")
    pick(field(second, "Species"), label="Dog")
    # Removing the first moves the second up with everything typed in it.
    dialog.get_by_role("button", name="Remove new animal 1").click()
    expect(groups).to_have_count(1)
    row = dialog.get_by_role("group", name="New animal 1", exact=True)
    expect(field(row, "Animal name")).to_have_value("Row B")
    expect(native_select(field(row, "Species"))).not_to_have_value("")
    expect(field(dialog, "Client's reference")).to_have_value("E2E-ROWS")
    expect(field(dialog, "Clinical history")).to_have_value(HISTORY)
    expect(native_select(field(dialog, "Collection date"))).to_have_value(
        (today() - timedelta(days=1)).isoformat()
    )
    dialog.get_by_role("button", name="Remove new animal 1").click()
    expect(groups).to_have_count(0)
    # Still on the form, nothing saved.
    expect(dialog).to_be_visible()
    expect(dialog.get_by_role("button", name="Receive accession", exact=True)).to_be_visible()
    assert Accession.objects.count() == saved
    assert not Accession.objects.filter(client_reference="E2E-ROWS").exists()
    fits(page, view)
    assert page.console_errors == []


def open_from_record(page: Page, accession, button: str):
    page.goto(f"/accessions/{accession.pk}/")
    expect(page.get_by_role("heading", level=1, name=accession.number)).to_be_visible()
    page.get_by_role("link", name=button, exact=True).click()
    dialog = page.locator("#vr-form-dialog")
    expect(dialog).to_be_visible()
    return dialog


def test_correct_details_keeps_the_old_value_and_never_shows_the_licence(
    page: Page, demo, view: View
):
    from accessions.models import Accession

    accession = accession_named("AMB-2207")
    sign_in(page, "demo_client_services", demo.password)
    dialog = open_from_record(page, accession, "Correct details")
    expect(dialog.locator("#vr-form-title")).to_have_text(f"Correct {accession.number}")
    field(dialog, "Client's reference").fill("AMB-2270")
    field(dialog, "Licence or accreditation number").fill("SYN-VET-7731")
    # A correction needs its reason: refused inline, what was typed kept.
    dialog.get_by_role("button", name="Save corrections", exact=True).click()
    expect(dialog.get_by_text("This field is required.")).to_be_visible()
    expect(field(dialog, "Client's reference")).to_have_value("AMB-2270")
    expect(field(dialog, "Reason for correction")).to_have_attribute("aria-invalid", "true")
    assert Accession.objects.get(pk=accession.pk).client_reference == "AMB-2207"
    field(dialog, "Reason for correction").fill("Reference misread; licence added from the form")
    dialog.get_by_role("button", name="Save corrections", exact=True).click()
    expect(dialog).to_be_hidden()

    expect(page.get_by_text("Corrections recorded with their reason.")).to_be_visible()
    facts = page.get_by_role("region", name="Accession", exact=True)
    expect(facts).to_contain_text("AMB-2270")
    expect(facts).to_contain_text("SYN-VET-7731")  # the licence is shown on the record itself
    history = page.get_by_role("region", name="History", exact=True)
    expect(history.get_by_text("Details corrected")).to_have_count(1)
    expect(history).to_contain_text("Reference misread; licence added from the form")
    expect(history).to_contain_text("Client's reference")
    expect(history).to_contain_text("AMB-2207")  # the first value is kept ...
    expect(history).to_contain_text("AMB-2270")  # ... beside the new one
    expect(history).to_contain_text("Licence or accreditation number")
    expect(history).to_contain_text("Changed")
    expect(history).not_to_contain_text("SYN-VET-7731")
    expect(history).not_to_contain_text("SYN-VET-0412")  # nor the licence it replaced
    fits(page, view)
    assert page.console_errors == []


def test_cancel_with_a_reason_keeps_the_number_and_removes_the_actions(
    page: Page, demo, view: View
):
    accession = accession_named("CAH-8830")
    sign_in(page, "demo_client_services", demo.password)
    dialog = open_from_record(page, accession, "Cancel accession")
    expect(dialog).to_contain_text(accession.number)
    dialog.get_by_role("button", name="Cancel accession", exact=True).click()
    expect(dialog.get_by_text("This field is required.")).to_be_visible()
    field(dialog, "Reason for cancelling").fill("Submitted under the wrong practice")
    dialog.get_by_role("button", name="Cancel accession", exact=True).click()
    expect(dialog).to_be_hidden()

    expect(page.get_by_text(f"Accession {accession.number} cancelled.")).to_be_visible()
    notice = page.get_by_text("This accession is cancelled.")
    expect(notice).to_be_visible()
    expect(page.get_by_text("Submitted under the wrong practice").first).to_be_visible()
    expect(page.get_by_text("Cancelled", exact=True).first).to_be_visible()
    for action in ("Cancel accession", "Correct details"):
        expect(page.get_by_role("link", name=action)).to_have_count(0)
    expect(page.get_by_role("heading", level=1, name=accession.number)).to_be_visible()
    fits(page, view)
    # The cancelled accession is still listed under its number.
    page.goto("/accessions/")
    row = page.locator("table.vr-table tbody tr").filter(has_text=accession.number)
    expect(row).to_have_count(1)
    expect(row).to_contain_text("Cancelled")
    # Its pages no longer offer a change: the server sends the person back to the record.
    page.goto(f"/accessions/{accession.pk}/correct/")
    expect(page).to_have_url(re.compile(rf"/accessions/{accession.pk}/$"))
    assert page.console_errors == []


@pytest.mark.usefixtures("seed_without_dashboards", "seed_before_reports")  # Ruled (26): reports
def test_the_list_finds_accessions_by_number_reference_and_animal_and_filters_stat(
    page: Page, demo, view: View
):
    from accessions.models import Accession

    sign_in(page, "demo_technologist", demo.password)
    page.goto("/")
    if view.phone:
        page.get_by_role("navigation", name="Quick actions").get_by_role(
            "button", name="Menu"
        ).click()
    page.locator("#vr-nav").get_by_role("link", name="Accessions", exact=True).click()
    expect(page.get_by_role("heading", level=1, name="Accessions")).to_be_visible()
    rows = page.locator("table.vr-table tbody tr")
    expect(rows.first).to_be_visible()
    assert rows.count() == 6

    def search(text):
        page.goto("/accessions/")
        scope = open_filter_sheet(page) if view.phone else page
        grid_search(scope, re.compile("^Filter")).fill(text)
        scope.get_by_role("button", name="Apply").click()
        expect(page).to_have_url(re.compile(r"q="))

    # The reference and purpose columns give way on a phone, so each row is told by its number.
    number = {
        reference: Accession.objects.get(client_reference=reference).number
        for reference in ("AMB-2207", "SURV-26-031", "CAH-8821", "CAH-8830")
    }
    search(number["AMB-2207"])
    expect(rows).to_have_count(1)
    expect(rows.first).to_contain_text(number["AMB-2207"])
    search("surv-26-031")  # the client's reference, in other capitals
    expect(rows).to_have_count(1)
    expect(rows.first).to_contain_text(number["SURV-26-031"])
    search("Biscuit")  # an animal's name
    expect(rows).to_have_count(1)
    expect(rows.first).to_contain_text(number["CAH-8821"])
    expect(rows.first).to_contain_text("Biscuit")

    page.goto("/accessions/")
    scope = open_filter_sheet(page) if view.phone else page
    pick(field(scope, "Priority"), label="STAT")
    scope.get_by_role("button", name="Apply").click()
    expect(page).to_have_url(re.compile(r"priority=stat"))
    expect(rows).to_have_count(1)
    expect(rows.first).to_contain_text(number["CAH-8830"])
    expect(rows.first).to_contain_text("STAT")
    fits(page, view)

    search("no accession has this")
    expect(page.get_by_text("No accessions match these filters")).to_be_visible()
    expect(rows).to_have_count(0)
    fits(page, view)
    assert page.console_errors == []


@pytest.mark.usefixtures("seed_without_dashboards", "seed_before_reports")  # Ruled (26): reports
def test_an_administrator_sets_the_number_prefix_and_the_next_receipt_uses_it(page: Page, demo):
    sign_in(page, "demo_admin", demo.password)
    page.goto("/accessions/")
    page.get_by_role("link", name="Accession numbers", exact=True).click()
    dialog = page.locator("#vr-form-dialog")
    expect(dialog).to_be_visible()
    field(dialog, "Number prefix").fill("vd1")
    field(dialog, "Reason for change").fill("The laboratory's own prefix")
    dialog.get_by_role("button", name="Save numbering", exact=True).click()
    expect(dialog.get_by_text("Use up to four capital letters A to Z.")).to_be_visible()
    expect(field(dialog, "Number prefix")).to_have_value("vd1")
    field(dialog, "Number prefix").fill("vd")  # capitals are applied for the person
    dialog.get_by_role("button", name="Save numbering", exact=True).click()
    expect(dialog).to_be_hidden()
    expect(page.get_by_text("Accession numbering saved. New numbers use it.")).to_be_visible()
    expect(page).to_have_url(re.compile(r"/accessions/$"))

    dialog = start_receipt(page)
    fill_details(dialog, reference="E2E-PREFIX")
    pick(field(dialog, "Animals"), label=option_of("Juniper"))
    dialog.get_by_role("button", name="Receive accession", exact=True).click()
    expect(dialog).to_be_hidden()
    accession = accession_named("E2E-PREFIX")
    assert re.fullmatch(rf"{PREFIX}\d{{2}}-\d{{6,}}", accession.number), accession.number
    expect(page.get_by_role("heading", level=1, name=accession.number)).to_be_visible()
    # The accessions numbered before keep their numbers.
    page.goto("/accessions/")
    expect(page.locator("table.vr-table tbody tr")).to_have_count(7)
    expect(page.get_by_role("link", name=re.compile(r"^\d{2}-\d{6}$"))).to_have_count(6)
    assert page.console_errors == []


def test_each_role_reaches_only_the_accession_pages_it_may(page: Page, demo):
    from accessions.models import Accession

    accession = Accession.objects.get(client_reference="CAH-8821")
    sign_in(page, "demo_technologist", demo.password)
    for path in ("/accessions/", f"/accessions/{accession.pk}/"):
        assert page.goto(path).status == 200, path
    expect(page.get_by_role("link", name="Receive accession")).to_have_count(0)
    expect(page.get_by_role("link", name="Accession numbers")).to_have_count(0)
    page.goto(f"/accessions/{accession.pk}/")
    for action in ("Correct details", "Cancel accession"):
        expect(page.get_by_role("link", name=action)).to_have_count(0)
    for path in (
        "/accessions/new/",
        f"/accessions/{accession.pk}/correct/",
        f"/accessions/{accession.pk}/cancel/",
        "/accessions/numbering/",
    ):
        assert page.goto(path).status == 403, path

    page.context.clear_cookies()
    sign_in(page, "demo_client_services", demo.password)
    assert page.goto("/accessions/numbering/").status == 403
    page.goto("/accessions/")
    expect(page.get_by_role("link", name="Receive accession").first).to_be_visible()
    expect(page.get_by_role("link", name="Accession numbers")).to_have_count(0)
    for path in ("/accessions/new/", f"/accessions/{accession.pk}/correct/"):
        assert page.goto(path).status == 200, path


def test_the_list_filters_accessions_with_no_specimen_and_cancelled_ones(
    page: Page, demo, view: View
):
    """More filters: "Specimens: No specimen recorded" and "Cancelled" (the list the dashboard's
    Accessions with no specimen figure opens)."""
    from accessions.models import Accession

    # CAH-8840 is the seed's STAT accession whose specimens are not recorded yet; the seed's
    # cancelled duplicate has none either.
    waiting = accession_named("CAH-8840")
    bare = Accession.objects.filter(specimens__isnull=True)
    cancelled = Accession.objects.filter(status="cancelled")
    both = bare.filter(status="cancelled")
    with_specimens = Accession.objects.filter(specimens__isnull=False).distinct().first()
    assert waiting in bare and waiting not in both and with_specimens not in bare
    assert bare.count() > both.count() >= 1

    sign_in(page, "demo_client_services", demo.password)
    rows = page.locator("table.vr-table tbody tr")

    def apply(**choices):
        page.goto("/accessions/")
        scope = open_filter_sheet(page) if view.phone else page
        more = scope.get_by_role("button", name="More filters")
        if more.get_attribute("aria-expanded") != "true":
            more.click()
        for label, option in choices.items():
            pick(field(scope, label), label=option)
        scope.get_by_role("button", name="Apply").click()

    apply(Specimens="No specimen recorded")
    expect(page).to_have_url(re.compile(r"specimens=none"))
    expect(rows).to_have_count(bare.count())
    expect(rows.filter(has_text=waiting.number)).to_have_count(1)
    expect(rows.filter(has_text=with_specimens.number)).to_have_count(0)
    expect(page.locator(".vr-pagination p.vr-count")).to_contain_text("matching filters")
    fits(page, view)

    apply(Cancelled="Cancelled")
    expect(page).to_have_url(re.compile(r"cancelled=yes"))
    expect(rows).to_have_count(cancelled.count())
    expect(rows.filter(has_text=waiting.number)).to_have_count(0)
    expect(rows.filter(has_text=with_specimens.number)).to_have_count(0)
    fits(page, view)

    apply(Specimens="No specimen recorded", Cancelled="Cancelled")
    expect(page).to_have_url(re.compile(r"(?=.*specimens=none)(?=.*cancelled=yes)"))
    expect(rows).to_have_count(both.count())

    apply(Cancelled="Not cancelled")
    expect(page).to_have_url(re.compile(r"cancelled=no"))
    expect(rows).to_have_count(Accession.objects.exclude(status="cancelled").count())
    expect(rows.filter(has_text=waiting.number)).to_have_count(1)

    # The dashboard's figure opens the same list, with the filter in the address.
    page.goto("/accessions/?status=received&specimens=none")
    expect(rows).to_have_count(bare.exclude(status="cancelled").count())
    expect(rows.filter(has_text=waiting.number)).to_have_count(1)
    assert page.console_errors == []
