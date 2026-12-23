"""Session expiry in case and deadline dialogs, across both widths and themes. The Pathology
cases list names each case's submitter and animal and finds the case by them."""

import re
from datetime import timedelta
from urllib.parse import urlencode

import pytest
from django.db.models.functions import Now
from django.urls import reverse
from helpers import field, sign_in
from playwright.sync_api import Page, expect
from subject_lines import check_names_layout
from test_kept_typing import INACTIVITY, open_session

from accessions.order_models import OrderedTest
from accounts.models import User
from results.pathology_assignments import set_preliminary_deadline
from results.pathology_models import CaseAssignment
from results.pathology_selectors import latest_assignment, preliminary_deadline

pytestmark = pytest.mark.django_db(transaction=True)
SUPERVISOR = "demo_supervisor"
REASON = "Returned to the team’s case queue."
EXPIRED_POST_CONSOLE = (
    "Failed to load resource: the server responded with a status of 401 (Unauthorized)"
)


def _expire_and_submit(page, dialog, address, action):
    assert open_session(SUPERVISOR).update(last_active_at=Now() - INACTIVITY - timedelta(seconds=5))
    with page.expect_response(
        lambda response: response.url.endswith(address) and response.request.method == "POST"
    ) as expired:
        dialog.get_by_role("button", name=action, exact=True).click()
    assert expired.value.status == 401
    expect(page).to_have_url(re.compile(r"/accounts/login/\?next="))


def test_assignment_recovers_explicit_clear_and_reason(page: Page, demo, view):
    assignment = CaseAssignment.objects.get()
    address = reverse("results:case-assign", args=[assignment.order_id])
    sign_in(page, SUPERVISOR, demo.password)
    page.goto(address)
    dialog = page.locator("#vr-form-dialog")
    expect(dialog).to_be_visible()
    field(dialog, "Clear assignment").check()
    field(dialog, "Reason for change").fill(REASON)
    _expire_and_submit(page, dialog, address, "Assign pathologist")
    assert latest_assignment(assignment.order_id) == assignment

    sign_in(page, SUPERVISOR, demo.password, visit=False)
    expect(dialog.locator("[data-vr-kept-notice]")).to_be_visible()
    expect(field(dialog, "Clear assignment")).to_be_checked()
    expect(field(dialog, "Reason for change")).to_have_value(REASON)
    assert page.evaluate("document.documentElement.scrollWidth") <= view.viewport["width"]
    dialog.get_by_role("button", name="Assign pathologist", exact=True).click()
    expect(dialog).to_be_hidden()
    revised = latest_assignment(assignment.order_id)
    assert revised.pathologist_id is None and revised.reason == REASON
    assert page.console_errors == [EXPIRED_POST_CONSOLE]


def test_deadline_recovers_hours_and_refuses_a_stale_save(page: Page, demo, view):
    sign_in(page, SUPERVISOR, demo.password)
    address = reverse("results:preliminary-deadline")
    page.goto(address)
    dialog = page.locator("#vr-form-dialog")
    expect(dialog).to_be_visible()
    hours = field(dialog, "Hours after first gross findings")
    hours.fill("24")
    _expire_and_submit(page, dialog, address, "Save deadline")
    assert preliminary_deadline() is None
    current = set_preliminary_deadline(
        actor=User.objects.get(username="demo_admin"), expected_number=0, hours=3
    )

    sign_in(page, SUPERVISOR, demo.password, visit=False)
    expect(dialog.locator("[data-vr-kept-changed]")).to_be_visible()
    expect(hours).to_have_value("24")
    assert page.evaluate("document.documentElement.scrollWidth") <= view.viewport["width"]
    dialog.get_by_role("button", name="Save deadline", exact=True).click()
    expect(dialog).to_contain_text("The deadline changed")
    expect(hours).to_have_value("24")
    assert preliminary_deadline() == current
    assert page.console_errors == [EXPIRED_POST_CONSOLE]


def test_a_case_names_its_practice_and_animal_and_is_found_by_them(page: Page, demo, view):
    """Search finds the demonstration pathology order by its animal's number and by its
    submitter, and the row names both under the accession number, in the first column at 1280px
    and on the phone card."""
    order = OrderedTest.objects.select_related(
        "accession__submitter", "accession__owner", "specimen__subject__species"
    ).get(test__code="DEMO-NARR")
    accession, subject = order.accession, order.specimen.subject
    sign_in(page, "demo_pathologist", demo.password)
    link = re.compile(
        rf"^{re.escape(accession.number)} · .+ · {re.escape(order.specimen.display_code)}$"
    )
    for search in (subject.number, accession.submitter.name):
        page.goto(reverse("results:pathology-cases") + "?" + urlencode({"q": search}))
        row = page.locator("table[aria-label='Pathology cases'] tbody tr").filter(
            has=page.get_by_role("link", name=link)
        )
        expect(row).to_have_count(1)
    header = row.locator("th")
    expect(header).to_contain_text(accession.submitter.name)
    if accession.owner_shown:
        expect(header).to_contain_text(f"Owner {accession.owner_shown}")
    expect(header).to_contain_text(subject.label)
    expect(header.locator(".vr-signalment-species")).to_have_text(subject.species_name)
    check_names_layout(page, view, header, "Pathology cases")
    assert page.console_errors == []
