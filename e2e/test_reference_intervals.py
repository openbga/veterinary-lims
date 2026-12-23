"""Reference intervals: a supervisor browses, adds and ends them through the form dialog, asks which
interval applies to an animal, and a role that only reads sees no controls to change them. Run at a
desktop and a phone width in both themes (the `view` fixture). The demonstration's intervals are
invented values; every page that shows one says so."""

import re
from datetime import timedelta

import pytest
from conftest import View
from helpers import field, grid_search, native_select, pick, sign_in
from playwright.sync_api import Page, expect
from test_catalog import no_sideways_scroll, open_catalog, submit
from test_phone_layout import open_filter_sheet

pytestmark = pytest.mark.django_db(transaction=True)

DEMO = "Demonstration values"
CONTROLS = ("New interval", "Edit interval")
WBC = "White blood cells (×10³/µL)"
REFUSAL = "Another interval already applies"


def search_list(page: Page, view: View, text: str) -> None:
    """Narrow the list with its own search box (inside the filter sheet on a phone)."""
    scope = open_filter_sheet(page) if view.phone else page
    grid_search(scope, re.compile("^Filter")).fill(text)
    scope.get_by_role("button", name="Apply").click()
    expect(page).to_have_url(re.compile(r"q="))


def open_intervals(page: Page, view: View) -> None:
    open_catalog(page, view, "Reference intervals")
    expect(page).to_have_url(re.compile(r"/intervals/$"))


def test_supervisor_opens_an_interval_from_the_list(page: Page, demo, view: View):
    sign_in(page, "demo_supervisor", demo.password)
    open_intervals(page, view)

    rows = page.locator("table.vr-table tbody tr")
    expect(rows.first).to_be_visible()
    expect(rows.first).to_contain_text(DEMO)
    for control in ("Which interval applies", "New interval"):
        expect(page.get_by_role("link", name=control).first).to_be_visible()
    no_sideways_scroll(page, view)

    # One breed's interval is found by the breed's name, and its page says what it is.
    search_list(page, view, "German Shepherd")
    expect(rows).to_have_count(1)
    expect(rows.first).to_contain_text("Hematocrit")
    expect(rows.first).to_contain_text("41.0 to 59.0 %")
    expect(rows.first).to_contain_text(DEMO)
    rows.first.get_by_role("link", name="Hematocrit").click()

    title = "Hematocrit · Dog · German Shepherd Dog"
    expect(page.get_by_role("heading", level=1, name=title)).to_be_visible()
    expect(page).to_have_title(re.compile(f"^{title} · Reference intervals"))
    notice = page.get_by_text(re.compile("^Demonstration values: invented"))
    expect(notice).to_be_visible()
    expect(notice).to_contain_text("must not be used to interpret results")
    facts = page.get_by_role("region", name="Interval", exact=True)
    expect(facts).to_contain_text("Hematocrit")
    expect(facts).to_contain_text("Complete blood count")
    expect(facts).to_contain_text("Dog")
    expect(facts).to_contain_text("German Shepherd Dog")
    expect(facts).to_contain_text("Every sex")
    expect(facts).to_contain_text("41.0")
    expect(facts).to_contain_text("59.0")
    expect(facts).to_contain_text("Demonstration values, invented")
    expect(facts).to_contain_text("No end given")
    for group in ("Applies to", "Limits and unit", "Dates", "Where the limits come from"):
        expect(facts.get_by_role("heading", level=3, name=group, exact=True)).to_be_visible()
    expect(page.get_by_role("link", name="Edit interval")).to_be_visible()

    # The dog's other hematocrit bands sit beside it, this one marked in words.
    bands = page.get_by_role("region", name="Hematocrit intervals for Dog")
    rows = bands.locator("tbody tr")
    expect(rows).to_have_count(3)
    expect(rows.filter(has_text="This interval")).to_contain_text("German Shepherd Dog")
    expect(bands).to_contain_text("the most specific applies")
    expect(bands).to_contain_text(DEMO)
    young = rows.filter(has_text="Under 6 months")
    expect(young).to_contain_text("In use")
    expect(young).to_contain_text("30.0 to 48.0 %")
    history = page.get_by_role("region", name=re.compile("History"))
    expect(history).to_contain_text("Interval added")
    expect(history).to_contain_text("Demonstration seed")
    no_sideways_scroll(page, view)

    # Another band opens its own page, named for its animals.
    young.get_by_role("link", name="Dog · Under 6 months").click()
    expect(
        page.get_by_role("heading", level=1, name="Hematocrit · Dog · Under 6 months")
    ).to_be_visible()
    crumbs = page.get_by_role("navigation", name=re.compile("Breadcrumb", re.I))
    expect(crumbs).to_contain_text("Hematocrit · Dog · Under 6 months")
    # Its breadcrumb still returns to the list as it was searched.
    expect(crumbs.get_by_role("link", name="Reference intervals")).to_have_attribute(
        "href", re.compile(r"q=German")
    )
    assert page.console_errors == []


def test_supervisor_adds_an_interval_and_an_equal_one_is_refused(page: Page, demo, view: View):
    from catalog.interval_models import ReferenceInterval

    sign_in(page, "demo_supervisor", demo.password)
    open_intervals(page, view)
    dialog = page.locator("#vr-form-dialog")

    def fill_form(low: str) -> None:
        pick(field(dialog, "Component"), label=WBC)
        pick(field(dialog, "Species"), label="Dog")
        pick(field(dialog, "Sex"), label="Spayed female")
        field(dialog, "Low limit").fill(low)
        field(dialog, "High limit").fill("15.00")
        field(dialog, "Source").fill("E2E synthetic source")

    page.get_by_role("link", name="New interval").first.click()
    expect(dialog).to_be_visible()
    expect(dialog.get_by_role("heading", name="New reference interval")).to_be_visible()
    fill_form("5.00")
    submit(page, "Add interval")
    expect(
        page.get_by_role("heading", level=1, name="White blood cells · Dog · Spayed female")
    ).to_be_visible()
    expect(page.get_by_text("Reference interval added.")).to_be_visible()
    facts = page.get_by_role("region", name="Interval", exact=True)
    expect(facts).to_contain_text("Spayed female")
    expect(facts).to_contain_text("5.00")
    expect(facts).to_contain_text("15.00")
    expect(facts).to_contain_text("E2E synthetic source")
    expect(facts).to_contain_text("No end given")
    # Typed by staff, not seeded: no demonstration notice. The seeded band beside it is marked.
    expect(page.get_by_text(re.compile("^Demonstration values: invented"))).to_have_count(0)
    expect(facts).not_to_contain_text(DEMO)
    bands = page.get_by_role("region", name="White blood cells intervals for Dog")
    expect(bands.locator("tbody tr").filter(has_text="This interval")).not_to_contain_text(DEMO)
    expect(bands.locator("tbody tr").filter(has_text="5.50 to 16.50")).to_contain_text(DEMO)
    stored = ReferenceInterval.objects.get(source="E2E synthetic source")
    assert (stored.sex, str(stored.low), str(stored.high), stored.is_demo) == (
        "female_spayed",
        "5.00",
        "15.00",
        False,
    )
    expect(page.get_by_role("region", name=re.compile("History"))).to_contain_text("Interval added")

    # The same animals on the same days with the same specificity: refused, and the input stays.
    page.goto("/intervals/")
    page.get_by_role("link", name="New interval").first.click()
    expect(dialog).to_be_visible()
    fill_form("6.00")
    dialog.get_by_role("button", name="Add interval", exact=True).click()
    expect(dialog.get_by_text(re.compile(REFUSAL))).to_be_visible()
    expect(dialog).to_be_visible()
    expect(field(dialog, "Low limit")).to_have_value("6.00")
    expect(field(dialog, "High limit")).to_have_value("15.00")
    expect(field(dialog, "Source")).to_have_value("E2E synthetic source")
    expect(native_select(field(dialog, "Component"))).to_have_value(re.compile(r"\d+"))
    assert ReferenceInterval.objects.filter(source="E2E synthetic source").count() == 1

    # Narrowing it by age makes it a different interval, which is accepted.
    field(dialog, "Age from").fill("1")
    pick(field(dialog, "Unit").first, label="Years")
    submit(page, "Add interval")
    expect(page.get_by_text("Reference interval added.")).to_be_visible()
    assert ReferenceInterval.objects.filter(source="E2E synthetic source").count() == 2
    no_sideways_scroll(page, view)


def test_supervisor_gives_an_interval_an_end(page: Page, demo, view: View):
    from catalog.interval_models import ReferenceInterval
    from catalog.intervals import today

    interval = ReferenceInterval.objects.get(
        component__code="ALT", species__code="DOG", high__isnull=False, low__isnull=True
    )
    sign_in(page, "demo_supervisor", demo.password)
    open_intervals(page, view)
    search_list(page, view, "Alanine")
    row = page.locator("table.vr-table tbody tr").filter(has_text="Dog")
    expect(row).to_have_count(1)
    expect(row).to_contain_text("Up to 110")
    row.get_by_role("link").first.click()
    expect(page.get_by_role("heading", level=1, name=re.compile(r"· Dog$"))).to_be_visible()
    expect(
        page.get_by_role("region", name="Alanine aminotransferase intervals for Dog")
    ).to_be_visible()

    page.get_by_role("link", name="Edit interval").click()
    dialog = page.locator("#vr-form-dialog")
    expect(dialog).to_be_visible()
    expect(dialog.get_by_text(re.compile("^Demonstration values: invented"))).to_be_visible()
    expect(field(dialog, "Source")).to_have_value(interval.source)
    # What the interval applies to and its limits are shown, not editable.
    expect(dialog.get_by_label("Low limit")).to_have_count(0)
    expect(dialog.get_by_label("High limit")).to_have_count(0)

    end = today() + timedelta(days=14)
    field(dialog, "Ends on").fill(end.isoformat())
    field(dialog, "Reason for change").fill("Synthetic: the analyser is replaced")
    submit(page, "Save changes")
    expect(page.get_by_text("Changes recorded with their reason.")).to_be_visible()
    facts = page.get_by_role("region", name="Interval", exact=True)
    expect(facts).to_contain_text(end.isoformat())
    expect(facts).not_to_contain_text("No end given")
    stored = ReferenceInterval.objects.get(pk=interval.pk)
    assert stored.valid_to == end
    assert (stored.low, stored.high) == (interval.low, interval.high)

    history = page.get_by_role("region", name=re.compile("History"))
    expect(history).to_contain_text("End given")
    expect(history).to_contain_text("Synthetic: the analyser is replaced")
    expect(history).to_contain_text("Ends on")
    expect(history).to_contain_text(end.isoformat())
    expect(history).to_contain_text("Interval added")
    no_sideways_scroll(page, view)

    # An end today or later only: yesterday is refused and the typed reason stays.
    page.get_by_role("link", name="Edit interval").click()
    expect(dialog).to_be_visible()
    expect(field(dialog, "Ends on")).to_have_value(end.isoformat())
    field(dialog, "Ends on").fill((today() - timedelta(days=1)).isoformat())
    field(dialog, "Reason for change").fill("Synthetic: too early")
    dialog.get_by_role("button", name="Save changes", exact=True).click()
    expect(dialog).to_be_visible()
    expect(field(dialog, "Reason for change")).to_have_value("Synthetic: too early")
    assert ReferenceInterval.objects.get(pk=interval.pk).valid_to == end
    assert page.console_errors == []


def test_a_form_open_while_the_interval_changes_is_refused(page: Page, demo, view: View):
    from accounts.models import User
    from catalog.interval_models import ReferenceInterval
    from catalog.intervals import INTERVAL_CHANGED, update_interval

    interval = ReferenceInterval.objects.get(
        component__code="MCV", species__code="CAT", valid_to__isnull=True
    )
    sign_in(page, "demo_supervisor", demo.password)
    page.goto(f"/intervals/{interval.pk}/")
    page.get_by_role("link", name="Edit interval").click()
    dialog = page.locator("#vr-form-dialog")
    expect(dialog).to_be_visible()

    update_interval(
        actor=User.objects.get(username="demo_admin"),
        interval_id=interval.pk,
        expected_revision=interval.revision,
        reason="Synthetic: the source was corrected meanwhile",
        source="E2E synthetic corrected source",
    )
    field(dialog, "Source").fill("E2E synthetic stale source")
    field(dialog, "Reason for change").fill("Synthetic: stale form")
    dialog.get_by_role("button", name="Save changes", exact=True).click()
    expect(dialog.get_by_text(INTERVAL_CHANGED)).to_be_visible()
    assert ReferenceInterval.objects.get(pk=interval.pk).source == "E2E synthetic corrected source"


def test_preview_shows_which_interval_applies(page: Page, demo, view: View):
    sign_in(page, "demo_supervisor", demo.password)
    open_intervals(page, view)
    page.get_by_role("link", name="Which interval applies").click()
    expect(page.get_by_role("heading", level=1, name="Which interval applies")).to_be_visible()
    expect(page.get_by_role("heading", name="Intervals that apply")).to_have_count(0)

    pick(field(page, "Test"), label="Complete blood count")
    pick(field(page, "Species"), label="Dog")
    field(page, "Age").fill("3")
    pick(field(page, "Age unit"), label="Months")
    page.get_by_role("button", name="Show intervals").click()

    panel = page.get_by_role("region", name=re.compile("^Intervals that apply"))
    expect(panel).to_be_visible()
    hematocrit = panel.locator("tbody tr").filter(has_text="Hematocrit")
    expect(hematocrit).to_contain_text("30.0 to 48.0")
    expect(hematocrit).to_contain_text(DEMO)
    # The species-wide interval also matched; the narrower one is the one that applies.
    expect(hematocrit).to_contain_text("Dog")
    expect(panel.locator("tbody tr").filter(has_text="White blood cells")).to_contain_text(
        "5.50 to 16.50"
    )
    expect(page.get_by_text(re.compile("^Demonstration values: invented"))).to_be_visible()
    no_sideways_scroll(page, view)

    # A breed's own interval comes before the age range.
    pick(field(page, "Breed"), label="German Shepherd Dog")
    page.get_by_role("button", name="Show intervals").click()
    expect(page).to_have_url(re.compile(r"breed="))
    panel = page.get_by_role("region", name=re.compile("^Intervals that apply"))
    hematocrit = panel.locator("tbody tr").filter(has_text="Hematocrit")
    expect(hematocrit).to_contain_text("41.0 to 59.0")
    expect(hematocrit).to_contain_text("German Shepherd Dog")
    expect(hematocrit).to_contain_text(DEMO)
    expect(hematocrit).not_to_contain_text("30.0 to 48.0")
    # A link from the answer opens the interval's own page.
    hematocrit.get_by_role("link", name=re.compile("41.0 to 59.0")).click()
    expect(
        page.get_by_role("heading", level=1, name="Hematocrit · Dog · German Shepherd Dog")
    ).to_be_visible()
    expect(page.get_by_role("region", name="Interval", exact=True)).to_contain_text(
        "German Shepherd Dog"
    )
    assert page.console_errors == []


def test_preview_says_when_no_interval_applies(page: Page, demo, view: View):
    """A dog's alkaline phosphatase is kept for ages only: an unknown age matches none."""
    sign_in(page, "demo_supervisor", demo.password)
    page.goto("/intervals/preview/")
    pick(field(page, "Test"), label="Chemistry profile")
    pick(field(page, "Species"), label="Dog")
    page.get_by_role("button", name="Show intervals").click()
    panel = page.get_by_role("region", name=re.compile("^Intervals that apply"))
    expect(panel.locator("tbody tr").filter(has_text="Albumin")).to_contain_text("2.6 to 4.0")
    phosphatase = panel.locator("tbody tr").filter(has_text="Alkaline phosphatase")
    expect(phosphatase).to_contain_text("No interval applies")
    no_sideways_scroll(page, view)

    field(page, "Age").fill("3")
    pick(field(page, "Age unit"), label="Years")
    page.get_by_role("button", name="Show intervals").click()
    phosphatase = panel.locator("tbody tr").filter(has_text="Alkaline phosphatase")
    expect(phosphatase).to_contain_text("15 to 140")
    expect(phosphatase).not_to_contain_text("No interval applies")
    assert page.console_errors == []


def test_a_role_that_only_reads_sees_no_controls_to_change(page: Page, demo, view: View):
    from catalog.interval_models import ReferenceInterval

    pk = ReferenceInterval.objects.first().pk
    sign_in(page, "demo_technologist", demo.password)
    open_intervals(page, view)
    expect(page.locator("table.vr-table tbody tr").first).to_contain_text(DEMO)
    expect(page.get_by_role("link", name="Which interval applies")).to_be_visible()
    for label in CONTROLS:
        expect(page.get_by_role("link", name=label)).to_have_count(0)
    page.locator("table.vr-table tbody").get_by_role("link").first.click()
    expect(page.get_by_role("region", name="Interval", exact=True)).to_be_visible()
    expect(page.get_by_role("region", name=re.compile("History"))).to_be_visible()
    for label in CONTROLS:
        expect(page.get_by_role("link", name=label)).to_have_count(0)
    no_sideways_scroll(page, view)

    assert page.goto("/intervals/new/").status == 403
    assert page.goto(f"/intervals/{pk}/edit/").status == 403
    assert page.goto("/intervals/preview/").status == 200
    expect(page.get_by_role("heading", level=1, name="Which interval applies")).to_be_visible()


def test_each_interval_is_one_line_saying_who_it_is_for(page: Page, demo, view: View):
    sign_in(page, "demo_technologist", demo.password)
    open_intervals(page, view)
    rows = page.locator("table.vr-table tbody tr")
    expect(rows.first).to_be_visible()
    for gone in ("Every sex", "Every age", "Every breed"):
        expect(page.locator("main").get_by_text(gone)).to_have_count(0)
    search_list(page, view, "Hematocrit")

    # Sorted by For: by species, then the interval that sets nothing first, then age and breed.
    if view.phone:
        sheet = open_filter_sheet(page)
        sheet.locator(".vr-sort-chips a", has_text=re.compile(r"^\s*For")).click()
    else:
        heads = page.locator("table.vr-table thead th")
        expect(heads).to_have_text(
            ["Component", "For", "Limits", "Test", "In use from", "Ends on", "Status"]
        )
        heads.get_by_role("link", name="For", exact=True).click()
    expect(page).to_have_url(re.compile(r"sort=for"))
    fors = [row.locator("td").first.inner_text().strip() for row in rows.all()]
    assert fors == ["Cat", "Dog", "Dog · German Shepherd Dog", "Dog · Under 6 months"], fors
    for row in rows.all():
        expect(row).to_contain_text(DEMO)
        expect(row).to_contain_text("Complete blood count")

    young = rows.filter(has_text="Dog · Under 6 months")
    status = young.locator('[data-vr-compact="aside"]')
    expect(status).to_have_text("In use")
    if view.phone:
        # The compact card: the component with its status beside it, then who it is for, the
        # limits and the test; the dates are left out.
        name, aside = young.locator("th").bounding_box(), status.bounding_box()
        assert abs(name["y"] - aside["y"]) < name["height"], (name, aside)
        assert aside["x"] > name["x"] + name["width"] - 1, (name, aside)
        expect(young.locator('[data-vr-compact="hide"]').first).to_be_hidden()
        expect(young.get_by_text("Under 6 months")).to_be_visible()
        expect(young.get_by_text("30.0 to 48.0 %")).to_be_visible()
    no_sideways_scroll(page, view)
    assert page.console_errors == []


def test_the_filters_narrow_the_list(page: Page, demo, view: View):
    sign_in(page, "demo_technologist", demo.password)
    open_intervals(page, view)
    rows = page.locator("table.vr-table tbody tr")

    scope = open_filter_sheet(page) if view.phone else page
    pick(field(scope, "Test"), label="Chemistry profile")
    pick(field(scope, "Species"), label="Cat")
    scope.get_by_role("button", name="Apply").click()
    expect(page).to_have_url(re.compile(r"test=\d+"))
    expect(rows.first).to_be_visible()
    for text in rows.all_inner_texts():
        assert "Cat" in text, text
    expect(page.get_by_text("Hematocrit")).to_have_count(0)

    page.goto("/intervals/")
    scope = open_filter_sheet(page) if view.phone else page
    pick(field(scope, "Status"), label="Ended")
    scope.get_by_role("button", name="Apply").click()
    expect(page).to_have_url(re.compile(r"status=ended"))
    expect(rows).to_have_count(1)
    expect(rows.first).to_contain_text("Glucose")
    expect(rows.first).to_contain_text("Ended")

    page.goto("/intervals/")
    scope = open_filter_sheet(page) if view.phone else page
    pick(field(scope, "Status"), label="In use")
    scope.get_by_role("button", name="Apply").click()
    expect(page).to_have_url(re.compile(r"status=in_use"))
    expect(rows.first).to_be_visible()
    expect(rows.filter(has_text="Ended")).to_have_count(0)
    assert page.console_errors == []


def test_a_tests_page_shows_which_species_have_intervals(page: Page, demo, view: View):
    from catalog.models import Test

    sign_in(page, "demo_technologist", demo.password)
    open_catalog(page, view, "Tests")
    page.locator("table.vr-table tbody").get_by_role("link", name="Complete blood count").click()
    expect(page.get_by_role("heading", level=1, name="Complete blood count")).to_be_visible()
    panel = page.get_by_role("region", name=re.compile("^Reference intervals by species"))
    expect(panel).to_be_visible()
    expect(panel.get_by_role("status").filter(has_text=DEMO)).to_be_visible()
    rows = panel.locator("tbody tr")
    expect(rows.locator("th")).to_have_text(
        [
            "White blood cells",
            "Red blood cells",
            "Hemoglobin",
            "Hematocrit",
            "Mean cell volume",
            "Platelets",
        ]
    )  # Band neutrophils, retired by the seed, is left out
    expect(panel.locator("thead th")).to_have_count(3)  # Component, Cat, Dog
    hematocrit = rows.filter(has_text="Hematocrit")
    expect(hematocrit).to_contain_text("29.0 to 47.0 %")  # the cats' one interval
    expect(hematocrit).to_contain_text("3 intervals, by age and breed")  # the dogs' bands
    expect(panel.locator('[data-tone="danger"]')).to_have_count(0)  # red is kept for critical
    no_sideways_scroll(page, view)

    # The dogs' three bands open the list narrowed to them.
    hematocrit.get_by_role("link", name="3 intervals, by age and breed").click()
    expect(page).to_have_url(re.compile(r"/intervals/\?.*status=in_use"))
    expect(page).to_have_url(re.compile(r"[?&]component=\d+"))  # the component, not a search
    listed = page.locator("table.vr-table tbody tr")
    expect(listed).to_have_count(3)
    for text in listed.all_inner_texts():
        assert "Hematocrit" in text and "Dog" in text, text
    # Changing the status and applying keeps the component the cell chose.
    scope = open_filter_sheet(page) if view.phone else page
    pick(field(scope, "Status"), label="Any status")
    scope.get_by_role("button", name="Apply").click()
    expect(page).to_have_url(re.compile(r"[?&]component=\d+"))
    expect(page).not_to_have_url(re.compile(r"status=in_use"))
    if not view.phone:
        expect(page.get_by_role("link", name="Remove filter Component: Hematocrit")).to_be_visible()
    for text in listed.all_inner_texts():
        assert "Hematocrit" in text and "Dog" in text, text

    # A cat's potassium interval ends next month: the cell says when, in words.
    page.goto(f"/tests/{Test.objects.get(code='CHEM').pk}/")
    panel = page.get_by_role("region", name=re.compile("^Reference intervals by species"))
    potassium = panel.locator("tbody tr").filter(has_text="Potassium")
    expect(potassium).to_contain_text("3.6 to 5.6 mmol/L")
    expect(potassium).to_contain_text("3.5 to 5.4 mmol/L")
    expect(potassium).to_contain_text(
        re.compile(r"3\.5 to 5\.4 mmol/L\s*Ends on \d{4}-\d{2}-\d{2}")
    )
    # The dogs' two age bands leave out a dog whose age is not recorded: amber, in words.
    alp = panel.locator("tbody tr").filter(has_text="Alkaline phosphatase")
    expect(alp).to_contain_text(re.compile(r"2 intervals, by age\s*Not every animal"))
    potassium.get_by_role("link", name="3.6 to 5.6 mmol/L").click()
    expect(page.get_by_role("region", name="Interval", exact=True)).to_contain_text("Potassium")

    # A test for every species with no interval in use says so in one sentence.
    page.goto(f"/tests/{Test.objects.get(code='BILE-ACIDS').pk}/")
    panel = page.get_by_role("region", name=re.compile("^Reference intervals by species"))
    expect(panel).to_contain_text("No reference intervals in use")
    expect(panel.locator("table")).to_have_count(0)
    no_sideways_scroll(page, view)
    assert page.console_errors == []
