"""Released reports: a pathologist finds a reviewed accession that no report covers, releases a
preliminary version, reads it and downloads its PDF; a technologist reads a recheck's replaced and
current versions; an accession with a final version offers no release. The demonstration
laboratory supplies the accessions: the practice's first accession (client reference CAH-8821)
has its chemistry profile reviewed and no version, and the recheck (CAH-8904) has a preliminary
and a final one. The journeys that follow one person's work run at a desktop and a phone width in
both themes (the `view` fixture); each test starts on a freshly seeded database, so a release
here never reaches another journey."""

import re

import pytest
from conftest import View
from helpers import contrast_failures, field, pick, sign_in, theme_samples
from playwright.sync_api import Page, expect
from test_phone_layout import check, open_filter_sheet

pytestmark = pytest.mark.django_db(transaction=True)

FIRST = "CAH-8821"
RECHECK = "CAH-8904"
CLASS = "table.vr-table"


def accession_named(reference: str):
    from accessions.models import Accession

    return Accession.objects.get(client_reference=reference)


def versions_of(accession) -> list:
    from reports.models import ReportVersion

    return list(ReportVersion.objects.filter(accession=accession).order_by("number"))


def fits(page: Page, view: View) -> None:
    assert page.evaluate("document.documentElement.scrollWidth") <= view.viewport["width"]


def theme_is(page: Page, view: View) -> None:
    expect(page.locator("html")).to_have_attribute("data-bs-theme", view.theme)


def reports_panel(page: Page):
    return page.get_by_role("region", name=re.compile("^Reports"))


def open_accession(page: Page, accession) -> None:
    page.goto(f"/accessions/{accession.pk}/")
    expect(page.get_by_role("heading", level=1, name=accession.number)).to_be_visible()


def version_row(page: Page, code: str):
    return (
        reports_panel(page)
        .locator(f"{CLASS} tbody tr")
        .filter(has=page.get_by_role("rowheader", name=code, exact=True))
    )


def target_is_tall(locator) -> None:
    box = locator.bounding_box()
    assert box is not None and box["height"] >= 44, box


def test_a_pathologist_releases_a_preliminary_report_reads_it_and_downloads_its_pdf(
    page: Page, demo, view: View
):
    from reports.models import ReportVersion

    accession = accession_named(FIRST)
    assert versions_of(accession) == []
    sign_in(page, "demo_pathologist", demo.password)
    theme_is(page, view)

    # The Accessions list's Report filter finds the accession a reviewed test of which no
    # version reports.
    page.goto("/accessions/")
    expect(page.get_by_role("heading", level=1, name="Accessions")).to_be_visible()
    rows = page.locator(f"{CLASS} tbody tr")
    expect(rows.first).to_be_visible()
    every = rows.count()
    if view.phone:
        scope = open_filter_sheet(page)
    else:
        scope = page
    scope.get_by_role("button", name="More filters").click()
    pick(field(scope, "Report"), label="Reviewed, not yet released")
    scope.get_by_role("button", name="Apply").click()
    expect(page).to_have_url(re.compile(r"report=unreleased"))
    expect(rows).to_have_count(1)
    assert every > 1
    expect(rows.first).to_contain_text(accession.number)
    fits(page, view)
    rows.first.get_by_role("link", name=accession.number).click()
    expect(page.get_by_role("heading", level=1, name=accession.number)).to_be_visible()

    # The accession's Reports panel has no version yet and offers the release.
    panel = reports_panel(page)
    expect(panel).to_contain_text("No report released yet")
    release = panel.get_by_role("link", name=f"Release report for {accession.number}")
    expect(release).to_have_count(1)
    release.click()
    expect(page).to_have_url(re.compile(rf"/reports/accessions/{accession.pk}/release/$"))
    code = f"{accession.number}-R1"
    expect(
        page.get_by_role("heading", level=1, name=f"Release report: {accession.number}")
    ).to_be_visible()
    expect(page.get_by_text("This report cannot be released now")).to_have_count(0)

    # The preview: a preliminary report that lists the tests still pending.
    main = page.get_by_role("main")
    expect(main).to_contain_text(f"Release preliminary report {code}")
    expect(main).to_contain_text("This is a preliminary report.")
    pending = page.get_by_role("region", name="Tests pending")
    expect(pending).to_contain_text("Heartworm antigen")
    expect(pending).to_contain_text("Urinalysis")
    expect(page.get_by_role("heading", level=2, name="What the report holds")).to_be_visible()
    expect(page.get_by_role("region", name="Results")).to_be_visible()
    expect(page.locator("main button[type=submit]")).to_have_count(1)
    submit = page.get_by_role("button", name="Release report", exact=True)
    expect(submit).to_have_count(1)
    fits(page, view)
    assert versions_of(accession) == []  # looking releases nothing
    submit.click()

    # The version page: released, current, with its PDF.
    version = versions_of(accession)[0]
    assert version.code == code and version.kind == "preliminary"
    expect(page).to_have_url(re.compile(rf"/reports/versions/{version.pk}/$"))
    expect(page.get_by_text(f"{code} is released as the preliminary report.")).to_be_visible()
    expect(page.get_by_role("heading", level=1, name=f"Report {code}")).to_be_visible()
    expect(page.get_by_text("Nothing: this is the current version")).to_be_visible()
    expect(main).to_contain_text("Preliminary")
    expect(main).to_contain_text("SHA-256")
    expect(main).to_contain_text(version.pdf_sha256)
    fits(page, view)

    download_link = page.get_by_role("link", name=f"Download PDF of {code}")
    expect(download_link).to_have_count(1)
    with page.expect_download() as download:
        download_link.click()
    assert download.value.suggested_filename == f"{code}.pdf"
    with open(download.value.path(), "rb") as handle:
        data = handle.read()
    assert data.startswith(b"%PDF-")
    assert len(data) == version.pdf_size

    # Back on the accession: the version is current and the accession reads Preliminary. Nothing
    # new is reviewed since, so the panel offers no next release (reports.services.refusals, the
    # rule the release page asks too).
    open_accession(page, accession)
    row = version_row(page, code)
    expect(row).to_have_count(1)
    expect(row).to_contain_text("Current")
    expect(row).to_contain_text("Preliminary")
    expect(row.get_by_role("link", name=f"PDF of {code}")).to_have_count(1)
    expect(
        reports_panel(page).get_by_role("link", name=f"Release report for {accession.number}")
    ).to_have_count(0)
    expect(page.get_by_role("link", name="Cancel accession", exact=True)).to_have_count(0)
    row.get_by_role("link", name=code, exact=True).click()
    expect(page).to_have_url(re.compile(rf"/reports/versions/{version.pk}/$"))
    assert ReportVersion.objects.filter(accession=accession).count() == 1
    assert page.console_errors == []


def test_a_technologist_reads_the_recheck_s_current_and_replaced_versions(
    page: Page, demo, view: View
):
    accession = accession_named(RECHECK)
    first, second = versions_of(accession)
    assert (first.code, second.code) == (f"{accession.number}-R1", f"{accession.number}-R2")
    sign_in(page, "demo_technologist", demo.password)
    theme_is(page, view)
    open_accession(page, accession)
    fits(page, view)

    panel = reports_panel(page)
    current = version_row(page, second.code)
    replaced = version_row(page, first.code)
    expect(current).to_contain_text("Current")
    expect(current).to_contain_text("Final")
    expect(replaced).to_contain_text("Replaced")
    expect(replaced).to_contain_text(f"by {second.code}")
    expect(replaced).to_contain_text("Preliminary")
    expect(current.get_by_role("link", name=f"PDF of {second.code}")).to_have_count(1)
    expect(replaced.get_by_role("link", name=f"PDF of {first.code}")).to_have_count(1)
    # A technologist reads and downloads but holds no capability to release.
    expect(page.get_by_role("link", name=re.compile("^Release report"))).to_have_count(0)
    expect(panel.get_by_role("link", name=re.compile("^Release report"))).to_have_count(0)

    replaced.get_by_role("link", name=first.code, exact=True).click()
    expect(page).to_have_url(re.compile(rf"/reports/versions/{first.pk}/$"))
    expect(page.get_by_role("heading", level=1, name=f"Report {first.code}")).to_be_visible()
    expect(page.get_by_text(f"This version is replaced by {second.code}")).to_be_visible()
    expect(page.get_by_text("Replaced", exact=True).first).to_be_visible()
    main = page.get_by_role("main")
    expect(main).to_contain_text("Preliminary")
    fits(page, view)
    # The other versions of the accession are listed, this one marked and not a link.
    versions = page.get_by_role("region", name=re.compile("^Versions of this report"))
    expect(versions.get_by_role("link", name=second.code, exact=True)).to_have_count(1)
    expect(versions.get_by_role("link", name=first.code, exact=True)).to_have_count(0)
    expect(versions).to_contain_text("(this page)")
    with page.expect_download() as download:
        page.get_by_role("link", name=f"Download PDF of {first.code}").click()
    assert download.value.suggested_filename == f"{first.code}.pdf"

    # The release page is the releaser's: the technologist is refused it.
    assert page.goto(f"/reports/accessions/{accession.pk}/release/").status == 403
    assert not page.console_errors or all("403" in message for message in page.console_errors)


def test_an_accession_with_a_final_version_offers_no_release_even_to_a_pathologist(
    page: Page, demo, view: View
):
    accession = accession_named(RECHECK)
    final = versions_of(accession)[-1]
    assert final.kind == "final"
    sign_in(page, "demo_pathologist", demo.password)
    theme_is(page, view)
    open_accession(page, accession)
    expect(version_row(page, final.code)).to_contain_text("Current")
    expect(page.get_by_role("link", name=re.compile("^Release report"))).to_have_count(0)
    fits(page, view)

    # Asked for directly, the release page says why and offers no form.
    page.goto(f"/reports/accessions/{accession.pk}/release/")
    expect(page.get_by_text("This report cannot be released now")).to_be_visible()
    expect(page.get_by_role("button", name="Release report", exact=True)).to_have_count(0)
    back = page.get_by_role("link", name=f"Back to the accession {accession.number}")
    expect(back).to_have_count(1)
    fits(page, view)
    back.click()
    expect(page.get_by_role("heading", level=1, name=accession.number)).to_be_visible()
    assert len(versions_of(accession)) == 2


def test_the_release_and_version_pages_fit_a_phone_and_stay_legible_in_both_themes(
    page: Page, demo, view: View
):
    """The release page, the version page and the accession's Reports panel, at a desktop and a
    phone width in both themes: nothing scrolls the page sideways (the 64 character checksum
    wraps), a phone's targets are at least 44 px tall, its primary actions are within one thumb's
    reach, and every sampled pair of colours keeps its contrast."""
    first = accession_named(FIRST)
    recheck = accession_named(RECHECK)
    replaced, current = versions_of(recheck)
    sign_in(page, "demo_pathologist", demo.password)
    theme_is(page, view)
    problems: list[str] = []

    def inspect(where: str) -> None:
        theme_is(page, view)
        fits(page, view)
        problems.extend(f"{where}: {line}" for line in contrast_failures(theme_samples(page)))
        if view.phone:
            check(page, where, problems)

    # The release page: its primary action is a 44 px button on the first screen, in the lower
    # half of the phone, ahead of the long preview.
    page.goto(f"/reports/accessions/{first.pk}/release/")
    submit = page.get_by_role("button", name="Release report", exact=True)
    expect(submit).to_be_visible()
    inspect("release page")
    if view.phone:
        box = submit.bounding_box()
        assert box["height"] >= 44 and box["y"] > view.viewport["height"] / 2, box
        assert box["y"] + box["height"] <= view.viewport["height"], box
        assert box["x"] >= 0 and box["x"] + box["width"] <= view.viewport["width"], box
    cancel = page.get_by_role("link", name="Cancel", exact=True)
    if view.phone:
        target_is_tall(cancel)

    # A refused release (the final version is out) and its way back.
    page.goto(f"/reports/accessions/{recheck.pk}/release/")
    expect(page.get_by_text("This report cannot be released now")).to_be_visible()
    inspect("refused release page")
    if view.phone:
        target_is_tall(page.get_by_role("link", name=f"Back to the accession {recheck.number}"))

    # The version pages: a replaced and a current one; on a phone the download is in the thumb
    # bar at the bottom of the screen.
    for version, status in ((replaced, "Replaced"), (current, "Current")):
        page.goto(f"/reports/versions/{version.pk}/")
        expect(page.get_by_role("heading", level=1, name=f"Report {version.code}")).to_be_visible()
        expect(page.get_by_text(version.pdf_sha256)).to_be_visible()
        inspect(f"version page {version.code} ({status})")
        download = page.get_by_role("link", name=f"Download PDF of {version.code}")
        expect(download).to_have_count(1)
        if view.phone:
            box = download.bounding_box()
            assert box["height"] >= 44 and box["y"] > view.viewport["height"] * 0.75, box
            expect(page.get_by_role("navigation", name="Quick actions")).to_be_visible()

    # The accession's Reports panel with the versions' links and the release.
    open_accession(page, recheck)
    inspect("recheck accession page")
    if view.phone:
        for version in (replaced, current):
            target_is_tall(page.get_by_role("link", name=f"PDF of {version.code}"))
    open_accession(page, first)
    expect(
        reports_panel(page).get_by_role("link", name=f"Release report for {first.number}")
    ).to_be_visible()
    inspect("first accession page")
    assert not problems, "\n".join(dict.fromkeys(problems))
    assert page.console_errors == []
