"""The two management roles document prior contacts and publish conditions on real pages."""

import re

import pytest
from conftest import View
from django.urls import reverse
from helpers import field, sign_in
from playwright.sync_api import Page, expect

pytestmark = pytest.mark.django_db(transaction=True)


def link(page, label):
    return page.get_by_role("link", name=label, exact=True).first


def submit(scope, label):
    scope.get_by_role("button", name=label, exact=True).click()


def fits(page, view):
    assert page.evaluate("document.documentElement.scrollWidth") <= view.viewport["width"]


def test_prior_contact_correction_and_withdrawal(page: Page, view: View, sign_in_as):
    from conditions.models import Notification

    sign_in_as("supervisor")
    pending = page.locator('.vr-figure[data-figure="conditions.pending"] .vr-queue-link')
    expect(pending).to_contain_text("Oldest review")
    pending.click()
    expect(page).to_have_url(re.compile(r"[?&]status=pending"))
    fits(page, view)
    row = page.locator(".vr-row-link").filter(has_text="Demonstration record A").first
    identifiers = page.locator("tr").filter(has=row).locator("td:has(.vr-id)")
    if view.phone:
        page.set_viewport_size({**view.viewport, "width": 360})
        # Exercise a long prefix without changing the saved demonstration records.
        identifiers.locator(".vr-id, .vr-muted").evaluate_all(
            "nodes => nodes.forEach(node => node.prepend('WWWW'))"
        )
    accession = identifiers.locator(".vr-id").bounding_box()
    specimen = identifiers.locator(".vr-muted").bounding_box()
    assert specimen["y"] >= accession["y"] + accession["height"] - 1
    assert identifiers.evaluate("cell => cell.scrollWidth <= cell.clientWidth")
    page.set_viewport_size(view.viewport)
    row.click()
    trigger = link(page, "Record notification")
    trigger.press("Enter")
    dialog = page.locator("#vr-form-dialog")
    expect(field(dialog, "Authority notified")).to_be_focused()
    page.keyboard.press("Escape")
    expect(dialog).to_be_hidden()
    expect(trigger).to_be_focused()
    trigger.click()
    dialog.locator("[data-vr-documentation-toggle]").click()
    help_panel = page.locator("#vr-documentation")
    expect(help_panel.locator("[data-vr-documentation-id]")).to_have_attribute(
        "data-vr-documentation-id", "conditions-notification"
    )
    submit(help_panel, "Close documentation")
    expect(field(dialog, "Authority notified")).to_have_value("Example records office")
    field(dialog, "Person reached").fill("Synthetic recipient")
    field(dialog, "Notified by").fill("Example staff member")
    field(dialog, "Channel").fill("Example call")
    field(dialog, "Time notified").fill("2025-01-06 09:15")
    field(dialog, "Follow-up").fill("No further correspondence recorded.")
    submit(dialog, "Record notification")
    case = field(dialog, "Case class")
    expect(case).to_have_attribute("aria-invalid", "true")
    expect(case).to_be_focused()
    expect(field(dialog, "Time notified")).to_have_value("2025-01-06 09:15")
    expect(field(dialog, "Person reached")).to_have_value("Synthetic recipient")
    fits(page, view)
    case.fill("Example class")
    submit(dialog, "Record notification")
    expect(dialog).to_be_hidden()
    link(page, "Correct notification").click()
    expect(field(dialog, "Person reached")).to_have_value("Synthetic recipient")
    field(dialog, "Person reached").fill("Revised recipient")
    field(dialog, "Reason for the change").fill("Corrected a spelling error.")
    submit(dialog, "Correct notification")
    expect(dialog).to_be_hidden()
    link(page, "Withdraw notification record").click()
    field(dialog, "Reason for the change").fill("Entered against the wrong record.")
    submit(dialog, "Withdraw notification record")
    expect(dialog).to_be_hidden()
    expect(trigger).to_be_visible()
    for text in ("Synthetic recipient", "Revised recipient", "Entered against the wrong record."):
        expect(page.locator("main")).to_contain_text(text)
    assert list(
        Notification.objects.filter(match__code="DEMO-A")
        .order_by("pk")
        .values_list("action", flat=True)
    ) == ["record", "correct", "withdraw"]
    fits(page, view)
    assert page.console_errors == []


def test_publish_revise_and_retire(page: Page, view: View, sign_in_as):
    from conditions.models import Condition

    sign_in_as("admin")
    page.goto(reverse("conditions:condition-list"))
    link(page, "New condition").click()
    component = Condition.objects.get(code="DEMO-A").component
    page.goto(reverse("conditions:component-list") + "?q=" + component.code)
    select = reverse("conditions:condition-create", args=[component.pk])
    page.locator(f'a.vr-row-link[href="{select}"]').click()
    dialog = page.locator("#vr-form-dialog")
    for label, value in (
        ("Condition code", "EXAMPLE"),
        ("Condition name", "Synthetic register entry"),
        ("List version", "First edition"),
        ("Category", "Example category"),
        ("Authority to notify", "Example records office"),
        ("Target time", "60"),
        ("Source", "Example local register, 2025"),
        ("Matching values", "1\n1"),
    ):
        field(dialog, label).fill(value)
    submit(dialog, "Publish condition")
    alternatives = field(dialog, "Matching values")
    expect(alternatives).to_have_attribute("aria-invalid", "true")
    expect(alternatives).to_be_focused()
    expect(alternatives).to_have_value("1\n1")
    fits(page, view)
    alternatives.fill("1\n<1")
    submit(dialog, "Publish condition")
    expect(dialog).to_be_hidden()
    link(page, "Revise condition").click()
    expect(field(dialog, "List version")).to_have_value("First edition")
    field(dialog, "List version").fill("Second edition")
    field(dialog, "Reason for the revision").fill("Updated source register.")
    submit(dialog, "Publish condition")
    expect(dialog).to_be_hidden()
    link(page, "Retire condition").click()
    field(dialog, "Reason for retirement").fill("Entry discontinued.")
    submit(dialog, "Retire condition")
    expect(dialog).to_be_hidden()
    expect(page.locator("main")).to_contain_text("Inactive")
    link(page, "Revision 1").click()
    expect(page.locator("main")).to_contain_text("Earlier revision")
    expect(page.locator("main")).to_contain_text("First edition")
    expect(link(page, "Revise condition")).to_have_count(0)
    link(page, "Current revision").click()
    expect(link(page, "Revise condition")).to_be_visible()
    fits(page, view)
    assert page.console_errors == []


def test_withdraw_with_no_script(browser, browser_context_args, demo):
    from conditions.models import Match

    with browser.new_context(**browser_context_args, java_script_enabled=False) as context:
        page = context.new_page()
        sign_in(page, "demo_admin", demo.password)
        match = Match.objects.get(code="DEMO-B", entries__isnull=False)
        page.goto(reverse("conditions:match-detail", args=[match.pk]))
        link(page, "Withdraw notification record").click()
        field(page, "Reason for the change").fill("Example administrative correction.")
        submit(page, "Withdraw notification record")
        expect(link(page, "Record notification")).to_be_visible()
        expect(page.locator("main")).to_contain_text("Example administrative correction.")


@pytest.mark.parametrize("dialog_policy", [True, False])
def test_a_two_line_value_matches_across_dialog_and_native_forms(
    browser, browser_context_args, demo, dialog_policy
):
    from accounts.models import User
    from catalog.models import ResultKind
    from conditions.models import Match
    from results.models import Result
    from results.tests.conftest import complete, review

    saved = Result.objects.get(
        order__status="in_progress", order__reviews__decision="returned", kind=ResultKind.TEXT
    )
    wording = "Synthetic entry\nExample register"
    with browser.new_context(**browser_context_args, java_script_enabled=dialog_policy) as context:
        page = context.new_page()
        sign_in(page, "demo_supervisor", demo.password)
        page.goto(reverse("conditions:condition-create", args=[saved.component_id]))
        scope = page.locator("#vr-form-dialog") if dialog_policy else page
        for label, text in (
            ("Condition code", "LINES"),
            ("Condition name", "Text example"),
            ("List version", "Example edition"),
            ("Category", "Example register"),
            ("Authority to notify", "Example records office"),
            ("Target time", "15"),
            ("Source", "Synthetic local register, 2025"),
            ("Matching value", wording),
        ):
            field(scope, label).fill(text)
        submit(scope, "Publish condition")
        expect(link(page, "Revise condition")).to_be_visible()

    with browser.new_context(
        **browser_context_args, java_script_enabled=not dialog_policy
    ) as context:
        page = context.new_page()
        sign_in(page, "demo_technologist", demo.password)
        page.goto(reverse("results:enter", args=[saved.order_id]))
        scope = page if dialog_policy else page.locator("#vr-form-dialog")
        field(scope, saved.component.name).fill(wording)
        field(scope, "Reason for changing saved values").fill("Administrative spelling correction.")
        submit(scope, "Save results")
        expect(link(page, "Mark complete")).to_be_visible()
    complete(User.objects.get(username="demo_technologist"), saved.order)
    review(User.objects.get(username="demo_supervisor"), saved.order)
    match = Match.objects.get(code="LINES")
    texts = (match.rule.value, match.result_revision.value_text)
    assert {text.replace("\r\n", "\n") for text in texts} == {wording}
    assert texts[0] != texts[1]
