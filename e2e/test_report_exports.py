"""Run staff and client downloads for current and replaced synthetic reports."""

import csv
import io
import json
from pathlib import Path

import pytest
from conftest import View
from helpers import contrast_failures, sign_in, theme_samples
from playwright.sync_api import Page, expect
from test_reports import FIRST, RECHECK, accession_named, versions_of

from core.models import AccessRecord

pytestmark = pytest.mark.django_db(transaction=True)

FORMATS = {"JSON": ".json", "CSV": "-results.csv"}


def download(page, link, *, filename):
    expect(link).to_be_visible()
    with page.expect_download() as finished:
        link.click()
    saved = finished.value
    assert saved.suggested_filename == filename
    return Path(saved.path()).read_bytes()


def fits_and_matches_theme(page: Page, view: View):
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    expect(page.locator("html")).to_have_attribute("data-bs-theme", view.theme)
    assert not contrast_failures(theme_samples(page))


def assert_download_help(page: Page, task: str):
    """The page's help names its download task (`task`, the task's title)."""
    page.get_by_role("button", name="Help", exact=True).click()
    help_panel = page.get_by_role("dialog", name="Page documentation")
    expect(help_panel.get_by_text(task, exact=True)).to_be_visible()
    help_panel.get_by_role("button", name="Close documentation").click()
    expect(help_panel).to_be_hidden()


def assert_touch_target(link):
    size = link.bounding_box()
    assert size and size["height"] >= 44 and size["width"] >= 44


def test_staff_and_client_download_the_files_for_each_version(page: Page, demo, view: View):
    from django.urls import reverse

    recheck = accession_named(RECHECK)
    replaced, current = versions_of(recheck)
    sign_in(page, "demo_technologist", demo.password)

    exports = {}
    for version in (replaced, current):
        page.goto(reverse("reports:version", kwargs={"pk": version.pk}))
        expect(page.get_by_role("heading", level=1, name=f"Report {version.code}")).to_be_visible()
        fits_and_matches_theme(page, view)
        if version.pk == current.pk:
            assert_download_help(page, "Download the report or its data")
        for label, suffix in FORMATS.items():
            link = page.get_by_role("link", name=f"Download {label} of {version.code}", exact=True)
            if view.phone:
                assert_touch_target(link)
            exports[version.pk, label] = download(page, link, filename=f"{version.code}{suffix}")
        payload = json.loads(exports[version.pk, "JSON"])
        assert payload["schema"] == "vl.report-data/1"
        assert payload["report"]["code"] == version.code
        assert payload["report"]["kind"] == version.kind
        rows = list(csv.DictReader(io.StringIO(exports[version.pk, "CSV"].decode("utf-8-sig"))))
        assert rows and {row["report_number"] for row in rows} == {version.code}
        animals = {animal["place"]: animal for animal in payload["animals"]}
        specimens = {specimen["code"]: specimen for specimen in payload["specimens"]}
        for row in rows:
            animal = animals[specimens[row["specimen"]]["animal"]]
            assert (row["animal_place"], row["animal_number"], row["species"]) == (
                str(animal["place"]),
                animal["number"],
                animal["species"],
            )

    page.context.clear_cookies()
    sign_in(page, "demo_client", demo.password)
    submission = reverse("portal_reports:accession", kwargs={"pk": recheck.pk})
    page.goto(submission)
    expect(page.get_by_role("heading", level=1, name=recheck.number)).to_be_visible()
    fits_and_matches_theme(page, view)
    table = page.get_by_role("table", name="Report versions")
    if not view.phone:
        page.set_viewport_size({"width": 1024, "height": view.viewport["height"]})
        fits_and_matches_theme(page, view)
        page.set_viewport_size(view.viewport)
    assert_download_help(page, "Download report data or results")

    for version in (replaced, current):
        row = table.get_by_role("row").filter(
            has=page.get_by_role("rowheader", name=version.code, exact=True)
        )
        expect(row).to_contain_text("Current" if version.pk == current.pk else "Replaced")
        pdf = row.get_by_role("link", name=f"PDF of {version.code}", exact=True)
        actions = row.get_by_role("button", name="Actions", exact=True)
        expect(pdf).to_be_visible()
        if view.phone:
            assert_touch_target(pdf)
            assert_touch_target(actions)
            assert pdf.bounding_box()["y"] == actions.bounding_box()["y"]
        for label, suffix in FORMATS.items():
            link = row.get_by_role("link", name=f"{label} of {version.code}", exact=True)
            expect(link).to_be_hidden()
            actions.click()
            expect(actions).to_have_attribute("aria-expanded", "true")
            if view.phone:
                assert_touch_target(link)
            assert (
                download(page, link, filename=f"{version.code}{suffix}")
                == exports[version.pk, label]
            )
    expect(page.get_by_role("heading", level=1, name=recheck.number)).to_be_visible()

    unreleased = accession_named(FIRST)
    page.goto(reverse("portal_reports:accession", kwargs={"pk": unreleased.pk}))
    expect(page.get_by_text("No report released yet", exact=True)).to_be_visible()
    expect(page.get_by_role("button", name="Actions", exact=True)).to_have_count(0)

    records = list(AccessRecord.objects.filter(kind="file").values_list("capacity", "object_id"))
    for version in (replaced, current):
        assert records.count(("laboratory", str(version.pk))) == len(FORMATS)
        assert records.count(("client", str(version.pk))) == len(FORMATS)
    assert len(records) == 2 * 2 * len(FORMATS)
    assert page.console_errors == []


def test_a_different_client_cannot_request_report_data_by_address(page: Page, demo):
    from django.urls import reverse

    recheck = accession_named(RECHECK)
    sign_in(page, "demo_client_farm", demo.password)
    for version in versions_of(recheck):
        for label in FORMATS:
            route = reverse(f"portal_reports:{label.lower()}", kwargs={"pk": version.pk})
            missing = reverse(f"portal_reports:{label.lower()}", kwargs={"pk": 10**9})
            denied = page.request.get(route)
            assert denied.status == page.request.get(missing).status == 404
            assert "content-disposition" not in denied.headers
    assert not AccessRecord.objects.filter(kind="file").exists()


@pytest.fixture
def single_release_farm_submission(demo):
    """Seed another NORTH submission for just this test. The amended example keeps both copies."""
    from accessions.services import receive_accession
    from accounts.models import User
    from reports import seed

    farm = accession_named("DF-0912")
    desk = User.objects.get(username=seed.DESK)
    entrant = User.objects.get(username=seed.ENTRANT)
    reviewer = User.objects.get(username=seed.PATHOLOGIST)
    submission = receive_accession(
        actor=desk,
        submitter_id=farm.submitter_id,
        submitter_site=farm.submitter_site,
        client_reference="DF-SINGLE",
        purpose=farm.purpose,
        collected_on=farm.collected_on,
        received_at=farm.received_at,
        route=farm.route,
        history="Separate demonstration submission for a single preliminary release.",
        animals=[farm.subjects.get().animal],
    )
    serum = seed._specimen(entrant, submission, "SERUM")
    feces = seed._specimen(entrant, submission, "FECES")
    order = seed._order(desk, serum, "BVDV-PCR")
    seed._order(desk, feces, "FEC-FLOT")
    seed._finish(order, seed.BVDV, entrant, reviewer)
    seed._release(reviewer, submission)
    return submission


def test_single_version_actions_are_unclipped_and_return_keyboard_focus(
    page: Page, demo, view: View, single_release_farm_submission
):
    from django.urls import reverse

    dairy = single_release_farm_submission
    [version] = versions_of(dairy)
    sign_in(page, "demo_client_farm", demo.password)
    page.goto(reverse("portal_reports:accession", kwargs={"pk": dairy.pk}))
    table = page.get_by_role("table", name="Report versions")
    row = table.get_by_role("row").filter(
        has=page.get_by_role("rowheader", name=version.code, exact=True)
    )
    actions = row.get_by_role("button", name="Actions", exact=True)
    links = {
        label: table.get_by_role("link", name=f"{label} of {version.code}", exact=True)
        for label in FORMATS
    }

    for label, suffix in FORMATS.items():
        actions.press("ArrowDown")
        expect(actions).to_have_attribute("aria-expanded", "true")
        expect(links["JSON"]).to_be_focused()
        for name, link in links.items():
            assert link.evaluate("""element => {
                const rect = element.getBoundingClientRect();
                const x = rect.left + rect.width / 2;
                return [rect.top + 2, rect.bottom - 2].every(y =>
                    element.contains(document.elementFromPoint(x, y))
                );
            }"""), f"{name} is clipped or covered"
        if label == "CSV":
            links["JSON"].press("ArrowDown")
        expect(links[label]).to_be_focused()
        with page.expect_download() as finished:
            page.keyboard.press("Enter")
        assert finished.value.suggested_filename == f"{version.code}{suffix}"
        expect(actions).to_have_attribute("aria-expanded", "false")
        expect(actions).to_be_focused()
    assert AccessRecord.objects.filter(kind="file", object_id=version.pk).count() == 2
    assert page.console_errors == []
