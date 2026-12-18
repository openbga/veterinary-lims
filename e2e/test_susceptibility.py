"""Add an invented breakpoint and enter a susceptibility on the demonstration isolate."""

import pytest
from conftest import View
from django.urls import reverse
from helpers import field, pick, sign_in, sign_out
from playwright.sync_api import Page, expect
from test_catalog import no_sideways_scroll, submit
from test_enter_results import result_row

pytestmark = pytest.mark.django_db(transaction=True)


def test_supervisor_adds_a_breakpoint_and_the_entry_is_interpreted_with_it(
    page: Page, demo, view: View
):
    from accessions.order_models import OrderedTest

    order = OrderedTest.objects.get(test__code="DEMO-AST")
    main = page.get_by_role("main")
    dialog = page.locator("#vr-form-dialog")

    sign_in(page, "demo_supervisor", demo.password)
    page.goto(reverse("catalog:breakpoint-list"))
    expect(main).to_contain_text("Example drug X1")
    expect(main).to_contain_text("Demonstration values")
    no_sideways_scroll(page, view)
    page.get_by_role("link", name="New breakpoint").first.click()
    expect(dialog).to_be_visible()
    pick(field(dialog, "Measure"), label="MIC (µg/mL)")
    pick(field(dialog, "Species"), label=order.specimen.subject.species.common_name)
    pick(field(dialog, "Organism group"), label="Example organism group X")
    pick(field(dialog, "Drug"), label="Example drug X3 (DRUG-X3) · Example drug panel")
    field(dialog, "Susceptible limit").fill("4")
    field(dialog, "Resistant limit").fill("16")
    field(dialog, "Document").fill("Example laboratory table")
    field(dialog, "Edition").fill("Edition 1")
    no_sideways_scroll(page, view)
    submit(page, "Create breakpoint")
    expect(main).to_contain_text("Example laboratory table")
    expect(main).to_contain_text("In use")
    sign_out(page, who=r"^(Demo |Account$)")

    sign_in(page, "demo_technologist", demo.password)
    page.goto(reverse("results:order", args=[order.pk]))
    row = result_row(page, "MIC panel")
    expect(row).to_contain_text("Example drug X3")
    expect(row).to_contain_text("No interpretation")
    page.get_by_role("link", name="Enter results", exact=True).click()
    expect(dialog).to_be_visible()
    value = field(dialog, "Example drug X3")
    expect(value).to_have_value("16")
    value.fill("nope")
    dialog.get_by_role("button", name="Save results").click()
    expect(dialog).to_contain_text("Enter a number")
    value.fill("16")
    field(dialog, "Reason for changing saved values").fill("Breakpoint added for this drug.")
    no_sideways_scroll(page, view)
    submit(page, "Save results")
    expect(row).to_contain_text("Resistant")
    expect(row).to_contain_text("Example laboratory table, Edition 1")
    no_sideways_scroll(page, view)
    result = order.results.get()
    rows = {r["drug"]["code"]: r for r in result.susceptibility["rows"]}
    assert rows["DRUG-X3"]["interpretation"] == "resistant"
    assert rows["DRUG-X1"]["interpretation"] == "susceptible"
    assert page.console_errors == []
