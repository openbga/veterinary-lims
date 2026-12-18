"""An approval retired while a staff member is ordering must be checked again on submission."""

import pytest
from conftest import View
from helpers import field, native_select, pick
from playwright.sync_api import Page, expect
from test_catalog import no_sideways_scroll
from test_order_tests import BVDV, OUTSIDE, OUTSIDE_REASON
from test_panels import open_order_form, serum_of_the_dog

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.mark.parametrize("panel", [False, True], ids=["single", "panel"])
def test_retiring_an_approval_refuses_the_open_order_and_keeps_the_reason(
    page: Page, sign_in_as, view: View, panel
):
    from django.urls import reverse

    from accessions.order_models import OrderedTest
    from accounts.models import User
    from catalog.methods import retire_method
    from catalog.models import Test
    from catalog.panels import create_panel

    sign_in_as("client_services")
    specimen = serum_of_the_dog()
    keeper = User.objects.get(username="demo_supervisor")
    test = Test.objects.get(code="BVDV-PCR")
    current = test.current_revision.method
    orders = OrderedTest.objects.filter(specimen=specimen)
    before = list(orders.order_by("pk").values_list("pk", flat=True))
    if panel:
        group = create_panel(
            actor=keeper,
            code="CHECK",
            name="Synthetic panel",
            tests=[Test.objects.get(code="BILE-ACIDS"), test],
        )
        dialog = open_order_form(page, specimen)
        choice = dialog.get_by_role("radio", name=f"{group.name} ({group.code})", exact=True)
        choice.check()
        submit = "Order panel"
    else:
        page.goto(reverse("accessions:order-add", args=[specimen.pk]))
        dialog = page.locator("#vr-form-dialog")
        pick(field(dialog, OUTSIDE), label=BVDV)
        submit = "Order tests"
    reason = "Synthetic request outside the ordinary selection."
    field(dialog, OUTSIDE_REASON).fill(reason)
    retire_method(
        actor=keeper,
        method_id=current.pk,
        expected_revision=current.revision,
        reason="Synthetic retirement while the order form is open.",
    )
    dialog.get_by_role("button", name=submit, exact=True).click()
    expect(dialog).to_contain_text("was retired")
    expect(field(dialog, OUTSIDE_REASON)).to_have_value(reason)
    if panel:
        expect(choice).to_be_checked()
    else:
        expect(native_select(field(dialog, OUTSIDE))).to_have_values([str(test.pk)])
        expect(dialog).to_contain_text("Needs an approved method")
    assert list(orders.order_by("pk").values_list("pk", flat=True)) == before
    no_sideways_scroll(page, view)
    assert page.console_errors == []
