"""Specimens and rejection reasons: client services records a specimen on an accession (the
animal, type, containers, coolant, a container problem and an acceptance with a deviation), a
technologist decides a specimen that waited, client services corrects one with a reason, a
supervisor keeps the rejection reasons, a refused save keeps what was typed, and each role reaches
only what it may. Run at a desktop and a phone width in both themes where a person does the work
(the `view` fixture)."""

import re

import pytest
from conftest import View
from helpers import described_text, field, native_select, pick, sign_in
from playwright.sync_api import Page, expect

# Ruled (26): seeded as before result entry; the mark runs before the demo fixture seeds.
pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.usefixtures("seed_before_results"),
]

DEVIATION = "Tube about half full: the blood to EDTA ratio is low."
STATEMENT = "The haematocrit and red cell indices may read low."
NOTE = "Clotted and haemolysed on arrival; the practice was asked to send a fresh sample."
REASON = "Containers counted again from the submission form."


def fits(page: Page, view: View) -> None:
    assert page.evaluate("document.documentElement.scrollWidth") <= view.viewport["width"]


def accession_named(reference: str):
    from accessions.models import Accession

    return Accession.objects.get(client_reference=reference, status="received")


def animal_choice(subject) -> str:
    """How the specimen form words the choice of an accession's animal."""
    animal = subject.animal
    return " · ".join(
        part for part in (animal.number, animal.name, subject.species.common_name) if part
    )


def specimen_on(accession, type_code: str, decision: str | None = None):
    from accessions.specimen_models import Specimen

    rows = Specimen.objects.filter(accession=accession, specimen_type__code=type_code)
    if decision is not None:
        rows = rows.filter(decision=decision)
    return rows.get()


def open_accession(page: Page, accession) -> None:
    page.goto(f"/accessions/{accession.pk}/")
    expect(page.get_by_role("heading", level=1, name=accession.number)).to_be_visible()


def panel_rows(page: Page):
    panel = page.get_by_role("region", name=re.compile("^Specimens"))
    return panel, panel.locator("tbody tr")


def decide(scope, label: str) -> None:
    scope.get_by_label(label, exact=True).check()


def open_form(page: Page, link, title: str):
    """Open a form from the page's own link: it opens in the shared dialog, headed by its title."""
    link.click()
    dialog = page.locator("#vr-form-dialog")
    expect(dialog).to_be_visible()
    expect(dialog.locator("#vr-form-title")).to_have_text(title)
    return dialog


def open_at(page: Page, path: str, title: str):
    """Open a form by its address: the dialog opens over the record page behind it."""
    page.goto(path)
    dialog = page.locator("#vr-form-dialog")
    expect(dialog).to_be_visible()
    expect(dialog.locator("#vr-form-title")).to_have_text(title)
    return dialog


def test_client_services_adds_a_specimen_accepted_with_a_deviation(page: Page, demo, view: View):
    from accessions.specimen_models import Specimen

    accession = accession_named("AMB-2207")
    heifer = accession.subjects.order_by("sequence").last()
    taken = accession.specimens.count()
    sign_in(page, "demo_client_services", demo.password)
    open_accession(page, accession)
    panel, rows = panel_rows(page)
    expect(rows).to_have_count(taken)
    # By its address; the panel's own link is covered by the last test of this file.
    expect(panel.get_by_role("link", name="Add specimen", exact=True)).to_be_visible()
    dialog = open_at(
        page, f"/accessions/{accession.pk}/specimens/new/", f"Add specimen to {accession.number}"
    )
    fits(page, view)

    pick(field(dialog, "Animal"), label=animal_choice(heifer))
    pick(field(dialog, "Specimen type"), label="Whole blood, EDTA")
    field(dialog, "Containers").fill("2")
    pick(field(dialog, "Coolant on arrival"), label="Cold packs, warm")
    dialog.get_by_label("Leaked", exact=True).check()
    decide(dialog, "Accepted with a deviation")
    field(dialog, "Deviation").fill(DEVIATION)
    dialog.get_by_label("Client consulted", exact=True).check()
    dialog.get_by_label("Client asked for testing to go ahead", exact=True).check()
    field(dialog, "Statement for the report").fill(STATEMENT)
    fits(page, view)
    dialog.get_by_role("button", name="Record specimen", exact=True).click()
    expect(dialog).to_be_hidden()

    code = f"{accession.number}-{taken + 1}"
    expect(page).to_have_url(re.compile(rf"/accessions/{accession.pk}/$"))
    expect(
        page.get_by_text(f"Specimen {code} recorded: Accepted with a deviation.")
    ).to_be_visible()
    panel, rows = panel_rows(page)
    expect(rows).to_have_count(taken + 1)
    row = rows.filter(has_text=code)
    expect(row).to_have_count(1)
    expect(row).to_contain_text("Whole blood, EDTA")
    expect(row).to_contain_text("Cold packs, warm")
    expect(row).to_contain_text("Leaked")
    expect(row).to_contain_text("Accepted with a deviation")
    expect(row.locator("td[data-vr-label=Containers]")).to_contain_text(re.compile(r"\b2$"))
    fits(page, view)

    specimen = Specimen.objects.get(code=code)
    assert specimen.subject_id == heifer.pk
    assert specimen.container_problems == ["leaked"]
    assert specimen.client_consulted and specimen.client_asked
    assert (specimen.deviation, specimen.report_statement) == (DEVIATION, STATEMENT)
    row.get_by_role("link", name=code, exact=True).click()
    expect(page.get_by_role("heading", level=1, name=code)).to_be_visible()
    decision = page.get_by_role("region", name="Receipt decision", exact=True)
    expect(decision).to_contain_text(DEVIATION)
    expect(decision).to_contain_text(STATEMENT)
    expect(decision).to_contain_text("Client consulted")
    fits(page, view)
    assert page.console_errors == []


def test_a_technologist_rejects_the_specimen_that_waited_for_its_decision(
    page: Page, demo, view: View
):
    from accessions.specimen_models import Decision

    accession = accession_named("EXP-MAPLE-1")
    waiting = specimen_on(accession, "PLASMA-CIT", Decision.PENDING)
    sign_in(page, "demo_technologist", demo.password)
    open_accession(page, accession)
    _panel, rows = panel_rows(page)
    row = rows.filter(has_text=waiting.display_code)
    expect(row).to_contain_text("Not decided yet")
    row.get_by_role("link", name=waiting.display_code, exact=True).click()
    expect(page.get_by_text("This specimen takes no tests until it is accepted.")).to_be_visible()
    dialog = open_form(
        page,
        page.get_by_role("link", name="Record decision", exact=True),
        f"Decide {waiting.display_code}",
    )
    # Not decided yet is not a choice here.
    expect(dialog.get_by_label("Not decided yet", exact=True)).to_have_count(0)
    decide(dialog, "Rejected")
    pick(field(dialog, "Reason for rejecting"), label="Too haemolysed to test")
    field(dialog, "Note on the rejection").fill(NOTE)
    fits(page, view)
    dialog.get_by_role("button", name="Record decision", exact=True).click()
    expect(dialog).to_be_hidden()

    expect(page).to_have_url(re.compile(rf"/accessions/specimens/{waiting.pk}/$"))
    expect(page.get_by_text(f"{waiting.display_code}: Rejected.")).to_be_visible()
    expect(page.get_by_text("This specimen takes no tests.")).to_be_visible()
    decision = page.get_by_role("region", name="Receipt decision", exact=True)
    expect(decision).to_contain_text("Rejected")
    expect(decision.get_by_role("link", name="Too haemolysed to test")).to_be_visible()
    expect(decision).to_contain_text(NOTE)
    history = page.get_by_role("region", name="History", exact=True)
    expect(history.get_by_text("Decision recorded")).to_have_count(1)
    expect(history).to_contain_text("Not decided yet")
    # Decided: the page no longer offers the decision, and the form sends the person back.
    expect(page.get_by_role("link", name="Record decision", exact=True)).to_have_count(0)
    page.goto(f"/accessions/specimens/{waiting.pk}/decide/")
    expect(page).to_have_url(re.compile(rf"/accessions/specimens/{waiting.pk}/$"))
    expect(
        page.get_by_text("This specimen is already decided. Correct it with a reason instead.")
    ).to_be_visible()
    fits(page, view)
    assert page.console_errors == []


def test_client_services_corrects_a_specimen_and_the_history_keeps_the_reason(
    page: Page, demo, view: View
):
    from accessions.specimen_models import Decision, Specimen

    accession = accession_named("CAH-8821")
    serum = specimen_on(accession, "SERUM")
    assert serum.containers == 1
    sign_in(page, "demo_client_services", demo.password)
    page.goto(f"/accessions/specimens/{serum.pk}/")
    expect(page.get_by_role("heading", level=1, name=serum.display_code)).to_be_visible()
    dialog = open_form(
        page,
        page.get_by_role("link", name="Correct specimen", exact=True),
        f"Correct {serum.display_code}",
    )
    # An unchanged specimen is not saved, and a correction needs its reason.
    field(dialog, "Reason for correction").fill(REASON)
    dialog.get_by_role("button", name="Save corrections", exact=True).click()
    expect(dialog.get_by_text("Change at least one detail before saving.").first).to_be_visible()
    field(dialog, "Containers").fill("3")
    field(dialog, "Reason for correction").fill("")
    dialog.get_by_role("button", name="Save corrections", exact=True).click()
    expect(field(dialog, "Reason for correction")).to_have_attribute("aria-invalid", "true")
    expect(field(dialog, "Containers")).to_have_value("3")
    assert Specimen.objects.get(pk=serum.pk).containers == 1
    field(dialog, "Reason for correction").fill(REASON)
    pick(field(dialog, "Coolant on arrival"), label="Dry ice present")
    fits(page, view)
    dialog.get_by_role("button", name="Save corrections", exact=True).click()
    expect(dialog).to_be_hidden()

    expect(page).to_have_url(re.compile(rf"/accessions/specimens/{serum.pk}/$"))
    expect(page.get_by_text("Corrections recorded with their reason.")).to_be_visible()
    expect(page.get_by_role("region", name="On arrival", exact=True)).to_contain_text(
        "Dry ice present"
    )
    history = page.get_by_role("region", name="History", exact=True)
    expect(history.get_by_text("Specimen corrected")).to_have_count(1)
    expect(history).to_contain_text(REASON)
    expect(history).to_contain_text("Containers")
    expect(history).to_contain_text("Coolant on arrival")
    expect(history).to_contain_text("Cold packs, still cold")  # the first value is kept ...
    expect(history).to_contain_text("Dry ice present")  # ... beside the new one
    fits(page, view)
    changed = Specimen.objects.get(pk=serum.pk)
    assert (changed.containers, changed.coolant_state) == (3, "dry_ice")
    assert changed.decision == Decision.ACCEPTED
    assert page.console_errors == []


def test_a_supervisor_adds_a_rejection_reason_and_retires_another(page: Page, demo, view: View):
    from accessions.specimen_models import RejectionReason

    sign_in(page, "demo_supervisor", demo.password)
    page.goto("/accessions/rejection-reasons/")
    expect(page.get_by_role("heading", level=1, name="Rejection reasons")).to_be_visible()
    rows = page.locator("table.vr-table tbody tr")
    expect(rows).to_have_count(5)
    fits(page, view)
    dialog = open_form(
        page,
        page.get_by_role("link", name="New rejection reason", exact=True).first,
        "New rejection reason",
    )
    field(dialog, "Wording").fill("Received frozen, the type is not tested frozen")
    field(dialog, "Code").fill("frozen")
    fits(page, view)
    dialog.get_by_role("button", name="Create rejection reason", exact=True).click()
    expect(dialog).to_be_hidden()
    expect(
        page.get_by_text("Received frozen, the type is not tested frozen added.")
    ).to_be_visible()
    expect(
        page.get_by_role("heading", level=1, name="Received frozen, the type is not tested frozen")
    ).to_be_visible()
    facts = page.get_by_role("region", name="Rejection reason", exact=True)
    expect(facts).to_contain_text("FROZEN")  # capitals are applied for the person
    expect(facts).to_contain_text("Specimens rejected with it")
    assert RejectionReason.objects.get(code="FROZEN").is_active

    # Retire one: it needs its reason, and the list then shows it as retired.
    retired = RejectionReason.objects.get(code="QNS")
    page.goto(f"/accessions/rejection-reasons/{retired.pk}/")
    dialog = open_form(
        page,
        page.get_by_role("link", name="Edit rejection reason", exact=True),
        f"Edit {retired.label}",
    )
    expect(dialog.get_by_text("A rejection reason's code never changes.")).to_be_visible()
    field(dialog, "Active").uncheck()
    dialog.get_by_role("button", name="Save changes", exact=True).click()
    expect(field(dialog, "Reason for change")).to_have_attribute("aria-invalid", "true")
    field(dialog, "Reason for change").fill("No longer used by the laboratory.")
    dialog.get_by_role("button", name="Save changes", exact=True).click()
    expect(dialog).to_be_hidden()
    expect(page.get_by_text("Changes recorded with their reason.")).to_be_visible()
    expect(page.get_by_text("This rejection reason is retired.")).to_be_visible()
    history = page.get_by_role("region", name="History", exact=True)
    expect(history).to_contain_text("No longer used by the laboratory.")
    expect(history).to_contain_text("Active")
    fits(page, view)
    assert not RejectionReason.objects.get(pk=retired.pk).is_active

    page.goto("/accessions/rejection-reasons/")
    expect(rows).to_have_count(6)
    expect(rows.filter(has_text=retired.label)).to_contain_text("Retired")
    expect(rows.filter(has_text="Received frozen")).to_contain_text("Active")
    fits(page, view)
    # A retired reason is no longer offered for a new rejection.
    from accessions.specimen_models import Decision

    waiting = specimen_on(accession_named("EXP-MAPLE-1"), "PLASMA-CIT", Decision.PENDING)
    dialog = open_at(
        page, f"/accessions/specimens/{waiting.pk}/decide/", f"Decide {waiting.display_code}"
    )
    decide(dialog, "Rejected")
    options = (
        native_select(field(dialog, "Reason for rejecting")).locator("option").all_text_contents()
    )
    assert (
        retired.label not in options and "Received frozen, the type is not tested frozen" in options
    )
    assert page.console_errors == []


def test_each_role_sees_only_the_specimen_actions_it_may_use(page: Page, demo):
    from accessions.specimen_models import Decision

    accession = accession_named("EXP-MAPLE-1")
    waiting = specimen_on(accession, "PLASMA-CIT", Decision.PENDING)
    accepted = specimen_on(accession, "SERUM")
    sign_in(page, "demo_technologist", demo.password)
    open_accession(page, accession)
    expect(page.get_by_role("link", name="Add specimen", exact=True)).to_have_count(1)
    page.goto(f"/accessions/specimens/{accepted.pk}/")
    expect(page.get_by_role("heading", level=1, name=accepted.display_code)).to_be_visible()
    expect(page.get_by_role("link", name="Correct specimen", exact=True)).to_have_count(0)
    expect(page.get_by_role("link", name="Record decision", exact=True)).to_have_count(0)
    assert page.goto(f"/accessions/specimens/{accepted.pk}/correct/").status == 403
    page.goto(f"/accessions/specimens/{waiting.pk}/")
    expect(page.get_by_role("link", name="Record decision", exact=True)).to_have_count(1)
    expect(page.get_by_role("link", name="Correct specimen", exact=True)).to_have_count(0)
    assert page.goto(f"/accessions/specimens/{waiting.pk}/decide/").status == 200
    # Reasons are read, not kept.
    page.goto("/accessions/rejection-reasons/")
    expect(page.get_by_role("link", name="New rejection reason")).to_have_count(0)

    page.context.clear_cookies()
    sign_in(page, "demo_pathologist", demo.password)
    open_accession(page, accession)
    _panel, rows = panel_rows(page)
    expect(rows.first).to_be_visible()  # reads the specimens
    expect(page.get_by_role("link", name="Add specimen")).to_have_count(0)
    page.goto(f"/accessions/specimens/{waiting.pk}/")
    for action in ("Record decision", "Correct specimen"):
        expect(page.get_by_role("link", name=action, exact=True)).to_have_count(0)
    assert page.goto(f"/accessions/{accession.pk}/specimens/new/").status == 403

    page.context.clear_cookies()
    sign_in(page, "demo_client_services", demo.password)
    page.goto(f"/accessions/specimens/{accepted.pk}/")
    expect(page.get_by_role("link", name="Correct specimen", exact=True)).to_have_count(1)
    expect(page.get_by_role("link", name="Record decision", exact=True)).to_have_count(0)
    page.goto("/accessions/rejection-reasons/")
    expect(page.get_by_role("link", name="New rejection reason")).to_have_count(0)
    assert page.goto("/accessions/rejection-reasons/new/").status == 403


def test_a_refused_save_keeps_what_was_typed(page: Page, demo, view: View):
    from accessions.specimen_models import Specimen

    accession = accession_named("CAH-8830")
    taken = Specimen.objects.filter(accession=accession).count()
    sign_in(page, "demo_client_services", demo.password)
    dialog = open_at(
        page, f"/accessions/{accession.pk}/specimens/new/", f"Add specimen to {accession.number}"
    )
    pick(field(dialog, "Specimen type"), label="Urine")
    field(dialog, "Containers").fill("4")
    pick(field(dialog, "Coolant on arrival"), label="Dry ice gone")
    dialog.get_by_label("Broken", exact=True).check()
    decide(dialog, "Accepted with a deviation")
    field(dialog, "Deviation").fill(DEVIATION)
    dialog.get_by_label("Client consulted", exact=True).check()
    dialog.get_by_role("button", name="Record specimen", exact=True).click()

    # Refused beside the field it concerns, in the dialog; nothing typed is lost; nothing saved.
    statement = field(dialog, "Statement for the report")
    expect(statement).to_have_attribute("aria-invalid", "true")
    assert "Required for this decision." in described_text(page, "id_report_statement")
    expect(dialog).to_be_visible()
    expect(dialog.locator("#vr-form-title")).to_have_text(f"Add specimen to {accession.number}")
    expect(field(dialog, "Deviation")).to_have_value(DEVIATION)
    expect(field(dialog, "Containers")).to_have_value("4")
    expect(dialog.get_by_label("Accepted with a deviation", exact=True)).to_be_checked()
    expect(dialog.get_by_label("Broken", exact=True)).to_be_checked()
    expect(dialog.get_by_label("Client consulted", exact=True)).to_be_checked()
    expect(
        dialog.get_by_label("Client asked for testing to go ahead", exact=True)
    ).not_to_be_checked()
    expect(dialog.get_by_role("alert").first).to_be_visible()
    fits(page, view)
    assert Specimen.objects.filter(accession=accession).count() == taken

    # Writing the statement then saves it, with what was kept.
    statement.fill(STATEMENT)
    dialog.get_by_role("button", name="Record specimen", exact=True).click()
    expect(dialog).to_be_hidden()
    expect(page).to_have_url(re.compile(rf"/accessions/{accession.pk}/$"))
    code = f"{accession.number}-{taken + 1}"
    row = (
        page.get_by_role("region", name=re.compile("^Specimens"))
        .locator("tbody tr")
        .filter(has_text=code)
    )
    expect(row).to_contain_text("Urine")
    expect(row).to_contain_text("Broken")
    expect(row).to_contain_text("Accepted with a deviation")
    assert Specimen.objects.get(code=code).deviation == DEVIATION
    assert page.console_errors == []


def test_adding_from_the_panel_link_closes_the_dialog_and_shows_the_specimen(page: Page, demo):
    accession = accession_named("CAH-8830")
    taken = accession.specimens.count()
    sign_in(page, "demo_client_services", demo.password)
    open_accession(page, accession)
    panel, rows = panel_rows(page)
    dialog = open_form(
        page,
        panel.get_by_role("link", name="Add specimen", exact=True),
        f"Add specimen to {accession.number}",
    )
    pick(field(dialog, "Specimen type"), label="Urine")
    pick(field(dialog, "Coolant on arrival"), label="Cold packs, still cold")
    dialog.get_by_role("button", name="Record specimen", exact=True).click()
    expect(dialog).to_be_hidden()
    expect(rows).to_have_count(taken + 1)


def test_a_technologist_decides_and_adds_specimens_at_the_bench(page: Page, demo, view: View):
    """The Receipt decisions page: a card each, the decision as buttons that open only their own
    section, Save and next specimen, and Add a specimen keeping the animal and coolant."""
    from accessions.specimen_models import Decision, Specimen

    accession = accession_named("EXP-MAPLE-1")
    waiting = specimen_on(accession, "PLASMA-CIT", Decision.PENDING)
    received = Specimen.objects.filter(accession=accession, parent__isnull=True)
    total = received.count()
    decided = received.exclude(decision=Decision.PENDING).count()
    sign_in(page, "demo_technologist", demo.password)
    open_accession(page, accession)
    panel, _rows = panel_rows(page)
    panel.get_by_role("link", name="Receipt decisions", exact=True).click()
    expect(page.get_by_role("heading", level=1)).to_have_text(
        f"Receipt decisions for {accession.number}"
    )
    expect(page.get_by_text(f"{decided} of {total}", exact=True)).to_be_visible()
    fits(page, view)

    card = page.locator(f"#specimen-{waiting.pk}")
    deviation = card.locator('[data-vr-decision-section="deviation"]')
    rejection = card.locator('[data-vr-decision-section="rejected"]')
    expect(card.get_by_label("Not decided yet", exact=True)).to_have_count(0)
    expect(deviation).to_be_hidden()
    expect(rejection).to_be_hidden()
    # The buttons are radios: the keyboard moves the choice and opens its section.
    card.get_by_label("Accepted", exact=True).focus()
    page.keyboard.press("ArrowRight")
    expect(card.get_by_label("Accepted with a deviation", exact=True)).to_be_checked()
    expect(deviation).to_be_visible()
    decide(card, "Rejected")
    expect(deviation).to_be_hidden()
    expect(rejection).to_be_visible()
    box = card.locator("label", has_text="Rejected").first.bounding_box()
    assert box and box["height"] >= 44
    pick(field(card, "Reason for rejecting"), label="Too haemolysed to test")
    field(card, "Note on the rejection").fill(NOTE)
    card.get_by_role("button", name="Save and next specimen", exact=True).click()

    expect(page.get_by_text(f"{waiting.display_code}: Rejected.")).to_be_visible()
    expect(page.get_by_text(f"{decided + 1} of {total}", exact=True)).to_be_visible()
    waiting.refresh_from_db()
    assert waiting.decision == Decision.REJECTED and waiting.rejection_note == NOTE
    expect(page.locator(f"#specimen-{waiting.pk}").locator("form")).to_have_count(0)

    adding = page.locator("#add-specimen")
    subjects = list(accession.subjects.exclude(kind="pool").order_by("sequence"))
    if len(subjects) > 1:
        adding.get_by_label(animal_choice(subjects[0]), exact=True).check()
    pick(field(adding, "Specimen type"), label="Whole blood, EDTA")
    adding.get_by_role("button", name=re.compile("^One more")).click()
    expect(field(adding, "Containers")).to_have_value("2")
    decide(adding, "Cold packs, warm")
    decide(adding, "Not decided yet")
    fits(page, view)
    adding.get_by_role("button", name="Save and add another", exact=True).click()

    code = f"{accession.number}-{accession.specimens.filter(parent__isnull=True).count()}"
    expect(page.get_by_text(f"Specimen {code} recorded: Not decided yet.")).to_be_visible()
    added = Specimen.objects.get(code=code)
    assert added.containers == 2 and added.coolant_state == "warm" and added.is_pending
    adding = page.locator("#add-specimen")
    expect(adding.get_by_label("Cold packs, warm", exact=True)).to_be_checked()
    expect(page.locator(f"#specimen-{added.pk}").locator("form")).to_have_count(1)
