"""Method register: a supervisor records a method from the test's page and adds its evidence and a
file; the supervisor who wrote it is not offered Approve (and says why); a pathologist opens the
register, reads the method and approves it; the test's page then names the approved method with its
day and approver; the supervisor corrects it with a reason; a second method replaces the first (the
first shows Retired); the supervisor retires the approved one and the test's page says why it has no
approved method. A role that only reads sees no controls to change anything. Every method the
demonstration seed invented says "Demonstration value" wherever it is shown. Run at a desktop and a
phone width in both themes (the `view` fixture)."""

import re
from urllib.parse import urljoin

import pytest
from conftest import View
from helpers import described_text, field, pick, sign_in
from method_fixtures import png_bytes
from playwright.sync_api import Locator, Page, expect
from test_catalog import no_sideways_scroll, open_catalog, submit
from test_phone_layout import open_filter_sheet
from test_reference_intervals import search_list

pytestmark = pytest.mark.django_db(transaction=True)

DEMO = "Demonstration value"
TEST_NAME = "E2E Method Panel"
TEST_CODE = "E2E-MP"
FIRST = "E2E first record"
SECOND = "E2E second record"
CONTROLS = (
    "Record a method",
    "Edit method",
    "Correct method",
    "Add evidence",
    "Approve method",
    "Retire method",
    "Withdraw evidence",
)
AUTHOR_NOTE = "You recorded or changed this method or its evidence; another supervisor or"


def lab_day() -> str:
    from catalog.intervals import today

    return today().isoformat()


def display_name(username: str) -> str:
    from accounts.models import User

    user = User.objects.get(username=username)
    return user.get_full_name() or user.username


def switch_to(page: Page, username: str, password: str) -> None:
    """Sign in as another account in the same browser."""
    page.context.clear_cookies()
    sign_in(page, username, password)
    expect(page.get_by_role("heading", level=1, name="Dashboard")).to_be_visible()


def make_test():
    """A test of the laboratory with no method recorded."""
    from accounts.models import User
    from catalog.lab_tests import create_test
    from catalog.models import Section, SpecimenType

    return create_test(
        actor=User.objects.get(username="demo_supervisor"),
        code=TEST_CODE,
        name=TEST_NAME,
        section=Section.objects.order_by("name").first(),
        specimen_types=[SpecimenType.objects.order_by("name").first()],
    )


def open_form(page: Page, link: str, title: str) -> Locator:
    """Open a form from its link on the page: the dialog, with its title."""
    page.get_by_role("link", name=link, exact=True).first.click()
    dialog = page.locator("#vr-form-dialog")
    expect(dialog).to_be_visible()
    expect(dialog.locator("#vr-form-title")).to_have_text(title)
    return dialog


def in_reach(view: View, dialog: Locator, name: str) -> None:
    """The dialog's action is on screen without scrolling, and a finger can hit it."""
    box = dialog.get_by_role("button", name=name, exact=True).bounding_box()
    assert box, name
    assert box["x"] >= 0 and box["x"] + box["width"] <= view.viewport["width"] + 1, box
    assert box["y"] + box["height"] <= view.viewport["height"] + 1, box
    if view.phone:
        assert box["height"] >= 44, box


def no_form_overflow(page: Page) -> None:
    assert page.evaluate(
        "document.documentElement.scrollWidth <= document.documentElement.clientWidth + 1"
    ), "The dialog must not introduce horizontal document scrolling."


def heading_of(page: Page, text: str):
    return page.get_by_role("heading", level=1, name=re.compile(re.escape(text)))


def record_method(page: Page, view: View, name: str, procedure: str, summary: str) -> None:
    dialog = open_form(page, "Record a method", "Record a method")
    expect(field(dialog, "Name")).to_be_focused()
    no_form_overflow(page)
    in_reach(view, dialog, "Record method")
    field(dialog, "Name").fill(name)
    field(dialog, "Procedure document").fill(procedure)
    field(dialog, "Principle and scope").fill(summary)
    submit(page, "Record method")
    expect(page.get_by_text(re.compile(r"recorded in development\."))).to_be_visible()


def add_evidence(page: Page, view: View, title: str, *, file=None) -> None:
    dialog = open_form(page, "Add evidence", "Add evidence")
    no_form_overflow(page)
    pick(field(dialog, "Kind"), label="Verification")
    field(dialog, "Completed on").fill(lab_day())
    field(dialog, "Title").fill(title)
    field(dialog, "Report").fill("E2E-RPT-" + title[-3:])
    field(dialog, "What it shows").fill("Synthetic: the method met its stated limits.")
    if file is not None:
        dialog.locator("input[type=file]").set_input_files(str(file))
        expect(dialog.locator("[data-vr-files-list]")).to_contain_text(file.name)
    in_reach(view, dialog, "Add evidence")
    submit(page, "Add evidence")
    expect(
        page.get_by_text(re.compile(r"^Evidence recorded( with \d+ files?)?\.$"))
    ).to_be_visible()
    expect(page.get_by_role("region", name=re.compile("^Evidence"))).to_contain_text(title)


def approve(page: Page, view: View, *, replaces: str = "") -> None:
    dialog = open_form(page, "Approve method", "Approve method")
    expect(dialog.get_by_role("region", name="Method to approve")).to_be_visible()
    expect(dialog.get_by_role("region", name=re.compile("^Current evidence"))).to_contain_text(
        "Verification"
    )
    replaced = dialog.get_by_role("region", name="Approved method it replaces")
    if replaces:
        expect(replaced).to_contain_text(replaces)
        expect(replaced).to_contain_text("retires it")
    else:
        expect(replaced).to_contain_text("has no approved method now: nothing is retired")
    expect(dialog).to_contain_text(
        "does not make the laboratory accredited, compliant or validated"
    )
    no_form_overflow(page)
    field(dialog, "Note").fill("Synthetic: reviewed against the report.")
    in_reach(view, dialog, "Approve method")
    submit(page, "Approve method")
    expect(page.get_by_text(re.compile(r" approved for "))).to_be_visible()


def test_a_method_is_recorded_evidenced_approved_corrected_replaced_and_retired(
    page: Page, demo, view: View, tmp_path
):
    from catalog.method_models import Method

    test = make_test()
    report = tmp_path / "e2e-validation-report.png"
    report.write_bytes(png_bytes())
    day = lab_day()
    approver = display_name("demo_pathologist")

    # The supervisor records a method from the test's page.
    sign_in(page, "demo_supervisor", demo.password)
    page.goto(f"/tests/{test.pk}/")
    notice = page.get_by_text(re.compile("has no approved method: none has been recorded"))
    expect(notice).to_be_visible()
    section = page.get_by_role("region", name=re.compile("^Method"))
    expect(section.get_by_text("No methods recorded")).to_be_visible()
    # Cancel leaves a clean form, and the focus returns to the link that opened it.
    dialog = open_form(page, "Record a method", "Record a method")
    expect(field(dialog, "Name")).to_be_focused()
    page.keyboard.press("Escape")
    expect(page.locator("#vr-form-dialog")).to_be_hidden()
    expect(page.get_by_role("link", name="Record a method", exact=True).first).to_be_focused()

    record_method(
        page,
        view,
        FIRST,
        "E2E-SOP-001 rev 1",
        "Synthetic scope.",
    )
    expect(heading_of(page, f"{TEST_NAME} · Method 1 · {FIRST}")).to_be_visible()
    first = Method.objects.get(test=test, version=1)
    assert first.status == "development"
    assert first.is_demo is False
    # Typed by staff, not seeded: no demonstration mark anywhere.
    expect(page.get_by_text(DEMO)).to_have_count(0)
    # Without evidence its author is told, not offered, Approve.
    expect(page.get_by_text(AUTHOR_NOTE)).to_be_visible()
    expect(page.get_by_role("link", name="Approve method")).to_have_count(0)
    expect(page.get_by_text("No evidence recorded")).to_be_visible()
    no_sideways_scroll(page, view)

    # Evidence with a small file; the author is still not offered Approve.
    add_evidence(page, view, "E2E report 001", file=report)
    evidence = page.get_by_role("region", name=re.compile("^Evidence"))
    expect(
        evidence.get_by_role("link", name=re.compile(r"^e2e-validation-report\.png"))
    ).to_be_visible()
    expect(evidence).to_contain_text("Not scanned")
    expect(evidence).to_contain_text("Verification")
    expect(evidence).to_contain_text(day)
    expect(page.get_by_text(AUTHOR_NOTE)).to_be_visible()
    expect(page.get_by_role("link", name="Approve method")).to_have_count(0)
    expect(page.get_by_role("link", name="Edit method").first).to_be_visible()
    # The page for Approve says the same when the address is opened directly.
    page.goto(f"/methods/{first.pk}/approve/")
    expect(page.locator("#vr-form-dialog")).to_be_visible()
    expect(page.locator("#vr-form-dialog")).to_contain_text(AUTHOR_NOTE)
    expect(
        page.locator("#vr-form-dialog").get_by_role("button", name="Approve method")
    ).to_have_count(0)
    page.locator("#vr-form-dialog").get_by_role("link", name="Cancel", exact=True).click()
    expect(page.locator("#vr-form-dialog")).to_be_hidden()
    assert Method.objects.get(pk=first.pk).status == "development"

    # A pathologist opens the register from the menu and finds the method.
    switch_to(page, "demo_pathologist", demo.password)
    open_catalog(page, view, "Method register")
    expect(page).to_have_url(re.compile(r"/methods/$"))
    search_list(page, view, TEST_CODE)
    rows = page.locator("table.vr-table tbody tr")
    expect(rows).to_have_count(1)
    expect(rows.first).to_contain_text(f"Method 1 · {FIRST}")
    expect(rows.first).to_contain_text("In development")
    expect(rows.first).to_contain_text(TEST_NAME)
    expect(rows.first).not_to_contain_text(DEMO)
    no_sideways_scroll(page, view)
    rows.first.get_by_role("link", name=re.compile("^Method 1")).click()
    expect(heading_of(page, f"{TEST_NAME} · Method 1")).to_be_visible()
    expect(page.get_by_role("region", name="Method", exact=True)).to_contain_text(
        "E2E-SOP-001 rev 1"
    )
    expect(page.get_by_text(AUTHOR_NOTE)).to_have_count(0)
    for label in ("Edit method", "Correct method", "Add evidence", "Retire method"):
        expect(page.get_by_role("link", name=label)).to_have_count(0)
    assert page.goto(f"/methods/{first.pk}/edit/").status == 403
    assert page.goto(f"/methods/{first.pk}/evidence/new/").status == 403
    page.console_errors.clear()  # a refused page logs its failed load
    page.goto(f"/methods/{first.pk}/")

    # Approving: the dialog shows the method and its evidence, and replaces nothing yet.
    approve(page, view)
    expect(page.get_by_text(re.compile(r"Test revision \d+ names it\."))).to_be_visible()
    facts = page.get_by_role("region", name="Method", exact=True)
    expect(facts).to_contain_text("Approved")
    expect(facts).to_contain_text(day)
    expect(facts).to_contain_text(approver)
    expect(page.get_by_text(f"Approved on {day}")).to_be_visible()
    revisions = page.get_by_role("region", name=re.compile("^Test revisions that name this method"))
    expect(revisions).to_contain_text("In force")
    history = page.get_by_role("region", name=re.compile("History"))
    expect(history).to_contain_text("Method recorded")
    expect(history).to_contain_text("Evidence recorded: E2E report 001")
    expect(history).to_contain_text("Method approved")
    expect(history).to_contain_text("Synthetic: reviewed against the report.")
    expect(page.get_by_role("link", name="Approve method")).to_have_count(0)
    first.refresh_from_db()
    assert first.status == "approved"
    assert first.approved_by.username == "demo_pathologist"
    no_sideways_scroll(page, view)

    # The test's page names the approved method with its day and approver.
    page.get_by_role("region", name="Method", exact=True).get_by_role(
        "link", name=TEST_NAME
    ).click()
    expect(heading_of(page, TEST_NAME)).to_be_visible()
    section = page.get_by_role("region", name=re.compile("^Method"))
    expect(section).to_contain_text(
        f"Performed under Method 1 · {FIRST}, approved on {day} by {approver}"
    )
    expect(section.get_by_text("No approved method", exact=True)).to_have_count(0)
    expect(section.get_by_role("link", name="Method register")).to_be_visible()
    expect(page.get_by_role("link", name="Record a method")).to_have_count(0)  # a pathologist reads
    no_sideways_scroll(page, view)

    # The supervisor corrects the approved method: a reason is required, and what was typed stays.
    switch_to(page, "demo_supervisor", demo.password)
    page.goto(f"/methods/{first.pk}/")
    expect(page.get_by_role("link", name="Edit method")).to_have_count(0)  # approved: corrected
    dialog = open_form(page, "Correct method", "Correct method")
    expect(dialog).to_contain_text("A correction fixes how the method is described")
    expect(field(dialog, "Name")).to_be_focused()
    summary = "Synthetic scope including the second reference."
    field(dialog, "Principle and scope").fill(summary)
    in_reach(view, dialog, "Correct method")
    dialog.get_by_role("button", name="Correct method", exact=True).click()
    reason = field(dialog, "Reason for correction")
    expect(reason).to_have_attribute("aria-invalid", "true")
    expect(reason).to_be_focused()
    assert "required" in described_text(page, reason.get_attribute("id")).lower()
    expect(field(dialog, "Principle and scope")).to_have_value(summary)
    assert Method.objects.get(pk=first.pk).summary != summary
    reason.fill("The second reference was left out of the description.")
    submit(page, "Correct method")
    expect(page.get_by_text("Correction recorded with its reason.")).to_be_visible()
    corrections = page.get_by_role("region", name=re.compile("^Corrections"))
    expect(corrections).to_contain_text("The second reference was left out")
    expect(corrections).to_contain_text("Principle and scope")
    expect(corrections).to_contain_text("Synthetic scope.")
    expect(corrections).to_contain_text(summary)
    expect(page.get_by_role("region", name="Method", exact=True)).to_contain_text("Approved")
    expect(page.get_by_role("region", name=re.compile("History"))).to_contain_text(
        "Method corrected"
    )
    no_sideways_scroll(page, view)

    # A second method: its form starts from the first, and the first stays approved meanwhile.
    page.goto(f"/tests/{test.pk}/")
    dialog = open_form(page, "Record a method", "Record a method")
    expect(dialog).to_contain_text(f"filled in from Method 1 · {FIRST}")
    expect(field(dialog, "Name")).to_have_value(FIRST)
    expect(field(dialog, "Principle and scope")).to_have_value(summary)
    field(dialog, "Name").fill(SECOND)
    field(dialog, "Procedure document").fill("E2E-SOP-002 rev 1")
    submit(page, "Record method")
    expect(heading_of(page, f"{TEST_NAME} · Method 2 · {SECOND}")).to_be_visible()
    second = Method.objects.get(test=test, version=2)
    add_evidence(page, view, "E2E report 002")
    page.goto(f"/tests/{test.pk}/")
    section = page.get_by_role("region", name=re.compile("^Method"))
    expect(section).to_contain_text("Performed under Method 1")
    expect(section).to_contain_text(
        "is in development: approve or retire it before recording another"
    )
    expect(page.get_by_role("link", name="Record a method")).to_have_count(0)

    # The pathologist approves it; the approval says what it replaces and retires it.
    switch_to(page, "demo_pathologist", demo.password)
    page.goto(f"/methods/{second.pk}/")
    approve(page, view, replaces=f"Method 1 · {FIRST}")
    expect(page.get_by_text(re.compile("Method 2 · .* approved for"))).to_be_visible()
    first.refresh_from_db()
    assert first.status == "retired"
    assert first.retired_on.isoformat() == day
    page.goto("/methods/")
    search_list(page, view, TEST_CODE)
    rows = page.locator("table.vr-table tbody tr")
    expect(rows).to_have_count(2)
    expect(rows.nth(0)).to_contain_text("Method 2")
    expect(rows.nth(0)).to_contain_text("Approved")
    expect(rows.nth(1)).to_contain_text("Method 1")
    expect(rows.nth(1)).to_contain_text("Retired")
    rows.nth(1).get_by_role("link", name=re.compile("^Method 1")).click()
    expect(page.get_by_text("This method is retired and is kept as it was")).to_be_visible()
    expect(page.get_by_role("region", name="Method", exact=True)).to_contain_text(
        f"Replaced by method 2, approved on {day}."
    )
    expect(page.get_by_role("region", name=re.compile("^Evidence"))).to_contain_text(
        "e2e-validation-report.png"
    )
    # Retired: nothing is offered to change it, by anyone.
    for label in (
        "Edit method",
        "Correct method",
        "Retire method",
        "Add evidence",
        "Approve method",
    ):
        expect(page.get_by_role("link", name=label)).to_have_count(0)
    no_sideways_scroll(page, view)

    # The supervisor retires the approved method: the form says what follows, and needs a reason.
    switch_to(page, "demo_supervisor", demo.password)
    page.goto(f"/methods/{second.pk}/")
    dialog = open_form(page, "Retire method", "Retire method")
    expect(dialog).to_contain_text("the test cannot be ordered until another method is approved")
    expect(dialog).to_contain_text("A retired method never changes again")
    expect(field(dialog, "Reason for retiring")).to_be_focused()
    in_reach(view, dialog, "Retire method")
    dialog.get_by_role("button", name="Retire method", exact=True).click()
    reason = field(dialog, "Reason for retiring")
    expect(reason).to_have_attribute("aria-invalid", "true")
    expect(reason).to_be_focused()
    assert "required" in described_text(page, reason.get_attribute("id")).lower()
    assert Method.objects.get(pk=second.pk).status == "approved"
    reason.fill("Synthetic record withdrawn from use.")
    submit(page, "Retire method")
    expect(
        page.get_by_text(
            re.compile(r"Method 2 · .* retired\. Its record, evidence and files are kept")
        )
    ).to_be_visible()
    facts = page.get_by_role("region", name="Method", exact=True)
    expect(facts).to_contain_text("Retired on")
    expect(facts).to_contain_text("Synthetic record withdrawn from use.")
    no_sideways_scroll(page, view)

    # The test's page says it has no approved method, and why.
    page.get_by_role("region", name="Method", exact=True).get_by_role(
        "link", name=TEST_NAME
    ).click()
    section = page.get_by_role("region", name=re.compile("^Method"))
    expect(section.get_by_text("No approved method", exact=True)).to_be_visible()
    expect(section).to_contain_text(
        f"{TEST_NAME} has no approved method: method 2 was retired on {day}."
    )
    expect(section).not_to_contain_text("Performed under")
    expect(section.locator("tbody tr")).to_have_count(2)
    expect(section.locator("tbody tr").filter(has_text="Retired")).to_have_count(2)
    expect(page.get_by_role("link", name="Record a method").first).to_be_visible()
    no_sideways_scroll(page, view)
    assert page.console_errors == []

    from django.db import transaction

    from catalog.methods import orderable

    with transaction.atomic():
        answer = orderable(test)
    assert not answer.allowed
    assert "method 2 was retired on" in answer.reason


def test_a_form_that_cannot_be_saved_says_so_and_offers_no_save(page: Page, demo, view: View):
    """Approve and Retire opened for a method that cannot take them: the notice, and no button."""
    from catalog.method_models import Method

    retired = Method.objects.get(test__code="FEC-SMEAR")
    sign_in(page, "demo_supervisor", demo.password)
    page.goto(f"/methods/{retired.pk}/retire/")
    dialog = page.locator("#vr-form-dialog")
    expect(dialog).to_be_visible()
    expect(dialog.get_by_text("This method is retired and is kept as it was.")).to_be_visible()
    expect(dialog.get_by_role("button", name="Retire method")).to_have_count(0)
    no_form_overflow(page)
    dialog.get_by_role("link", name="Cancel", exact=True).click()
    expect(dialog).to_be_hidden()


def test_a_demonstration_method_is_marked_wherever_it_is_shown(page: Page, demo, view: View):
    from catalog.method_models import Method

    approver = display_name("demo_pathologist")
    chem = Method.objects.get(test__code="CHEM", version=2)
    old_chem = Method.objects.get(test__code="CHEM", version=1)
    sign_in(page, "demo_technologist", demo.password)
    open_catalog(page, view, "Method register")
    rows = page.locator("table.vr-table tbody tr")
    expect(rows.first).to_be_visible()
    # Every method here is invented: each row says so, beside the name.
    assert rows.count() >= 10
    for text in rows.all_inner_texts():
        assert DEMO in text, text
    expect(page.get_by_text("Approval records the laboratory's own decision")).to_be_visible()
    no_sideways_scroll(page, view)

    search_list(page, view, "CHEM")
    chem_rows = rows.filter(has_text="Chemistry profile")
    expect(chem_rows).to_have_count(2)
    expect(chem_rows.nth(0)).to_contain_text("Method 2 · Chemistry record B")
    expect(chem_rows.nth(0)).to_contain_text("Approved")
    expect(chem_rows.nth(1)).to_contain_text("Method 1 · Chemistry record A")
    expect(chem_rows.nth(1)).to_contain_text("Retired")
    chem_rows.nth(0).get_by_role("link", name=re.compile("^Method 2")).click()

    expect(heading_of(page, "Chemistry profile · Method 2")).to_be_visible()
    notice = page.get_by_text(re.compile("^Demonstration value: this method was invented"))
    expect(notice).to_be_visible()
    expect(notice).to_contain_text("does not describe how any laboratory performs the test")
    expect(
        page.get_by_role("region", name="Method", exact=True).get_by_text(DEMO, exact=True)
    ).to_have_count(1)
    facts = page.get_by_role("region", name="Method", exact=True)
    expect(facts).to_contain_text("DEMO-CHEM-02")
    expect(facts).to_contain_text("Approved on")
    expect(facts).to_contain_text(chem.approved_on.isoformat())
    expect(facts).to_contain_text(approver)
    expect(page.get_by_role("region", name=re.compile("^Evidence"))).to_contain_text(
        "Demonstration verification report for Chemistry profile"
    )
    for label in CONTROLS:  # a technologist reads
        expect(page.get_by_role("link", name=label)).to_have_count(0)
    no_sideways_scroll(page, view)

    # The method this one replaced is retired by the approval, and is marked too.
    page.goto(f"/methods/{old_chem.pk}/")
    expect(
        page.get_by_text(re.compile("^Demonstration value: this method was invented"))
    ).to_be_visible()
    expect(page.get_by_text("This method is retired and is kept as it was")).to_be_visible()
    expect(page.get_by_role("region", name="Method", exact=True)).to_contain_text(
        "Replaced by method 2, approved on"
    )
    # The test's page lists both, each marked, and names the approved one.
    page.goto(f"/tests/{chem.test_id}/")
    section = page.get_by_role("region", name=re.compile("^Method"))
    expect(section).to_contain_text("Performed under Method 2 · Chemistry record B")
    expect(section.locator("tbody tr")).to_have_count(2)
    for text in section.locator("tbody tr").all_inner_texts():
        assert DEMO in text, text
    expect(section.get_by_text(DEMO)).to_have_count(3)
    # Why the other two demonstration tests cannot be ordered.
    for code, reason in (
        ("HISTO-1", "method 1 is in development and not approved yet"),
        ("FEC-SMEAR", "method 1 was retired on"),
    ):
        page.goto(f"/tests/{Method.objects.get(test__code=code).test_id}/")
        section = page.get_by_role("region", name=re.compile("^Method"))
        expect(section.get_by_text("No approved method", exact=True)).to_be_visible()
        expect(section).to_contain_text(reason)
        expect(section.locator("tbody tr").first).to_contain_text(DEMO)
    assert page.console_errors == []


def test_acts_on_a_demonstration_method_say_so_in_their_messages(page: Page, demo, view: View):
    from catalog.method_models import Method

    development = Method.objects.get(test__code="HISTO-1")
    sign_in(page, "demo_supervisor", demo.password)
    page.goto(f"/methods/{development.pk}/")
    expect(
        page.get_by_text(re.compile("^Demonstration value: this method was invented"))
    ).to_be_visible()
    # The forms of a demonstration method say so too.
    dialog = open_form(page, "Add evidence", "Add evidence")
    expect(
        dialog.get_by_text(re.compile("^Demonstration value: this method was invented"))
    ).to_be_visible()
    dialog.get_by_role("link", name="Cancel", exact=True).click()
    expect(dialog).to_be_hidden()

    switch_to(page, "demo_pathologist", demo.password)
    page.goto(f"/methods/{development.pk}/")
    dialog = open_form(page, "Approve method", "Approve method")
    expect(
        dialog.get_by_text(re.compile("^Demonstration value: this method was invented"))
    ).to_be_visible()
    expect(dialog.get_by_role("region", name="Method to approve")).to_contain_text(DEMO)
    submit(page, "Approve method")
    expect(page.get_by_text(re.compile(rf"approved for .*\({DEMO}\)\."))).to_be_visible()

    switch_to(page, "demo_supervisor", demo.password)
    page.goto(f"/methods/{development.pk}/")
    dialog = open_form(page, "Retire method", "Retire method")
    field(dialog, "Reason for retiring").fill("Synthetic: the demonstration method is withdrawn.")
    submit(page, "Retire method")
    expect(page.get_by_text(re.compile(rf"retired \({DEMO}\)\."))).to_be_visible()
    assert page.console_errors == []


def test_a_role_that_only_reads_sees_no_controls_to_change(page: Page, demo, view: View):
    from catalog.method_models import Method

    approved = Method.objects.get(test__code="CBC", status="approved")
    development = Method.objects.get(test__code="HISTO-1")
    evidence = development.evidence.first()
    sign_in(page, "demo_technologist", demo.password)
    page.goto(f"/tests/{approved.test_id}/")
    section = page.get_by_role("region", name=re.compile("^Method"))
    expect(section.get_by_role("link", name="Method register")).to_be_visible()
    expect(section).to_contain_text(f"Performed under {approved.label}")
    for label in CONTROLS:
        expect(page.get_by_role("link", name=label)).to_have_count(0)
    section.get_by_role("link", name=re.compile("^Method 1")).first.click()
    expect(page.get_by_role("region", name="Method", exact=True)).to_be_visible()
    expect(page.get_by_role("region", name=re.compile("^Evidence"))).to_be_visible()
    expect(page.get_by_role("region", name=re.compile("History"))).to_be_visible()
    for label in CONTROLS:
        expect(page.get_by_role("link", name=label)).to_have_count(0)
    no_sideways_scroll(page, view)

    page.goto(f"/methods/{development.pk}/")
    expect(page.get_by_role("region", name="Method", exact=True)).to_contain_text("In development")
    # A role that cannot approve is told nothing about authors, and is offered nothing.
    expect(page.get_by_text(AUTHOR_NOTE)).to_have_count(0)
    for label in CONTROLS:
        expect(page.get_by_role("link", name=label)).to_have_count(0)
    for path in (
        f"/tests/{approved.test_id}/methods/new/",
        f"/methods/{development.pk}/edit/",
        f"/methods/{approved.pk}/correct/",
        f"/methods/{development.pk}/evidence/new/",
        f"/methods/{development.pk}/evidence/{evidence.pk}/withdraw/",
        f"/methods/{development.pk}/approve/",
        f"/methods/{approved.pk}/retire/",
    ):
        assert page.goto(path).status == 403, path
    assert page.goto("/methods/").status == 200


def test_the_filters_narrow_the_register(page: Page, demo, view: View):
    sign_in(page, "demo_technologist", demo.password)
    page.goto("/methods/")
    rows = page.locator("table.vr-table tbody tr")

    scope = open_filter_sheet(page) if view.phone else page
    pick(field(scope, "Status"), label="Retired")
    scope.get_by_role("button", name="Apply").click()
    expect(page).to_have_url(re.compile(r"status=retired"))
    expect(rows).to_have_count(2)  # the fecal smear's, and the chemistry profile's first
    for text in rows.all_inner_texts():
        assert "Retired" in text, text

    page.goto("/methods/")
    scope = open_filter_sheet(page) if view.phone else page
    pick(field(scope, "Status"), label="In development")
    scope.get_by_role("button", name="Apply").click()
    expect(page).to_have_url(re.compile(r"status=development"))
    expect(rows).to_have_count(1)
    expect(rows.first).to_contain_text("Histopathology record")

    page.goto("/methods/")
    scope = open_filter_sheet(page) if view.phone else page
    pick(field(scope, "Status"), label="Approved")
    scope.get_by_role("button", name="Apply").click()
    expect(page).to_have_url(re.compile(r"status=approved"))
    expect(rows.first).to_be_visible()
    expect(rows.filter(has_text="Retired")).to_have_count(0)
    # A search that matches nothing says so, and the unfiltered register is one link away.
    search_list(page, view, "no such test")
    expect(page.get_by_text("No methods match these filters")).to_be_visible()
    assert page.console_errors == []


def test_current_evidence_fits_the_approval_dialog(page: Page, sign_in_as, view: View):
    from django.urls import reverse
    from method_fixtures import seeded_method_pages

    sign_in_as("pathologist")
    records = seeded_method_pages()
    page.goto(reverse("catalog:method-approve", args=[records.development]))
    dialog = page.locator("#vr-form-dialog")
    expect(dialog.locator("#vr-form-title")).to_have_text("Approve method")
    evidence = dialog.get_by_role("region", name=re.compile("^Current evidence"))
    expect(evidence.get_by_role("heading", level=3)).to_have_count(2)
    for caption in ("Completed on", "What it shows"):
        expect(evidence.get_by_text(caption, exact=True)).to_have_count(2)
    expect(evidence.get_by_role("link", name=re.compile("^e2e-report.png"))).to_have_attribute(
        "href", urljoin(page.url, reverse("attachments:download", args=[records.file]))
    )
    expect(evidence.get_by_role("link", name=re.compile("^Withdraw"))).to_have_count(0)

    def fits():
        no_form_overflow(page)
        # Catch nested table wrappers and clipped content even if the document itself fits.
        clipped = evidence.evaluate(
            """panel => {
              const bounds = panel.getBoundingClientRect()
              return [...panel.querySelectorAll('h3,dl,dt,dd,ul,li,a,table,th,td,.vr-table-wrap')]
                .filter(el => {
                  const rect = el.getBoundingClientRect()
                  return rect.left < bounds.left - 1 || rect.right > bounds.right + 1 ||
                    (el.clientWidth > 0 && el.scrollWidth > el.clientWidth + 1)
                }).map(el => el.tagName + '.' + el.className)
            }"""
        )
        assert not clipped, clipped

    fits()
    if not view.phone:
        fullscreen = re.compile(r"(?:^|\s)modal-fullscreen(?:\s|$)")
        maximize = dialog.locator("[data-vr-form-maximize]")
        maximize.click()
        expect(dialog.locator(".modal-dialog")).to_have_class(fullscreen)
        fits()
        maximize.click()
        expect(dialog.locator(".modal-dialog")).not_to_have_class(fullscreen)
        fits()
    assert page.console_errors == []
