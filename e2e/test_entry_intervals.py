"""The reference interval in view while entering results: a technologist opens Enter results on
the demonstration cat's complete blood count, sees the hemoglobin line's interval, reads the flag
of the value as typed in words beside it, and saves a value far outside the interval only after
confirming it is correct as typed. The demonstration laboratory supplies the order (every line
entered, hemoglobin as 7.9 g/dL, so the new value needs a reason) and the cat's hemoglobin
interval, 9.5 to 15.5 g/dL with no critical limit, so far means above 31.0. Runs at a desktop
and a phone width in both themes (the `view` fixture)."""

import re

import pytest
from conftest import View
from helpers import field, sign_in
from playwright.sync_api import Page, expect
from test_enter_results import fits, line, results_of, save

pytestmark = pytest.mark.django_db(transaction=True)

CHANGE_WHY = "Synthetic reason: the analyser was rerun on a fresh aliquot."


def blood_count():
    from accessions.order_models import OrderedTest

    return OrderedTest.objects.select_related("specimen").get(test__code="CBC")


def test_the_flag_as_typed_shows_in_words_and_a_far_value_is_confirmed_before_saving(
    page: Page, demo, view: View
):
    order = blood_count()
    assert results_of(order)["HGB"] == ("7.9", "")
    sign_in(page, "demo_technologist", demo.password)
    page.goto(f"/results/orders/{order.pk}/")
    page.get_by_role("link", name="Enter results", exact=True).click()
    dialog = page.locator("#vr-form-dialog")
    expect(dialog).to_be_visible()
    fits(page, view)

    hgb = line(dialog, "Hemoglobin")
    expect(hgb).to_contain_text("Reference interval 9.5 to 15.5")
    expect(hgb).to_contain_text("it is worked out again when you save")
    number = field(hgb, "Hemoglobin")
    flag = hgb.locator("[data-vr-interval-flag]")

    # The flag follows what is typed, in words, and describes the number field.
    number.fill("12.0")
    expect(flag).to_have_text("As typed: Within the interval.")
    expect(flag).to_have_attribute("aria-live", "polite")
    flag_id = flag.get_attribute("id")
    assert flag_id and flag_id in (number.get_attribute("aria-describedby") or "").split()
    number.fill("8.0")
    expect(flag).to_have_text("As typed: Low.")
    expect(flag.locator("svg.vr-icon")).to_have_count(1)
    number.fill("40.0")
    expect(flag).to_have_text("As typed: High. Far outside: you will be asked to confirm it.")
    fits(page, view)

    # A far value is drawn again for confirmation, not saved.
    field(dialog, "Reason for changing saved values").fill(CHANGE_WHY)
    save(dialog)
    far = dialog.get_by_role("group", name="Values far outside the reference interval")
    expect(far).to_be_visible()
    expect(far).to_contain_text("40.0")
    assert results_of(order)["HGB"] == ("7.9", "")
    fits(page, view)

    # Confirmed as typed, it is saved, with the flag the save works out.
    far.get_by_label(re.compile("correct as typed")).check()
    save(dialog)
    expect(dialog).to_be_hidden()
    expect(page.get_by_text("Results saved for CBC.")).to_be_visible()
    assert results_of(order)["HGB"] == ("40.0", "")
    assert page.console_errors == []
