"""Enter results on an ordered test: a technologist opens Result entry, picks a section, opens the
urinalysis order, enters a value on each line and marks it complete; a refused value keeps what was
typed; a saved value is changed only with a reason and the history shows the earlier one struck
through; the comment is written and changed with a reason on its own page; the qualifier shows
before the number; a line is left as not done with a reason; entry opens from the accession's
page; a pathologist enters and client services only reads. The
demonstration laboratory supplies the accessions and the urinalysis, its specific gravity (1.025,
for which no reference interval matches) entered and the rest still to enter. The journeys
that follow one person's work run at a desktop and a phone width in both themes (the `view`
fixture)."""

import re

import pytest
from conftest import View
from helpers import described_text, field, pick, sign_in
from playwright.sync_api import Page, expect

pytestmark = pytest.mark.django_db(transaction=True)

NOT_DONE_WHY = "Synthetic reason: too little urine was left for a sediment."
CHANGE_WHY = "Synthetic reason: the refractometer was read again against the printout."
COMMENT_FIRST = "Synthetic comment: the urine was slightly turbid on receipt."
COMMENT_NEXT = "Synthetic comment: turbid on receipt; the sediment was spun twice."
COMMENT_WHY = "Synthetic reason: the second spin was left out of the first comment."


# The urinalysis line the demonstration seed entered (no reference interval matches it).
SEEDED = {"USG": ("1.025", "")}


def fits(page: Page, view: View) -> None:
    assert page.evaluate("document.documentElement.scrollWidth") <= view.viewport["width"]


def urinalysis():
    from accessions.order_models import OrderedTest

    return OrderedTest.objects.select_related("specimen", "accession").get(test__code="UA")


def results_of(order) -> dict:
    """The saved lines of an order by component code: (value text, not done reason)."""
    from results.models import Result

    return {
        result.component.code: (result.value_text, result.not_done_reason)
        for result in Result.objects.filter(order=order).select_related("component")
    }


def open_result_entry(page: Page, view: View) -> None:
    """Open Result entry from the sidebar (behind the Menu button on a phone)."""
    if view.phone:
        page.get_by_role("button", name="Menu", exact=True).click()
    nav = page.locator("#vr-nav")
    expect(nav).to_be_visible()
    nav.get_by_role("link", name="Result entry", exact=True).click()
    expect(page).to_have_url(re.compile(r"/results/worklists/$"))
    expect(page.get_by_role("heading", level=1, name="Result entry")).to_be_visible()


def open_results_page(page: Page, order) -> None:
    page.goto(f"/results/orders/{order.pk}/")
    expect(
        page.get_by_role(
            "heading", level=1, name=f"Results: Urinalysis on {order.specimen.display_code}"
        )
    ).to_be_visible()


def open_entry_form(page: Page, order):
    """Click Enter results on the order's results page: the form opens in the shared dialog."""
    page.get_by_role("link", name="Enter results", exact=True).click()
    dialog = page.locator("#vr-form-dialog")
    expect(dialog).to_be_visible()
    expect(dialog.locator("#vr-form-title")).to_have_text(
        f"Enter results: Urinalysis on {order.specimen.display_code}"
    )
    return dialog


def line(dialog, name: str):
    """The fieldset of one result line (its legend is the line's name and code)."""
    return dialog.get_by_role("group", name=re.compile(rf"^{re.escape(name)} [A-Z-]+$"))


def save(dialog) -> None:
    dialog.get_by_role("button", name="Save results", exact=True).click()


def result_row(page: Page, name: str):
    """A row of the results table, found by its line's name."""
    return (
        page.get_by_role("main")
        .locator("table.vr-table tbody tr")
        .filter(has=page.get_by_role("rowheader", name=re.compile(rf"^{re.escape(name)} [A-Z-]+$")))
    )


def test_a_technologist_enters_every_line_of_a_urinalysis_and_marks_it_complete(
    page: Page, demo, view: View
):
    order = urinalysis()
    assert order.status == "in_progress" and results_of(order) == SEEDED
    code = order.specimen.display_code
    sign_in(page, "demo_technologist", demo.password)
    open_result_entry(page, view)
    fits(page, view)

    # The sections list the open orders; the section's list opens the order's results.
    page.get_by_role("link", name="Clinical pathology", exact=True).click()
    expect(
        page.get_by_role("heading", level=1, name="Clinical pathology: result entry")
    ).to_be_visible()
    row = page.locator("table.vr-table tbody tr").filter(has_text="Urinalysis")
    expect(row).to_have_count(1)
    expect(row).to_contain_text("1 of 5")
    fits(page, view)
    row.get_by_role("link", name=order.accession.number, exact=True).click()
    open_results_page(page, order)
    expect(page.get_by_role("link", name="Mark complete", exact=True)).to_have_count(0)
    expect(page.get_by_role("main")).to_contain_text("Still to enter before the order is complete")
    fits(page, view)

    # One value on each line: two numbers (the seeded one as it is), two dipstick grades, a text.
    dialog = open_entry_form(page, order)
    fits(page, view)
    usg = field(line(dialog, "Specific gravity"), "Specific gravity")
    expect(usg).to_have_attribute("inputmode", "decimal")
    expect(usg).to_have_value("1.025")
    expect(line(dialog, "Specific gravity")).to_contain_text("No reference interval matches")
    field(line(dialog, "pH"), "pH").fill("6.5")
    pick(field(line(dialog, "Protein (dipstick)"), "Protein (dipstick)"), label="Negative")
    pick(field(line(dialog, "Glucose (dipstick)"), "Glucose (dipstick)"), label="Trace")
    field(line(dialog, "Sediment"), "Sediment").fill("Few epithelial cells; no casts seen.")
    fits(page, view)
    save(dialog)
    expect(dialog).to_be_hidden()

    expect(page).to_have_url(re.compile(rf"/results/orders/{order.pk}/$"))
    expect(page.get_by_text("Results saved for UA.")).to_be_visible()
    expect(page.get_by_text("In progress", exact=True).first).to_be_visible()
    expect(result_row(page, "Specific gravity")).to_contain_text("1.025")
    expect(result_row(page, "pH")).to_contain_text("6.5")
    expect(result_row(page, "Protein (dipstick)")).to_contain_text("Negative")
    expect(result_row(page, "Glucose (dipstick)")).to_contain_text("Trace")
    expect(result_row(page, "Sediment")).to_contain_text("Few epithelial cells; no casts seen.")
    history = page.get_by_role("region", name="History", exact=True)
    expect(history).to_contain_text("1.025")
    expect(history).to_contain_text("Few epithelial cells")
    fits(page, view)
    assert results_of(order) == {
        "USG": ("1.025", ""),
        "PH": ("6.5", ""),
        "PROT": ("Negative", ""),
        "GLU-UA": ("Trace", ""),
        "SEDIMENT": ("Few epithelial cells; no casts seen.", ""),
    }

    # Every line has a value: the order can be marked complete.
    page.get_by_role("link", name="Mark complete", exact=True).click()
    dialog = page.locator("#vr-form-dialog")
    expect(dialog).to_be_visible()
    expect(dialog.locator("#vr-form-title")).to_have_text(f"Mark UA on {code} complete")
    expect(dialog).to_contain_text("1.025")
    fits(page, view)
    dialog.get_by_role("button", name="Mark complete", exact=True).click()
    expect(dialog).to_be_hidden()
    expect(page.get_by_text(f"UA on {code} is complete.")).to_be_visible()
    expect(page.get_by_text("Complete", exact=True).first).to_be_visible()
    expect(page.get_by_role("main")).to_contain_text("Every line has a value or the reason")
    expect(page.get_by_role("link", name="Mark complete", exact=True)).to_have_count(0)
    fits(page, view)
    order.refresh_from_db()
    assert order.status == "complete"

    # A complete order leaves the entry worklist.
    page.goto("/results/worklists/")
    open_section = page.get_by_role("link", name="Clinical pathology", exact=True)
    open_section.click()
    expect(page.locator("table.vr-table tbody tr").filter(has_text="Urinalysis")).to_have_count(0)
    assert page.console_errors == []


def test_the_clinical_history_is_read_on_the_results_page_and_in_the_entry_dialog(
    page: Page, demo, view: View
):
    """The submitter's history, with the practice, site, client's reference and day received, is a
    fact of the results page and a read-only section of the dialog, above the comment, on a
    numeric order and on a narrative one; focus still lands in the form."""
    from accessions.days import laboratory_date
    from accessions.order_models import OrderedTest
    from results.narrative_seed import CODE

    order = urinalysis()
    accession = order.accession
    assert accession.history and accession.client_reference
    source = re.compile(
        rf"From {re.escape(accession.submitter.name)}, {re.escape(accession.submitter_site.name)}"
        rf" · client's reference {re.escape(accession.client_reference)}"
        rf" · received {laboratory_date(accession.received_at).isoformat()}"
    )
    sign_in(page, "demo_pathologist", demo.password)
    open_results_page(page, order)
    facts = page.get_by_role("region", name="Animal and specimen", exact=True)
    expect(facts).to_contain_text(accession.history)
    expect(facts).to_contain_text(source)
    fits(page, view)

    dialog = open_entry_form(page, order)
    history = dialog.get_by_role("region", name="Clinical history", exact=True)
    expect(history).to_contain_text(accession.history)
    expect(history).to_contain_text(source)
    expect(history.locator("input, textarea, select")).to_have_count(0)
    comment = dialog.get_by_role("region", name="Comment on the order", exact=True)
    assert history.bounding_box()["y"] < comment.bounding_box()["y"]
    expect(dialog.locator("form.vr-form :focus")).to_have_count(1)
    fits(page, view)

    narrative = OrderedTest.objects.select_related("specimen").get(
        test__code=CODE, accession=accession
    )
    page.goto(f"/results/orders/{narrative.pk}/")
    page.get_by_role("link", name="Enter results", exact=True).click()
    expect(dialog).to_be_visible()
    expect(dialog.locator("#vr-form-title")).to_have_text(
        f"Enter results: {narrative.test_name} on {narrative.specimen.display_code}"
    )
    history = dialog.get_by_role("region", name="Clinical history", exact=True)
    expect(history).to_contain_text(accession.history)
    expect(history).to_contain_text(source)
    comment = dialog.get_by_role("region", name="Comment on the order", exact=True)
    assert history.bounding_box()["y"] < comment.bounding_box()["y"]
    expect(dialog.locator("form.vr-form :focus")).to_have_count(1)
    fits(page, view)
    assert page.console_errors == []


def test_a_value_with_a_comma_is_refused_beside_its_field_and_what_was_typed_is_kept(
    page: Page, demo, view: View
):
    order = urinalysis()
    sign_in(page, "demo_technologist", demo.password)
    open_results_page(page, order)
    dialog = open_entry_form(page, order)
    usg = field(line(dialog, "Specific gravity"), "Specific gravity")
    usg.fill("1,025")
    field(line(dialog, "pH"), "pH").fill("6.5")
    save(dialog)

    # Refused beside the field; the dialog stays open with both values kept; nothing is saved.
    expect(usg).to_have_attribute("aria-invalid", "true")
    expect(dialog).to_be_visible()
    assert "point" in described_text(page, usg.get_attribute("id"))
    expect(usg).to_have_value("1,025")
    expect(field(line(dialog, "pH"), "pH")).to_have_value("6.5")
    fits(page, view)
    assert results_of(order) == SEEDED

    usg.fill("1.025")  # as saved: no change, so no reason
    save(dialog)
    expect(dialog).to_be_hidden()
    expect(result_row(page, "Specific gravity")).to_contain_text("1.025")
    assert results_of(order) == {"USG": ("1.025", ""), "PH": ("6.5", "")}

    # Too many decimal places is refused the same way.
    dialog = open_entry_form(page, order)
    ph = field(line(dialog, "pH"), "pH")
    ph.fill("6.55")
    expect(field(line(dialog, "Specific gravity"), "Specific gravity")).to_have_value("1.025")
    field(dialog, "Reason for changing saved values").fill(CHANGE_WHY)
    save(dialog)
    expect(ph).to_have_attribute("aria-invalid", "true")
    expect(ph).to_have_value("6.55")
    assert "1 decimal place" in described_text(page, ph.get_attribute("id"))
    assert results_of(order)["PH"] == ("6.5", "")
    assert page.console_errors == []


def test_a_saved_value_is_changed_only_with_a_reason_and_the_history_keeps_the_earlier_one(
    page: Page, demo, view: View
):
    order = urinalysis()
    sign_in(page, "demo_technologist", demo.password)
    open_results_page(page, order)
    expect(result_row(page, "Specific gravity")).to_contain_text("1.025")  # the seed's

    # The saved value is drawn in the form; changing it without a reason is refused.
    dialog = open_entry_form(page, order)
    usg = field(line(dialog, "Specific gravity"), "Specific gravity")
    expect(usg).to_have_value("1.025")
    expect(line(dialog, "Specific gravity")).to_contain_text("Saved: 1.025")
    usg.fill("1.030")
    save(dialog)
    reason = field(dialog, "Reason for changing saved values")
    expect(reason).to_have_attribute("aria-invalid", "true")
    expect(dialog).to_contain_text("Say why the saved values are changed.")
    expect(usg).to_have_value("1.030")
    fits(page, view)
    assert results_of(order)["USG"] == ("1.025", "")

    reason.fill(CHANGE_WHY)
    save(dialog)
    expect(dialog).to_be_hidden()
    expect(page.get_by_text("Results saved for UA.")).to_be_visible()
    expect(result_row(page, "Specific gravity")).to_contain_text("1.030")
    expect(result_row(page, "Specific gravity")).to_contain_text("changed")
    history = page.get_by_role("region", name="History", exact=True)
    # The earlier value is the seed's, an invented one, so it carries its mark.
    expect(history.locator("del.vr-prior")).to_have_text("1.025 (demonstration value)")
    expect(history).to_contain_text("1.030")
    expect(history).to_contain_text(CHANGE_WHY)
    fits(page, view)
    assert results_of(order)["USG"] == ("1.030", "")
    assert page.console_errors == []


def test_the_comment_is_written_and_changed_with_a_reason_on_its_own_page(
    page: Page, demo, view: View
):
    from results.models import OrderComment

    order = urinalysis()
    sign_in(page, "demo_technologist", demo.password)
    open_results_page(page, order)
    comment = page.get_by_role("region", name="Comment", exact=True)
    expect(comment).to_contain_text("No comment on this order.")
    comment.get_by_role("link", name="Write a comment", exact=True).click()
    dialog = page.locator("#vr-form-dialog")
    expect(dialog).to_be_visible()
    expect(dialog.locator("#vr-form-title")).to_have_text(
        f"Write a comment: Urinalysis on {order.specimen.display_code}"
    )
    expect(dialog.get_by_label("Reason for change", exact=True)).to_have_count(0)
    field(dialog, "Comment").fill(COMMENT_FIRST)
    dialog.get_by_role("button", name="Save comment", exact=True).click()
    expect(dialog).to_be_hidden()
    expect(page.get_by_text("Comment saved for UA.")).to_be_visible()
    expect(comment).to_contain_text(COMMENT_FIRST)

    # A change needs a reason; refused without one, what was typed is kept.
    comment.get_by_role("link", name="Change the comment", exact=True).click()
    expect(dialog).to_be_visible()
    text = field(dialog, "Comment")
    expect(text).to_have_value(COMMENT_FIRST)
    text.fill(COMMENT_NEXT)
    dialog.get_by_role("button", name="Save comment", exact=True).click()
    reason = field(dialog, "Reason for change")
    expect(reason).to_have_attribute("aria-invalid", "true")
    expect(dialog).to_contain_text("Say why the comment is changed.")
    expect(text).to_have_value(COMMENT_NEXT)
    fits(page, view)
    reason.fill(COMMENT_WHY)
    dialog.get_by_role("button", name="Save comment", exact=True).click()
    expect(dialog).to_be_hidden()
    expect(comment).to_contain_text(COMMENT_NEXT)
    history = page.get_by_role("region", name="History", exact=True)
    expect(history).to_contain_text(COMMENT_WHY)
    fits(page, view)
    saved = OrderComment.objects.get(order=order)
    assert (saved.text, saved.revision) == (COMMENT_NEXT, 2)
    assert urinalysis().status == "in_progress"  # the seed's entry started it; the comment did not
    assert page.console_errors == []


def test_the_qualifier_shows_before_the_number(page: Page, demo):
    order = urinalysis()
    sign_in(page, "demo_technologist", demo.password)
    open_results_page(page, order)
    dialog = open_entry_form(page, order)
    group = line(dialog, "pH")
    pick(field(group, "pH: qualifier"), label="<")
    field(group, "pH").fill("5.0")
    save(dialog)
    expect(dialog).to_be_hidden()
    cell = result_row(page, "pH")
    expect(cell).to_contain_text(re.compile(r"<\s?5\.0"))
    assert results_of(order)["PH"][0].replace(" ", "") == "<5.0"

    # The form draws it again as a qualifier and a number.
    dialog = open_entry_form(page, order)
    expect(field(line(dialog, "pH"), "pH")).to_have_value("5.0")
    expect(field(line(dialog, "pH"), "pH: qualifier")).to_have_value("<")
    assert page.console_errors == []


def test_a_line_is_not_done_with_a_reason(page: Page, demo):
    order = urinalysis()
    sign_in(page, "demo_technologist", demo.password)
    open_results_page(page, order)
    dialog = open_entry_form(page, order)
    field(line(dialog, "pH"), "pH").fill("6.0")
    field(line(dialog, "Sediment"), "Not done because").fill(NOT_DONE_WHY)
    save(dialog)
    expect(dialog).to_be_hidden()
    expect(result_row(page, "Sediment")).to_contain_text(f"Not done: {NOT_DONE_WHY}")
    expect(result_row(page, "pH")).to_contain_text("6.0")
    assert results_of(order) == {**SEEDED, "PH": ("6.0", ""), "SEDIMENT": ("", NOT_DONE_WHY)}

    # A value and a reason on the same line is refused: say one or the other.
    dialog = open_entry_form(page, order)
    expect(field(line(dialog, "Sediment"), "Not done because")).to_have_value(NOT_DONE_WHY)
    field(line(dialog, "Specific gravity"), "Not done because").fill("Synthetic: both given.")
    save(dialog)
    expect(dialog.get_by_text("not both")).to_be_visible()
    assert results_of(order)["USG"] == ("1.025", "")
    assert page.console_errors == []


def test_results_are_entered_from_the_accession_page(page: Page, demo):
    order = urinalysis()
    sign_in(page, "demo_technologist", demo.password)
    page.goto(f"/accessions/{order.accession_id}/")
    panel = page.get_by_role("region", name=re.compile("^Results"))
    expect(panel).to_be_visible()
    row = panel.locator("tbody tr").filter(has_text="Urinalysis")
    expect(row).to_contain_text("1 of 5")
    # Named with the test and specimen: nothing else on the accession's page has the name.
    row.get_by_role(
        "link",
        name=f"Enter results for Urinalysis (UA) on {order.specimen.display_code}",
        exact=True,
    ).click()
    dialog = page.locator("#vr-form-dialog")
    expect(dialog).to_be_visible()
    expect(dialog.locator("#vr-form-title")).to_have_text(
        f"Enter results: Urinalysis on {order.specimen.display_code}"
    )
    field(line(dialog, "pH"), "pH").fill("7.0")
    save(dialog)
    expect(dialog).to_be_hidden()
    expect(page.get_by_text("Results saved for UA.")).to_be_visible()
    assert results_of(order) == {**SEEDED, "PH": ("7.0", "")}

    # The order's own page carries a Results panel that opens the results page.
    page.goto(f"/accessions/orders/{order.pk}/")
    order_panel = page.get_by_role("region", name=re.compile("^Results"))
    expect(order_panel).to_contain_text("2 of 5")
    order_panel.get_by_role("link", name="Results and history", exact=True).click()
    expect(page).to_have_url(re.compile(rf"/results/orders/{order.pk}/$"))
    assert page.console_errors == []


def test_a_pathologist_enters_results(page: Page, demo):
    from results.models import Result

    order = urinalysis()
    sign_in(page, "demo_pathologist", demo.password)
    open_results_page(page, order)
    dialog = open_entry_form(page, order)
    pick(field(line(dialog, "Protein (dipstick)"), "Protein (dipstick)"), label="1+")
    save(dialog)
    expect(dialog).to_be_hidden()
    expect(page.get_by_text("Results saved for UA.")).to_be_visible()
    expect(result_row(page, "Protein (dipstick)")).to_contain_text("1+")
    protein = Result.objects.get(order=order, component__code="PROT")
    assert protein.changed_by.username == "demo_pathologist"
    assert page.console_errors == []


def test_client_services_reads_results_but_does_not_enter_them(page: Page, demo):
    order = urinalysis()
    sign_in(page, "demo_client_services", demo.password)
    open_results_page(page, order)
    expect(page.get_by_role("link", name="Enter results", exact=True)).to_have_count(0)
    expect(page.get_by_role("link", name="Mark complete", exact=True)).to_have_count(0)
    expect(result_row(page, "pH")).to_contain_text("Not entered")
    expect(result_row(page, "Specific gravity")).to_contain_text("No reference interval matches")
    page.goto(f"/accessions/{order.accession_id}/")
    panel = page.get_by_role("region", name=re.compile("^Results"))
    expect(panel).to_be_visible()
    expect(panel.get_by_role("link", name=re.compile("^Enter results"))).to_have_count(0)
    assert page.goto(f"/results/orders/{order.pk}/enter/").status == 403
    expect(page.get_by_role("heading", level=1)).to_have_text("You do not have access to this page")
    assert page.goto(f"/results/orders/{order.pk}/complete/").status == 403
    assert results_of(order) == SEEDED
