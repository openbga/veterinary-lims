"""A portal account changes report emails. The demonstration keeps every notice unsent."""

import re

import pytest
from conftest import View
from helpers import contrast_failures, sign_in, sign_out, theme_samples
from playwright.sync_api import Page, expect

pytestmark = pytest.mark.django_db(transaction=True)


def test_report_emails_and_demo_suppression(page: Page, demo, view: View, mailoutbox):
    from jobs.models import Notice, NoticeStatus, NotSentReason
    from reports.models import ReportNoticePreference, ReportVersion
    from reports.notices import TOPIC

    sign_in(page, "demo_client", demo.password)
    nav = page.get_by_role("navigation", name="Portal")
    link = nav.get_by_role("link", name="Preferences")
    expect(link).to_be_visible()
    if view.phone:
        for width in (360, 430, view.viewport["width"]):
            page.set_viewport_size({**view.viewport, "width": width})
            box = link.bounding_box()
            assert box and box["height"] >= 44 and box["x"] + box["width"] <= width
            assert page.evaluate("document.documentElement.scrollWidth") <= width
    link.focus()
    page.keyboard.press("Enter")
    dialog = page.get_by_role("dialog", name="Preferences")
    choice = dialog.get_by_role("checkbox", name="Email me when a report is ready")
    expect(choice).to_be_checked()
    expect(dialog).to_contain_text("Email is off")
    assert not contrast_failures(theme_samples(page))
    assert page.evaluate("document.documentElement.scrollWidth") <= view.viewport["width"]
    dialog.get_by_role("button", name="Help").click()
    article = page.locator('#vr-documentation [data-vr-documentation-id="portal-preferences"]')
    expect(article).to_be_visible()
    expect(article).to_contain_text("Stop report emails")
    page.keyboard.press("Escape")
    expect(article).not_to_be_visible()
    choice.focus()
    page.keyboard.press("Space")
    expect(choice).not_to_be_checked()
    save = dialog.get_by_role("button", name="Save preferences")
    save.focus()
    page.keyboard.press("Enter")
    expect(page.get_by_text("Report emails turned off for this account.")).to_be_visible()
    assert ReportNoticePreference.objects.get().enabled is False
    link.click()
    expect(choice).not_to_be_checked()
    choice.check()
    save.click()
    expect(page.get_by_text("Report emails turned on for this account.")).to_be_visible()
    assert ReportNoticePreference.objects.get().enabled is True
    sign_out(page, who=r"^Account$" if view.phone else r"^Demo ")
    sign_in(page, "demo_admin", demo.password)
    page.goto("/lab/scheduled-jobs/")
    panel = page.get_by_role("region", name="Email notices")
    # The four original releases, the farm's herd among them, still have eight suppressed
    # notices. The farm's amendment reaches the same two recipients and stays unsent as well.
    suppressed = Notice.objects.filter(
        topic=TOPIC,
        status=NoticeStatus.NOT_SENT,
        not_sent_reason=NotSentReason.MAIL_OFF,
        attempts=0,
        sent_at__isnull=True,
    )
    originals = ReportVersion.objects.filter(amendment__isnull=True)
    amended = ReportVersion.objects.filter(amendment__isnull=False)
    assert suppressed.filter(object_id__in=originals.values("pk")).count() == 8
    assert suppressed.filter(object_id__in=amended.values("pk")).count() == 2
    expect(panel).to_contain_text(re.compile(r"Report ready\s*Not sent\s*10 in the last 7 days"))
    expect(panel).to_contain_text("Email is off on this deployment")
    expect(panel).to_contain_text("Account notice")
    expect(panel).to_contain_text("DemonstrationFailure")
    assert "@" not in panel.inner_text()
    assert page.evaluate("document.documentElement.scrollWidth") <= view.viewport["width"]
    assert not contrast_failures(theme_samples(page))
    assert not mailoutbox and page.console_errors == []
