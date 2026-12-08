"""Sections, specimen types and units: a supervisor keeps each through the form dialog, a role that
only reads sees no controls to change them, and the lists filter. Run at a desktop and a phone
width in both themes (the `view` fixture)."""

import re

import pytest
from conftest import View
from helpers import field, grid_search, pick, sign_in
from playwright.sync_api import Page, expect
from test_phone_layout import open_filter_sheet

pytestmark = pytest.mark.django_db(transaction=True)

CONTROLS = (
    "New section",
    "Edit section",
    "New specimen type",
    "Edit specimen type",
    "New unit",
    "Edit unit",
)
SYMBOL = "×10⁹/L"


def open_catalog(page: Page, view: View, item: str) -> None:
    """Open an item of Reference data from the sidebar (a drawer behind the Menu button on a
    phone)."""
    if view.phone:
        page.get_by_role("navigation", name="Quick actions").get_by_role(
            "button", name="Menu"
        ).click()
    nav = page.locator("#vr-nav")
    if view.phone:
        # Bootstrap marks the drawer "showing" while it slides in: tap a link once it has settled.
        expect(nav).to_have_class(re.compile(r"\bshow\b"))
        expect(nav).not_to_have_class(re.compile(r"\bshowing\b"))
    expect(nav.get_by_text("Reference data", exact=True)).to_be_visible()
    nav.get_by_role("link", name=item, exact=True).click()
    expect(page.get_by_role("heading", level=1, name=item)).to_be_visible()


def submit(page: Page, name: str):
    """Save the open form dialog and wait for it to close."""
    dialog = page.locator("#vr-form-dialog")
    dialog.get_by_role("button", name=name, exact=True).click()
    expect(dialog).to_be_hidden()


def no_sideways_scroll(page: Page, view: View) -> None:
    assert page.evaluate("document.documentElement.scrollWidth") <= view.viewport["width"]


def test_supervisor_keeps_a_section(page: Page, demo, view: View):
    from accounts.models import User
    from catalog.models import Section

    lead = User.objects.get(username="demo_supervisor")
    sign_in(page, "demo_supervisor", demo.password)
    open_catalog(page, view, "Sections")

    page.get_by_role("link", name="New section").first.click()
    dialog = page.locator("#vr-form-dialog")
    expect(dialog).to_be_visible()
    field(dialog, "Name").fill("E2E Cytology")
    field(dialog, "Code").fill("e2e-cyto")
    pick(field(dialog, "Lead supervisor"), label=lead.get_full_name() or lead.username)
    submit(page, "Create section")
    expect(page.get_by_role("heading", level=1, name="E2E Cytology")).to_be_visible()
    expect(page.get_by_text("E2E Cytology added.")).to_be_visible()
    facts = page.get_by_role("region", name="Section")
    expect(facts.get_by_text("E2E-CYTO", exact=True)).to_be_visible()
    expect(facts).to_contain_text(lead.get_full_name() or lead.username)
    section = Section.objects.get(name="E2E Cytology")
    assert section.code == "E2E-CYTO"
    assert section.lead == lead

    page.get_by_role("link", name="Edit section").click()
    expect(dialog).to_be_visible()
    expect(field(dialog, "Name")).to_have_value("E2E Cytology")
    field(dialog, "Name").fill("E2E Cytology and hematology")
    field(dialog, "Reason for change").fill("Hematology joined the section")
    submit(page, "Save changes")
    expect(page.get_by_role("heading", level=1, name="E2E Cytology and hematology")).to_be_visible()

    page.get_by_role("link", name="Edit section").click()
    expect(dialog).to_be_visible()
    field(dialog, "Active").uncheck()
    field(dialog, "Reason for change").fill("Merged into another section")
    submit(page, "Save changes")
    expect(page.get_by_text(re.compile("^This section is retired"))).to_be_visible()
    assert not Section.objects.get(pk=section.pk).is_active

    history = page.get_by_role("region", name=re.compile("History"))
    expect(history).to_contain_text("Hematology joined the section")
    expect(history).to_contain_text("Merged into another section")
    expect(history).to_contain_text("E2E Cytology")
    expect(history).to_contain_text("E2E Cytology and hematology")
    no_sideways_scroll(page, view)


def test_supervisor_keeps_a_specimen_type(page: Page, demo, view: View):
    from catalog.models import SpecimenType

    sign_in(page, "demo_supervisor", demo.password)
    open_catalog(page, view, "Specimen types")

    page.get_by_role("link", name="New specimen type").first.click()
    dialog = page.locator("#vr-form-dialog")
    expect(dialog).to_be_visible()
    field(dialog, "Name").fill("E2E Aspirate")
    field(dialog, "Code").fill("e2e-asp")
    field(dialog, "Container or tube").fill("E2E syringe")
    pick(field(dialog, "Coolant"), label="Dry ice")
    field(dialog, "Can be divided").check()
    submit(page, "Create specimen type")
    expect(page.get_by_role("heading", level=1, name="E2E Aspirate")).to_be_visible()
    expect(page.get_by_text("E2E Aspirate added.")).to_be_visible()
    facts = page.get_by_role("region", name="Specimen type")
    expect(facts).to_contain_text("E2E syringe")
    expect(facts).to_contain_text("Dry ice")
    expect(facts).to_contain_text("Yes")
    stored = SpecimenType.objects.get(name="E2E Aspirate")
    assert (stored.code, stored.coolant, stored.divisible) == ("E2E-ASP", "dry_ice", True)

    page.get_by_role("link", name="Edit specimen type").click()
    expect(dialog).to_be_visible()
    expect(field(dialog, "Container or tube")).to_have_value("E2E syringe")
    field(dialog, "Container or tube").fill("E2E vial")
    field(dialog, "Reason for change").fill("The laboratory moved to vials")
    submit(page, "Save changes")
    expect(page.get_by_role("region", name="Specimen type")).to_contain_text("E2E vial")
    assert SpecimenType.objects.get(pk=stored.pk).container == "E2E vial"

    history = page.get_by_role("region", name=re.compile("History"))
    expect(history).to_contain_text("The laboratory moved to vials")
    expect(history).to_contain_text("Container or tube")
    expect(history).to_contain_text("E2E syringe")
    expect(history).to_contain_text("E2E vial")
    no_sideways_scroll(page, view)


def test_supervisor_keeps_a_unit(page: Page, demo, view: View):
    from catalog.models import Unit

    sign_in(page, "demo_supervisor", demo.password)
    open_catalog(page, view, "Units")
    dialog = page.locator("#vr-form-dialog")

    # A UCUM code with a space is refused where it is typed, and what was typed is kept.
    page.get_by_role("link", name="New unit").first.click()
    expect(dialog).to_be_visible()
    field(dialog, "Symbol").fill(SYMBOL)
    field(dialog, "Code").fill("g-l9")
    field(dialog, "UCUM code").fill("10 9/L")
    field(dialog, "Description").fill("E2E billions per litre")
    dialog.get_by_role("button", name="Create unit", exact=True).click()
    expect(
        dialog.get_by_text("A UCUM code uses only ASCII letters, digits and signs")
    ).to_be_visible()
    expect(dialog).to_be_visible()
    expect(field(dialog, "Symbol")).to_have_value(SYMBOL)
    expect(field(dialog, "Code")).to_have_value(re.compile("^g-l9$", re.IGNORECASE))
    expect(field(dialog, "UCUM code")).to_have_value("10 9/L")
    expect(field(dialog, "Description")).to_have_value("E2E billions per litre")
    assert not Unit.objects.filter(symbol=SYMBOL).exists()

    field(dialog, "UCUM code").fill("10*9/L")
    submit(page, "Create unit")
    expect(page.get_by_role("heading", level=1, name=SYMBOL)).to_be_visible()
    expect(page.get_by_text(f"{SYMBOL} added.")).to_be_visible()
    facts = page.get_by_role("region", name="Unit")
    expect(facts.get_by_text(SYMBOL, exact=True)).to_be_visible()
    expect(facts.get_by_text("10*9/L", exact=True)).to_be_visible()
    expect(facts.get_by_text("G-L9", exact=True)).to_be_visible()
    stored = Unit.objects.get(symbol=SYMBOL)
    assert (stored.code, stored.ucum_code) == ("G-L9", "10*9/L")

    # Another unit with the same code is refused.
    page.goto("/units/")
    page.get_by_role("link", name="New unit").first.click()
    expect(dialog).to_be_visible()
    field(dialog, "Symbol").fill("E2E-other")
    field(dialog, "Code").fill("g-l9")
    dialog.get_by_role("button", name="Create unit", exact=True).click()
    expect(dialog.get_by_text("Another unit already uses this code.")).to_be_visible()
    assert not Unit.objects.filter(symbol="E2E-other").exists()
    no_sideways_scroll(page, view)


def test_a_role_that_only_reads_sees_no_controls_to_change(page: Page, demo, view: View):
    sign_in(page, "demo_technologist", demo.password)
    for item in ("Sections", "Specimen types", "Units"):
        if item != "Sections":
            page.goto("/")
        open_catalog(page, view, item)
        expect(page.locator("table.vr-table tbody tr").first).to_be_visible()
        for label in CONTROLS:
            expect(page.get_by_role("link", name=label)).to_have_count(0)
        page.locator("table.vr-table tbody").get_by_role("link").first.click()
        expect(page.locator(".vr-id").first).to_be_visible()
        expect(page.get_by_role("region", name=re.compile("History"))).to_be_visible()
        for label in CONTROLS:
            expect(page.get_by_role("link", name=label)).to_have_count(0)
    for path in ("/sections/new/", "/specimen-types/new/", "/units/new/"):
        assert page.goto(path).status == 403


def test_filters_on_specimen_types_and_units(page: Page, demo, view: View):
    sign_in(page, "demo_technologist", demo.password)
    open_catalog(page, view, "Specimen types")
    rows = page.locator("table.vr-table tbody tr")

    scope = open_filter_sheet(page) if view.phone else page
    pick(field(scope, "Coolant"), label="Dry ice")
    scope.get_by_role("button", name="Apply").click()
    expect(page).to_have_url(re.compile(r"coolant=dry_ice"))
    expect(rows).to_have_count(1)
    expect(rows.first).to_contain_text("Plasma, citrate")
    expect(page.get_by_text("Swab, dry")).to_have_count(0)

    page.goto("/specimen-types/")
    scope = open_filter_sheet(page) if view.phone else page
    pick(field(scope, "Status"), label="Retired")
    scope.get_by_role("button", name="Apply").click()
    expect(page).to_have_url(re.compile(r"active=no"))
    expect(rows).to_have_count(1)
    expect(rows.first).to_contain_text("Swab, dry")
    expect(rows.first).to_contain_text("Retired")

    page.goto("/")
    open_catalog(page, view, "Units")
    scope = open_filter_sheet(page) if view.phone else page
    grid_search(scope, re.compile("^Filter")).fill("⁶")
    scope.get_by_role("button", name="Apply").click()
    expect(page).to_have_url(re.compile(r"q="))
    expect(rows).to_have_count(1)
    expect(rows.first).to_contain_text("×10⁶/µL")
