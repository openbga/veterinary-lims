"""Catalog CSV handoff, retry and correction on the isolated demo database."""

import pytest
from conftest import View
from django.urls import reverse
from helpers import contrast_failures, field, theme_samples
from playwright.sync_api import Page, expect
from test_panel_spacing import CHECK
from test_phone_layout import check

from catalog.models import Unit
from core.models import AuditEvent

pytestmark = pytest.mark.django_db(transaction=True)


def inspect_layout(page, view, stage):
    expect(page.locator("html")).to_have_attribute("data-bs-theme", view.theme)
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    for table in page.locator("#vr-form-dialog .vr-table-wrap:visible").all():
        assert table.evaluate("el => el.scrollWidth <= el.clientWidth + 1"), stage
    problems = contrast_failures(theme_samples(page))
    if view.phone:
        check(page, stage, problems)
    else:
        problems.extend(page.evaluate(CHECK)["problems"])
    assert not problems, (stage, problems)


def test_catalog_file_preview_refusal_commit_and_correction(page: Page, view: View, sign_in_as):
    sign_in_as("supervisor")
    page.goto(reverse("catalog:csv"))
    expect(page.get_by_role("heading", level=1)).to_have_text("Catalog CSV files")
    inspect_layout(page, view, "overview")
    with page.expect_download() as downloaded:
        page.get_by_role("link", name="Starter for units", exact=True).click()
    data = downloaded.value.path().read_bytes()
    assert b"invented example" in data

    dialog = page.locator("#vr-form-dialog")
    button = page.get_by_role("link", name="Import units", exact=True)
    button.press("Enter")
    expect(dialog.locator("#vr-form-title")).to_have_text("Import units")
    dialog.get_by_role("button", name="Help", exact=True).click()
    help_panel = page.locator("#vr-documentation")
    expect(help_panel.get_by_role("heading", level=2)).to_have_text("Import units")
    help_panel.get_by_text("Columns and rules", exact=True).click()
    expect(help_panel.get_by_text("ucum_code", exact=True)).to_be_visible()
    help_panel.get_by_role("button", name="Close documentation").click()
    expect(dialog.get_by_role("button", name="Help", exact=True)).to_be_focused()

    def preview(content):
        dialog.locator("input[type=file]").set_input_files(
            {"name": "sample.csv", "mimeType": "text/csv", "buffer": content}
        )
        dialog.get_by_role("button", name="Preview", exact=True).click()

    save = dialog.get_by_role("button", name="Import file", exact=True)
    preview(data.replace(b"true", b"maybe"))
    expect(dialog.get_by_text("Rows refused", exact=True)).to_be_visible()
    expect(dialog).to_contain_text("is_active must be true or false.")
    expect(save).to_have_count(0)
    inspect_layout(page, view, "refusal")

    preview(data)
    expect(save).to_be_enabled()
    expect(dialog).to_contain_text("Ready to import")
    assert not Unit.objects.filter(code="EX-U").exists()
    inspect_layout(page, view, "preview")
    save.click()
    expect(dialog).to_be_hidden()
    expect(page.get_by_text("Units imported.", exact=False)).to_be_visible()
    unit = Unit.objects.get(code="EX-U")
    with page.expect_download() as exported:
        page.get_by_role("link", name="Export units", exact=True).click()
    assert b"EX-U,exU" in exported.value.path().read_bytes()

    button.click()
    preview(data)
    expect(dialog.get_by_text("No changes", exact=True)).to_be_visible()
    expect(save).to_have_count(0)
    description = "Updated example " + "X" * 104
    preview(data.replace(b"Invented unit", description.encode()))
    expect(save).to_be_enabled()
    expect(dialog).to_contain_text("from Invented unit to Updated example")
    inspect_layout(page, view, "correction")
    save.click()
    reason = field(dialog, "Reason for changes")
    expect(reason).to_have_attribute("aria-invalid", "true")
    expect(reason).to_be_focused()
    reason.fill("Correct the example")
    save.press("Enter")
    expect(dialog).to_be_hidden()
    unit.refresh_from_db()
    assert unit.description == description
    assert (
        AuditEvent.objects.get(action="unit.updated", object_id=str(unit.pk)).reason
        == "Correct the example"
    )
    assert page.console_errors == []
