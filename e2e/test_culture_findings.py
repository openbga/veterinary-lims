"""Transcribe an invented finding and review the retained correction."""

import pytest
from conftest import View
from django.urls import reverse
from helpers import field, native_select, pick, sign_in, sign_out
from playwright.sync_api import Page, expect
from test_catalog import no_sideways_scroll, submit
from test_enter_results import result_row

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture
def existing_reference(demo):
    from accessions.days import laboratory_today
    from accessions.derived import add_derived_specimen
    from accessions.order_models import OrderedTest
    from accessions.specimen_models import DerivedKind
    from accounts.models import User
    from results.finding_seed import CODE

    order = OrderedTest.objects.get(test__code=CODE)
    parent = order.specimen
    reference = add_derived_specimen(
        actor=User.objects.get(username="demo_client_services"),
        parent_id=parent.pk,
        expected_revision=parent.revision,
        kind=DerivedKind.ISOLATE,
        made_on=laboratory_today(),
        specimen_type=parent.specimen_type,
        type_shown=parent.specimen_type.name,
    )
    return order, reference


def test_synthetic_supplied_finding_through_review(
    page: Page, demo, view: View, existing_reference
):
    order, reference = existing_reference
    main = page.get_by_role("main")
    dialog = page.locator("#vr-form-dialog")
    sign_in(page, "demo_supervisor", demo.password)
    page.goto(reverse("catalog:test-detail", args=[order.test_id]))
    expect(main).to_contain_text("Example identifications")
    page.get_by_role("link", name="Supplied finding", exact=True).click()
    expect(dialog).to_be_visible()
    expect(dialog).to_contain_text("Culture results")
    expect(dialog).not_to_contain_text("Numeric results")
    expect(native_select(field(dialog, "Amount list"))).to_be_disabled()
    expect(native_select(field(dialog, "Identification list"))).to_be_disabled()
    no_sideways_scroll(page, view)
    dialog.get_by_role("link", name="Cancel", exact=True).click()
    expect(dialog).to_be_hidden()
    sign_out(page, who=r"^(Demo |Account$)")

    sign_in(page, "demo_technologist", demo.password)
    url = reverse("results:order", args=[order.pk])
    page.goto(url)
    row = result_row(page, "Supplied finding")
    expect(row).to_contain_text("No growth")
    enter = page.get_by_role("link", name="Enter results", exact=True)
    enter.click()
    expect(dialog).to_contain_text(reference.code)
    dialog.locator("[data-vr-documentation-toggle]").click()
    help_panel = page.locator("#vr-documentation")
    expect(help_panel).to_contain_text("Record a supplied finding")
    help_panel.get_by_role("heading", level=2).press("Escape")
    expect(help_panel).to_be_hidden()
    pick(field(dialog, "Supplied finding"), label="Growth")
    reason = field(dialog, "Reason for changing saved values")
    reason.fill("Later supplied entry.")
    dialog.get_by_role("button", name="Save results").click()
    expect(dialog).to_contain_text("Growth needs an existing reference")
    expect(reason).to_have_value("Later supplied entry.")
    no_sideways_scroll(page, view)
    pick(field(dialog, "Amount"), label="Example AX7 (AX7)")
    submit(page, "Save results")
    expect(row).to_contain_text(reference.code)
    expect(row).to_contain_text("Example AX7")
    expect(row).to_contain_text("Identification pending")
    enter.click()
    pick(field(dialog, "Identification"), label="Example IX3 (IX3)")
    reason.fill("ID now supplied.")
    submit(page, "Save results")
    expect(row).to_contain_text("Example IX3")
    expect(row).not_to_contain_text("Identification pending")
    history = page.get_by_role("region", name="History", exact=True)
    expect(history).to_contain_text("Identification pending")
    expect(history).to_contain_text("ID now supplied.")
    page.get_by_role("link", name="Mark complete", exact=True).click()
    expect(dialog).to_contain_text("Example IX3")
    submit(page, "Mark complete")
    no_sideways_scroll(page, view)
    sign_out(page, who=r"^(Demo |Account$)")

    sign_in(page, "demo_pathologist", demo.password)
    page.goto(reverse("results:review", args=[order.pk]))
    expect(main).to_contain_text("Example IX3")
    expect(main).to_contain_text("Later supplied entry.")
    no_sideways_scroll(page, view)
    page.get_by_label("Accept the results", exact=True).check()
    page.get_by_role("button", name="Save review", exact=True).click()
    expect(page).to_have_url(reverse("results:review-queue"))
    page.goto(url)
    expect(main).to_contain_text("Reviewed by")
    expect(enter).to_have_count(0)
    assert order.results.get().findings[0]["identification"]["code"] == "IX3"
    assert page.console_errors == []
