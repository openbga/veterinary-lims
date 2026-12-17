"""Administrative history on the sealed demonstration's existing fictional records."""

import re
from datetime import timedelta

import pytest
from django.urls import reverse
from django.utils import timezone
from helpers import field, pick
from playwright.sync_api import expect

from accessions.days import day_start
from core.seeding import clock
from retention.demo import example
from retention.models import Event, Kind, RetentionClass, Schedule

pytestmark = pytest.mark.django_db(transaction=True)


def fits(page, view):
    """Check the page and individual stacked values, including grouped status or class text."""
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    assert page.locator(".vr-table-wrap").evaluate_all(
        "rows => rows.every(el => el.scrollWidth <= el.clientWidth + 1)"
    )
    if view.phone:
        assert page.locator("table.vr-table tbody td").evaluate_all(
            """cells => cells.every(cell => !cell.clientWidth ||
                (cell.scrollWidth <= cell.clientWidth + 1 &&
                 [...cell.children].every(child =>
                    child.getBoundingClientRect().right <=
                        cell.getBoundingClientRect().right + 1)))"""
        )


def check_help(page, route, dialog=None):
    trigger = (dialog or page.locator(".vr-topbar")).locator("[data-vr-documentation-toggle]")
    trigger.click()
    panel = page.locator("#vr-documentation")
    expect(panel).to_be_visible()
    expect(panel.locator("[data-vr-documentation-id]")).to_have_attribute(
        "data-vr-documentation-id", f"retention-{route}"
    )
    panel.get_by_role("button", name="Close documentation").click()
    expect(panel).to_be_hidden()
    expect(trigger).to_be_focused()


def activate(page, name):
    link = page.get_by_role("link", name=name, exact=True)
    link.focus()
    link.press("Enter")
    dialog = page.locator("#vr-form-dialog")
    expect(dialog).to_be_visible()
    expect(dialog.get_by_role("heading", name=name, level=2)).to_be_visible()
    return dialog


def submit(dialog, name):
    dialog.get_by_role("button", name=name, exact=True).press("Enter")


def test_due_record_and_correction(page, view, sign_in_as):
    schedule = example(days=1, positive_days=3, positive=False, occurred_at=timezone.now())
    if view.phone:
        page.set_viewport_size({"width": 360, "height": 780})
    occurrence = day_start(schedule.due_on) + timedelta(hours=12)
    with clock(occurrence + timedelta(hours=2)):
        sign_in_as("technologist")
        tile = page.locator('[data-figure="retention.due"]')
        expect(tile).to_contain_text(f"Oldest due {schedule.due_on}")
        expect(tile.locator(".vr-queue-count")).to_contain_text("1")
        tile.get_by_role("link").press("Enter")
        expect(page).to_have_url(re.compile(r"/retention/\?state=due$"))
        expect(page.locator("table tbody tr")).to_have_count(1)
        expect(page.locator("table tbody tr")).to_contain_text("DEMO-REF-7")
        fits(page, view)
        check_help(page, "queue")
        link = page.locator("th[scope=row] a.vr-row-link")
        expect(link).to_contain_text(schedule.specimen.code)
        link.press("Enter")
        expect(page.get_by_role("heading", name="Retention record", exact=True)).to_be_visible()
        expect(page.get_by_role("link", name="Review retention")).to_have_count(0)
        fits(page, view)
        check_help(page, "detail")
        dialog = activate(page, "Record location")
        check_help(page, "location", dialog)
        page.keyboard.press("Escape")
        expect(dialog).to_be_hidden()
        dialog = activate(page, "Record disposal")
        check_help(page, "disposal", dialog)
        field(dialog, "Event date and time").fill(
            (occurrence + timedelta(days=1)).strftime("%Y-%m-%d %H:%M")
        )
        submit(dialog, "Record disposal")
        expect(dialog.get_by_text("This time is in the future.").first).to_be_visible()
        field(dialog, "Event date and time").fill(occurrence.strftime("%Y-%m-%d %H:%M"))
        submit(dialog, "Record disposal")
        expect(dialog).to_be_hidden()
        expect(page.locator(".vr-page-meta")).to_contain_text("Disposal recorded")
        fits(page, view)
        saved = Event.objects.get(kind=Kind.DISPOSAL)
        assert saved.occurred_at == occurrence and saved.recorded_at > occurrence
        page.context.clear_cookies()
        sign_in_as("supervisor")
        page.goto(reverse("retention:detail", args=[schedule.specimen_id]))
        dialog = activate(page, "Withdraw disposal entry")
        check_help(page, "withdraw", dialog)
        field(dialog, "Reason").fill("Example entered against the wrong record")
        submit(dialog, "Withdraw disposal entry")
        expect(dialog).to_be_hidden()
        expect(page.locator(".vr-page-meta")).to_contain_text("Due today")
        expect(page.locator(".vr-timeline")).to_contain_text("Disposal entry withdrawn")
        assert Event.objects.get(kind=Kind.WITHDRAWAL).corrects == saved
        assert not page.console_errors


def test_classes_and_review(page, view, sign_in_as):
    schedule = example(days=1, positive_days=3, positive=False, occurred_at=timezone.now())
    if view.phone:
        page.set_viewport_size({"width": 360, "height": 780})
    sign_in_as("supervisor")
    page.goto("/retention/classes/?configured=yes")
    fits(page, view)
    check_help(page, "classes")
    page.locator("table tbody tr th a").first.press("Enter")
    check_help(page, "class-detail")
    dialog = activate(page, "Set retention class")
    check_help(page, "set-class", dialog)
    field(dialog, "Class name").fill("Example replacement")
    field(dialog, "Standard period").fill("4")
    field(dialog, "Reason").fill("Example revision")
    submit(dialog, "Set retention class")
    expect(field(dialog, "Positive period")).to_be_focused()
    expect(field(dialog, "Class name")).to_have_value("Example replacement")
    field(dialog, "Positive period").fill("9")
    submit(dialog, "Set retention class")
    expect(dialog).to_be_hidden()
    expect(page.locator(".vr-timeline")).to_contain_text("Example replacement")
    assert RetentionClass.objects.count() == 2
    fits(page, view)
    page.goto(reverse("retention:detail", args=[schedule.specimen_id]))
    expect(page.locator(".vr-page-meta")).to_contain_text("Needs review")
    dialog = activate(page, "Review retention")
    check_help(page, "review", dialog)
    pick(dialog.locator("select").first, "positive")
    field(dialog, "Reason").fill("Example classification")
    submit(dialog, "Review retention")
    expect(dialog).to_be_hidden()
    expect(page.locator(".vr-timeline")).to_contain_text("positive · 9 days")
    assert Schedule.objects.count() == 2
    opener = page.get_by_role("link", name="Correct location")
    dialog = activate(page, "Correct location")
    check_help(page, "correct-location", dialog)
    page.keyboard.press("Escape")
    expect(dialog).to_be_hidden()
    expect(opener).to_be_focused()
    fits(page, view)
    assert not page.console_errors
