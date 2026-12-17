"""The dashboard is one page per role: client services sees its figures in three groups, each count
opens the list it counts with the same number of rows, a person with several roles switches
dashboards and finds the choice kept, and the page stays usable as the available space changes. Run
at a desktop and a phone width in both themes (the `view` fixture)."""

import re

import pytest
from conftest import View
from helpers import sign_in
from playwright.sync_api import Page, expect

pytestmark = pytest.mark.django_db(transaction=True)

GROUPS = ("Needs you now", "At risk", "Received today")
FIGURES = {
    "Specimens not decided yet": "/accessions/specimens/?decision=pending&cancelled=no",
    "Accessions with no specimen": "/accessions/?status=received&specimens=none",
    "Mail and fax not recorded": "/reports/deliveries/?show=pending",
    "Active organizations without an active contact": "/clients/?active=yes&contacts=none",
    "Requests waiting for receipt": "/submissions/?status=waiting",
    "Deviations without client consultation": (
        "/accessions/specimens/?decision=deviation&consulted=no&cancelled=no"
    ),
    "Referred, not shipped": "/referrals/?state=unshipped",
    "Referrals without results": "/referrals/?state=overdue",
    "Accessions received today": None,  # its address carries today's date
}


def fits(page: Page, view: View) -> None:
    assert page.evaluate("document.documentElement.scrollWidth") <= view.viewport["width"]


def box(locator):
    return locator.bounding_box()


def number(text: str) -> int:
    """The first whole number in `text`, thousands separators removed."""
    return int(re.search(r"\d[\d,]*", text).group().replace(",", ""))


def panel_of(page: Page, group: str):
    return page.get_by_role("region", name=group, exact=True)


def figure_row(page: Page, label: str):
    """The row link of the figure called `label`."""
    return page.locator(".vr-figure").filter(has_text=label).locator(".vr-queue-link").first


def figure_count(page: Page, label: str) -> int:
    return number(figure_row(page, label).locator(".vr-queue-count").inner_text())


def list_count(page: Page) -> int:
    """How many rows the open list says it has: the "of N" of its footer, or none when it shows
    its empty state."""
    footer = page.locator(".vr-pagination p.vr-count")
    empty = page.get_by_text(re.compile("^No .* match these filters$"))
    expect(footer.or_(empty).first).to_be_visible()
    if footer.count() == 0:
        return 0
    return number(re.search(r"of ([\d,]+)", footer.inner_text()).group(1))


@pytest.mark.usefixtures("deviations_before_reports")  # Ruled (26): reports
def test_client_services_dashboard_figures_open_the_lists_they_count(page: Page, demo, view: View):
    sign_in(page, "demo_client_services", demo.password)
    expect(page.get_by_role("heading", level=1, name="Dashboard")).to_be_visible()
    expect(page.get_by_text(re.compile(r"^Counted at \d\d:\d\d$"))).to_be_visible()
    # One role: no dashboards to choose between.
    expect(page.get_by_role("navigation", name="Dashboards")).to_have_count(0)
    for group in GROUPS:
        expect(panel_of(page, group)).to_be_visible()
    expect(page.get_by_role("link", name="New organization")).to_be_visible()

    rows = page.locator(".vr-queue-link")
    expect(rows).to_have_count(len(FIGURES))
    for label in FIGURES:
        row = figure_row(page, label)
        expect(row).to_be_visible()
        assert box(row)["height"] >= 44, f"{label}: {box(row)['height']}px high"
        expect(row.locator(".vr-queue-count")).to_contain_text(re.compile(r"\d"))
    # The seed leaves work in the figures that the receipt examples feed.
    assert figure_count(page, "Accessions with no specimen") >= 1
    assert figure_count(page, "Mail and fax not recorded") == 0
    assert figure_count(page, "Deviations without client consultation") >= 1
    assert figure_count(page, "Accessions received today") >= 2
    expect(panel_of(page, "At risk")).to_contain_text("Deviations without client consultation")
    expect(panel_of(page, "Received today")).to_contain_text("Accessions received today")
    fits(page, view)

    # Each count opens the list it counts, which says the same number.
    for label, address in FIGURES.items():
        page.goto("/")
        expected = figure_count(page, label)
        figure_row(page, label).locator(".vr-queue-count").click()
        if address:
            expect(page).to_have_url(re.compile(re.escape(address) + "$"))
        else:
            expect(page).to_have_url(re.compile(r"/accessions/\?.*received_from=\d{4}-\d\d-\d\d"))
        assert list_count(page) == expected, f"{label}: the list says something else"
        fits(page, view)

    # A part opens the list with the part's count.
    page.goto("/")
    for label, part in (
        ("Specimens not decided yet", "Received before today"),
        ("Accessions received today", "STAT"),
    ):
        link = page.get_by_role("link", name=re.compile(rf"^{label}, {part}: \d+$"))
        expect(link).to_have_count(1)
        expected = number(link.get_attribute("aria-label").rsplit(":", 1)[1])
        link.click()
        assert list_count(page) == expected, f"{label}, {part}: the list says something else"
        page.goto("/")
    stat = page.get_by_role("link", name=re.compile(r"^Accessions received today, STAT: \d+$"))
    assert number(stat.get_attribute("aria-label").rsplit(":", 1)[1]) >= 1  # CAH-8840
    assert page.console_errors == []


def test_the_overview_below_the_figures_and_the_queue_definitions(page: Page, demo, view: View):
    sign_in(page, "demo_client_services", demo.password)
    first = panel_of(page, GROUPS[0])
    recent = page.get_by_role("region", name="Recently added organizations")
    expect(page.get_by_role("region", name="Turnaround by section")).to_be_visible()
    expect(recent.locator("tbody tr")).to_have_count(7)  # the seven demonstration organizations
    # The figure groups run the full width, so the overview sits below them at every width.
    assert box(recent)["y"] >= box(first)["y"] + box(first)["height"]
    assert box(recent)["x"] < box(first)["x"] + box(first)["width"]
    fits(page, view)

    control = first.get_by_role("button", name="Queue definitions")
    control.click()
    sheet = page.get_by_role("dialog", name="Queue definitions")
    expect(sheet).to_be_focused()
    for label in FIGURES:
        expect(sheet).to_contain_text(label)
    expect(sheet).to_contain_text("Received before today:")
    page.keyboard.press("Escape")
    expect(sheet).to_be_hidden()
    expect(control).to_be_focused()
    assert page.console_errors == []


def test_a_person_with_several_roles_switches_dashboards_and_the_choice_is_kept(
    page: Page, demo, view: View
):
    sign_in(page, "demo_admin", demo.password)
    tabs = page.get_by_role("navigation", name="Dashboards")
    expect(tabs).to_be_visible()
    expect(tabs.get_by_role("link")).to_have_text(
        [
            "Administrator",
            "Laboratory supervisor",
            "Pathologist",
            "Technologist",
            "Client services",
            "Billing",
        ]
    )
    # The first role they hold: the Administrator dashboard, with the turnaround panel and no
    # Recently added organizations.
    expect(tabs.get_by_role("link", name="Administrator")).to_have_attribute("aria-current", "page")
    expect(panel_of(page, "Needs you now")).to_contain_text("Email notices that failed")
    expect(panel_of(page, "At risk")).to_contain_text("Scheduler")
    expect(page.get_by_role("region", name="Recently added organizations")).to_have_count(0)
    expect(page.get_by_role("region", name="Turnaround by section")).to_be_visible()
    fits(page, view)

    tabs.get_by_role("link", name="Client services").click()
    expect(page).to_have_url(re.compile(r"/\?view=client_services$"))
    tabs = page.get_by_role("navigation", name="Dashboards")
    expect(tabs.get_by_role("link", name="Client services")).to_have_attribute(
        "aria-current", "page"
    )
    expect(tabs.get_by_role("link", name="Administrator")).not_to_have_attribute(
        "aria-current", "page"
    )
    for group in GROUPS:
        expect(panel_of(page, group)).to_be_visible()
    expect(page.locator(".vr-queue-link")).to_have_count(len(FIGURES))
    fits(page, view)

    # Opening the dashboard again, with no choice in the address, shows the kept one.
    page.goto("/")
    expect(
        page.get_by_role("navigation", name="Dashboards").get_by_role(
            "link", name="Client services"
        )
    ).to_have_attribute("aria-current", "page")
    expect(page.locator(".vr-queue-link")).to_have_count(len(FIGURES))

    # A choice in the address wins and is kept in its turn.
    page.goto("/?view=technologist")
    tabs = page.get_by_role("navigation", name="Dashboards")
    expect(tabs.get_by_role("link", name="Technologist")).to_have_attribute("aria-current", "page")
    # The bench dashboard: its section rows, and no Turnaround by section panel.
    expect(panel_of(page, "Needs you now")).to_contain_text("Specimens not decided yet")
    expect(page.get_by_role("region", name="Turnaround by section")).to_have_count(0)
    page.goto("/")
    expect(
        page.get_by_role("navigation", name="Dashboards").get_by_role("link", name="Technologist")
    ).to_have_attribute("aria-current", "page")
    assert page.console_errors == []


def test_billing_dashboard_figures_open_the_lists_they_count(page: Page, demo, view: View):
    sign_in(page, "demo_billing", demo.password)
    expect(page.get_by_role("heading", level=1, name="Dashboard")).to_be_visible()
    expect(page.get_by_role("region", name="Recently added organizations")).to_have_count(0)
    expect(page.get_by_role("region", name="Turnaround by section")).to_have_count(0)
    expect(page.get_by_role("link", name="New organization")).to_have_count(0)
    expect(page.get_by_role("navigation", name="Dashboards")).to_have_count(0)
    expect(panel_of(page, "Needs you now")).to_contain_text("USD 41.60")
    expect(panel_of(page, "How the laboratory is doing")).to_contain_text("USD -2.15")
    fits(page, view)

    links = (
        ("Ready charge lines,", r"/billing/charges/\?state=ready$"),
        ("Bill-to organizations with ready charges,", r"/clients/\?ready_charges=yes$"),
        ("Final with no charges", r"/accessions/\?billing_charges=none$"),
        ("Ready charges without a billing contact", r"/billing/charges/\?billing_contact=missing$"),
        ("This month invoices,", r"/billing/invoices/\?kind=invoice&issued_from="),
        ("This month credit notes,", r"/billing/invoices/\?kind=credit&issued_from="),
        ("Previous month invoices,", r"/billing/invoices/\?kind=invoice&issued_from="),
        ("Previous month credit notes,", r"/billing/invoices/\?kind=credit&issued_from="),
    )
    for label, address in links:
        link = page.get_by_role("link", name=re.compile(rf"^{label}"))
        expect(link).to_be_visible()
        assert box(link)["height"] >= 44
        expected = number(
            link.inner_text() if "," in label else link.locator(".vr-queue-count").inner_text()
        )
        assert expected >= 1
        link.click()
        expect(page).to_have_url(re.compile(address))
        assert list_count(page) == expected
        fits(page, view)
        page.goto("/")

    control = panel_of(page, "Needs you now").get_by_role("button", name="Queue definitions")
    control.click()
    sheet = page.get_by_role("dialog", name="Queue definitions")
    expect(sheet).to_be_focused()
    expect(sheet).to_contain_text("Ready charges without a billing contact")
    page.keyboard.press("Escape")
    expect(sheet).to_be_hidden()
    expect(control).to_be_focused()
    page.get_by_role("button", name="Help", exact=True).click()
    help_drawer = page.locator('#vr-documentation [data-vr-documentation-id="core-dashboard"]')
    expect(help_drawer).to_be_visible()
    expect(help_drawer).to_contain_text("Check what is ready to invoice")
    page.keyboard.press("Escape")
    expect(help_drawer).not_to_be_visible()
    assert page.console_errors == []


def test_the_bench_dashboard_rows_open_the_worklists_they_count(page: Page, demo, view: View):
    """A technologist's section rows: STAT first, each count and part opening its list with the
    same number, the sections with nothing open folded into one line; no turnaround panel and no
    Recently added organizations."""
    sign_in(page, "demo_technologist", demo.password)
    now = panel_of(page, "Needs you now")
    expect(now).to_be_visible()
    expect(page.get_by_role("region", name="Turnaround by section")).to_have_count(0)
    expect(page.get_by_role("region", name="Recently added organizations")).to_have_count(0)
    rows = now.locator('.vr-figure[data-figure^="section-"]')
    assert rows.count() >= 2, "the seed gives open orders to at least two sections"
    first = rows.first.locator(".vr-queue-link")
    expect(
        rows.first.get_by_role("link", name=re.compile(r" \(\w+\), STAT: [1-9]\d*$"))
    ).to_have_count(1)
    for index in range(rows.count()):
        row = rows.nth(index).locator(".vr-queue-link")
        assert box(row)["height"] >= 44
    fits(page, view)

    # The name; the code after it is visually hidden, for screen readers.
    label = re.sub(r"\s*\(\w+\)$", "", first.locator("strong").inner_text().strip())
    expected = number(first.locator(".vr-queue-count").inner_text())
    first.click()
    expect(page.get_by_role("heading", level=1, name=f"{label} worklist")).to_be_visible()
    assert list_count(page) == expected
    fits(page, view)

    for part in ("STAT", "Overdue", "Due today"):
        page.goto("/")
        link = page.get_by_role(
            "link", name=re.compile(rf"^{re.escape(label)} \(\w+\), {part}: \d+$")
        )
        expect(link).to_have_count(1)
        expected = number(link.get_attribute("aria-label").rsplit(":", 1)[1])
        link.click()
        assert list_count(page) == expected, part
        fits(page, view)

    page.goto("/")
    folded = page.locator('.vr-figure[data-figure="accessions.sections.folded"] .vr-queue-link')
    if folded.count():
        folded.click()
        expect(page.get_by_role("heading", level=1, name="Worklists")).to_be_visible()
    assert page.console_errors == []


def test_the_administrator_dashboard_opens_the_scheduled_jobs_page(page: Page, demo, view: View):
    """The seed's failed notice is counted, and the Scheduled jobs page says the same; the
    scheduler's state reads in words; Announcements showing now opens the list filtered."""
    sign_in(page, "demo_admin", demo.password)
    now = panel_of(page, "Needs you now")
    expect(now).to_be_visible()
    for label in (
        "Scheduled jobs that failed",
        "Email notices that failed",
        "Announcements showing now",
    ):
        row = figure_row(page, label)
        expect(row).to_be_visible()
        assert box(row)["height"] >= 44
    expect(panel_of(page, "At risk")).to_contain_text("Never run on this deployment")
    expect(panel_of(page, "At risk")).to_contain_text("Matches without a notification")
    fits(page, view)

    failed = figure_count(page, "Email notices that failed")
    assert failed == 1
    figure_row(page, "Email notices that failed").click()
    expect(page.get_by_role("heading", level=1, name="Scheduled jobs")).to_be_visible()
    expect(page.get_by_role("main")).to_contain_text("DemonstrationFailure")
    fits(page, view)

    page.goto("/")
    showing = figure_count(page, "Announcements showing now")
    figure_row(page, "Announcements showing now").click()
    expect(page).to_have_url(re.compile(r"/announcements/\?state=showing$"))
    assert list_count(page) == showing
    fits(page, view)
    assert page.console_errors == []


def test_the_supervisor_dashboard_sections_risk_and_receipt_outcomes(page: Page, demo, view: View):
    """The demo supervisor leads Clinical pathology and Serology: only their rows, with the part
    ordered outside the rule. The two current shares open the historical indicators and
    each count opens exactly its measured records."""
    sign_in(page, "demo_supervisor", demo.password)
    now = panel_of(page, "Needs you now")
    expect(now).not_to_contain_text("You lead no section")
    rows = now.locator('.vr-figure[data-figure^="section-"]')
    expect(rows.first).to_be_visible()
    shown = rows.count()
    folded = now.locator('.vr-figure[data-figure="accessions.led_sections.folded"]')
    hidden = number(folded.inner_text()) if folded.count() else 0
    assert shown + hidden == 2, "the two sections the demo supervisor leads, with work or folded"
    for other in ("Microbiology", "Molecular diagnostics", "Histopathology"):
        expect(rows.filter(has_text=other)).to_have_count(0)
    expect(
        page.get_by_role("link", name=re.compile(r", Ordered outside the rule: \d+$")).first
    ).to_be_visible()
    if not view.phone:
        # On a wide screen a section's four parts (STAT, Ordered outside the rule, Overdue,
        # Due today) sit on one line at the end of its row.
        parts = rows.first.locator(".vr-figure-parts a")
        expect(parts).to_have_count(4)
        tops = {round(box(parts.nth(i))["y"]) for i in range(4)}
        assert len(tops) == 1, f"the parts sit on {len(tops)} lines"
    expect(panel_of(page, "At risk")).to_contain_text("Specimens not decided since before today")
    expect(panel_of(page, "At risk")).to_contain_text("Matches without a notification")
    expect(panel_of(page, "At risk")).to_contain_text("Deviations without client consultation")
    expect(page.get_by_role("region", name="Turnaround by section")).to_have_count(0)
    doing = panel_of(page, "How the laboratory is doing")
    expect(doing.get_by_role("table")).to_have_count(0)
    expect(doing.get_by_role("img")).to_have_count(0)
    for label in ("Rejected", "Accepted with a deviation"):
        expect(doing.get_by_role("link", name=re.compile(label + r"\s+\d+\.\d%"))).to_be_visible()
    fits(page, view)
    for row, col, title in (("Decisions", 0, "Receipt decisions"), ("Rejected", 1, "Rejected")):
        page.goto("/")
        panel_of(page, "How the laboratory is doing").get_by_role(
            "link", name=re.compile("^Rejected")
        ).click()
        expect(page.get_by_role("img", name=re.compile("^Rejected share"))).to_have_count(1)
        table = page.get_by_role("table", name="Rejected share", exact=True)
        link = table.get_by_role("row", name=re.compile("^" + row)).get_by_role("link").nth(col)
        expected = number(link.inner_text())
        link.click()
        expect(page.get_by_role("heading", level=1, name=title, exact=True)).to_be_visible()
        assert list_count(page) == expected
        fits(page, view)
    assert page.console_errors == []


def test_pathologist_opens_filtered_case_lists_and_takes_a_case(page: Page, demo, view: View):
    from django.urls import reverse

    from accessions.order_models import OrderedTest
    from results.pathology_models import CaseAssignment

    sign_in(page, "demo_pathologist", demo.password)
    expect(page.get_by_text("Open orders by section", exact=True)).to_have_count(0)
    expect(page.get_by_text("Necropsies without a preliminary report", exact=True)).to_have_count(0)
    expect(figure_row(page, "Waiting for your review")).to_be_visible()
    fits(page, view)

    waiting = figure_count(page, "Your cases waiting on other sections")
    assert waiting > 0
    part = page.get_by_role(
        "link", name=re.compile(r"^Your cases waiting on other sections, Only one open:")
    )
    count = number(part.get_attribute("aria-label"))
    assert count == waiting
    part.click()
    assert list_count(page) == count
    expect(page.get_by_role("heading", name="Pathology cases", level=1)).to_be_visible()
    fits(page, view)
    page.go_back()

    unassigned = figure_count(page, "Cases nobody has taken")
    assert unassigned > 0
    figure_row(page, "Cases nobody has taken").click()
    assert list_count(page) == unassigned
    order = OrderedTest.objects.get(test__code="DEMO-NARR")
    page.get_by_role("rowheader").get_by_role(
        "link", name=re.compile("Demonstration pathology report")
    ).click()
    expect(page).to_have_url(reverse("results:order", args=[order.pk]))
    page.get_by_role("link", name="Take case", exact=True).click()
    dialog = page.locator("#vr-form-dialog")
    expect(dialog).to_be_visible()
    dialog.get_by_role("button", name="Take case", exact=True).click()
    expect(dialog).to_be_hidden()
    expect(page.get_by_role("region", name="Case assignment")).to_contain_text("Demo Pathologist")
    assert CaseAssignment.objects.get(order=order).pathologist.username == "demo_pathologist"
    fits(page, view)
    assert page.console_errors == []
