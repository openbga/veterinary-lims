"""Record two generations of aliquots, correct a preparation date and order on the last aliquot."""

import re
from datetime import timedelta

import pytest
from conftest import View
from helpers import field, native_select, pick
from playwright.sync_api import Page, expect

from accessions.days import laboratory_date, laboratory_today
from accessions.specimen_models import Specimen

pytestmark = pytest.mark.django_db(transaction=True)


def record_aliquot(page, parent, made_on):
    trigger = page.get_by_role("link", name="Add derived specimen", exact=True)
    trigger.focus()
    trigger.press("Enter")
    dialog = page.locator("#vr-form-dialog")
    expect(dialog).to_be_visible()
    pick(field(dialog, "Kind"), value="aliquot")
    pick(field(dialog, "Specimen type"), label="Serum")
    date = field(dialog, "Date made")
    date.fill(made_on.isoformat())
    date.press("Tab")
    expect(native_select(date)).to_have_value(made_on.isoformat())
    dialog.get_by_role("button", name="Record derived specimen", exact=True).click()
    expect(dialog).to_be_hidden()
    child = Specimen.objects.get(parent=parent, sequence=1)
    expect(
        page.get_by_role("heading", level=1, name=child.display_code, exact=True)
    ).to_be_visible()
    assert child.code == f"{parent.code}.1"
    assert child.made_on == made_on
    assert child.subject_id == parent.subject_id
    return child


def test_follow_the_aliquot_from_its_received_specimen_to_its_order(
    page: Page, sign_in_as, view: View
):
    root = Specimen.objects.get(
        accession__client_reference="CAH-8821", parent__isnull=True, specimen_type__code="SERUM"
    )
    first_day = laboratory_date(root.accession.received_at)
    corrected_day = first_day + timedelta(days=1)
    sign_in_as("client_services")
    page.goto(f"/accessions/specimens/{root.pk}/")
    expect(page.get_by_role("heading", level=1, name=root.display_code, exact=True)).to_be_visible()
    aliquot = record_aliquot(page, root, first_day)

    # Closing a clean dialog returns keyboard focus to the action that opened it.
    correct = page.get_by_role("link", name="Correct derived specimen", exact=True)
    correct.focus()
    correct.press("Enter")
    dialog = page.locator("#vr-form-dialog")
    dismiss = dialog.get_by_role("button", name="Close form", exact=True)
    expect(dismiss).to_be_enabled()
    dismiss.press("Escape")
    expect(dialog).to_be_hidden()
    expect(correct).to_be_focused()
    correct.press("Enter")
    date = field(dialog, "Date made")
    date.fill(corrected_day.isoformat())
    date.press("Tab")
    dialog.get_by_role("button", name="Save corrections", exact=True).click()
    reason = field(dialog, "Reason for correction")
    expect(reason).to_have_attribute("aria-invalid", "true")
    expect(native_select(date)).to_have_value(corrected_day.isoformat())
    explanation = "Preparation log gives the following day."
    reason.fill(explanation)
    dialog.get_by_role("button", name="Save corrections", exact=True).click()
    expect(dialog).to_be_hidden()
    expect(page.get_by_role("region", name="History", exact=True)).to_contain_text(explanation)
    aliquot.refresh_from_db()
    assert aliquot.made_on == corrected_day

    portion = record_aliquot(page, aliquot, laboratory_today())
    lineage = page.get_by_role("region", name="Lineage", exact=True)
    expect(lineage.get_by_role("link", name=root.display_code, exact=True)).to_be_visible()
    lineage.get_by_role("link", name=aliquot.display_code, exact=True).click()
    expect(
        page.get_by_role("heading", level=1, name=aliquot.display_code, exact=True)
    ).to_be_visible()
    lineage.get_by_role("link", name=portion.display_code, exact=True).click()
    expect(
        page.get_by_role("heading", level=1, name=portion.display_code, exact=True)
    ).to_be_visible()

    # Chemistry is already ordered on the received serum. The new aliquot has its own orders.
    orders = page.get_by_role("region", name=re.compile("^Orders"))
    expect(orders.get_by_role("link", name="Chemistry profile", exact=True)).to_have_count(0)
    orders.get_by_role("link", name="Order tests", exact=True).first.click()
    dialog.get_by_label("Chemistry profile (CHEM) · Clinical pathology", exact=True).check()
    dialog.get_by_role("button", name="Order tests", exact=True).click()
    expect(dialog).to_be_hidden()
    expect(page.get_by_role("heading", level=1, name=root.accession.number)).to_be_visible()
    assert root.orders.filter(test__code="CHEM").count() == 1
    assert portion.orders.filter(test__code="CHEM").count() == 1
    assert not aliquot.orders.exists()

    specimens = page.get_by_role("region", name=re.compile("^Specimens"))
    ordered_codes = specimens.locator("tbody tr th[scope=row] a.vr-row-link").all_text_contents()
    start = ordered_codes.index(root.display_code)
    assert ordered_codes[start : start + 3] == [
        root.display_code,
        aliquot.display_code,
        portion.display_code,
    ]
    row = specimens.locator("tbody tr").filter(
        has=page.get_by_role("link", name=portion.display_code, exact=True)
    )
    expect(row).to_contain_text(aliquot.display_code)
    expect(row).to_contain_text("Aliquot")
    assert page.evaluate("document.documentElement.scrollWidth") <= view.viewport["width"]
    assert page.console_errors == []


def test_long_lineage_stays_readable_on_a_narrow_phone(page: Page, sign_in_as):
    from accessions.derived import add_derived_specimen
    from accounts.models import User

    root = Specimen.objects.get(
        accession__client_reference="CAH-8821", parent__isnull=True, specimen_type__code="SERUM"
    )
    actor = User.objects.get(username="demo_client_services")
    parent = root
    length_limit = Specimen._meta.get_field("code").max_length
    while len(parent.code) + len(".1") <= length_limit:
        parent = add_derived_specimen(
            actor=actor,
            parent_id=parent.pk,
            expected_revision=parent.revision,
            specimen_type=root.specimen_type_id,
            type_shown=root.specimen_type.name,
            kind="aliquot",
            made_on=laboratory_today(),
        )

    page.set_viewport_size({"width": 360, "height": 780})
    sign_in_as("client_services")
    page.goto(f"/accessions/specimens/{parent.pk}/")
    expect(page.get_by_role("heading", name=parent.display_code, exact=True)).to_be_visible()
    lineage = page.get_by_role("region", name="Lineage", exact=True)
    expect(lineage.get_by_role("link", name=root.display_code, exact=True)).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth") <= 360, page.url

    for action in ("correct-derived", "orders/new"):
        page.goto(f"/accessions/specimens/{parent.pk}/{action}/")
        dialog = page.locator("#vr-form-dialog")
        expect(dialog.get_by_role("button", name="Close form")).to_be_enabled()
        assert page.evaluate("document.documentElement.scrollWidth") <= 360, page.url
    page.goto(f"/accessions/{root.accession_id}/")
    expect(page.get_by_role("region", name=re.compile("^Specimens"))).to_contain_text(parent.code)
    assert page.evaluate("document.documentElement.scrollWidth") <= 360, page.url
    assert page.console_errors == []
