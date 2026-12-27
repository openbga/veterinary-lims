"""An administrator hands off two synthetic versions and requests the earlier files again."""

import pytest
from accessibility import Review
from conftest import View
from django.urls import reverse
from helpers import field, sign_in
from playwright.sync_api import Page, expect
from test_form_dialog import EXPORT_RESEND, assert_direct_form_dialog
from test_panel_spacing import CHECK
from test_phone_layout import check
from test_report_exports import download, fits_and_matches_theme

from accessions.tests.conftest import PASSWORD
from exports.models import Dispatch
from exports.outbox import attempt
from exports.tests.conftest import *  # noqa: F403
from jobs.runner import run
from reports.tests.conftest import finish, release

pytestmark = pytest.mark.django_db(transaction=True)

# A sealed demonstration cannot have a handoff, so test_accessibility leaves these pages to
# test_handoff_pages_are_accessible, which checks them on an ordinary synthetic release.
HANDOFF_PAGES = {("exports:detail", "exports-detail"), (EXPORT_RESEND, "exports-resend")}


def layout(page: Page, view: View, where: str):
    fits_and_matches_theme(page, view)
    if not view.phone:
        assert not page.evaluate(CHECK)["problems"]
        for width in (1280, 1440):
            page.set_viewport_size({**view.viewport, "width": width})
            assert page.locator(".vr-table-wrap").evaluate_all(
                "wraps => wraps.every(w => w.scrollWidth <= w.clientWidth + 1)"
            )
        page.set_viewport_size(view.viewport)
    else:
        problems = []
        for width in (360, 390, 430):
            page.set_viewport_size({**view.viewport, "width": width})
            check(page, f"{where} at {width}px", problems)
        page.set_viewport_size(view.viewport)
        assert not problems


def files(page, dispatch):
    return [
        download(
            page,
            page.get_by_role("link", name=label, exact=True),
            filename=f"dispatch-{dispatch.pk}-{part}.json",
        )
        for label, part in (("Download JSON", "report"), ("Download code maps", "maps"))
    ]


def test_local_handoff_and_resend(
    page: Page, view: View, administrator, reviewed_order, second, tech, releaser, accession
):
    sign_in(page, administrator.username, PASSWORD)
    page.goto(reverse("exports:outbox"))
    expect(page.get_by_text("No dispatches yet", exact=True)).to_be_visible()
    page.get_by_role("navigation", name="Export outbox").get_by_role("link", name="Targets").click()
    new = page.get_by_role("link", name="New target", exact=True).first
    new.press("Enter")
    dialog = page.locator("#vr-form-dialog")
    expect(field(dialog, "Target code")).to_be_focused()
    expect(field(dialog, "Enable local handoff")).not_to_be_checked()
    page.keyboard.press("Escape")
    expect(new).to_be_focused()
    new.press("Enter")
    field(dialog, "Target code").fill("WAREHOUSE")
    field(dialog, "Code system").fill("Example terms")
    field(dialog, "Code system").press("Tab")
    layout(page, view, "new-target")
    dialog.get_by_role("button", name="Create target").click()
    expect(page.get_by_role("heading", level=1, name="WAREHOUSE")).to_be_visible()
    expect(page.get_by_text("Disabled", exact=True).first).to_be_visible()
    page.get_by_role("link", name="Edit", exact=True).click()
    expect(field(dialog, "Target code")).to_be_disabled()
    field(dialog, "Enable local handoff").check()
    field(dialog, "Reason").fill("Keep future copies for the laboratory")
    dialog.get_by_role("button", name="Save changes").click()
    expect(page.get_by_text("Revision 2", exact=True).first).to_be_visible()
    layout(page, view, "target")

    first = release(releaser, accession).version
    original = Dispatch.objects.get()
    finish(second, tech, releaser)
    latest = release(releaser, accession).version
    page.goto(reverse("exports:outbox"))
    row = page.get_by_role("row").filter(has_text=first.code)
    expect(row.get_by_text("Replaced", exact=True)).to_be_visible()
    expect(row.get_by_role("link", name=f"Replaced by {latest.code}")).to_be_visible()
    assert row.locator("td, th").evaluate_all(
        "cells => cells.every(cell => cell.querySelectorAll('a').length <= 1)"
    )
    report = row.get_by_role("link", name=first.code, exact=True)
    expect(report).to_be_visible()
    assert report.evaluate("link => link.scrollWidth <= link.clientWidth")
    expect(row).to_contain_text("Waiting")
    layout(page, view, "dispatches")
    row.get_by_role("link", name=str(original), exact=True).click()
    expect(page.get_by_role("button", name="Resend export")).to_be_disabled()
    expect(page.get_by_role("link", name="Download JSON")).to_have_count(0)
    (job,) = run(only=["dispatch_exports"])
    assert job.counts["handed_off"] == 2
    page.reload()
    expect(page.get_by_text("Local receipt", exact=True)).to_be_visible()
    expect(page.get_by_role("link", name=latest.code)).to_be_visible()
    layout(page, view, "receipt")
    page.get_by_role("button", name="Help", exact=True).click()
    help_panel = page.get_by_role("dialog", name="Page documentation")
    expect(help_panel.get_by_text("Download the original files", exact=True)).to_be_visible()
    help_panel.get_by_role("button", name="Close documentation").click()
    expect(help_panel).to_be_hidden()
    previous = files(page, original)
    assert previous == [original.export.payload, original.export.maps]

    page.get_by_role("link", name="Resend export", exact=True).press("Enter")
    expect(field(dialog, "Reason")).to_be_focused()
    expect(dialog).to_contain_text("A resend uses the earlier version")
    expect(dialog.get_by_role("link", name=latest.code)).to_be_visible()
    field(dialog, "Reason").fill("   ")
    dialog.get_by_role("button", name="Resend export").click()
    expect(dialog).to_contain_text("This field is required")
    field(dialog, "Reason").fill("Verify the earlier copy after archive maintenance")
    layout(page, view, "resend")
    dialog.get_by_role("button", name="Resend export").click()
    expect(page.get_by_text("Resend queued for local handoff.", exact=True)).to_be_visible()
    later = Dispatch.objects.get(previous=original)
    (job,) = run(only=["dispatch_exports"])
    assert job.counts["handed_off"] == 1
    page.reload()
    expect(page.get_by_role("link", name=str(original), exact=True)).to_be_visible()
    assert files(page, later) == previous
    assert page.console_errors == []


@pytest.fixture
def local_handoff(queued):
    """Use a real handoff on an ordinary synthetic release, outside the demonstration seed."""
    assert attempt(queued.pk) == "handed_off"
    queued.refresh_from_db()
    return queued


def test_resend_dialog_opens_directly_and_cancel_returns_to_receipt(
    page: Page, administrator, local_handoff
):
    sign_in(page, administrator.username, PASSWORD)
    path = reverse(EXPORT_RESEND, args=[local_handoff.pk])
    assert_direct_form_dialog(page, EXPORT_RESEND, path)
    expect(page).to_have_url(reverse("exports:detail", args=[local_handoff.pk]))
    expect(page.get_by_text("Local receipt", exact=True)).to_be_visible()
    assert not Dispatch.objects.filter(previous=local_handoff).exists()
    assert page.console_errors == []


def test_handoff_pages_are_accessible(page: Page, view: View, administrator, local_handoff):
    review = Review(page, view)
    sign_in(page, administrator.username, PASSWORD)
    for name, _guide in sorted(HANDOFF_PAGES):
        review.visit(name, local_handoff.pk)
    # The outbox is empty in the demonstration; here it lists the handoff.
    review.visit("exports:outbox")
    expect(page.get_by_role("link", name=str(local_handoff), exact=True)).to_be_visible()
    review.finish()
    assert review.visited > HANDOFF_PAGES
