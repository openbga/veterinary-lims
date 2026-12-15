"""Independent review of results: a pathologist opens Review results from the sidebar (the queue
opens on Waiting for: Your review; Any reviewer lists every complete order), opens the heartworm
antigen's review page (the values, the comment and the history), returns the order to its entrant
without a reason (refused, the choice kept) and with one (back on the queue, the order's page
showing the Returned notice); the technologist works from the Returned results list, changes a
value with a reason, marks the order complete again and the supervisor, who returned it and
entered nothing, accepts it; someone who entered or changed a value of an order is sent to its
results instead of its review page; the queue and the review page answer 403 to every account
without the capability, Returned results answers every staff role, and the sidebar shows Review
results only to its holders; a reviewed order is locked. The demonstration laboratory supplies
the orders: the dog's chemistry profile reviewed, its heartworm antigen waiting for review, the
STAT cat's blood count returned to the technologist with a reason. The journey that follows one
person's work runs at a desktop and a phone width in both themes (the `view` fixture)."""

import re

import pytest
from conftest import View
from helpers import field, native_select, pick, sign_in, sign_out
from playwright.sync_api import Page, expect
from test_phone_layout import open_filter_sheet

pytestmark = pytest.mark.django_db(transaction=True)

RETURN_WHY = "Synthetic reason: the antigen strip was read before the development time was over."
CHANGE_WHY = "Synthetic reason: the hemoglobin was read again against the analyzer printout."
AUTHOR_WHY = "Synthetic reason: the strip was read again by the supervisor."
AUTHOR_REFUSAL = "You entered or changed a value of this order, so someone else reviews it."
LOCKED = "This order does not take results now."
STAFF_ROLES = ("admin", "supervisor", "technologist", "pathologist", "client_services", "billing")
REVIEWERS = ("supervisor", "pathologist")


def fits(page: Page, view: View) -> None:
    assert page.evaluate("document.documentElement.scrollWidth") <= view.viewport["width"]


def order_of(code: str, status: str):
    from accessions.order_models import OrderedTest

    return OrderedTest.objects.select_related("specimen", "accession").get(
        test__code=code, status=status
    )


def open_sidebar_link(page: Page, view: View, name: str) -> None:
    """Follow a sidebar item (behind the Menu button on a phone)."""
    if view.phone:
        page.get_by_role("button", name="Menu", exact=True).click()
    nav = page.locator("#vr-nav")
    expect(nav).to_be_visible()
    nav.get_by_role("link", name=name, exact=True).click()


def open_results_page(page: Page, order) -> None:
    page.goto(f"/results/orders/{order.pk}/")
    expect(page.get_by_role("heading", level=1, name=re.compile(r"^Results: "))).to_be_visible()


def line(dialog, name: str):
    return dialog.get_by_role("group", name=re.compile(rf"^{re.escape(name)} [A-Z-]+$"))


def enter_form(page: Page):
    page.get_by_role("link", name="Enter results", exact=True).click()
    dialog = page.locator("#vr-form-dialog")
    expect(dialog).to_be_visible()
    return dialog


def test_a_pathologist_returns_the_heartworm_antigen_to_its_entrant_with_a_reason(
    page: Page, demo, view: View
):
    from results.models import Review

    order = order_of("HW-AG", "complete")
    code = order.specimen.display_code
    sign_in(page, "demo_pathologist", demo.password)
    open_sidebar_link(page, view, "Review results")
    expect(page).to_have_url(re.compile(r"/results/review/$"))
    expect(page.get_by_role("heading", level=1, name="Review results")).to_be_visible()
    fits(page, view)

    # The queue opens on Waiting for: Your review, the orders this person may review; the
    # heartworm antigen is one. Any reviewer lists every complete order, this one too.
    rows = page.locator("table.vr-table tbody tr")
    row = rows.filter(has_text="HW-AG")
    expect(row).to_have_count(1)
    expect(row).to_contain_text(order.accession.number)
    fits(page, view)
    scope = open_filter_sheet(page) if view.phone else page
    waiting = field(scope, "Waiting for")
    expect(native_select(waiting)).to_have_value("")
    pick(waiting, label="Any reviewer")
    scope.get_by_role("button", name="Apply").click()
    expect(page).to_have_url(re.compile(r"reviewer=any"))
    expect(row).to_have_count(1)
    fits(page, view)
    page.goto("/results/review/")
    row = rows.filter(has_text="HW-AG")
    row.get_by_role("link", name=re.compile(rf"review HW-AG on {re.escape(code)}$")).click()

    # The page shows the values, the comment and the history, then the decision.
    expect(page).to_have_url(re.compile(rf"/results/orders/{order.pk}/review/$"))
    expect(
        page.get_by_role("heading", level=1, name=f"Review: Heartworm antigen on {code}")
    ).to_be_visible()
    main = page.get_by_role("main")
    expect(main.get_by_role("heading", name="Results to review")).to_be_visible()
    expect(
        main.locator("table.vr-table tbody tr").filter(has_text="Heartworm antigen")
    ).to_contain_text("Negative")
    expect(main.get_by_role("heading", name="Comment on the order")).to_be_visible()
    expect(main.get_by_role("heading", name="History of the results")).to_be_visible()
    expect(main).to_contain_text("Entered or changed by")
    fits(page, view)

    # Returning without a reason is refused and the choice is kept.
    page.get_by_label("Return them to the entrant", exact=True).check()
    page.get_by_role("button", name="Save review", exact=True).click()
    reason = field(page, "Reason for returning")
    expect(reason).to_have_attribute("aria-invalid", "true")
    expect(main).to_contain_text("Say why the order is returned to the entrant.")
    expect(page.get_by_label("Return them to the entrant", exact=True)).to_be_checked()
    expect(page).to_have_url(re.compile(rf"/results/orders/{order.pk}/review/$"))
    fits(page, view)
    assert not Review.objects.filter(order=order).exists()

    # With a reason it is returned: back on the queue, which is empty for this reviewer.
    reason.fill(RETURN_WHY)
    page.get_by_role("button", name="Save review", exact=True).click()
    expect(page).to_have_url(re.compile(r"/results/review/$"))
    expect(page.get_by_text(f"HW-AG on {code} is returned to the entrant.")).to_be_visible()
    expect(page.get_by_text("Nothing to review", exact=True)).to_be_visible()
    fits(page, view)
    saved = Review.objects.get(order=order)
    assert (saved.decision, saved.reason) == ("returned", RETURN_WHY)

    # The order's page says it was returned, by whom and why.
    open_results_page(page, order)
    notice = page.get_by_role("main").locator(".alert").filter(has_text="Returned")
    expect(notice).to_contain_text("Returned to the entrant by")
    expect(notice).to_contain_text(RETURN_WHY)
    expect(
        page.get_by_role("main").get_by_role("link", name="Review results", exact=True)
    ).to_have_count(0)
    fits(page, view)
    order.refresh_from_db()
    assert order.status == "in_progress"
    assert page.console_errors == []


def test_the_technologist_corrects_a_returned_blood_count_and_the_supervisor_accepts_it(
    page: Page, demo
):
    from results.models import Review

    order = order_of("CBC", "in_progress")
    code = order.specimen.display_code
    sign_in(page, "demo_technologist", demo.password)

    # The Result entry page links to the returned orders, and to those returned to this person.
    page.goto("/results/worklists/")
    expect(page.get_by_role("link", name=re.compile(r"^Returned results: 1 order"))).to_be_visible()
    page.get_by_role("link", name=re.compile(r"returned to you$")).click()
    expect(page).to_have_url(re.compile(r"entrant=me"))
    expect(page.get_by_role("heading", level=1, name="Returned results")).to_be_visible()
    row = page.locator("table.vr-table tbody tr").filter(has_text="CBC")
    expect(row).to_have_count(1)
    expect(row).to_contain_text("STAT")
    expect(row).to_contain_text("Demonstration seed:")
    page.goto("/results/returned/")
    pick(field(page, "Returned to"), label="You")
    page.get_by_role("button", name="Apply").click()
    expect(page).to_have_url(re.compile(r"entrant=me"))
    expect(page.locator("table.vr-table tbody tr").filter(has_text="CBC")).to_have_count(1)
    page.locator("table.vr-table tbody tr").filter(has_text="CBC").get_by_role(
        "link", name=re.compile(rf"returned results of CBC on {re.escape(code)}$")
    ).click()

    # The order says it was returned; a value changes with a reason; it is marked complete again.
    expect(page).to_have_url(re.compile(rf"/results/orders/{order.pk}/$"))
    notice = page.get_by_role("main").locator(".alert").filter(has_text="Returned")
    expect(notice).to_contain_text("Returned to the entrant by")
    expect(notice).to_contain_text("platelet count reads low")
    dialog = enter_form(page)
    hemoglobin = field(line(dialog, "Hemoglobin"), "Hemoglobin")
    hemoglobin.fill("8.1")
    field(dialog, "Reason for changing saved values").fill(CHANGE_WHY)
    dialog.get_by_role("button", name="Save results", exact=True).click()
    expect(dialog).to_be_hidden()
    expect(page.get_by_text("Results saved for CBC.")).to_be_visible()
    page.get_by_role("link", name="Mark complete", exact=True).click()
    dialog = page.locator("#vr-form-dialog")
    expect(dialog).to_be_visible()
    dialog.get_by_role("button", name="Mark complete", exact=True).click()
    expect(dialog).to_be_hidden()
    expect(page.get_by_text(f"CBC on {code} is complete.")).to_be_visible()
    order.refresh_from_db()
    assert order.status == "complete"
    page.goto("/results/returned/")
    expect(page.get_by_text("Nothing returned", exact=True)).to_be_visible()

    # It waits for the supervisor, who returned it and entered no value.
    sign_out(page)
    sign_in(page, "demo_supervisor", demo.password)
    page.goto("/results/review/")
    row = page.locator("table.vr-table tbody tr").filter(has_text="CBC")
    expect(row).to_have_count(1)
    row.get_by_role("link", name=re.compile(rf"review CBC on {re.escape(code)}$")).click()
    expect(page.get_by_role("main")).to_contain_text("Returned before")
    expect(page.get_by_role("main")).to_contain_text("platelet count reads low")
    page.get_by_label("Accept the results", exact=True).check()
    page.get_by_role("button", name="Save review", exact=True).click()
    expect(page).to_have_url(re.compile(r"/results/review/$"))
    expect(page.get_by_text(f"CBC on {code} is reviewed.")).to_be_visible()
    assert Review.objects.filter(order=order, decision="accepted").count() == 1

    open_results_page(page, order)
    expect(page.get_by_role("main")).to_contain_text("Reviewed by")
    expect(page.get_by_role("link", name="Enter results", exact=True)).to_have_count(0)
    expect(page.get_by_role("link", name="Mark complete", exact=True)).to_have_count(0)
    order.refresh_from_db()
    assert order.status == "reviewed"
    assert page.console_errors == []


def test_someone_who_changed_a_value_is_sent_to_the_results_instead_of_the_review_page(
    page: Page, demo
):
    order = order_of("HW-AG", "complete")
    code = order.specimen.display_code
    sign_in(page, "demo_supervisor", demo.password)

    # Before the supervisor changes anything, the review page opens.
    page.goto(f"/results/orders/{order.pk}/review/")
    expect(
        page.get_by_role("heading", level=1, name=f"Review: Heartworm antigen on {code}")
    ).to_be_visible()

    # The supervisor changes the saved value, with a reason.
    open_results_page(page, order)
    dialog = enter_form(page)
    pick(field(line(dialog, "Heartworm antigen"), "Heartworm antigen"), label="Positive")
    field(dialog, "Reason for changing saved values").fill(AUTHOR_WHY)
    dialog.get_by_role("button", name="Save results", exact=True).click()
    expect(dialog).to_be_hidden()
    expect(page.get_by_text("Results saved for HW-AG.")).to_be_visible()
    expect(
        page.get_by_role("main").get_by_role("link", name="Review results", exact=True)
    ).to_have_count(0)

    page.goto(f"/results/orders/{order.pk}/review/")
    expect(page).to_have_url(re.compile(rf"/results/orders/{order.pk}/$"))
    expect(page.get_by_text(AUTHOR_REFUSAL)).to_be_visible()

    # The queue lists it with a note and a link to the results, and not as theirs to review.
    page.goto("/results/review/")
    expect(page.locator("table.vr-table tbody tr").filter(has_text="HW-AG")).to_have_count(0)
    pick(field(page, "Waiting for"), label="Any reviewer")
    page.get_by_role("button", name="Apply").click()
    expect(page).to_have_url(re.compile(r"reviewer=any"))
    row = page.locator("table.vr-table tbody tr").filter(has_text="HW-AG")
    expect(row).to_contain_text("You entered or changed a value: someone else reviews it")
    results_link = re.compile(rf"results of HW-AG on {re.escape(code)}$")
    expect(row.get_by_role("link", name=results_link)).to_have_count(1)
    expect(row.get_by_role("link", name=re.compile(r"review HW-AG"))).to_have_count(0)

    # Another reviewer may review it.
    sign_out(page)
    sign_in(page, "demo_pathologist", demo.password)
    page.goto(f"/results/orders/{order.pk}/review/")
    expect(page).to_have_url(re.compile(rf"/results/orders/{order.pk}/review/$"))
    from accounts.models import User

    supervisor = User.objects.get(username="demo_supervisor")
    expect(page.get_by_role("main")).to_contain_text(
        supervisor.get_full_name() or supervisor.username
    )
    assert page.console_errors == []


@pytest.mark.parametrize("role", ["technologist", "client_services", "billing", "client"])
def test_the_queue_and_the_review_page_are_refused_without_the_capability(
    page: Page, sign_in_as, role
):
    order = order_of("HW-AG", "complete")
    sign_in_as(role)
    for path in ("/results/review/", f"/results/orders/{order.pk}/review/"):
        assert page.goto(path).status == 403, f"{role} {path}"
        expect(page.get_by_role("heading", level=1)).to_have_text(
            "You do not have access to this page"
        )


@pytest.mark.parametrize("role", REVIEWERS)
def test_the_queue_and_the_review_page_open_for_the_holders_of_the_capability(
    page: Page, sign_in_as, role
):
    order = order_of("HW-AG", "complete")
    sign_in_as(role)
    for path in ("/results/review/", f"/results/orders/{order.pk}/review/"):
        assert page.goto(path).status == 200, f"{role} {path}"


@pytest.mark.parametrize("role", STAFF_ROLES)
def test_returned_results_are_read_by_every_staff_role_and_reviewing_shows_only_to_its_holders(
    page: Page, sign_in_as, role
):
    sign_in_as(role)
    assert page.goto("/results/returned/").status == 200
    expect(page.get_by_role("heading", level=1, name="Returned results")).to_be_visible()
    expect(page.locator("table.vr-table tbody tr").filter(has_text="CBC")).to_have_count(1)
    link = page.locator("#vr-nav").get_by_role("link", name="Review results", exact=True)
    expect(link).to_have_count(1 if role in REVIEWERS else 0)
    if role in REVIEWERS:
        link.click()
        expect(page).to_have_url(re.compile(r"/results/review/$"))


def test_a_portal_account_is_refused_the_returned_results(page: Page, sign_in_as):
    sign_in_as("client")
    assert page.goto("/results/returned/").status == 403


def test_a_reviewed_order_is_locked_against_entry(page: Page, demo):
    order = order_of("CHEM", "reviewed")
    sign_in(page, "demo_technologist", demo.password)
    open_results_page(page, order)
    expect(page.get_by_role("main")).to_contain_text("Reviewed by")
    expect(page.get_by_role("link", name="Enter results", exact=True)).to_have_count(0)
    expect(page.get_by_role("link", name="Mark complete", exact=True)).to_have_count(0)
    page.goto(f"/results/orders/{order.pk}/enter/")
    expect(page).to_have_url(re.compile(rf"/results/orders/{order.pk}/$"))
    expect(page.get_by_text(LOCKED)).to_be_visible()
    assert page.console_errors == []
