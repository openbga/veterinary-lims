"""Two independent signatures on one synthetic case and a retained preliminary report."""

import pytest
from conftest import View
from django.urls import reverse
from helpers import field, pick, sign_in, sign_out
from playwright.sync_api import Page, expect
from test_catalog import submit
from test_narrative_results import layout

pytestmark = pytest.mark.django_db(transaction=True)
GROSS = "Supplied wording Alder"
SUMMARY = "Example summary Birch"


def case_orders(count=1):
    from accessions.days import laboratory_today
    from accessions.services import receive_accession
    from accessions.specimens import add_specimen
    from accessions.tests.order_fixtures import place
    from accounts.models import User
    from animals.models import Animal
    from catalog.lab_tests import add_component, create_test
    from catalog.models import Coolant, ResultKind, Section, SpecimenType
    from catalog.tests.method_helpers import approve_for_orders

    actor = User.objects.get(username="demo_admin")
    animal = Animal.objects.filter(
        client__name="Example Companion Animal Hospital", is_active=True
    ).first()
    body_type, _ = SpecimenType.objects.get_or_create(
        code="BODY", defaults={"name": "Example body", "coolant": Coolant.AMBIENT}
    )
    test = create_test(
        actor=actor,
        code="CASE-EX",
        name="Example case",
        section=Section.objects.get(code="HISTO"),
        species=[],
        specimen_types=[body_type],
    )
    add_component(
        actor=actor, test_id=test.pk, code="GROSS", name="Gross findings", kind=ResultKind.TEXT
    )
    approve_for_orders(actor, test)
    orders = []
    for _ in range(count):
        accession = receive_accession(
            actor=actor,
            submitter_id=animal.client_id,
            animals=[animal],
            collected_on=laboratory_today(),
            route="courier",
        )
        specimen = add_specimen(
            actor=actor,
            accession_id=accession.pk,
            subject=accession.subjects.get(),
            specimen_type=body_type,
            type_shown=body_type.name,
            coolant_state="cold",
            decision="accepted",
        )
        orders.extend(place(actor, specimen, test))
    return orders


def test_gross_and_summary_release(page: Page, demo, view: View):
    from accessions.days import laboratory_today
    from reports.models import ReportVersion

    (order,) = case_orders()
    main = page.get_by_role("main")
    dialog = page.locator("#vr-form-dialog")
    case_url = reverse("results:case", args=[order.pk])
    sign_in(page, "demo_admin", demo.password)
    page.goto(reverse("results:order", args=[order.pk]))
    main.get_by_role("link", name="Record necropsy case").click()
    expect(field(dialog, "Gross findings")).to_be_focused()
    layout(page, view, "Record case")
    field(dialog, "Gross findings").fill(GROSS)
    submit(page, "Record necropsy case")
    expect(page).to_have_url(case_url)
    expect(main).to_contain_text(GROSS)
    layout(page, view, "Gross findings")
    page.locator(".vr-topbar [data-vr-documentation-toggle]").click()
    expect(page.locator("#vr-help-tasks")).to_contain_text("Check what is ready for release")
    page.keyboard.press("Escape")
    main.get_by_role("link", name="Record disposition").click()
    pick(field(dialog, "Body disposition"), label="Return")
    field(dialog, "Disposition date").fill(laboratory_today().isoformat())
    layout(page, view, "Disposition")
    submit(page, "Record disposition")
    expect(main).to_contain_text("Return")
    main.get_by_role("link", name="Record summary").click()
    field(dialog, "Case summary").fill(SUMMARY)
    layout(page, view, "Draft summary")
    submit(page, "Record summary")
    expect(main).to_contain_text(SUMMARY)
    main.get_by_role("link", name="Mark complete", exact=True).click()
    submit(page, "Mark complete")
    sign_out(page, who=r"^(Demo |Account$)")

    sign_in(page, "demo_pathologist", demo.password)
    page.goto(reverse("results:review", args=[order.pk]))
    expect(main).to_contain_text("The summary needs a separate signature")
    page.get_by_label("Sign out and approve", exact=True).check()
    field(main, "Your password").fill(demo.password)
    page.get_by_role("button", name="Save review", exact=True).click()
    expect(page).to_have_url(reverse("results:review-queue"))
    page.goto(reverse("reports:release", args=[order.accession_id]))
    expect(main).to_contain_text("Release preliminary report")
    expect(main).not_to_contain_text(SUMMARY)
    page.get_by_role("button", name="Release report", exact=True).click()
    expect(main).to_contain_text("Case summary pending")
    first = ReportVersion.objects.get(accession_id=order.accession_id)
    assert first.kind == "preliminary"
    page.goto(case_url)
    main.get_by_role("link", name="Sign case summary").click()
    expect(main).to_contain_text(GROSS)
    expect(main).to_contain_text(SUMMARY)
    layout(page, view, "Sign case summary")
    field(main, "Your password").fill(demo.password)
    main.get_by_role("button", name="Sign case summary").click()
    expect(page).to_have_url(case_url)
    expect(main).to_contain_text("Summary signed")
    main.get_by_role("link", name="Release report", exact=True).click()
    expect(main).to_contain_text("Release final report")
    expect(main).to_contain_text(SUMMARY)
    expect(main).not_to_contain_text("Body disposition")
    layout(page, view, "Final case report")
    page.get_by_role("button", name="Release report", exact=True).click()
    expect(main).to_contain_text("SHA-256")
    assert ReportVersion.objects.get(accession_id=order.accession_id, number=2).kind == "final"
    page.goto(reverse("reports:version", args=[first.pk]))
    expect(main).to_contain_text(GROSS)
    expect(main).not_to_contain_text(SUMMARY)
    assert page.console_errors == []


def test_the_case_opens_with_the_animal_and_the_submission(page: Page, demo, view: View):
    """The demonstration case's header names the animal with its signalment tags and the
    accession's own status; its first panel holds the animal, the submitter, the owner, the
    client's reference and the clinical history, before the gross findings and first in the
    page's own links, at desktop and phone widths, light and dark."""
    from accessions.order_models import OrderedTest

    order = OrderedTest.objects.select_related(
        "accession__submitter", "accession__owner", "specimen__subject__species"
    ).get(test__code="DEMO-CASE")
    accession, subject = order.accession, order.specimen.subject
    main = page.get_by_role("main")
    sign_in(page, "demo_pathologist", demo.password)
    page.goto(reverse("results:case", args=[order.pk]))
    meta = page.locator(".vr-page-meta")
    expect(meta).to_contain_text(subject.label)
    expect(meta.locator(".vr-signalment-species")).to_have_text(subject.species_name)
    expect(meta).to_contain_text(f"Accession {accession.get_status_display().lower()}")
    expect(meta).not_to_contain_text(order.test_code)
    panel = main.locator("section[aria-labelledby='submission-heading']")
    expect(panel.get_by_role("heading", level=2)).to_have_text("Animal and submission")
    expect(panel).to_contain_text(accession.submitter.name)
    if accession.owner_shown:
        expect(panel).to_contain_text(accession.owner_shown)
    if accession.client_reference:
        expect(panel).to_contain_text(accession.client_reference)
    expect(panel).to_contain_text(accession.history.splitlines()[0])
    headings = main.get_by_role("heading", level=2)
    expect(headings.first).to_have_text("Animal and submission")
    expect(headings.nth(1)).to_have_text("Gross findings")
    toc = page.get_by_role("navigation", name="On this page")
    expect(toc.get_by_role("link").first).to_have_text("Animal and submission")
    layout(page, view, "Animal and submission")
    assert page.console_errors == []
