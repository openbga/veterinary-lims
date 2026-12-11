"""The client portal home with work and reports: the farm's portal account (demo_client_farm, its
NORTH premises only) reads one new report and one submission at the laboratory with a preliminary
report, opens each count's list in one tap, opens the new report from the list, and then reads No
new reports; the hospital's account reads its own counts; nothing on the home page names an animal
or a result. The journeys run at a desktop and a phone width in both themes (the `view` fixture);
each test starts on a freshly seeded database."""

import re

import pytest
from conftest import View
from helpers import sign_in
from playwright.sync_api import Page, expect

pytestmark = pytest.mark.django_db(transaction=True)

FARM = "DF-0912"


def work_panel(page: Page):
    return page.get_by_role("region", name="Your work at the laboratory")


def listed(page: Page) -> list:
    return page.locator("table.vr-table tbody tr th[scope=row]").all_inner_texts()


def tall_enough(locator) -> None:
    box = locator.bounding_box()
    assert box is not None and box["height"] >= 44, box


def test_a_farm_account_opens_its_new_report_and_its_work_at_the_laboratory(
    page: Page, demo, view: View
):
    from accessions.models import Accession

    farm = Accession.objects.get(client_reference=FARM)
    cow = farm.subjects.get().animal
    sign_in(page, "demo_client_farm", demo.password)
    page.goto("/portal/")
    panel = work_panel(page)
    expect(panel).to_be_visible()
    for named in (cow.number, cow.name):  # the cow may have no name: its number then
        if named:
            assert named not in panel.inner_text()
    new = panel.get_by_role("link", name=re.compile(r"^1 new report"))
    at_lab = panel.get_by_role("link", name=re.compile(r"^1 at the laboratory"))
    preliminary = panel.get_by_role("link", name=re.compile(r"^1 of them with a preliminary"))
    for link in (new, at_lab, preliminary):
        expect(link).to_be_visible()
        if view.phone:
            tall_enough(link)
    assert page.evaluate("document.documentElement.scrollWidth") <= view.viewport["width"]

    new.click()
    expect(page).to_have_url(re.compile(r"/portal/accessions/\?show=new$"))
    assert listed(page) == [farm.number]
    page.goto("/portal/")
    work_panel(page).get_by_role("link", name=re.compile(r"^1 at the laboratory")).click()
    expect(page).to_have_url(re.compile(r"/portal/accessions/\?show=laboratory$"))
    assert listed(page) == [farm.number]
    page.goto("/portal/")
    work_panel(page).get_by_role("link", name=re.compile(r"^1 of them with a preliminary")).click()
    expect(page).to_have_url(re.compile(r"/portal/accessions/\?show=preliminary$"))
    assert listed(page) == [farm.number]

    # Opened from the list in one tap, the report is no longer new.
    report = page.get_by_role("link", name=re.compile(rf"^{farm.number}-R1 \(preliminary"))
    with page.expect_download() as download:
        report.click()
    assert download.value.suggested_filename == f"{farm.number}-R1.pdf"
    page.goto("/portal/")
    panel = work_panel(page)
    expect(panel).to_contain_text("No new reports")
    expect(panel.get_by_role("link", name=re.compile(r"^1 at the laboratory"))).to_be_visible()
    assert page.console_errors == []


def test_the_hospital_account_reads_its_own_counts(page: Page, demo, view: View):
    from accounts.models import User
    from reports.portal import home_figures

    # The hospital's counts on the seed as it stands (earlier items' examples add to its work):
    # what the Reports list's filters count (reports/tests/test_portal_home.py holds them equal).
    figures = home_figures(User.objects.get(username="demo_client"))
    assert figures.new >= 1 and figures.at_laboratory >= 1  # the recheck's new report; work
    sign_in(page, "demo_client", demo.password)
    page.goto("/portal/")
    panel = work_panel(page)
    new = rf"^{figures.new} new reports?\b"
    expect(panel.get_by_role("link", name=re.compile(new))).to_be_visible()
    at_lab = rf"^{figures.at_laboratory} at the laboratory"
    expect(panel.get_by_role("link", name=re.compile(at_lab))).to_be_visible()
    preliminary = panel.get_by_role("link", name=re.compile(r"with a preliminary"))
    if figures.preliminary:
        expect(preliminary).to_contain_text(f"{figures.preliminary} of them")
    else:
        expect(preliminary).to_have_count(0)
    text = panel.inner_text()
    for named in ("Biscuit", "Pepper", "Sam Example", "Robin Sample"):
        assert named not in text
    assert page.console_errors == []
