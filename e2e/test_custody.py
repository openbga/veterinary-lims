"""Sign an administrative chain on a seeded accession with the real password adapter."""

import pytest
from django.urls import reverse
from helpers import field
from playwright.sync_api import expect
from test_panel_spacing import CHECK
from test_phone_layout import check

from accessions.models import Accession
from core import signoffs
from core.models import AccessKind, AccessRecord
from custody.models import CustodyEvent
from custody.tests.examples import moment

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.confirmation]


def fits(page, width, where):
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    if width < 576:
        issues = []
        check(page, where, issues)
        assert not issues
    elif where == "record":
        assert not page.evaluate(CHECK)["problems"]


@pytest.mark.parametrize("width", [1280, 360, 430])
@pytest.mark.parametrize("theme", ["light", "dark"])
def test_sign_correct_and_download(page, sign_in_as, demo, width, theme):
    page.set_viewport_size({"width": width, "height": 844})
    page.emulate_media(color_scheme=theme)
    sign_in_as("supervisor")
    accession = Accession.objects.get(client_reference="CAH-8821")
    specimen = accession.specimens.order_by("pk").first()
    page.goto(reverse("accessions:detail", args=[accession.pk]))
    expect(page.locator("html")).to_have_attribute("data-bs-theme", theme)
    trigger = page.get_by_role("link", name="Mark as legal case")
    trigger.press("Enter")
    dialog = page.locator("#vr-form-dialog")
    confirm = dialog.get_by_role("checkbox")
    expect(confirm).to_be_focused()
    fits(page, width, "mark")
    page.keyboard.press("Escape")
    expect(trigger).to_be_focused()
    trigger.press("Enter")
    expect(confirm).to_be_focused()
    page.keyboard.press("Space")
    dialog.get_by_role("button", name="Mark as legal case").press("Enter")
    expect(dialog).to_be_hidden()
    expect(page.get_by_role("heading", level=1)).to_contain_text("Custody record")
    record = page.get_by_role("link", name=f"Record transfer for {specimen.code}", exact=True)
    record.press("Enter")
    giver = field(dialog, "Handed over by")
    expect(giver).to_be_focused()
    giver.fill("Sky Example")
    field(dialog, "Handed to").fill("Lee Example")
    field(dialog, "Transfer time").fill(moment().replace("T", " "))
    # Leave the seal blank to check focus return and the password's one-entry lifetime.
    password = field(dialog, "Your password")
    password.fill(demo.password)
    sign = dialog.get_by_role("button", name="Sign transfer")
    sign.press("Enter")
    seal = field(dialog, "Seal reference")
    expect(seal).to_be_focused()
    expect(giver).to_have_value("Sky Example")
    expect(password).to_have_value("")
    fits(page, width, "record transfer")
    seal.fill("EX-16")
    password.fill(demo.password)
    sign.press("Enter")
    expect(dialog).to_be_hidden()
    expect(page.get_by_role("main")).to_contain_text("EX-16")
    correction = page.get_by_role("link", name=f"Correct transfer 1 for {specimen.code}")
    correction.press("Enter")
    expect(seal).to_have_value("EX-16")
    expect(password).to_have_value("")
    seal.fill("EX-17")
    field(dialog, "Reason for correction").fill("Transcribed the reference incorrectly")
    password.fill(demo.password)
    fits(page, width, "correction")
    dialog.get_by_role("button", name="Sign correction").press("Enter")
    expect(dialog).to_be_hidden()
    main = page.get_by_role("main")
    for text in ("EX-16", "EX-17", "Corrects entry 1", "Transcribed the reference incorrectly"):
        expect(main).to_contain_text(text)
    # A second transfer names the same recipient; one handover correction renames it in both.
    record.press("Enter")
    expect(giver).to_have_value("Lee Example")
    field(dialog, "Handed to").fill("Jo Example")
    field(dialog, "Transfer time").fill(moment(hour=12).replace("T", " "))
    seal.fill("EX-18")
    password.fill(demo.password)
    sign.press("Enter")
    expect(dialog).to_be_hidden()
    page.get_by_role("link", name=f"Correct handover after transfer 1 for {specimen.code}").press(
        "Enter"
    )
    name = field(dialog, "Corrected name")
    expect(name).to_have_value("Lee Example")
    name.fill("Lea Example")
    field(dialog, "Reason for correction").fill("Misspelled the recipient")
    password.fill(demo.password)
    fits(page, width, "handover")
    dialog.get_by_role("button", name="Sign both corrections").press("Enter")
    expect(dialog).to_be_hidden()
    for text in ("Lea Example", "Handover corrected with entry 5", "Misspelled the recipient"):
        expect(main).to_contain_text(text)
    fits(page, width, "record")
    page.get_by_role("button", name="Help", exact=True).click()
    expect(page.locator("#vr-help-tasks")).to_contain_text("Check a correction")
    page.keyboard.press("Escape")
    with page.expect_download() as download:
        page.get_by_role("link", name=f"Download PDF for {accession.number}").click()
    assert download.value.path().read_bytes().startswith(b"%PDF-")
    assert download.value.suggested_filename == f"custody-{accession.number}.pdf"
    entries = CustodyEvent.objects.order_by("number")
    assert len(entries) == 5 and entries[1].corrects == entries[0]
    assert (entries[3].corrects, entries[4].corrects) == (entries[1], entries[2])
    assert entries[3].handed_to == entries[4].handed_by == "Lea Example"
    assert all(signoffs.intact(event.signature) for event in entries)
    assert (
        AccessRecord.objects.filter(
            object_type="custody.legalcase", object_id=str(accession.pk), kind=AccessKind.FILE
        ).count()
        == 1
    )
    assert page.console_errors == []
