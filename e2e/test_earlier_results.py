"""A repeat submission from the synthetic practice, at entry, review and release."""

import re

import pytest
from conftest import View
from helpers import contrast_failures, field, pick, sign_in, theme_samples
from playwright.sync_api import Page, expect
from test_phone_layout import check

pytestmark = pytest.mark.django_db(transaction=True)


def inspect(page, view, where):
    expect(page.locator("html")).to_have_attribute("data-bs-theme", view.theme)
    problems = list(contrast_failures(theme_samples(page)))
    if view.phone:
        for width in (360, 430, view.viewport["width"]):
            page.set_viewport_size({**view.viewport, "width": width})
            check(page, f"{where} {width}", problems)
    else:
        assert page.evaluate("document.documentElement.scrollWidth") <= view.viewport["width"]
    assert not problems, problems


def check_help(page, document, text, *, dialog=None):
    toggle = (
        dialog.get_by_role("button", name="Help", exact=True)
        if dialog is not None
        else page.locator(".vr-topbar [data-vr-documentation-toggle]")
    )
    toggle.click()
    drawer = page.locator("#vr-documentation")
    article = drawer.locator(f'[data-vr-documentation-id="{document}"]')
    expect(article).to_be_visible()
    expect(article).to_contain_text(text)
    drawer.get_by_role("button", name="Close documentation").click()
    expect(article).to_be_hidden()


def test_compare_and_include_earlier_results(page: Page, demo, view: View, mailoutbox):
    from reports.models import ReportVersion
    from reports.tests.earlier_examples import REFERENCE, repeat_submission

    urls = repeat_submission()
    sign_in(page, "demo_technologist", demo.password)
    page.goto(urls["animal"])
    panel = page.get_by_role("region", name="Accessions and earlier results")
    expect(panel.get_by_role("link", name=urls["report"])).to_be_visible()
    inspect(page, view, "Animal")
    check_help(page, "animals-animal-detail", "Find earlier results for one line")
    pick(field(panel, "Component"), label="BILE-ACIDS / PRE")
    panel.get_by_role("button", name="Apply").press("Enter")
    expect(panel.get_by_role("link", name="Clear filters")).to_be_visible()
    expect(panel).to_contain_text("6.8 µmol/L")
    expect(panel).not_to_contain_text("41.5 µmol/L")
    inspect(page, view, "Filtered animal")
    page.goto(urls["entry"])
    dialog = page.locator("#vr-form-dialog")
    expect(dialog).to_be_visible()
    expect(dialog.get_by_role("table", name="Earlier results")).to_contain_text(urls["report"])
    inspect(page, view, "Entry")
    check_help(page, "results-enter", "For a repeat submission", dialog=dialog)
    page.keyboard.press("Escape")
    page.context.clear_cookies()
    sign_in(page, "demo_pathologist", demo.password)
    page.goto(urls["review"])
    expect(page.get_by_role("table", name="Earlier results")).to_contain_text("41.5 µmol/L")
    inspect(page, view, "Review")
    check_help(page, "results-review", "Check an earlier value")
    page.goto(urls["release"])
    main = page.get_by_role("main")
    preview = main.get_by_role("button", name="Preview with earlier results")
    expect(preview).to_be_visible()
    expect(main).not_to_contain_text(urls["report"])
    inspect(page, view, "Release")
    check_help(page, "reports-release", "Include earlier results for the submitter")
    preview.press("Enter")
    expect(main).to_contain_text(urls["report"])
    inspect(page, view, "Preview")
    main.get_by_role("button", name="Remove earlier results").click()
    expect(preview).to_be_visible()
    expect(main).not_to_contain_text(urls["report"])
    preview.press("Enter")
    expect(main).to_contain_text("Included in this version")
    assert not ReportVersion.objects.filter(accession__client_reference=REFERENCE).exists()
    main.get_by_role("button", name="Release report", exact=True).click()
    expect(page).to_have_url(re.compile(r"/reports/versions/\d+/$"))
    expect(main.get_by_role("table", name=re.compile("^Earlier results"))).to_contain_text(
        urls["report"]
    )
    inspect(page, view, "Released version")
    check_help(page, "reports-version", "Identify a comparison on the report")
    assert not mailoutbox
    assert not page.console_errors
