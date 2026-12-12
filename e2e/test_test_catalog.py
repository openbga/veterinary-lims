"""Tests and choice lists: a supervisor keeps a test with its components and sees each change keep
a revision, and a choice list with its values, all through the form dialog; a role that only reads
sees no controls to change them; the Tests list filters by species and section and finds a test by
its component. Run at a desktop and a phone width in both themes (the `view` fixture)."""

import re

import pytest
from conftest import View
from helpers import field, grid_search, native_select, pick, sign_in
from playwright.sync_api import Page, expect
from test_catalog import no_sideways_scroll, open_catalog, submit
from test_phone_layout import open_filter_sheet

pytestmark = pytest.mark.django_db(transaction=True)

CONTROLS = (
    "New test",
    "Edit test",
    "Add component",
    "New choice list",
    "Edit choice list",
    "Add value",
)
FORMS = ("/tests/new/", "/choice-lists/new/")


def revision_in_force(page: Page) -> int:
    """The number the page header says is in force."""
    label = page.get_by_text(re.compile(r"^Revision \d+ in force$")).first
    expect(label).to_be_visible()
    return int(re.search(r"\d+", label.text_content()).group())


def add_component(page: Page, **values):
    """Open the Add component dialog, fill it and save; the test page comes back."""
    dialog = page.locator("#vr-form-dialog")
    page.get_by_role("link", name="Add component").click()
    expect(dialog).to_be_visible()
    field(dialog, "Name").fill(values["name"])
    field(dialog, "Code").fill(values["code"])
    pick(field(dialog, "Result kind"), label=values["kind"])
    if "unit" in values:
        pick(field(dialog, "Unit"), label=values["unit"])
        field(dialog, "Decimal places").fill(values["decimals"])
    if "choice_list" in values:
        pick(field(dialog, "Choice list"), label=values["choice_list"])
    submit(page, "Add component")
    expect(
        page.get_by_text("Component saved. The test's next revision is in force.")
    ).to_be_visible()


def test_supervisor_keeps_a_test_and_its_revisions(page: Page, demo, view: View):
    from catalog.models import Test

    sign_in(page, "demo_supervisor", demo.password)
    open_catalog(page, view, "Tests")
    dialog = page.locator("#vr-form-dialog")

    # A test needs a name, a section and a specimen type; the dialog says what is missing.
    page.get_by_role("link", name="New test").first.click()
    expect(dialog).to_be_visible()
    field(dialog, "Name").fill("E2E Renal panel")
    field(dialog, "Code").fill("e2e-renal")
    dialog.get_by_role("button", name="Create test", exact=True).click()
    expect(dialog).to_be_visible()
    expect(
        dialog.get_by_text("Choose at least one specimen type the test accepts.")
    ).to_be_visible()
    expect(field(dialog, "Name")).to_have_value("E2E Renal panel")
    assert not Test.objects.filter(name="E2E Renal panel").exists()

    pick(field(dialog, "Section"), label="Clinical pathology")
    dialog.get_by_label("Serum", exact=True).check()
    dialog.get_by_label("Urine", exact=True).check()
    dialog.get_by_label("Dog", exact=True).check()
    field(dialog, "Note for submitters").fill("Synthetic note: keep the tubes cold.")
    submit(page, "Create test")
    expect(page.get_by_role("heading", level=1, name="E2E Renal panel")).to_be_visible()
    expect(
        page.get_by_text("E2E Renal panel added. Add the components it reports.")
    ).to_be_visible()
    facts = page.get_by_role("region", name="Test", exact=True)
    expect(facts).to_contain_text("E2E-RENAL")
    expect(facts).to_contain_text("Clinical pathology")
    expect(facts).to_contain_text("Dog")
    expect(facts).to_contain_text("Serum, Urine")
    stored = Test.objects.get(name="E2E Renal panel")
    assert stored.code == "E2E-RENAL"
    assert list(stored.species.values_list("code", flat=True)) == ["DOG"]
    assert stored.specimen_types.count() == 2
    expect(page.get_by_text("No components yet")).to_be_visible()
    first = revision_in_force(page)

    # A numeric, a choice and a text component: each saved one puts a new revision in force.
    add_component(
        page, name="E2E Creatinine", code="e2e-crea", kind="Numeric", unit="mg/dL", decimals="1"
    )
    components = page.get_by_role("region", name=re.compile("^Components"))
    expect(components.get_by_role("link", name="E2E Creatinine")).to_be_visible()
    expect(components).to_contain_text("mg/dL")
    after_numeric = revision_in_force(page)
    assert after_numeric > first

    add_component(
        page,
        name="E2E Protein dipstick",
        code="e2e-prot",
        kind="Choice from a list",
        choice_list="Dipstick grade",
    )
    expect(components.get_by_role("link", name="Dipstick grade")).to_be_visible()
    after_choice = revision_in_force(page)
    assert after_choice > after_numeric

    add_component(page, name="E2E Sediment note", code="e2e-sed", kind="Text")
    expect(components.get_by_role("link", name="E2E Sediment note")).to_be_visible()
    after_text = revision_in_force(page)
    assert after_text > after_choice
    expect(components.locator("tbody tr")).to_have_count(3)
    stored.refresh_from_db()
    assert stored.current_revision.number == after_text
    numeric = stored.components.get(code="E2E-CREA")
    assert (numeric.kind, numeric.decimals, numeric.unit.symbol) == ("numeric", 1, "mg/dL")
    assert stored.components.get(code="E2E-PROT").choice_list.code == "DIPSTICK"

    # Renaming a component takes a reason and puts a new revision in force; the earlier one keeps
    # the old name.
    components.get_by_role("link", name="E2E Creatinine").click()
    expect(dialog).to_be_visible()
    expect(field(dialog, "Name")).to_have_value("E2E Creatinine")
    expect(native_select(field(dialog, "Result kind"))).to_be_disabled()
    field(dialog, "Name").fill("E2E Serum creatinine")
    dialog.get_by_role("button", name="Save changes", exact=True).click()
    expect(dialog).to_be_visible()  # the reason is required
    assert stored.components.get(code="E2E-CREA").name == "E2E Creatinine"
    field(dialog, "Reason for change").fill("Name the specimen in the component")
    submit(page, "Save changes")
    expect(components.get_by_role("link", name="E2E Serum creatinine")).to_be_visible()
    renamed = revision_in_force(page)
    assert renamed > after_text

    revisions = page.get_by_role("region", name=re.compile("^Revisions"))
    expect(revisions).to_contain_text("Name the specimen in the component")
    expect(revisions.get_by_text("In force", exact=True)).to_have_count(1)
    revisions.get_by_role("link", name=f"Revision {after_text}", exact=True).click()
    expect(page.get_by_role("heading", level=1, name=f"Revision {after_text}")).to_be_visible()
    expect(page.get_by_text("Earlier revision", exact=True).first).to_be_visible()
    shown = page.get_by_role("region", name="Components as they were")
    expect(shown).to_contain_text("E2E Creatinine")
    expect(shown).not_to_contain_text("E2E Serum creatinine")
    expect(shown).to_contain_text("Dipstick grade")
    no_sideways_scroll(page, view)
    page.get_by_role("navigation", name="Breadcrumb").get_by_role(
        "link", name="E2E Renal panel"
    ).click()
    history = page.get_by_role("region", name=re.compile("History"))
    expect(history).to_contain_text("Name the specimen in the component")

    # The test is retired with a reason: no component can be added to it.
    page.get_by_role("link", name="Edit test").click()
    expect(dialog).to_be_visible()
    field(dialog, "Active").uncheck()
    field(dialog, "Reason for change").fill("The panel is replaced by the chemistry profile")
    submit(page, "Save changes")
    expect(page.get_by_text("Retired", exact=True).first).to_be_visible()
    expect(page.get_by_role("link", name="Add component")).to_have_count(0)
    expect(page.get_by_text("Reactivate the test to add components.")).to_be_visible()
    assert not Test.objects.get(pk=stored.pk).is_active
    expect(history).to_contain_text("The panel is replaced by the chemistry profile")
    no_sideways_scroll(page, view)


def test_supervisor_keeps_a_choice_list(page: Page, demo, view: View):
    from catalog.models import ChoiceList

    sign_in(page, "demo_supervisor", demo.password)
    open_catalog(page, view, "Choice lists")
    dialog = page.locator("#vr-form-dialog")

    page.get_by_role("link", name="New choice list").first.click()
    expect(dialog).to_be_visible()
    field(dialog, "Name").fill("E2E Growth")
    field(dialog, "Code").fill("e2e-growth")
    submit(page, "Create choice list")
    expect(page.get_by_role("heading", level=1, name="E2E Growth")).to_be_visible()
    expect(page.get_by_text("E2E Growth added. Add its values.")).to_be_visible()
    expect(page.get_by_text("No values yet")).to_be_visible()
    stored = ChoiceList.objects.get(name="E2E Growth")
    assert stored.code == "E2E-GROWTH"

    values = page.get_by_role("region", name=re.compile("^Values"))
    for label, code, abnormal in (("No growth", "none", False), ("Growth", "growth", True)):
        page.get_by_role("link", name="Add value").click()
        expect(dialog).to_be_visible()
        field(dialog, "Label").fill(label)
        field(dialog, "Code").fill(code)
        if abnormal:
            field(dialog, "Abnormal finding").check()
        submit(page, "Add value")
        expect(page.get_by_text("Value saved.").first).to_be_visible()
        expect(values.get_by_role("link", name=label, exact=True)).to_be_visible()
    expect(values.locator("tbody tr")).to_have_count(2)
    assert stored.values.filter(abnormal=True).values_list("code", flat=True)[0] == "GROWTH"

    values.get_by_role("link", name="No growth", exact=True).click()
    expect(dialog).to_be_visible()
    expect(field(dialog, "Code")).to_be_disabled()
    field(dialog, "Active").uncheck()
    field(dialog, "Reason for change").fill("Reported as a comment instead")
    submit(page, "Save changes")
    row = values.locator("tbody tr").filter(has_text="No growth")
    expect(row).to_contain_text("Retired")
    expect(
        values.locator("tbody tr").filter(has_text="Growth").filter(has_text="Active")
    ).to_have_count(1)
    assert stored.values.get(code="NONE").is_active is False
    expect(page.get_by_text("1 active value", exact=False).first).to_be_visible()
    history = page.get_by_role("region", name=re.compile("History"))
    expect(history).to_contain_text("Reported as a comment instead")
    no_sideways_scroll(page, view)


def test_a_role_that_only_reads_sees_no_controls_to_change(page: Page, demo, view: View):
    from catalog.models import ChoiceList, Test

    sign_in(page, "demo_technologist", demo.password)
    open_catalog(page, view, "Tests")
    expect(page.locator("table.vr-table tbody tr").first).to_be_visible()
    for label in CONTROLS:
        expect(page.get_by_role("link", name=label)).to_have_count(0)
    page.locator("table.vr-table tbody").get_by_role("link", name="Chemistry profile").click()
    expect(page.get_by_role("heading", level=1, name="Chemistry profile")).to_be_visible()
    components = page.get_by_role("region", name=re.compile("^Components"))
    expect(components.get_by_text("Glucose", exact=True)).to_be_visible()
    # Links by role, as the original check: the one read link to this test's reference intervals
    # (a later item) shows for every role and is exempted by its address alone; any other link
    # here, whatever element draws it, is a control the role must not see.
    read_link = f"/intervals/?test={Test.objects.get(code='CHEM').pk}"
    others = components.get_by_role("link").and_(page.locator(f':not([href="{read_link}"])'))
    expect(others).to_have_count(0)
    expect(page.get_by_role("region", name=re.compile("^Revisions"))).to_be_visible()
    for label in CONTROLS:
        expect(page.get_by_role("link", name=label)).to_have_count(0)
    no_sideways_scroll(page, view)

    page.goto("/")
    open_catalog(page, view, "Choice lists")
    expect(page.locator("table.vr-table tbody tr").first).to_be_visible()
    page.locator("table.vr-table tbody").get_by_role("link", name="PCR detection").click()
    expect(page.get_by_role("heading", level=1, name="PCR detection")).to_be_visible()
    values = page.get_by_role("region", name=re.compile("^Values"))
    expect(values.get_by_text("Not detected", exact=True)).to_be_visible()
    for label in CONTROLS:
        expect(page.get_by_role("link", name=label)).to_have_count(0)
    expect(values.get_by_role("link")).to_have_count(0)

    cbc = Test.objects.get(code="CBC")
    paths = [
        *FORMS,
        f"/tests/{cbc.pk}/edit/",
        f"/tests/{cbc.pk}/components/new/",
        f"/choice-lists/{ChoiceList.objects.get(code='PCR').pk}/edit/",
        f"/choice-lists/{ChoiceList.objects.get(code='PCR').pk}/values/new/",
    ]
    for path in paths:
        assert page.goto(path).status == 403, path


def test_the_tests_list_filters_by_species_section_and_component(page: Page, demo, view: View):
    sign_in(page, "demo_technologist", demo.password)
    open_catalog(page, view, "Tests")
    rows = page.locator("table.vr-table tbody tr")
    expect(rows.filter(has_text="Heartworm antigen")).to_have_count(1)

    # A test offered for every species is listed under each one; a dog-only test is not.
    scope = open_filter_sheet(page) if view.phone else page
    pick(field(scope, "Species"), label="Cat")
    scope.get_by_role("button", name="Apply").click()
    expect(page).to_have_url(re.compile(r"species="))
    expect(rows.filter(has_text="Chemistry profile")).to_have_count(1)
    expect(rows.filter(has_text="Urinalysis")).to_have_count(1)
    expect(rows.filter(has_text="Heartworm antigen")).to_have_count(0)
    expect(rows.filter(has_text="Demonstration titre")).to_have_count(0)
    expect(rows.filter(has_text="Bovine viral diarrhea virus PCR")).to_have_count(0)

    page.goto("/tests/")
    scope = open_filter_sheet(page) if view.phone else page
    pick(field(scope, "Section"), label="Serology")
    scope.get_by_role("button", name="Apply").click()
    expect(page).to_have_url(re.compile(r"section="))
    expect(rows).to_have_count(2)
    for name in ("Heartworm antigen", "Demonstration titre"):
        row = rows.filter(has_text=name)
        expect(row).to_have_count(1)
        expect(row).to_contain_text("Dog")

    page.goto("/tests/")
    scope = open_filter_sheet(page) if view.phone else page
    grid_search(scope, re.compile("^Filter")).fill("Glucose")
    scope.get_by_role("button", name="Apply").click()
    expect(page).to_have_url(re.compile(r"q=Glucose"))
    expect(rows.filter(has_text="Chemistry profile")).to_have_count(1)
    expect(rows.filter(has_text="Urinalysis")).to_have_count(1)
    expect(rows.filter(has_text="Complete blood count")).to_have_count(0)
    expect(rows.filter(has_text="Heartworm antigen")).to_have_count(0)
    no_sideways_scroll(page, view)
