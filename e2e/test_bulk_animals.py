"""One seeded receipt and column entry in the actual form dialogs, through report release."""

import os
import re
from datetime import timedelta
from pathlib import Path

import pytest
from conftest import View
from django.urls import reverse
from helpers import field, pick, sign_in, sign_out
from playwright.sync_api import Page, expect
from test_accessions import accession_named, start_receipt, today
from test_documentation import help_article
from test_premises import fits

pytestmark = pytest.mark.django_db(transaction=True)


def submission_check():
    from accounts.models import User
    from animals.models import Species
    from catalog.lab_tests import add_component, create_test
    from catalog.models import ResultKind, Section, SpecimenType
    from catalog.tests.method_helpers import approve_for_orders

    actor = User.objects.get(username="demo_supervisor")
    check = create_test(
        actor=actor,
        code="CHECK",
        name="Submission check",
        section=Section.objects.get(code="CLINPATH"),
        species=[Species.objects.get(code="DOG")],
        specimen_types=[SpecimenType.objects.get(code="SERUM")],
    )
    add_component(
        actor=actor,
        test_id=check.pk,
        code="SCORE",
        name="Score",
        kind=ResultKind.NUMERIC,
        decimals=1,
    )
    return approve_for_orders(actor, check)


def example_column(client, species):
    """Supply the form inventory with an open column on an actual receipt."""
    import uuid

    from django.utils import timezone

    from accessions import bulk
    from accounts.models import User
    from catalog.models import SpecimenType

    actor = User.objects.get(username="demo_client_services")
    check = submission_check()
    check.refresh_from_db()
    kind = SpecimenType.objects.get(code="SERUM")
    submission = bulk.Submission(
        submitter=client.pk,
        details=dict(collected_on=today(), received_at=timezone.now(), route="courier"),
        species=species.pk,
        species_revision=species.revision,
        specimen_type=kind.pk,
        type_revision=kind.revision,
        type_shown=kind.name,
        coolant_state="cold",
        decision="accepted",
        requested_by="submitter",
        tests={check.pk: check.current_revision.number},
        text="tube\n014\n015",
        nonce=uuid.uuid4(),
    )
    token = bulk.preview(actor=actor, submission=submission).token
    accession = bulk.commit(actor=actor, submission=submission, token=token)
    return reverse(
        "results:bulk-entry",
        args=[accession.pk, check.current_revision_id, check.components.get().pk],
    )


def ready(dialog):
    expect(dialog.locator("#vr-form-content")).to_have_attribute("aria-busy", "false")


def dialog_help(dialog, key):
    ready(dialog)
    trigger = dialog.locator("[data-vr-documentation-toggle]")
    trigger.press("Enter")
    panel = dialog.page.locator("#vr-documentation")
    expect(panel).to_be_visible()
    expect(help_article(dialog.page)).to_have_attribute("data-vr-documentation-id", key)
    panel.get_by_role("button", name="Close documentation", exact=True).press("Enter")
    expect(panel).to_be_hidden()
    expect(trigger).to_be_focused()


def capture(page, view, stage):
    fits(page, view, stage)
    if stage != "report":
        body = page.locator("#vr-form-dialog .modal-body")
        assert body.evaluate("el => el.scrollWidth <= el.clientWidth")
    if folder := os.environ.get("BULK_SHOTS"):
        width = "phone" if view.phone else "desktop"
        page.screenshot(
            path=Path(folder) / f"bulk-{stage}-{width}-{view.theme}.png", animations="disabled"
        )


def receive(page, view, check):
    from animals.models import Animal

    dialog = start_receipt(page)
    many = dialog.get_by_role("link", name="Receive many animals", exact=True)
    ready(dialog)
    many.press("Enter")
    title = dialog.locator("#vr-form-title")
    expect(title).to_have_text("Receive many animals")
    dialog_help(dialog, "accessions-bulk-receive")
    dialog.get_by_role("link", name="Receive accession", exact=True).press("Enter")
    expect(title).to_have_text("Receive accession")
    ready(dialog)
    many.press("Enter")
    expect(title).to_have_text("Receive many animals")
    ready(dialog)
    field(dialog, "Client's reference").fill("HILLS-17")
    collected = field(dialog, "Collection date")
    collected.fill((today() - timedelta(days=1)).isoformat())
    collected.press("Tab")
    pick(field(dialog, "How it came"), label="Courier")
    pick(field(dialog, "Species"), label="Dog")
    pick(field(dialog, "Specimen type"), label="Serum")
    pick(field(dialog, "Coolant on arrival"), value="cold")
    pick(field(dialog, "Tests"), value=str(check.pk))
    pick(field(dialog, "Decision on receipt"), value="accepted")
    animal = Animal.objects.get(name="Juniper", client__account_number="EXCAH")
    rows = (
        "identifier,tube,name,sex,age\n"
        ",015,Hazel,female,2 years\n"
        f"{animal.number},,,,\n"
        ",017,Cedar,male,4 years\n"
        ",018,Maple,female,8 months\n"
    )
    dialog.locator("input[type=file]").set_input_files(
        {
            "name": "animals.csv",
            "mimeType": "text/csv",
            "buffer": rows.replace("2 years", "2").encode(),
        }
    )
    preview = dialog.get_by_role("button", name="Preview rows", exact=True)
    preview.press("Enter")
    table = dialog.get_by_role("table", name="Animal row preview")
    expect(table).to_contain_text("Give the age with its unit")
    text = field(dialog, "Animal rows")
    expect(text).to_be_focused()
    expect(text).to_have_value(rows.replace("2 years", "2"))
    dialog.get_by_text("Preview", exact=True).evaluate("el=>el.scrollIntoView({block:'start'})")
    capture(page, view, "refused")
    label = table.get_by_text("Refused", exact=True)
    assert label.evaluate("el => el.getBoundingClientRect().height < 40")
    text.fill(rows)
    preview.press("Enter")
    expect(dialog.get_by_text("Ready for receipt", exact=True)).to_be_visible()
    expect(table).to_contain_text("Juniper")
    expect(dialog.get_by_role("button", name="Preview again", exact=True)).to_be_visible()
    dialog.get_by_text("Preview", exact=True).evaluate("el=>el.scrollIntoView({block:'start'})")
    capture(page, view, "preview")
    dialog.get_by_role("button", name="Receive accession", exact=True).press("Enter")
    expect(dialog).to_be_hidden()
    accession = accession_named("HILLS-17")
    expect(page).to_have_url(re.compile(rf"/accessions/{accession.pk}/$"))
    expect(page.get_by_text("Reference at receipt", exact=True)).to_have_count(1)
    assert accession.orders.count() == 4
    fits(page, view, "accession")
    return accession


def enter_column(page, view, accession):
    from results.models import Result

    page.goto(reverse("accessions:detail", args=[accession.pk]))
    link = page.get_by_role("link", name=re.compile("^CHECK · Score"))
    link.press("Enter")
    dialog = page.locator("#vr-form-dialog")
    expect(dialog.locator("#vr-form-title")).to_have_text("Enter results by column")
    ready(dialog)
    page.keyboard.press("Escape")
    expect(dialog).to_be_hidden()
    expect(link).to_be_focused()
    link.press("Enter")
    expect(dialog).to_be_visible()
    dialog_help(dialog, "results-bulk-entry")
    cells = dialog.locator("[name^=result-]")
    expect(cells).to_have_count(4)
    cells.first.focus()
    for index, value in enumerate(("3.5", "4.2", "2.1", "3.1")):
        cell = cells.nth(index)
        expect(cell).to_be_focused()
        cell.fill(value)
        if index < 3:
            cell.press("Tab")
    submit = dialog.get_by_role("button", name="Save results", exact=True)
    cells.first.focus()
    dialog.locator(".modal-body").evaluate("el => el.scrollTop = 0")
    capture(page, view, "column")
    cells.last.fill("3.15")
    submit.press("Enter")
    expect(cells.last).to_have_attribute("aria-invalid", "true")
    ready(dialog)
    expect(cells.last).to_be_focused()
    expect(cells.first).to_have_value("3.5")
    assert not Result.objects.filter(order__accession=accession).exists()
    cells.last.fill("3.1")
    submit.press("Enter")
    expect(dialog).to_be_hidden()
    expect(page.get_by_text("Saved 4 results.", exact=True)).to_be_visible()
    assert Result.objects.filter(order__accession=accession).count() == 4


def released_report(page, view, accession):
    from accounts.models import User
    from reports.tests.conftest import release
    from results.tests.conftest import complete, review

    tech = User.objects.get(username="demo_technologist")
    reviewer = User.objects.get(username="demo_pathologist")
    for order in accession.orders.all():
        complete(tech, order)
        review(reviewer, order)
    version = release(reviewer, accession).version
    page.goto(reverse("reports:version", args=[version.pk]))
    title = page.get_by_role("heading", name="Results by animal", exact=True)
    expect(title).to_be_visible()
    title.evaluate("el => window.scrollBy(0, el.getBoundingClientRect().top - 86)")
    table = page.get_by_role("table", name="Results by animal")
    expect(table.locator("tbody tr")).to_have_count(4)
    expect(table.locator("tbody tr").first).to_contain_text("Tube 015")
    expect(table.locator("tbody tr").last).to_contain_text("3.1")
    capture(page, view, "report")


def test_many_animals(page: Page, demo, view: View):
    check = submission_check()
    sign_in(page, "demo_client_services", demo.password)
    accession = receive(page, view, check)
    sign_out(page, who=r"^(Demo |Account)")
    sign_in(page, "demo_technologist", demo.password)
    enter_column(page, view, accession)
    released_report(page, view, accession)
    sign_out(page, who=r"^(Demo |Account)")
    assert page.console_errors == []


@pytest.mark.parametrize("column", [False, True], ids=["receipt", "entry"])
def test_session_end_preserves_typing_without_receiving_or_saving(page: Page, demo, column):
    from django.db.models.functions import Now
    from helpers import native_select
    from test_kept_typing import INACTIVITY, KEPT, PUT_BACK, open_session, signed_in_at

    from accessions.bulk_models import BulkReceipt
    from accounts.models import KeptDraft
    from animals.models import Species
    from clients.models import Client
    from results.models import Result

    client = Client.objects.get(account_number="EXCAH")
    if column:
        address = example_column(client, Species.objects.get(code="DOG"))
        username, button, value = "demo_technologist", "Save results", "3.5"
    else:
        address = reverse("accessions:bulk-receive", query={"submitter": client.pk})
        username, button, value = "demo_client_services", "Preview rows", "tube,name\n007,Linden"
    before = BulkReceipt.objects.count(), Result.objects.count()
    signed_in_at(page, demo, username, address)
    dialog = page.locator("#vr-form-dialog")
    ready(dialog)
    if not column:
        pick(field(dialog, "Decision on receipt"), value="accepted")
    control = dialog.locator("[name^=result-]").first if column else field(dialog, "Animal rows")
    control.fill(value)
    assert open_session(username).update(last_active_at=Now() - INACTIVITY - timedelta(seconds=5))
    with page.expect_response(lambda response: response.request.method == "POST") as attempted:
        dialog.get_by_role("button", name=button, exact=True).press("Enter")
    assert attempted.value.status == 401
    expect(page).to_have_url(re.compile(r"/accounts/login/\?next="))
    expect(page.get_by_text(KEPT)).to_be_visible()
    draft = KeptDraft.objects.get()
    assert value in draft.values.values()
    assert not {"decision", "preview", "upload"} & draft.values.keys()
    assert (BulkReceipt.objects.count(), Result.objects.count()) == before
    sign_in(page, username, demo.password, visit=False)
    expect(page).to_have_url(re.compile(re.escape(address) + "$"))
    ready(dialog)
    expect(dialog.locator("[data-vr-kept-notice]")).to_contain_text(PUT_BACK)
    expect(control).to_have_value(value)
    if column:
        dialog.get_by_role("button", name=button, exact=True).press("Enter")
        expect(dialog).to_be_hidden()
        assert Result.objects.count() == before[1] + 1
    else:
        expect(native_select(field(dialog, "Decision on receipt"))).to_have_value("")
        expect(dialog.get_by_role("button", name=button, exact=True)).to_be_visible()
        assert not BulkReceipt.objects.exists()
    # Chromium reports the deliberately expired form POST above.
    assert page.console_errors == [
        "Failed to load resource: the server responded with a status of 401 (Unauthorized)"
    ]
