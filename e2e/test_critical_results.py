"""From the dashboard to a call, a correction and the exact revision still covered."""

import re

import pytest
from conftest import View
from helpers import field, pick, sign_in
from playwright.sync_api import Locator, Page, expect
from test_calculated_results import help_for
from test_catalog import no_sideways_scroll, submit
from test_phone_layout import PHONES, check

pytestmark = pytest.mark.django_db(transaction=True)

QUEUE = "Critical results without a call"


def assert_card_text(page, view, selector):
    """A flex cell may clip the animal or break Revision across lines without page scroll."""
    assert page.locator(selector).count()
    for width in [360, 390, 430] if view.phone else [1280, 1366]:
        page.set_viewport_size({"width": width, "height": view.viewport["height"]})
        problems = page.locator(selector).evaluate_all(
            """cards => {
                const issues = [];
                for (const card of cards) {
                    const box = card.getBoundingClientRect();
                    const walker = document.createTreeWalker(card, NodeFilter.SHOW_TEXT);
                    const range = document.createRange();
                    while (walker.nextNode()) {
                        const node = walker.currentNode;
                        if (node.parentElement.closest('.visually-hidden')) continue;
                        for (const word of node.data.matchAll(/[a-zA-Z]{3,}/g)) {
                            range.setStart(node, word.index);
                            range.setEnd(node, word.index + word[0].length);
                            const rects = Array.from(range.getClientRects());
                            if (rects.length > 1 || rects.some(
                                r => r.left < box.left - 1 || r.right > box.right + 1
                            )) issues.push(word[0]);
                        }
                    }
                }
                return issues;
            }"""
        )
        assert not problems, (width, selector, problems)
    page.set_viewport_size(view.viewport)


def assert_order_link_target(page: Page, view: View, link: Locator):
    expect(link).to_be_visible()
    if view.phone:
        for phone in PHONES:
            page.set_viewport_size(phone)
            box = link.bounding_box()
            assert box is not None and box["height"] >= 44 and box["width"] >= 44, (phone, box)
        page.set_viewport_size(view.viewport)


def test_technologist_records_and_corrects_a_call(page: Page, demo, view: View):
    from django.urls import reverse

    from results.models import ResultCall

    sign_in(page, "demo_technologist", demo.password)
    page.locator("main").get_by_role("link", name=re.compile(QUEUE)).first.click()
    expect(page.get_by_role("heading", level=1, name=QUEUE)).to_be_visible()
    help_for(page, page.locator(".vr-topbar"), "Find a critical result without a recorded call")
    rows = page.locator("table.vr-table tbody tr")
    expect(rows).to_have_count(1)
    expect(rows.first).to_contain_text("Demonstration limits")
    expect(rows.first).to_contain_text("21.40")
    no_sideways_scroll(page, view)
    assert_card_text(page, view, "table.vr-table tbody td")
    rows.first.get_by_role("link", name=re.compile("call log")).click()
    expect(page.get_by_role("heading", level=1, name="Call log")).to_be_visible()
    help_for(page, page.locator(".vr-topbar"), "Check which results were given")
    expect(page.get_by_text("No calls recorded", exact=True)).to_be_visible()
    pending = page.get_by_role("region", name=QUEUE)
    assert_order_link_target(page, view, pending.get_by_role("link", name=re.compile(r"\bWBC\b")))
    page.get_by_role("link", name="Record call", exact=True).first.click()
    dialog = page.locator("#vr-form-dialog")
    expect(dialog).to_be_visible()
    recipient = field(dialog, "Spoke to")
    expect(recipient).to_be_focused()
    help_for(page, dialog, "Record one conversation")
    recipient.fill("Example Morgan West")
    pick(field(dialog, "Method"), label="Telephone")
    spoken = dialog.get_by_role("checkbox", name=re.compile("WBC"))
    spoken.press("Space")
    expect(spoken).to_be_checked()
    dialog.get_by_role("button", name="Record call", exact=True).click()
    expect(dialog.get_by_role("alert")).to_be_visible()
    expect(recipient).to_have_value("Example Morgan West")
    expect(spoken).to_be_checked()
    pick(field(dialog, "Did the recipient read the results back?"), label="No")
    submit(page, "Record call")
    expect(page.locator("main")).to_contain_text("Read back no")
    expect(page.locator("main")).to_contain_text("Example Morgan West")
    expect(page.locator("main")).to_contain_text("No critical results are waiting")
    no_sideways_scroll(page, view)
    history = page.get_by_role("region", name=re.compile("History"))
    assert_order_link_target(page, view, history.get_by_role("link", name=re.compile(r"\bWBC\b")))
    page.get_by_role("link", name=re.compile("Correct call")).click()
    expect(dialog).to_be_visible()
    expect(spoken).to_be_checked()
    pick(field(dialog, "Did the recipient read the results back?"), label="Yes")
    help_for(page, dialog, "Correct the recorded conversation")
    field(dialog, "Reason for correction").fill("Corrected the read-back entry.")
    submit(page, "Save correction")
    expect(history).to_contain_text("Read back yes")
    expect(history).to_contain_text("Read back no")
    expect(history).to_contain_text("Superseded")
    expect(history).to_contain_text("Corrected the read-back entry.")
    no_sideways_scroll(page, view)
    assert_card_text(page, view, ".vr-history-item")
    original, correction = ResultCall.objects.filter(recipient="Example Morgan West")
    assert correction.replaces_id == original.pk
    assert original.lines.get().revision_id == correction.lines.get().revision_id
    breadcrumb = page.get_by_role("navigation", name="Breadcrumb")
    accession_link = breadcrumb.get_by_role("link", name=original.accession.number, exact=True)
    breadcrumb.get_by_role("link", name="Accessions", exact=True).focus()
    page.keyboard.press("Tab")
    expect(accession_link).to_be_focused()
    page.keyboard.press("Enter")
    expect(page).to_have_url(re.compile(reverse("accessions:detail", args=[original.accession_id])))
    page.goto("/results/critical/")
    expect(page.get_by_text("No critical results waiting for a call", exact=True)).to_be_visible()
    assert page.console_errors == []


def test_direct_call_pages_keep_the_caller_and_accession_visible(page: Page, demo, view: View):
    from django.urls import reverse
    from django.utils import timezone

    from accounts.models import User
    from results.calls import record_call
    from results.models import Result

    caller = User.objects.get(username="demo_technologist")
    supervisor = User.objects.get(username="demo_supervisor")
    result = Result.objects.filter(component__code="WBC", critical_flag="high").earliest("pk")
    accession = result.order.accession
    call = record_call(
        actor=caller,
        accession_id=accession.pk,
        revision_ids=[result.revisions.get(number=result.revision).pk],
        recipient="Example Lee",
        called_at=timezone.now(),
        method="in_person",
        read_back=True,
    )
    sign_in(page, supervisor.username, demo.password)
    dialog = page.locator("#vr-form-dialog")
    for name, args, title, person in (
        ("record-call", [accession.pk], "Record call", supervisor),
        ("correct-call", [accession.pk, call.pk], "Correct call", caller),
    ):
        path = reverse(f"results:{name}", args=args)
        expected = (
            f"Accession {accession.number} · Caller {person.get_full_name() or person.username}"
        )
        if name == "correct-call":
            expected += f" · Correcting call {call.pk}"
        page.goto(path)
        for refresh in (False, True):
            if refresh:
                page.reload()
            expect(dialog).to_be_visible()
            expect(dialog.locator("#vr-form-title")).to_have_text(title)
            intro = dialog.locator(".vr-page-intro")
            expect(intro).to_be_visible()
            expect(intro).to_have_text(expected)
            expect(field(dialog, "Spoke to")).to_be_visible()
            no_sideways_scroll(page, view)
        if view.phone:
            problems = []
            for phone in PHONES:
                page.set_viewport_size(phone)
                check(page, f"{title} at {phone['width']}px", problems)
            assert not problems, "\n".join(problems)
            page.set_viewport_size(view.viewport)
    assert page.console_errors == []
