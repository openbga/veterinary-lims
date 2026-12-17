"""The same demonstration order from catalog through entry and independent review."""

from decimal import Decimal

import pytest
from conftest import View
from django.urls import reverse
from helpers import field, sign_in, sign_out
from playwright.sync_api import Page, expect
from test_catalog import no_sideways_scroll, submit
from test_enter_results import result_row

pytestmark = pytest.mark.django_db(transaction=True)


def test_the_order_keeps_its_titre_settings_through_review(page: Page, demo, view: View):
    from accessions.order_models import OrderedTest
    from results.titre_seed import CODE

    order = OrderedTest.objects.get(test__code=CODE)
    dialog = page.locator("#vr-form-dialog")
    main = page.get_by_role("main")
    sign_in(page, "demo_supervisor", demo.password)
    page.goto(reverse("catalog:test-detail", args=[order.test_id]))
    expect(main).to_contain_text("Demonstration settings")
    page.get_by_role("link", name="Reported titre", exact=True).click()
    expect(dialog).to_be_visible()
    expect(dialog).not_to_contain_text("Numeric results")
    expect(dialog).not_to_contain_text("Choice results")
    expect(field(dialog, "Dilution series")).to_have_value("1:11 1:37 1:83 1:141")
    field(dialog, "Dilution series").fill("1:11 1:37 1:83")
    field(dialog, "Species cutoffs").fill("DOG 1:37 1:83")
    field(dialog, "Reason for change").fill("Invented settings for later orders.")
    no_sideways_scroll(page, view)
    submit(page, "Save changes")
    expect(main).to_contain_text("DOG negative through 1:37")
    no_sideways_scroll(page, view)

    sign_out(page, who=r"^(Demo |Account$)")
    sign_in(page, "demo_technologist", demo.password)
    url = reverse("results:order", args=[order.pk])
    page.goto(url)
    row = result_row(page, "Reported titre")
    expect(row).to_contain_text("Suspect (DOG) (demonstration settings)")
    page.get_by_role("link", name="Enter results", exact=True).click()
    expect(dialog).to_be_visible()
    expect(dialog).to_contain_text("1:11 1:37 1:83 1:141")
    expect(dialog).to_contain_text("cutoffs saved with the order")
    expect(dialog).not_to_contain_text("Each number")
    dialog.locator("[data-vr-documentation-toggle]").click()
    help_panel = page.locator("#vr-documentation")
    expect(help_panel).to_contain_text("Enter a number or a reported titre")
    help_panel.get_by_role("heading", level=2).press("Escape")
    expect(help_panel).to_be_hidden()
    value = field(dialog, "Reported titre")
    expect(value).to_have_value("1:37")
    value.fill("1:99")
    why = "Corrected the dilution on the invented report."
    field(dialog, "Reason for changing saved values").fill(why)
    dialog.get_by_role("button", name="Save results").click()
    expect(dialog).to_contain_text("Enter a dilution from this order's series.")
    expect(value).to_have_value("1:99")
    expect(value).to_be_focused()
    no_sideways_scroll(page, view)
    value.fill(">1:141")
    submit(page, "Save results")
    expect(row).to_contain_text(">1:141")
    expect(row).to_contain_text("Positive (DOG) (demonstration settings)")
    history = page.get_by_role("region", name="History", exact=True)
    expect(history).to_contain_text("1:37")
    expect(history).to_contain_text("Suspect")
    expect(history).to_contain_text(why)
    page.get_by_role("link", name="Mark complete", exact=True).click()
    expect(dialog).to_contain_text(">1:141")
    submit(page, "Mark complete")
    no_sideways_scroll(page, view)
    sign_out(page, who=r"^(Demo |Account$)")

    sign_in(page, "demo_pathologist", demo.password)
    page.goto(reverse("results:review", args=[order.pk]))
    expect(main).to_contain_text(">1:141")
    expect(main).to_contain_text("Positive (DOG) (demonstration settings)")
    no_sideways_scroll(page, view)
    page.get_by_label("Accept the results", exact=True).check()
    page.get_by_role("button", name="Save review", exact=True).click()
    expect(page).to_have_url(reverse("results:review-queue"))
    page.goto(url)
    expect(main).to_contain_text("Reviewed by")
    expect(main.get_by_role("link", name="Enter results")).to_have_count(0)
    assert order.results.get().titre_reciprocal == Decimal("141")
    assert page.console_errors == []
