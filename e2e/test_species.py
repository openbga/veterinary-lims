"""Species pages: a supervisor keeps species and their breeds through the form dialog, a role that
only reads sees no controls to change them, and the list finds species by breed and by status.
Run at a desktop and a phone width in both themes (the `view` fixture)."""

import re

import pytest
from conftest import View
from helpers import field, grid_search, pick, sign_in
from playwright.sync_api import Page, expect
from test_phone_layout import open_filter_sheet

pytestmark = pytest.mark.django_db(transaction=True)

CONTROLS = ("New species", "Edit species", "Add breed")


def open_species(page: Page, view: View) -> None:
    """Open Species from the sidebar (a drawer behind the Menu button on a phone)."""
    if view.phone:
        page.get_by_role("navigation", name="Quick actions").get_by_role(
            "button", name="Menu"
        ).click()
    nav = page.locator("#vr-nav")
    expect(nav.get_by_text("Reference data", exact=True)).to_be_visible()
    nav.get_by_role("link", name="Species", exact=True).click()
    expect(page.get_by_role("heading", level=1, name="Species")).to_be_visible()


def submit(page: Page, name: str):
    """Save the open form dialog and wait for it to close."""
    dialog = page.locator("#vr-form-dialog")
    dialog.get_by_role("button", name=name, exact=True).click()
    expect(dialog).to_be_hidden()


def test_supervisor_keeps_a_species_and_its_breeds(page: Page, demo, view: View):
    from animals.models import Breed, Species

    sign_in(page, "demo_supervisor", demo.password)
    open_species(page, view)

    page.get_by_role("link", name="New species").first.click()
    dialog = page.locator("#vr-form-dialog")
    expect(dialog).to_be_visible()
    field(dialog, "Common name").fill("Bison")
    field(dialog, "Code").fill("bison")
    pick(field(dialog, "Taxonomic group"), label="Bovine")
    submit(page, "Create species")
    expect(page.get_by_role("heading", level=1, name="Bison")).to_be_visible()
    expect(page.get_by_text("Bison added.")).to_be_visible()
    expect(
        page.get_by_role("region", name="Species").get_by_text("BISON", exact=True)
    ).to_be_visible()
    assert Species.objects.get(common_name="Bison").code == "BISON"

    # A breed: added, given a code, then retired.
    page.get_by_role("link", name="Add breed").click()
    field(dialog, "Breed name").fill("Plains bison")
    submit(page, "Add breed")
    expect(page.get_by_text("Breed saved.")).to_be_visible()
    breeds = page.get_by_role("region", name=re.compile("^Breeds"))
    breeds.get_by_role("link", name="Plains bison").click()
    expect(dialog).to_be_visible()
    field(dialog, "Code").fill("plains")
    field(dialog, "Reason for change").fill("Give the breed its code")
    submit(page, "Save changes")
    expect(breeds.get_by_text("PLAINS", exact=True)).to_be_visible()
    breeds.get_by_role("link", name="Plains bison").click()
    expect(field(dialog, "Code")).to_be_disabled()
    field(dialog, "Active").uncheck()
    field(dialog, "Reason for change").fill("No longer submitted")
    submit(page, "Save changes")
    expect(breeds.get_by_text("Retired", exact=True)).to_be_visible()
    assert not Breed.objects.get(name="Plains bison").is_active

    # The species: renamed, then retired.
    page.get_by_role("link", name="Edit species").click()
    expect(dialog).to_be_visible()
    field(dialog, "Scientific name").fill("Bison bison")
    field(dialog, "Reason for change").fill("Record the scientific name")
    submit(page, "Save changes")
    expect(page.get_by_text("Bison bison", exact=True).first).to_be_visible()
    page.get_by_role("link", name="Edit species").click()
    field(dialog, "Active").uncheck()
    field(dialog, "Reason for change").fill("Herd dispersed")
    submit(page, "Save changes")
    expect(page.get_by_text(re.compile("^This species is retired"))).to_be_visible()
    expect(page.get_by_role("link", name="Add breed")).to_have_count(0)
    expect(page.get_by_text("Reactivate the species to add breeds.")).to_be_visible()

    # History shows the species' changes and its breed's, each with its reason.
    history = page.get_by_role("region", name=re.compile("History"))
    expect(history).to_contain_text("Record the scientific name")
    expect(history).to_contain_text("Herd dispersed")
    expect(history).to_contain_text("Breed changed: Plains bison")
    expect(history).to_contain_text("Give the breed its code")
    expect(history).to_contain_text("No longer submitted")
    assert page.evaluate("document.documentElement.scrollWidth") <= view.viewport["width"]


def test_a_role_that_only_reads_sees_no_controls_to_change(page: Page, demo, view: View):
    sign_in(page, "demo_technologist", demo.password)
    open_species(page, view)
    expect(page.locator("table.vr-table tbody tr").first).to_be_visible()
    for label in CONTROLS:
        expect(page.get_by_role("link", name=label)).to_have_count(0)
    page.locator("table.vr-table tbody").get_by_role("link").first.click()
    expect(page.locator(".vr-id").first).to_be_visible()
    for label in CONTROLS:
        expect(page.get_by_role("link", name=label)).to_have_count(0)
    breeds = page.get_by_role("region", name=re.compile("^Breeds"))
    expect(breeds).to_be_visible()
    expect(breeds.get_by_role("link")).to_have_count(0)
    assert page.goto("/species/new/").status == 403


def test_search_by_breed_and_the_retired_filter(page: Page, demo, view: View):
    from accounts.models import User
    from animals.models import Species
    from animals.services import add_breed, create_species, update_species

    actor = User.objects.get(username="demo_supervisor")
    kept = create_species(
        actor=actor, code="E2EIBEX", common_name="Synthetic ibex", group="caprine"
    )
    old = create_species(actor=actor, code="E2EYAK", common_name="Synthetic yak", group="bovine")
    add_breed(actor=actor, species_id=kept.pk, name="Alpine zebu-ibex", code="")
    update_species(
        actor=actor,
        species_id=old.pk,
        common_name="Synthetic yak",
        scientific_name="",
        group="bovine",
        neutered_sex_values=old.neutered_sex_values,
        is_active=False,
        reason="Retired for the test",
        expected_revision=Species.objects.get(pk=old.pk).revision,
    )
    sign_in(page, "demo_technologist", demo.password)
    open_species(page, view)
    scope = open_filter_sheet(page) if view.phone else page
    grid_search(scope, re.compile("^Filter")).fill("zebu-ibex")
    scope.get_by_role("button", name="Apply").click()
    expect(page).to_have_url(re.compile(r"q=zebu-ibex"))
    rows = page.locator("table.vr-table tbody tr")
    expect(rows).to_have_count(1)
    expect(rows.first).to_contain_text("Synthetic ibex")

    page.goto("/species/")
    scope = open_filter_sheet(page) if view.phone else page
    pick(field(scope, "Status"), label="Retired")
    scope.get_by_role("button", name="Apply").click()
    expect(page).to_have_url(re.compile(r"active=no"))
    expect(rows).to_have_count(1)
    expect(rows.first).to_contain_text("Synthetic yak")
    expect(rows.first).to_contain_text("Retired")


def test_a_species_page_says_which_tests_have_intervals(page: Page, demo, view: View):
    sign_in(page, "demo_technologist", demo.password)
    open_species(page, view)
    page.locator("table.vr-table tbody").get_by_role("link", name="Dog", exact=True).click()
    expect(page.get_by_role("heading", level=1, name="Dog")).to_be_visible()
    panel = page.get_by_role("region", name=re.compile("^Tests for Dog"))
    expect(panel).to_be_visible()
    # Between the species' facts and its breeds.
    titles = page.locator("main h2").all_inner_texts()
    assert titles.index("Species") < titles.index("Tests for Dog") < titles.index("Breeds"), titles
    rows = panel.locator("tbody tr")
    cbc = rows.filter(has_text="Complete blood count")
    expect(cbc).to_contain_text("6 of 6 lines")  # HCT's age and breed bands beside a general one
    expect(cbc.locator('[data-tone="success"]')).to_have_count(1)
    chemistry = rows.filter(has_text="Chemistry profile")
    expect(chemistry).to_contain_text("7 of 8 lines")  # ALP has age bands only
    expect(chemistry).to_contain_text("1 line for some animals only")
    expect(chemistry.locator('[data-tone="warning"]')).to_have_count(1)
    bile = rows.filter(has_text="Bile acids, before and after a meal")  # for every species
    expect(bile).to_contain_text("0 of 2 lines")
    expect(bile.locator('[data-tone="warning"]')).to_have_count(1)  # amber: red is for critical
    expect(rows.filter(has_text="Bovine viral diarrhea virus PCR")).to_have_count(0)
    # The demonstration intervals bring the test page's notice.
    expect(panel.get_by_text(re.compile("^Demonstration values: invented"))).to_be_visible()
    # Up to ten tests not offered are named inline; beyond, behind a disclosure.
    disclosure = panel.locator("details.vr-disclosure")
    if disclosure.count():
        summary = disclosure.locator("summary")
        expect(summary).to_have_text(re.compile(r"^\d+ tests not offered for Dog$"))
        if view.phone:  # it opens from the keyboard
            summary.focus()
            page.keyboard.press("Enter")
            expect(disclosure).to_have_attribute("open", "")
    else:
        expect(panel).to_contain_text("Not offered for Dog:")
    expect(panel).to_contain_text("Bovine viral diarrhea virus PCR")
    assert page.evaluate("document.documentElement.scrollWidth") <= view.viewport["width"]

    rows.get_by_role("link", name="Complete blood count").click()
    expect(page.get_by_role("heading", level=1, name="Complete blood count")).to_be_visible()
    expect(
        page.get_by_role("region", name=re.compile("^Reference intervals by species"))
    ).to_be_visible()
    assert page.console_errors == []
