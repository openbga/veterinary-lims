"""A supervisor changes a due date and a holiday, then verifies the queues and monthly counts."""

import re
from datetime import timedelta

import pytest
from conftest import View
from django.db.models.functions import Now
from helpers import field, pick, sign_in
from playwright.sync_api import Page, expect
from test_kept_typing import INACTIVITY, open_session

# Ruled (26): seeded as before result entry; the mark runs before the demo fixture seeds.
pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.usefixtures("seed_before_results"),
]


def test_due_today_work_follows_the_calendar_and_target(page: Page, demo, view: View, monkeypatch):
    from accessions.days import laboratory_date
    from accessions.order_models import OrderedTest
    from turnaround.models import Holiday, Target

    order = OrderedTest.objects.get(test__code="CHEM", status="ordered")
    received = laboratory_date(order.accession.received_at)
    # Pin the queue's clock to the one-day target for this demonstration order.
    closed = set(Holiday.objects.filter(active=True).values_list("day", flat=True))
    due = received + timedelta(days=1)
    while due.weekday() > 4 or due in closed:
        due += timedelta(days=1)
    today = due
    monkeypatch.setattr("turnaround.selectors.laboratory_today", lambda: today)
    monkeypatch.setattr("turnaround.views.laboratory_today", lambda: today)

    # Laboratory supervisor dashboard item (rule 26): its section rows moved the panel off the
    # supervisor's dashboard; the administrator, who also does a supervisor's work, keeps it.
    sign_in(page, "demo_admin", demo.password)
    page.get_by_role(
        "link", name=re.compile(r"^Orders due today, Clinical pathology", re.I)
    ).click()
    expect(page).to_have_url(re.compile("deadline=today"))
    chemistry = page.locator("table tbody tr").filter(has_text="CHEM")
    expect(chemistry).to_contain_text(order.accession.number)
    expect(chemistry).to_contain_text(due.isoformat())
    expect(chemistry).to_contain_text(re.compile("Demonstration", re.I))
    expect(page.locator("html")).to_have_attribute("data-bs-theme", view.theme)
    assert page.evaluate("document.documentElement.scrollWidth") <= view.viewport["width"]

    # Closing the laboratory on the due date moves the order out of today's queue.
    page.goto("/turnaround/settings/")
    page.get_by_role("link", name="Add holiday", exact=True).first.click()
    dialog = page.locator("#vr-form-dialog")
    field(dialog, "Date").fill(due.isoformat())
    field(dialog, "Holiday name").fill("Synthetic laboratory closure")
    dialog.get_by_role("button", name="Add holiday", exact=True).click()
    expect(dialog).to_be_hidden()
    expect(page.get_by_role("main")).to_contain_text("Synthetic laboratory closure")
    assert Holiday.objects.get(day=due, active=True).name == "Synthetic laboratory closure"
    page.goto("/")
    page.get_by_role(
        "link", name=re.compile(r"^Orders due today, Clinical pathology", re.I)
    ).click()
    expect(chemistry).to_have_count(0)

    # An uncompleted order crosses its revised deadline. Removing its target moves it to
    # the section's unscheduled work and changes its classification in its receipt month.
    today = due + timedelta(days=14)
    page.goto("/")
    page.get_by_role("link", name=re.compile(r"^Overdue orders, Clinical pathology", re.I)).click()
    expect(page).to_have_url(re.compile("deadline=overdue"))
    expect(chemistry).to_contain_text(order.accession.number)
    page.goto(f"/turnaround/settings/targets/{order.test_id}/")
    expect(dialog).to_be_visible()
    field(dialog, "Business days").fill("")
    field(dialog, "Reason for change").fill("Synthetic review of the chemistry target.")
    dialog.get_by_role("button", name="Save changes", exact=True).click()
    expect(dialog).to_be_hidden()
    assert Target.objects.get(test_id="CHEM").business_days is None
    page.goto("/")
    page.get_by_role("link", name=re.compile(r"^Overdue orders, Clinical pathology", re.I)).click()
    expect(chemistry).to_have_count(0)

    page.goto(f"/turnaround/?section={order.test.section_id}&deadline=unscheduled")
    expect(chemistry).to_contain_text(order.accession.number)
    expect(chemistry).to_contain_text("No due date")
    page.goto(f"/turnaround/monthly/?month={received:%Y-%m}")
    expect(page.get_by_role("heading", level=1, name="Monthly turnaround")).to_be_visible()
    expect(chemistry.locator("td")).to_have_text(["1", "0", "0", "0", "1", "0"])
    assert page.evaluate("document.documentElement.scrollWidth") <= view.viewport["width"]
    assert page.console_errors == []


def test_weekdays_typed_before_sign_out_cannot_overwrite_another_save(page: Page, demo):
    from accounts.models import User
    from turnaround.services import save_weekdays, working_week

    username = "demo_supervisor"
    address = "/turnaround/settings/weekdays/"
    sign_in(page, username, demo.password)
    page.goto(address)
    dialog = page.locator("#vr-form-dialog")
    days = field(dialog, "Working days")
    pick(days, label="Saturday")
    reason = "Synthetic Saturday staffing trial."
    field(dialog, "Reason for change").fill(reason)
    assert open_session(username).update(last_active_at=Now() - INACTIVITY - timedelta(seconds=5))
    dialog.get_by_role("button", name="Save changes", exact=True).click()
    expect(page).to_have_url(re.compile(r"/accounts/login/\?next="))

    other = User.objects.get(username="demo_admin")
    save_weekdays(
        actor=other,
        weekdays=range(4),
        expected_revision=working_week(other).revision,
        reason="Synthetic four-day schedule.",
    )
    sign_in(page, username, demo.password, visit=False)
    expect(page).to_have_url(re.compile(re.escape(address) + "$"))
    expect(dialog.locator("[data-vr-kept-notice]")).to_be_visible()
    expect(field(dialog, "Reason for change")).to_have_value(reason)
    expect(dialog.locator('select[name="weekdays"]')).to_have_values(["0", "1", "2", "3", "4", "5"])
    dialog.get_by_role("button", name="Save changes", exact=True).click()
    expect(dialog).to_contain_text(re.compile("changed", re.I))
    expect(field(dialog, "Reason for change")).to_have_value(reason)
    expect(dialog.locator('select[name="weekdays"]')).to_have_values(["0", "1", "2", "3", "4", "5"])
    assert working_week(other).weekdays == (0, 1, 2, 3)


def test_dashboard_count_links_distinguish_sections_with_the_same_name(page: Page, demo):
    from accessions.order_models import OrderedTest
    from accounts.models import User
    from catalog.services import create_section, update_section

    supervisor = User.objects.get(username="demo_supervisor")
    order = OrderedTest.objects.get(test__code="CHEM", status="ordered")
    old = order.test.section
    update_section(
        actor=supervisor,
        section_id=old.pk,
        expected_revision=old.revision,
        is_active=False,
        reason="Synthetic section replacement",
    )
    new = create_section(actor=supervisor, code="EXNEW", name=old.name)

    # Laboratory supervisor dashboard item (rule 26): its section rows moved the panel off the
    # supervisor's dashboard; the administrator's dashboard keeps it.
    sign_in(page, "demo_admin", demo.password)
    panel = page.get_by_role("region", name="Turnaround by section", exact=True)
    expect(panel).to_have_count(1)
    for section in (old, new):
        for label, deadline in (("Overdue orders", "overdue"), ("Orders due today", "today")):
            name = re.compile(rf"^{label}, {re.escape(section.name)} \({section.code}\): \d+$")
            link = page.get_by_role("link", name=name)
            expect(link).to_have_count(1)
            expect(link).to_have_attribute(
                "href", f"/turnaround/?section={section.pk}&deadline={deadline}"
            )

    page.goto(f"/accessions/orders/{order.pk}/")
    expect(page.locator("dt").filter(has_text=re.compile("^Due date$"))).to_have_count(1)
