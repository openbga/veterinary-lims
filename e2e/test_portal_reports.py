"""The client portal's Reports pages: a portal account finds an accession of its organization,
opens its current report in one tap from the list, reads the accession's versions (current and
replaced) and downloads an earlier one; an accession with no released report says so and no
result value appears on any portal page; an account of another organization finds none of this
(404). The demonstration laboratory supplies the data: the hospital's portal account
(demo_client, whole organization) sees three accessions, the first (client reference CAH-8821)
and the STAT cat's with no report and the recheck (CAH-8904) with a preliminary version
replaced by a final one; the farm's account (demo_client_farm, its NORTH premises only) sees
none of them. The journeys run at a desktop and a phone width in both themes (the `view`
fixture); each test starts on a freshly seeded database."""

import re

import pytest
from conftest import View
from helpers import contrast_failures, grid_search, sign_in, theme_samples
from playwright.sync_api import Page, expect
from test_phone_layout import check, open_filter_sheet

pytestmark = pytest.mark.django_db(transaction=True)

FIRST = "CAH-8821"
STAT = "CAH-8830"
RECHECK = "CAH-8904"
CLASS = "table.vr-table"
# A result value of the demonstration's chemistry (creatinine 2.3, glucose 104) as a number of
# its own: not a part of a date, an accession number or a longer number.
RESULT_VALUE = re.compile(r"(?<![\w.:/-])(2\.3|104)(?![\w.:/-])")
RESULT_WORDS = re.compile(r"creatinine|glucose", re.IGNORECASE)


def accession_named(reference: str):
    from accessions.models import Accession

    return Accession.objects.get(client_reference=reference)


def versions_of(accession) -> list:
    from reports.models import ReportVersion

    return list(ReportVersion.objects.filter(accession=accession).order_by("number"))


def downloads_of(version) -> int:
    from core.models import AccessRecord

    return AccessRecord.objects.filter(
        kind="file", object_type="reports.reportversion", object_id=str(version.pk)
    ).count()


def fits(page: Page, view: View) -> None:
    assert page.evaluate("document.documentElement.scrollWidth") <= view.viewport["width"]


def theme_is(page: Page, view: View) -> None:
    expect(page.locator("html")).to_have_attribute("data-bs-theme", view.theme)


def target_is_tall(locator) -> None:
    box = locator.bounding_box()
    assert box is not None and box["height"] >= 44, box


def rows_of(page: Page):
    return page.locator(f"{CLASS} tbody tr")


def row_of(page: Page, accession):
    return rows_of(page).filter(has=page.get_by_role("link", name=accession.number, exact=True))


def open_reports(page: Page, view: View) -> None:
    """Reports from the portal navigation (the top bar; a bar at the bottom on a phone)."""
    page.goto("/portal/")
    navigation = page.get_by_role("navigation", name="Portal")
    expect(navigation.get_by_role("link", name="Reports", exact=True)).to_have_count(1)
    navigation.get_by_role("link", name="Reports", exact=True).click()
    # Reports opens by animal; the accession table is the By submission tab.
    expect(page).to_have_url(re.compile(r"/portal/animals/$"))
    views = page.get_by_role("navigation", name="Report views")
    views.get_by_role("link", name="By submission").click()
    expect(page).to_have_url(re.compile(r"/portal/accessions/$"))
    expect(page.get_by_role("heading", level=1, name="Reports", exact=True)).to_be_visible()
    expect(rows_of(page).first).to_be_visible()


def download_of(page: Page, link) -> bytes:
    """Follow a PDF link; the browser gets an attachment. Returns the file's name and bytes."""
    with page.expect_download() as download:
        link.click()
    with open(download.value.path(), "rb") as handle:
        return download.value.suggested_filename, handle.read()


def search(page: Page, view: View, text: str) -> None:
    scope = open_filter_sheet(page) if view.phone else page
    grid_search(scope, re.compile("^Filter")).fill(text)
    scope.get_by_role("button", name="Apply").click()
    expect(page).to_have_url(re.compile(r"q="))


def no_result_values(page: Page, where: str) -> None:
    text = page.locator("body").inner_text()
    assert not RESULT_VALUE.search(text), f"{where}: a result value is shown"
    assert not RESULT_WORDS.search(text), f"{where}: a result is named"


@pytest.mark.usefixtures("seed_without_supervisor_example")  # Ruled (26): the supervisor item
def test_a_client_opens_the_recheck_s_report_from_the_list_and_reads_its_versions(
    page: Page, demo, view: View
):
    recheck = accession_named(RECHECK)
    first, second = versions_of(recheck)
    assert (first.code, second.code) == (f"{recheck.number}-R1", f"{recheck.number}-R2")
    assert (first.kind, second.kind) == ("preliminary", "final")
    sign_in(page, "demo_client", demo.password)
    theme_is(page, view)
    open_reports(page, view)
    fits(page, view)

    # The hospital's five accessions on the seed as it stands on the train (its three and the
    # earlier dashboards item's two) are listed (portal verification, V4: exact); finding the
    # recheck by its reference narrows the list to it.
    expect(rows_of(page)).to_have_count(5)
    search(page, view, RECHECK)
    expect(rows_of(page)).to_have_count(1)
    row = row_of(page, recheck)
    expect(row).to_have_count(1)
    expect(row).to_contain_text(RECHECK)
    expect(row).to_contain_text("Final")
    fits(page, view)

    # Its current report opens in one tap: a PDF attachment of the final version, and one access
    # record of the download.
    assert (downloads_of(first), downloads_of(second)) == (0, 0)
    link = row.get_by_role("link", name=f"{second.code} (final report, PDF)", exact=True)
    expect(link).to_have_count(1)
    name, data = download_of(page, link)
    assert name == f"{second.code}.pdf"
    assert data.startswith(b"%PDF-")
    assert (downloads_of(first), downloads_of(second)) == (0, 1)
    from core.models import AccessRecord

    record = AccessRecord.objects.get(object_id=str(second.pk))
    assert (record.kind, record.capacity) == ("file", "client")
    assert record.account.username == "demo_client"
    expect(page.get_by_role("heading", level=1, name="Reports", exact=True)).to_be_visible()

    # The accession page: the current version and the replaced one.
    row.get_by_role("link", name=recheck.number, exact=True).click()
    expect(page).to_have_url(re.compile(rf"/portal/accessions/{recheck.pk}/$"))
    expect(page.get_by_role("heading", level=1, name=recheck.number)).to_be_visible()
    fits(page, view)
    open_current = page.get_by_role("link", name=f"Open report {second.code}")
    expect(open_current).to_have_count(1)
    panel = page.get_by_role("region", name=re.compile("^Reports"))
    versions = panel.locator(f"{CLASS} tbody tr")
    expect(versions).to_have_count(2)
    current_row = versions.filter(has=page.get_by_role("rowheader", name=second.code, exact=True))
    replaced_row = versions.filter(has=page.get_by_role("rowheader", name=first.code, exact=True))
    expect(current_row).to_contain_text("Current")
    expect(current_row).to_contain_text("Final")
    expect(replaced_row).to_contain_text(f"Replaced by {second.code}")
    expect(replaced_row).to_contain_text("Preliminary")
    expect(versions.first).to_contain_text(second.code)  # current first
    expect(panel.get_by_role("link", name=f"PDF of {second.code}")).to_have_count(1)
    expect(panel.get_by_role("link", name=f"PDF of {first.code}")).to_have_count(1)
    submission = page.get_by_role("region", name=re.compile("^Submission"))
    expect(submission).to_contain_text(RECHECK)
    # The portal's navigation marks Reports as the section.
    expect(
        page.get_by_role("navigation", name="Portal").get_by_role("link", name="Reports")
    ).to_have_attribute("aria-current", "page")

    # The earlier version downloads from its row: its own file and its own access record.
    name, data = download_of(page, replaced_row.get_by_role("link", name=f"PDF of {first.code}"))
    assert name == f"{first.code}.pdf"
    assert data.startswith(b"%PDF-")
    assert (downloads_of(first), downloads_of(second)) == (1, 1)
    # The page's primary action downloads the current version.
    name, data = download_of(page, open_current)
    assert name == f"{second.code}.pdf" and data.startswith(b"%PDF-")
    assert (downloads_of(first), downloads_of(second)) == (1, 2)
    assert page.console_errors == []


def test_an_accession_with_no_released_report_says_so_and_no_page_shows_a_result_value(
    page: Page, demo, view: View
):
    first = accession_named(FIRST)
    stat = accession_named(STAT)
    recheck = accession_named(RECHECK)
    assert versions_of(first) == [] and versions_of(stat) == []
    sign_in(page, "demo_client", demo.password)
    theme_is(page, view)
    open_reports(page, view)

    for accession in (first, stat):
        row = row_of(page, accession)
        expect(row).to_have_count(1)
        expect(row).to_contain_text("Not released yet")
        expect(row.get_by_role("link", name=re.compile(r"report, PDF\)$"))).to_have_count(0)
    expect(
        row_of(page, recheck).get_by_role("link", name=re.compile(r"R2 \(final report"))
    ).to_have_count(1)
    no_result_values(page, "the list")
    expect(page.locator("body")).to_contain_text("Biscuit")  # the animals are told, no results

    row_of(page, first).get_by_role("link", name=first.number, exact=True).click()
    expect(page.get_by_role("heading", level=1, name=first.number)).to_be_visible()
    panel = page.get_by_role("region", name=re.compile("^Reports"))
    expect(panel).to_contain_text("No report released yet")
    expect(panel.locator(CLASS)).to_have_count(0)
    expect(page.get_by_role("link", name=re.compile("^Open report"))).to_have_count(0)
    expect(page.get_by_role("link", name=re.compile(r"^PDF of"))).to_have_count(0)
    submission = page.get_by_role("region", name=re.compile("^Submission"))
    expect(submission).to_contain_text(FIRST)
    fits(page, view)

    # No portal page shows a result: the home, the list, each accession and the filtered lists.
    for url in (
        "/portal/",
        "/portal/accessions/",
        "/portal/accessions/?q=Biscuit",
        *(f"/portal/accessions/{a.pk}/" for a in (first, stat, recheck)),
    ):
        assert page.goto(url).status == 200, url
        expect(page.get_by_role("heading", level=1)).to_be_visible()
        no_result_values(page, url)
    assert page.console_errors == []


def test_another_organization_s_account_finds_none_of_the_hospital_s_accessions(page: Page, demo):
    recheck = accession_named(RECHECK)
    first = accession_named(FIRST)
    current = versions_of(recheck)[-1]
    sign_in(page, "demo_client_farm", demo.password)

    # Neither the list nor the search finds them.
    assert page.goto("/portal/accessions/").status == 200
    expect(page.get_by_role("heading", level=1, name="Reports", exact=True)).to_be_visible()
    for reference in (FIRST, STAT, RECHECK):
        expect(page.get_by_role("link", name=reference)).to_have_count(0)
    expect(page.get_by_role("main")).not_to_contain_text(RECHECK)
    expect(page.get_by_role("main")).not_to_contain_text("Biscuit")
    assert page.goto(f"/portal/accessions/?q={RECHECK}").status == 200
    expect(page.get_by_role("main")).not_to_contain_text(current.code)
    expect(page.get_by_role("link", name=re.compile(r"\(final report, PDF\)"))).to_have_count(0)

    # The addresses answer 404, as for an address that does not exist, and write no record.
    for accession in (recheck, first):
        response = page.goto(f"/portal/accessions/{accession.pk}/")
        assert response.status == 404, accession.number
        expect(page.get_by_role("main")).not_to_contain_text(accession.number)
    for version in versions_of(recheck):
        assert page.request.get(f"/portal/reports/{version.pk}/pdf/").status == 404
        assert page.goto(f"/portal/reports/{version.pk}/pdf/").status == 404
        assert downloads_of(version) == 0

    # The hospital's account, in turn, finds none of the farm's addresses it does not own: an
    # address of no account's accession is a 404 as well.
    page.context.clear_cookies()
    sign_in(page, "demo_client", demo.password)
    assert page.goto("/portal/accessions/999999/").status == 404
    assert page.request.get("/portal/reports/999999/pdf/").status == 404


def test_the_portal_reports_pages_fit_a_phone_and_stay_legible_in_both_themes(
    page: Page, demo, view: View
):
    """The list and the accession pages, at a desktop and a phone width in both themes: nothing
    scrolls the page sideways, a phone's rows stack and its targets are at least 44 px tall, the
    report opens in one tap from the list, and every sampled pair of colours keeps its contrast."""
    recheck = accession_named(RECHECK)
    first = accession_named(FIRST)
    replaced, current = versions_of(recheck)
    sign_in(page, "demo_client", demo.password)
    theme_is(page, view)
    problems: list[str] = []

    def inspect(where: str) -> None:
        theme_is(page, view)
        fits(page, view)
        problems.extend(f"{where}: {line}" for line in contrast_failures(theme_samples(page)))
        if view.phone:
            check(page, where, problems)

    open_reports(page, view)
    inspect("reports list")
    row = row_of(page, recheck)
    link = row.get_by_role("link", name=f"{current.code} (final report, PDF)", exact=True)
    expect(link).to_be_visible()
    if view.phone:
        # Rows stack as cards: the head is out of the way and each cell carries its label.
        expect(page.locator(f"{CLASS} > thead")).to_be_hidden()
        for label in ("Received", "Client reference", "Animals and groups", "Status", "Report"):
            expect(row.locator(f"[data-vr-label='{label}']")).to_be_visible()
        cells = row.locator("th, td")
        tops = [cells.nth(i).bounding_box()["y"] for i in range(cells.count())]
        assert tops == sorted(tops) and len(set(round(t) for t in tops)) == len(tops), tops
        target_is_tall(link)
        target_is_tall(row.get_by_role("link", name=recheck.number, exact=True))
        box = page.get_by_role("navigation", name="Portal").bounding_box()
        assert box["y"] > view.viewport["height"] * 0.75, box
        reports_link = page.get_by_role("navigation", name="Portal").get_by_role(
            "link", name="Reports", exact=True
        )
        target_is_tall(reports_link)
        # One tap: the file arrives, and the list is still the page.
        name, data = download_of(page, link)
        assert name == f"{current.code}.pdf" and data.startswith(b"%PDF-")
        expect(page.get_by_role("heading", level=1, name="Reports", exact=True)).to_be_visible()

    # The filtered list, and the filter sheet on a phone.
    page.goto("/portal/accessions/?status=final")
    expect(rows_of(page)).to_have_count(1)
    inspect("reports list, filtered")
    if view.phone:
        open_filter_sheet(page)
        inspect("reports filter sheet")

    # The accession with versions, and the one without.
    page.goto(f"/portal/accessions/{recheck.pk}/")
    expect(page.get_by_role("heading", level=1, name=recheck.number)).to_be_visible()
    inspect("accession with reports")
    expect(page.get_by_role("link", name=f"Open report {current.code}")).to_have_count(1)
    if view.phone:
        for version in (replaced, current):
            target_is_tall(page.get_by_role("link", name=f"PDF of {version.code}"))
        target_is_tall(page.get_by_role("link", name=f"Open report {current.code}"))
    page.goto(f"/portal/accessions/{first.pk}/")
    expect(page.get_by_text("No report released yet")).to_be_visible()
    inspect("accession without reports")
    page.goto("/portal/accessions/?q=CAH-8821")
    expect(page.get_by_text("Not released yet")).to_be_visible()
    inspect("list of an accession without report")

    assert not problems, "\n".join(dict.fromkeys(problems))
    assert page.console_errors == []


@pytest.mark.usefixtures("seed_without_supervisor_example")
def test_a_client_finds_an_animal_and_opens_its_latest_report_by_animal(
    page: Page, demo, view: View
):
    """Reports opens by animal: the recheck's animal is found by its name, in one row with its
    latest submission's report and the recheck among its earlier submissions, and no result value
    is shown."""
    from accessions.models import Accession

    recheck = accession_named(RECHECK)
    animal = recheck.subjects.get().animal
    submissions = Accession.objects.filter(
        submitter=recheck.submitter, subjects__animal=animal
    ).order_by("-received_at")
    latest = submissions.first()
    released = versions_of(latest)
    sign_in(page, "demo_client", demo.password)
    page.goto("/portal/")
    page.get_by_role("navigation", name="Portal").get_by_role(
        "link", name="Reports", exact=True
    ).click()
    expect(page).to_have_url(re.compile(r"/portal/animals/$"))
    tabs = page.get_by_role("navigation", name="Report views")
    expect(tabs.get_by_role("link", name="By animal")).to_have_attribute("aria-current", "page")
    expect(rows_of(page).first).to_be_visible()
    fits(page, view)

    search(page, view, animal.name)
    row = rows_of(page).filter(has=page.get_by_role("link", name=animal.name, exact=True))
    expect(row).to_have_count(1)
    expect(row).to_contain_text(animal.number)
    no_result_values(page, "reports by animal")
    if latest.pk != recheck.pk:
        earlier = row.locator("details.vr-earlier")
        summary = earlier.locator("summary")
        if view.phone:
            target_is_tall(summary)
        summary.click()
        expect(earlier.get_by_role("link", name=recheck.number, exact=True)).to_be_visible()
        expect(earlier).to_contain_text(versions_of(recheck)[-1].code)
    if not released:
        expect(row).to_contain_text("Not released yet")
        return
    current = released[-1]
    link = row.get_by_role("link", name=re.compile(re.escape(current.code)))
    expect(link).to_have_count(1)
    if view.phone:
        target_is_tall(link)
    filename, data = download_of(page, link)
    assert filename == f"{current.code}.pdf" and data.startswith(b"%PDF-")
    assert downloads_of(current) == 1
    expect(page.get_by_role("heading", level=1, name="Reports", exact=True)).to_be_visible()
    assert page.console_errors == []
