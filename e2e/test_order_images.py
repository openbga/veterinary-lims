"""Use a seeded order to check the print choice, review and released image."""

import re

import pytest
from conftest import View
from django.urls import reverse
from helpers import field, sign_in, sign_out
from playwright.sync_api import Page, expect
from test_catalog import submit
from test_narrative_results import layout

pytestmark = pytest.mark.django_db(transaction=True)


def check_dialog_help(page, guide, text):
    trigger = page.locator("#vr-form-dialog [data-vr-documentation-toggle]")
    trigger.press("Enter")
    panel = page.locator("#vr-documentation")
    expect(panel).to_be_visible()
    expect(panel.locator("[data-vr-documentation-id]")).to_have_attribute(
        "data-vr-documentation-id", f"results-{guide}"
    )
    expect(panel).to_contain_text(text)
    panel.get_by_role("button", name="Close documentation", exact=True).click()
    expect(trigger).to_be_focused()


def test_order_image_through_release(page: Page, demo, view: View):
    from accessions.order_models import OrderedTest
    from results.narrative_seed import CODE
    from results.tests.test_order_images_rendering import diagram

    order = OrderedTest.objects.get(test__code=CODE)
    path = reverse("results:order", args=[order.pk])
    dialog = page.locator("#vr-form-dialog")
    main = page.get_by_role("main")
    sign_in(page, "demo_admin", demo.password)
    page.goto(path)
    expect(page.locator("html")).to_have_attribute("data-bs-theme", view.theme)
    panel = main.get_by_role("region", name=re.compile("^Images and files"))
    # Each picture is a figure named by its caption; the image inside has an empty alt.
    expect(panel.get_by_role("figure")).to_have_count(2)
    expect(panel).to_contain_text("Staff only")
    expect(panel).to_contain_text("Print in report")
    layout(page, view, "Order files")
    panel.get_by_role("link", name="Add file").press("Enter")
    expect(dialog).to_be_visible()
    layout(page, view, "Add file")
    check_dialog_help(page, "file-add", "Unsigned 16-bit grayscale")
    file_input = dialog.locator('input[type="file"]')
    art = {"name": "pair.png", "mimeType": "image/png", "buffer": diagram()}
    file_input.set_input_files(art)
    dialog.get_by_role("button", name="Add file", exact=True).press("Enter")
    expect(field(dialog, "Caption")).to_be_focused()
    expect(dialog).to_contain_text("Choose your file again")
    file_input.set_input_files(art)
    field(dialog, "Caption").fill("Extra diagram")
    submit(page, "Add file")
    expect(panel.get_by_role("figure")).to_have_count(3)
    panel.get_by_role("link", name="Edit image pair.png").press("Enter")
    expect(field(dialog, "Caption")).to_have_value("Extra diagram")
    field(dialog, "Caption").fill("Square beside a circle")
    field(dialog, "Print in report").check()
    field(dialog, "Reason for change").fill("Choose the new diagram for print.")
    layout(page, view, "Edit image")
    check_dialog_help(page, "image-edit", "printed caption counts as a correction")
    expect(field(dialog, "Print in report")).to_be_checked()
    submit(page, "Save changes")
    expect(panel).to_contain_text("Square beside a circle")
    panel.get_by_role("link", name="Withdraw file example-layout.png").press("Enter")
    expect(dialog).to_be_visible()
    field(dialog, "Reason for withdrawal").fill("Duplicate staff copy.")
    layout(page, view, "Withdraw file")
    check_dialog_help(page, "file-withdraw", "Withdrawal is permanent")
    submit(page, "Withdraw file")
    expect(panel).to_contain_text("Withdrawn")
    expect(panel.get_by_role("figure")).to_have_count(2)
    page.locator(".vr-topbar [data-vr-documentation-toggle]").click()
    expect(page.locator("#vr-documentation")).to_contain_text("Images and files")
    page.keyboard.press("Escape")
    page.get_by_role("link", name="Mark complete", exact=True).click()
    submit(page, "Mark complete")
    sign_out(page, who=r"^(Demo |Account$)")

    sign_in(page, "demo_pathologist", demo.password)
    page.goto(reverse("results:review", args=[order.pk]))
    selected = main.get_by_role("region", name="Images for the report")
    expect(selected.get_by_role("figure")).to_have_count(2)
    expect(selected.get_by_role("figure", name="Square beside a circle")).to_be_visible()
    expect(selected).not_to_contain_text("Internal layout")
    layout(page, view, "Review pictures")
    page.get_by_label("Sign out and approve", exact=True).check()
    field(main, "Your password").fill(demo.password)
    main.get_by_role("button", name="Save review", exact=True).press("Enter")
    expect(page).to_have_url(reverse("results:review-queue"))

    page.goto(reverse("reports:release", args=[order.accession_id]))
    for label in ("Release preview", "Issued copy"):
        picture = main.get_by_role("figure", name="Square beside a circle").locator("img")
        expect(picture).to_be_visible()
        assert picture.evaluate("image => image.complete && image.naturalWidth === 320")
        expect(main).not_to_contain_text("Internal layout")
        expect(main).not_to_contain_text("pair.png")
        layout(page, view, label)
        if label == "Release preview":
            page.get_by_role("button", name="Release report", exact=True).press("Enter")
            expect(main.get_by_role("link", name=re.compile("^Download PDF"))).to_be_visible()
    assert not page.console_errors
