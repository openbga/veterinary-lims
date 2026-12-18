"""Entirely fictional paperwork, including independent receipt rows and keyboard recovery."""

import re

import pytest
from conftest import View
from django.urls import reverse
from helpers import field, pick, sign_in
from playwright.sync_api import Page, expect
from test_accessions import fill_new_animal, fits, start_receipt, today

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture
def paperwork(demo):
    from accessions.official_demo import seed_official_example

    example = seed_official_example(window_days=2)
    assert seed_official_example(window_days=2) == example
    return example


def assert_panel(page, view):
    panel = page.get_by_role("region", name="Official forms", exact=True)
    disclosure = panel.locator("summary").first
    expect(disclosure).to_be_visible()
    for width in (360, 390, 430) if view.phone else (view.viewport["width"],):
        page.set_viewport_size({**view.viewport, "width": width})
        for opened in (False, True):
            if opened:
                disclosure.press("Enter")
                expect(panel.get_by_text("Gray coat", exact=True)).to_be_visible()
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            assert panel.evaluate("el => el.scrollWidth <= el.clientWidth + 1")
            # Each value group stacks within one phone cell. A squeezed second child
            # used to make the disclosure and timestamp break one letter at a time.
            assert panel.locator("tbody td").evaluate_all(
                """cells => cells.every(cell => cell.childElementCount === 1 &&
                   cell.scrollWidth <= cell.clientWidth+1)"""
            )
            size = disclosure.bounding_box()
            assert size
            assert disclosure.evaluate("""el => {
                const text = document.createRange();
                text.selectNodeContents(el);
                return text.getClientRects().length === 1;
            }""")
            if view.phone:
                assert size["height"] >= 44
                button = panel.get_by_role("link", name=re.compile("^Correct form"))
                assert button.bounding_box()["height"] >= 44
            if opened:
                disclosure.press("Space")
                expect(panel.get_by_text("Gray coat", exact=True)).to_be_hidden()
    page.set_viewport_size(view.viewport)
    return panel


def test_enter_and_validation_keep_animal_and_paperwork_rows(
    page: Page, view: View, demo, paperwork
):
    from accessions.models import Accession, OfficialDeclaration

    sign_in(page, "demo_client_services", demo.password)
    dialog = start_receipt(page)
    field(dialog, "Client's reference").fill("EXAMPLE-300")
    field(dialog, "Collection date").fill(today().isoformat())
    field(dialog, "Client's reference").click()
    pick(field(dialog, "How it came"), label="Courier")
    field(dialog, "Clinical history").fill("Fictional administrative example")
    dialog.get_by_role("button", name="Add new animal", exact=True).click()
    animal = fill_new_animal(dialog, name="Example Rowan")
    dialog.get_by_role("button", name="Add official form", exact=True).click()
    row = dialog.get_by_role("group", name="Official form 1", exact=True)
    pick(field(row, "Animal on the form"), label="New animal 1 Example Rowan")
    row.get_by_role("radio", name=re.compile("^Example office record")).press("Space")
    field(row, "Draw date").fill(today().isoformat())
    field(row, "Form serial").fill("DEMO-0200")
    field(row, "The form states there are no markings").check()
    field(row, "Form serial").press("Enter")
    field(animal, "Animal name").press("Enter")
    expect(field(row, "Form serial")).to_have_value("DEMO-0200")
    expect(field(animal, "Animal name")).to_have_value("Example Rowan")
    dialog.get_by_role("button", name="Add official form", exact=True).click()
    other = dialog.get_by_role("group", name="Official form 2", exact=True)
    field(other, "Form serial").fill("DEMO-0201")
    other.get_by_role("button", name="Remove official form 2").click()
    expect(other).to_have_count(0)
    save = dialog.get_by_role("button", name="Receive accession", exact=True)
    # Row removal redraws the dialog. A keypress does not wait for enabled controls.
    expect(save).to_be_enabled()
    save.press("Enter")
    expect(field(row, "Animal description")).to_have_attribute("aria-invalid", "true")
    expect(field(row, "Form serial")).to_have_value("DEMO-0200")
    expect(field(animal, "Animal name")).to_have_value("Example Rowan")
    assert not Accession.objects.filter(client_reference="EXAMPLE-300").exists()
    field(row, "Animal description").fill("Gray coat")
    fits(page, view)
    save.press("Enter")
    expect(dialog).to_be_hidden()
    form = OfficialDeclaration.objects.get(serial="DEMO-0200")
    assert form.subject.animal.name == "Example Rowan"
    panel = assert_panel(page, view)
    panel.get_by_role("link", name=re.compile("^Correct form")).press("Enter")
    expect(dialog).to_be_visible()
    expect(dialog).to_contain_text("Existing orders keep their original serial")
    field(dialog, "Form serial").fill("DEMO-0202")
    dialog.locator("[data-vr-documentation-toggle]").click()
    help_panel = page.locator("#vr-documentation")
    expect(help_panel).to_contain_text("Existing orders keep their original serial")
    help_panel.get_by_role("button", name="Close documentation", exact=True).press("Enter")
    expect(field(dialog, "Form serial")).to_have_value("DEMO-0202")
    save = dialog.get_by_role("button", name="Correct form", exact=True)
    save.click()
    field(dialog, "Reason for recording or correcting the form").fill(
        "Correct the synthetic serial"
    )
    save.press("Enter")
    expect(dialog).to_be_hidden()
    expect(panel).to_contain_text("DEMO-0202")
    expect(panel).to_contain_text("DEMO-0200")
    assert OfficialDeclaration.objects.get(previous=form).serial == "DEMO-0202"
    assert page.console_errors == []


def test_signed_in_receiver_can_correct_paperwork_without_javascript(
    browser, browser_context_args, demo, paperwork
):
    with browser.new_context(**browser_context_args, java_script_enabled=False) as context:
        page = context.new_page()
        sign_in(page, "demo_client_services", demo.password)
        path = reverse("accessions:detail", args=[paperwork.subject.accession_id])
        page.goto(path)
        page.get_by_role("link", name=re.compile("^Correct form")).click()
        field(page, "Form serial").fill("DEMO-0400")
        page.get_by_role("button", name="Correct form", exact=True).click()
        expect(field(page, "Form serial")).to_have_value("DEMO-0400")
        field(page, "Reason for recording or correcting the form").fill(
            "Correct the synthetic copy"
        )
        page.get_by_role("button", name="Correct form", exact=True).click()
        expect(page).to_have_url(re.compile(path + "$"))
        expect(page.get_by_role("region", name="Official forms", exact=True)).to_contain_text(
            "DEMO-0400"
        )


def test_supervisor_changes_only_the_next_revision_after_error(
    page: Page, view: View, demo, paperwork
):
    sign_in(page, "demo_supervisor", demo.password)
    page.goto(reverse("catalog:test-edit", args=[paperwork.test_id]))
    dialog = page.locator("#vr-form-dialog")
    expect(field(dialog, "Official test")).to_be_checked()
    expect(field(dialog, "Form number")).to_have_value("DEMO-7")
    field(dialog, "Form edition").fill("Example B")
    days = field(dialog, "Maximum time from draw to receipt")
    days.clear()
    field(dialog, "Reason for change").fill("Record the example edition")
    save = dialog.get_by_role("button", name="Save changes", exact=True)
    save.press("Enter")
    expect(days).to_have_attribute("aria-invalid", "true")
    expect(field(dialog, "Form edition")).to_have_value("Example B")
    days.fill("0")
    fits(page, view)
    save.press("Enter")
    expect(dialog).to_be_hidden()
    paperwork.test.refresh_from_db()
    assert paperwork.test.official_form["edition"] == "Example B"
    assert paperwork.test.official_form["max_days"] == 0
    paperwork.refresh_from_db()
    assert paperwork.form["edition"] == "Example A"
    fits(page, view)
    assert page.console_errors == []


def test_receipt_rows_work_without_javascript(browser, browser_context_args, demo, paperwork):
    from accessions.models import OfficialDeclaration

    with browser.new_context(**browser_context_args, java_script_enabled=False) as context:
        page = context.new_page()
        sign_in(page, "demo_client_services", demo.password)
        page.goto(
            reverse(
                "accessions:receive",
                query={
                    "submitter": paperwork.subject.accession.submitter_id,
                },
            )
        )
        field(page, "Client's reference").fill("EXAMPLE-500")
        field(page, "Collection date").fill(today().isoformat())
        field(page, "How it came").select_option(label="Courier")
        page.get_by_role("button", name="Add new animal", exact=True).click()
        row = page.get_by_role("group", name="New animal 1", exact=True)
        field(row, "Animal name").fill("Example Ash")
        field(row, "Species").select_option(label="Dog")
        field(row, "Sex").select_option(label="Spayed female")
        page.get_by_role("button", name="Add official form", exact=True).click()
        form = page.get_by_role("group", name="Official form 1", exact=True)
        field(form, "Animal on the form").select_option(label="New animal 1 Example Ash")
        form.get_by_role("radio", name=re.compile("^Example office record")).check()
        field(form, "Draw date").fill(today().isoformat())
        field(form, "Form serial").fill("DEMO-0500")
        field(form, "The form states there are no markings").check()
        save = page.get_by_role("button", name="Receive accession", exact=True)
        save.click()
        expect(field(form, "Animal description")).to_have_attribute("aria-invalid", "true")
        expect(field(form, "Form serial")).to_have_value("DEMO-0500")
        expect(field(row, "Animal name")).to_have_value("Example Ash")
        field(form, "Animal description").fill("Gray coat")
        save.click()
        expect(page.get_by_role("region", name="Official forms", exact=True)).to_contain_text(
            "DEMO-0500"
        )
        assert (
            OfficialDeclaration.objects.get(serial="DEMO-0500").subject.animal.name == "Example Ash"
        )


def test_official_identifiers_keep_repeated_spaces(page: Page, demo, paperwork, view: View):
    from accessions.official import record_official_form
    from accounts.models import User
    from catalog.lab_tests import update_test
    from catalog.panels import create_panel

    supervisor = User.objects.get(username="demo_supervisor")
    accession = paperwork.subject.accession
    test = update_test(
        actor=supervisor,
        test_id=paperwork.test_id,
        expected_revision=paperwork.test.revision,
        reason="Synthetic revision",
        official_form={**paperwork.form, "number": "EX  7", "edition": "EX 7  <A>"},
    )
    create_panel(actor=supervisor, code="OFFICE", name="Office example", tests=[test])
    entry = record_official_form(
        actor=supervisor,
        accession_id=accession.pk,
        expected_revision=accession.revision,
        subject_id=paperwork.subject_id,
        test_id=test.pk,
        revision=test.current_revision.number,
        previous_id=paperwork.pk,
        reason="Correct the example",
        drawn_on=paperwork.drawn_on,
        description="Gray coat",
        no_markings=True,
        serial="EX   7",
    )
    sign_in(page, supervisor.username, demo.password)
    # Playwright text assertions normalize spaces. Read the browser's visible text directly.
    label = "EX  7 · edition EX 7  <A> · serial EX   7"
    assert entry.label == label
    serum = accession.specimens.get(specimen_type__code="SERUM")
    dialog = page.locator("#vr-form-dialog")
    outside = accession.specimens.get(specimen_type__code="URINE", parent_id__isnull=True)
    page.goto(reverse("accessions:order-add", args=[outside.pk]))
    native = dialog.locator(f"select[name=other_tests] option[value='{test.pk}']")
    assert label in native.evaluate("option => option.text").replace("\xa0", " ")
    pick(field(dialog, "Other tests, outside the catalog's rule"), str(test.pk))
    # The add-on item's request channel is another choice list in the same dialog.
    selected = dialog.locator(f".ts-control .item[data-value='{test.pk}']")
    assert label in selected.inner_text().replace("\xa0", " ")
    fits(page, view)
    for route in ("accessions:order-panel", "accessions:order-add"):
        page.goto(reverse(route, args=[serum.pk]))
        expect(dialog).to_be_visible()
        assert label in dialog.inner_text()
        fits(page, view)
    dialog.get_by_label(re.compile("^Example office record")).check()
    dialog.get_by_role("button", name="Order tests", exact=True).click()
    expect(dialog).to_be_hidden()
    assert label in page.get_by_role("region", name="Official forms", exact=True).inner_text()
    order = accession.orders.get(test=test)
    page.goto(reverse("accessions:order-detail", args=[order.pk]))
    assert label in page.locator("main").inner_text()
    page.goto(reverse("reports:release", args=[accession.pk]))
    assert label in page.locator("main").inner_text()
    page.get_by_role("button", name="Release report", exact=True).click()
    expect(page).to_have_url(re.compile(r"/reports/versions/\d+/$"))
    assert label in page.locator("main").inner_text()
    fits(page, view)
    for route, args in (
        ("catalog:test-detail", [test.pk]),
        ("catalog:test-revision", [test.pk, test.current_revision.number]),
        ("accessions:official-form", [accession.pk]),
    ):
        page.goto(reverse(route, args=args))
        assert "EX  7, edition EX 7  <A>" in page.locator("body").inner_text()
    page.goto(reverse("catalog:test-edit", args=[test.pk]))
    expect(field(dialog, "Form number")).to_have_value("EX  7")
    expect(field(dialog, "Form edition")).to_have_value("EX 7  <A>")
    page.goto(reverse("accessions:official-form", args=[accession.pk], query={"replace": entry.pk}))
    expect(field(dialog, "Form serial")).to_have_value("EX   7")
    assert page.console_errors == []
