"""Personal text, preservation of a draft and independent approval on seeded example data."""

import pytest
from conftest import View
from django.urls import reverse
from helpers import field, pick, sign_in, sign_out
from playwright.sync_api import Page, expect
from test_catalog import no_sideways_scroll, submit
from test_phone_layout import check

pytestmark = pytest.mark.django_db(transaction=True)


def layout(page, view, label):
    if not view.phone:
        no_sideways_scroll(page, view)
        return
    problems = []
    for width in (360, 430):
        page.set_viewport_size({**view.viewport, "width": width})
        check(page, f"{label} at {width}", problems)
    page.set_viewport_size(view.viewport)
    assert not problems, "\n".join(problems)


def test_snippet_to_signed_narrative(page: Page, demo, view: View):
    from accessions.order_models import OrderedTest
    from core.signoffs import intact
    from results.narrative_seed import CODE

    order = OrderedTest.objects.get(test__code=CODE)
    order_url = reverse("results:order", args=[order.pk])
    dialog = page.locator("#vr-form-dialog")
    main = page.get_by_role("main")
    sign_in(page, "demo_admin", demo.password)
    page.goto(reverse("results:snippets"))
    layout(page, view, "My snippets")
    page.get_by_role("link", name="New snippet", exact=True).first.click()
    expect(dialog).to_be_visible()
    field(dialog, "Title").fill("Example note")
    field(dialog, "Snippet text").fill("Private wording for this example.")
    layout(page, view, "New snippet")
    submit(page, "Create snippet")
    expect(main.get_by_role("heading", name="Example note", level=1)).to_be_visible()
    layout(page, view, "Snippet")
    main.get_by_role("link", name="Edit", exact=True).click()
    expect(field(dialog, "Title")).to_have_value("Example note")
    field(dialog, "Snippet text").fill("Revised example note.")
    field(dialog, "Reason").fill("Shorten the saved phrase.")
    submit(page, "Save changes")
    expect(main).to_contain_text("Shorten the saved phrase.")
    snippet_url = page.url

    page.goto(order_url)
    expect(main).to_contain_text("demonstration value")
    narrative = main.locator("td").filter(has=page.locator("dl.vr-narrative-sections"))
    expect(narrative.locator(".vr-status")).to_have_text(["Full report", "Demonstration value"])
    page.get_by_role("link", name="Enter results", exact=True).click()
    expect(dialog).to_be_visible()
    field(dialog, "Narrative comment").fill("")
    pick(field(dialog, "My snippets"), label="Example note")
    pick(field(dialog, "Insert into"), label="Narrative comment")
    dialog.get_by_role("button", name="Insert snippet", exact=True).press("Enter")
    expect(field(dialog, "Narrative comment")).to_have_value("Revised example note.")
    expect(field(dialog, "Narrative comment")).to_be_focused()
    pick(field(dialog, "Report content"), label="Diagnosis only")
    field(dialog, "Diagnoses").fill("")
    field(dialog, "Reason for changing saved values").fill("Updated the supplied text.")
    dialog.get_by_role("button", name="Save results").click()
    expect(dialog).to_contain_text("Enter at least one diagnosis")
    expect(field(dialog, "Diagnoses")).to_be_focused()
    expect(field(dialog, "Narrative comment")).to_have_value("Revised example note.")
    layout(page, view, "Enter narrative")
    field(dialog, "Diagnoses").fill("Maple\nRiver")
    submit(page, "Save results")
    expect(main).to_contain_text("Revised example note.")
    page.get_by_role("link", name="Mark complete", exact=True).click()
    expect(dialog).to_contain_text("Diagnosis only")
    submit(page, "Mark complete")
    page.goto(snippet_url)
    main.get_by_role("link", name="Retire snippet", exact=True).click()
    expect(dialog).to_be_visible()
    field(dialog, "Reason").fill("Retired after this report.")
    layout(page, view, "Retire snippet")
    submit(page, "Retire snippet")
    expect(main).to_contain_text("Snippet retired")
    sign_out(page, who=r"^(Demo |Account$)")

    sign_in(page, "demo_pathologist", demo.password)
    page.goto(reverse("results:review", args=[order.pk]))
    expect(main).to_contain_text("Revised example note.")
    expect(main).to_contain_text("Diagnosis only")
    sections = main.locator("dl.vr-narrative-sections")
    expect(sections.locator("dt")).to_contain_text(
        ["Gross description", "Microscopic description", "Diagnoses", "Narrative comment"]
    )
    expect(sections.get_by_role("term").filter(has_text="Narrative comment")).to_contain_text(
        "Not on the report"
    )
    expect(sections.get_by_role("list").get_by_role("listitem")).to_have_text(["Maple", "River"])
    layout(page, view, "Narrative sections")
    page.locator(".vr-topbar [data-vr-documentation-toggle]").click()
    tasks = page.locator("#vr-help-tasks")
    expect(tasks).to_be_visible()
    expect(tasks).to_contain_text("Approve a narrative order")
    page.keyboard.press("Escape")
    expect(tasks).not_to_be_visible()
    page.get_by_label("Sign out and approve", exact=True).check()
    page.get_by_role("button", name="Save review", exact=True).click()
    expect(main).to_contain_text("Enter your password again")
    expect(field(main, "Your password")).to_be_focused()
    layout(page, view, "Sign-out")
    field(main, "Your password").fill(demo.password)
    page.get_by_role("button", name="Save review", exact=True).click()
    expect(page).to_have_url(reverse("results:review-queue"))
    page.goto(order_url)
    expect(main).to_contain_text("Signed out")
    expect(main.get_by_role("link", name="Enter results")).to_have_count(0)
    assert intact(order.reviews.get().sign_off)
    layout(page, view, "Signed result")
    page.goto(reverse("reports:release", args=[order.accession_id]))
    expect(main).to_contain_text("Maple")
    expect(main).to_contain_text("River")
    expect(main).not_to_contain_text("Revised example note.")
    expect(main.locator(".vr-narrative-sections")).to_have_count(0)
    layout(page, view, "Printable narrative")
    assert page.console_errors == []
