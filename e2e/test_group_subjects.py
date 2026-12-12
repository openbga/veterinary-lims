"""A group entered at a client’s premises and a released copy in the farm portal."""

import re

import pytest
from conftest import View
from helpers import field, native_select, pick, sign_in
from playwright.sync_api import Page, expect
from test_accessions import fill_details
from test_animals import submit
from test_portal_reports import download_of, open_reports, row_of, rows_of, search
from test_premises import DAIRY, NORTH_LABEL, dairy, fits

pytestmark = pytest.mark.django_db(transaction=True)


def test_group_receipt_and_reasoned_count_correction(page: Page, demo, view: View):
    from accessions.group_subjects import group_option
    from accessions.models import Accession
    from animals.models import AnimalGroup

    sign_in(page, "demo_client_services", demo.password)
    client = dairy()
    page.goto(f"/clients/{client.pk}/")
    page.get_by_role("link", name="Add group", exact=True).click()
    dialog = page.locator("#vr-form-dialog")
    expect(dialog).to_be_visible()
    pick(field(dialog, "Premises"), label=f"{DAIRY} (EXDAIRY) · {NORTH_LABEL} (NORTH)")
    field(dialog, "Group name").fill("Demo orchard pen")
    pick(field(dialog, "Group kind"), label="Pen")
    pick(field(dialog, "Species"), label="Cattle")
    field(dialog, "Production class").fill("Dairy")
    fits(page, view, "Create group")
    submit(page, "Create group")
    group = AnimalGroup.objects.get(name="Demo orchard pen")
    expect(page.get_by_role("heading", name=group.name, level=1)).to_be_visible()
    fits(page, view, "The group record")

    page.goto("/accessions/")
    page.get_by_role("link", name="Receive accession", exact=True).first.click()
    pick(field(dialog, "Submitting organization"), label=DAIRY)
    dialog.get_by_role("button", name="Continue", exact=True).click()
    expect(dialog.get_by_role("button", name="Receive accession", exact=True)).to_be_visible()
    fill_details(dialog, reference="E2E-GROUP-17")
    pick(field(dialog, "Collection premises"), label=NORTH_LABEL)
    pick(field(dialog, "Group"), label=group_option(group))
    field(dialog, "Number in group").fill("20")
    field(dialog, "Number affected").fill("21")
    field(dialog, "Number dead").fill("0")
    dialog.get_by_role("button", name="Receive accession", exact=True).click()
    expect(dialog.get_by_text("This count cannot exceed the number in the group.")).to_be_visible()
    expect(field(dialog, "Number in group")).to_have_value("20")
    expect(native_select(field(dialog, "Group"))).to_have_value(re.compile(rf"^{group.pk}:"))
    field(dialog, "Number affected").fill("")
    fits(page, view, "Receive with group")
    submit(page, "Receive accession")
    accession = Accession.objects.get(client_reference="E2E-GROUP-17")
    expect(page).to_have_url(re.compile(rf"/accessions/{accession.pk}/$"))
    panel = page.get_by_role("region", name="Group at collection")
    expect(panel).to_contain_text(group.number)
    expect(panel).to_contain_text("Unknown")
    expect(panel.get_by_text("0", exact=True)).to_be_visible()
    fits(page, view, "The group accession")
    page.get_by_role("link", name="Correct details", exact=True).click()
    field(dialog, "Number affected").fill("3")
    field(dialog, "Reason for correction").fill("Updated submission record")
    submit(page, "Save corrections")
    expect(panel.get_by_text("3", exact=True)).to_be_visible()
    expect(page.get_by_text("Updated submission record")).to_be_visible()
    expect(panel.get_by_role("link", name=f"{group.number} {group.name}")).to_be_visible()
    panel.get_by_role("link", name=f"{group.number} {group.name}").click()
    page.get_by_role("link", name="Edit group", exact=True).click()
    field(dialog, "Group name").fill("Renamed orchard pen")
    field(dialog, "Reason for change").fill("Current name")
    submit(page, "Save changes")
    page.goto(f"/accessions/{accession.pk}/")
    expect(panel).to_contain_text("Demo orchard pen")
    expect(panel).not_to_contain_text("Renamed orchard pen")
    assert page.console_errors == []


def test_farm_opens_and_downloads_its_group_report(page: Page, demo, view: View):
    from accessions.models import Accession
    from reports.group_seed import REFERENCE
    from reports.models import ReportVersion
    from reports.tests.conftest import pdf_text

    accession = Accession.objects.get(client_reference=REFERENCE)
    subject = accession.subjects.get()
    sign_in(page, "demo_client_farm", demo.password)
    open_reports(page, view)
    search(page, view, subject.name)
    expect(rows_of(page)).to_have_count(1)
    row = row_of(page, accession)
    expect(row).to_contain_text(subject.number)
    row.get_by_role("link", name=accession.number, exact=True).click()
    expect(page.get_by_text(subject.label, exact=False).first).to_be_visible()
    expect(page.get_by_role("link", name=subject.label)).to_have_count(0)
    fits(page, view, "A group submission in the farm portal")
    version = ReportVersion.objects.get(accession=accession)
    filename, pdf = download_of(
        page, page.get_by_role("link", name=re.compile(re.escape(version.code))).first
    )
    assert filename == f"{version.code}.pdf" and pdf == bytes(version.pdf)
    text = " ".join(pdf_text(pdf))
    assert "Group at collection" in text and subject.number in text and subject.name in text
    assert "Number affected" in text and "Number dead" in text
    assert page.console_errors == []
