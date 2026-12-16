"""A synthetic calculation from supervisor configuration to independent review."""

import pytest
from conftest import View
from django.urls import reverse
from helpers import field, native_select, pick, sign_in, sign_out
from playwright.sync_api import Page, expect
from test_catalog import submit
from test_enter_results import line, result_row

pytestmark = pytest.mark.django_db(transaction=True)


def fits(page, view):
    for width in (
        [360, 430, view.viewport["width"]] if view.phone else [1280, view.viewport["width"]]
    ):
        page.set_viewport_size({"width": width, "height": view.viewport["height"]})
        assert page.evaluate("document.documentElement.scrollWidth") <= width
        for content in page.locator("#vr-form-dialog:visible .modal-body").all():
            assert content.evaluate("el => el.scrollWidth <= el.clientWidth")
        for wrapper in (
            page.locator(".vr-table-wrap:visible").filter(has=page.locator("td.vr-wrap")).all()
        ):
            assert wrapper.evaluate("el => el.scrollWidth <= el.clientWidth"), width
        # A phone card can fit the viewport but squeeze a value or its notes into
        # several columns of fragments. Each of these short tokens fits on one line.
        broken = page.evaluate(
            r"""() => {
                const words = /\b(?:\d+[.:]\d+|[a-z]+)\b/gi;
                const checked = new Set([
                    '0.62', '0.88', '5.00', '7.00', '8.00', '1:37', '1:83', '1:141',
                    'reference', 'interval', 'calculated', 'demonstration', 'suspect', 'settings'
                ]);
                const found = [];
                const range = document.createRange();
                const cells = document.querySelectorAll('td, .vr-history-item, .vr-form-section');
                for (const el of cells) {
                    const tree = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
                    while (tree.nextNode()) {
                        const node = tree.currentNode;
                        for (const match of node.data.matchAll(words)) {
                            if (!checked.has(match[0].toLowerCase())) continue;
                            range.setStart(node, match.index);
                            range.setEnd(node, match.index + match[0].length);
                            if (range.getClientRects().length > 1) found.push(match[0]);
                        }
                    }
                }
                return found;
            }"""
        )
        assert not broken, (width, broken)


def help_for(page, dialog, text):
    dialog.locator("[data-vr-documentation-toggle]").click()
    help_panel = page.locator("#vr-documentation")
    expect(help_panel).to_contain_text(text)
    help_panel.get_by_role("heading", level=2).press("Escape")
    expect(help_panel).to_be_hidden()


def test_calculated_result_keeps_its_ordered_formula_and_each_input(page: Page, demo, view: View):
    from accessions.order_models import OrderedTest
    from results.calculation_seed import CODE
    from results.titre_seed import CODE as TITRE

    order = OrderedTest.objects.select_related("test_revision").get(test__code=CODE)
    components = {row.code: row.pk for row in order.test.components.all()}
    dialog = page.locator("#vr-form-dialog")
    main = page.get_by_role("main")
    sign_in(page, "demo_supervisor", demo.password)
    titre = OrderedTest.objects.select_related("test_revision").get(test__code=TITRE)
    for route, args in (
        ("catalog:test-detail", [titre.test_id]),
        ("catalog:test-revision", [titre.test_id, titre.test_revision.number]),
        ("results:order", [titre.pk]),
    ):
        page.goto(reverse(route, args=args))
        expect(main).to_contain_text("1:37")
        fits(page, view)
    page.goto(reverse("catalog:test-detail", args=[order.test_id]))
    expect(main).to_contain_text("PART ÷ TOTAL · Half to even")
    fits(page, view)
    main.get_by_role("link", name="Example share").click()
    expect(dialog).to_be_visible()
    expect(native_select(field(dialog, "Operation"))).to_have_value("ratio")
    expect(native_select(field(dialog, "First input"))).to_have_value(str(components["PART"]))
    expect(native_select(field(dialog, "Second input"))).to_have_value(str(components["TOTAL"]))
    expect(native_select(field(dialog, "Rounding"))).to_have_value("half_even")
    fits(page, view)
    help_for(page, dialog, "Calculate a result from two inputs")
    pick(field(dialog, "Operation"), value="difference")
    pick(field(dialog, "Rounding"), value="half_up")
    field(dialog, "Reason for change").fill("Invented difference for future orders.")
    submit(page, "Save changes")
    expect(main).to_contain_text("PART − TOTAL · Half away from zero")
    page.goto(reverse("catalog:test-revision", args=[order.test_id, order.test_revision.number]))
    expect(main).to_contain_text("Earlier revision")
    expect(main).to_contain_text("PART ÷ TOTAL · Half to even")
    fits(page, view)
    sign_out(page, who=r"^(Demo |Account$)")

    sign_in(page, "demo_technologist", demo.password)
    url = reverse("results:order", args=[order.pk])
    page.goto(reverse("accessions:order-detail", args=[order.pk]))
    expect(main).to_contain_text("PART ÷ TOTAL · Half to even")
    fits(page, view)
    page.goto(url)
    row = result_row(page, "Example share")
    expect(row).to_contain_text("0.62")
    expect(row).to_contain_text("PART ÷ TOTAL · Half to even")
    fits(page, view)
    main.get_by_role("link", name="Enter results", exact=True).click()
    expect(dialog).to_be_visible()
    share = line(dialog, "Example share")
    expect(share).to_contain_text("PART = 5.00")
    expect(share).to_contain_text("TOTAL = 8.00")
    expect(share.locator("input, textarea, select")).to_have_count(0)
    fits(page, view)
    help_for(page, dialog, "Check a calculated result")
    part = field(dialog, "Example part")
    why = "Corrected the invented input."
    part.fill("7.000")
    field(dialog, "Reason for changing saved values").fill(why)
    dialog.get_by_role("button", name="Save results").click()
    expect(part).to_have_value("7.000")
    expect(part).to_be_focused()
    expect(share).to_contain_text("PART = 5.00")
    fits(page, view)
    part.fill("7.00")
    submit(page, "Save results")
    expect(row).to_contain_text("0.88")
    expect(row).to_contain_text("PART = 7.00 (revision 2)")
    expect(row).not_to_contain_text("PART − TOTAL")
    history = page.get_by_role("region", name="History", exact=True)
    expect(history).to_contain_text("PART = 5.00")
    expect(history).to_contain_text("PART = 7.00")
    expect(history).to_contain_text(why)
    fits(page, view)
    main.get_by_role("link", name="Mark complete", exact=True).click()
    expect(dialog).to_contain_text("PART ÷ TOTAL · Half to even")
    fits(page, view)
    submit(page, "Mark complete")
    sign_out(page, who=r"^(Demo |Account$)")

    sign_in(page, "demo_pathologist", demo.password)
    page.goto(reverse("results:review", args=[order.pk]))
    review = page.get_by_role("region", name="Results to review")
    expect(review).to_contain_text("PART ÷ TOTAL · Half to even")
    expect(review).to_contain_text("PART = 7.00 (revision 2)")
    expect(review).to_contain_text("0.88")
    expect(page.get_by_role("region", name="History of the results")).to_contain_text("PART = 5.00")
    fits(page, view)
    page.get_by_label("Accept the results", exact=True).check()
    page.get_by_role("button", name="Save review", exact=True).click()
    expect(page).to_have_url(reverse("results:review-queue"))
    page.goto(url)
    expect(main).to_contain_text("Reviewed by")
    expect(main.get_by_role("link", name="Enter results")).to_have_count(0)
    assert order.results.get(component__code="SHARE").revision == 2
    assert page.console_errors == []
