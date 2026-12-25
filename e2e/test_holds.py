"""Supervisors place and lift holds, then check a version's actual delivery history."""

import re

import pytest
from conftest import View
from django.urls import reverse
from helpers import contrast_failures, field, pick, theme_samples
from playwright.sync_api import Page, expect
from test_documentation import help_article, open_help
from test_phone_layout import check, open_filter_sheet
from test_reports import FIRST, accession_named, reports_panel

from accessions.days import laboratory_today
from accessions.order_models import OrderedTest
from accounts.models import User
from holds.models import Hold
from holds.services import lift_hold
from holds.tests.examples import place
from reports.tests.delivery_examples import pending_delivery
from runs.models import Run

pytestmark = pytest.mark.django_db(transaction=True)


def inspect(page, view, slug, *, dialog=None, guide=None):
    """Check the live surface and open its own guide, including the phone sheet."""
    expect(page.locator("html")).to_have_attribute("data-bs-theme", view.theme)
    issues = list(contrast_failures(theme_samples(page)))
    if view.phone:
        for width in (360, 430, view.viewport["width"]):
            page.set_viewport_size({**view.viewport, "width": width})
            check(page, f"{slug} {width}", issues)
    else:
        assert page.evaluate("document.documentElement.scrollWidth") <= view.viewport["width"]
    assert not issues, issues
    if dialog:
        dialog.get_by_role("button", name="Help", exact=True).click()
    else:
        open_help(page)
    article = help_article(page)
    expect(article).to_be_visible()
    expect(article).to_have_attribute("data-vr-documentation-id", guide or f"holds-{slug}")
    if guide:
        expect(article).to_contain_text("Release paused")
    page.locator("#vr-documentation").get_by_role("button", name="Close documentation").click()
    expect(article).to_be_hidden()


def test_order_and_test_holds_and_recipients(page: Page, sign_in_as, view: View):
    sign_in_as("supervisor")
    order = OrderedTest.objects.filter(status="ordered").order_by("pk").first()
    delivery = pending_delivery()
    version = delivery.version
    test = version.reported_orders.filter(state="reviewed").first().order.test
    register = reverse("holds:register")
    page.goto(register)
    expect(page.get_by_text("No holds yet", exact=True)).to_be_visible()
    inspect(page, view, "register")
    new = page.get_by_role("link", name="New order hold", exact=True).first
    new.focus()
    page.keyboard.press("Enter")
    dialog = page.locator("#vr-form-dialog")
    expect(dialog).to_be_visible()
    inspect(page, view, "place-orders", dialog=dialog)
    page.keyboard.press("Escape")
    expect(new).to_be_focused()
    page.keyboard.press("Enter")
    pick(
        field(dialog, "Orders"),
        label=f"{order.specimen.code} · {order.test_code} · {order.test_name}",
    )
    day = laboratory_today().isoformat()
    expect(field(dialog, "First day")).to_have_value(day)
    field(dialog, "Last day").fill(day)
    field(dialog, "External reference").fill("CHECK-37")
    create = dialog.get_by_role("button", name="Create hold", exact=True)
    create.click()
    expect(field(dialog, "Reason")).to_be_focused()
    expect(field(dialog, "External reference")).to_have_value("CHECK-37")
    expect(dialog).to_contain_text(order.specimen.code)
    field(dialog, "Reason").fill("Check the recorded order number.")
    create.click()
    expect(dialog).to_be_hidden()
    hold = Hold.objects.get()
    expect(page).to_have_url(re.compile(re.escape(reverse("holds:detail", args=[hold.pk])) + "$"))
    expect(page.get_by_text("CHECK-37", exact=True)).to_be_visible()
    inspect(page, view, "detail")

    page.get_by_role("link", name="Lift hold", exact=True).click()
    expect(dialog).to_be_visible()
    inspect(page, view, "lift", dialog=dialog)
    field(dialog, "Reason").fill("The number matches.")
    dialog.get_by_role("button", name="Lift hold", exact=True).click()
    expect(dialog).to_be_hidden()
    expect(page.get_by_role("button", name="Lift hold", exact=True)).to_be_disabled()
    reason = page.locator(".vr-history-reason", has_text="The number matches.")
    expect(reason).to_be_visible()

    page.goto(register)
    page.get_by_role("link", name="New test hold", exact=True).click()
    expect(dialog).to_be_visible()
    inspect(page, view, "place", dialog=dialog)
    pick(field(dialog, "Test"), label=f"{test.code} · {test.name}")
    field(dialog, "Last day").fill(day)
    field(dialog, "Reason").fill("Check the catalog number.")
    create.click()
    expect(dialog).to_be_hidden()
    page.get_by_role("link", name="Reports for this test", exact=True).click()
    expect(page.get_by_role("link", name=version.code, exact=True)).to_be_visible()
    inspect(page, view, "affected")
    scope = open_filter_sheet(page) if view.phone else page
    field(scope, "Released from").fill(day)
    field(scope, "Released to").fill(day)
    scope.get_by_role("button", name="Apply", exact=True).click()
    page.get_by_role("link", name=f"Recipients of {version.code}").click()
    expect(page.get_by_text(delivery.recipient.destination, exact=True)).to_be_visible()
    expect(page.get_by_text("Not recorded", exact=True)).to_be_visible()
    inspect(page, view, "recipients")


def test_release_pause_on_a_reviewed_order_and_its_accession(page: Page, sign_in_as, view: View):
    sign_in_as("pathologist")
    supervisor = User.objects.get(username="demo_supervisor")
    accession = accession_named(FIRST)
    orders = OrderedTest.objects.filter(accession=accession)
    reviewed = orders.filter(status="reviewed").first()
    # A pending order without values can still be listed in this preliminary copy.
    pending = orders.exclude(status__in=["reviewed", "cancelled"]).first()
    place(supervisor, pending, reference="PRIVATE-19")
    detail = reverse("accessions:detail", args=[accession.pk])
    page.goto(detail)
    panel = reports_panel(page)
    release = panel.get_by_role("link", name=f"Release report for {accession.number}")
    expect(release).to_be_visible()
    assert "Release paused" not in panel.inner_text()

    hold = place(supervisor, reviewed, reference="PRIVATE-23")
    page.reload()
    expect(release).to_have_count(0)
    visible = panel.inner_text()
    assert "Release paused" in visible and "results on hold" in visible
    assert "a preliminary report can be released" not in visible
    assert hold.reason not in visible and hold.reference not in visible
    inspect(page, view, "accession", guide="accessions-accession-detail")

    page.goto(reverse("results:order", args=[reviewed.pk]))
    visible = page.get_by_role("main").inner_text()
    assert "Reviewed by" in visible and "Release paused" in visible
    assert hold.reason not in visible and hold.reference not in visible
    inspect(page, view, "order", guide="results-order")

    page.goto(reverse("reports:release", args=[accession.pk]))
    assert "results on hold" in page.get_by_role("main").inner_text()
    lift_hold(actor=supervisor, hold_id=hold.pk, reason="Order verified.")
    page.goto(detail)
    expect(release).to_be_visible()
    assert "Release paused" not in panel.inner_text()


def test_run_hold_from_the_run_page(page: Page, sign_in_as, view: View):
    sign_in_as("supervisor")
    run = Run.objects.filter(positions__order__isnull=False).order_by("pk").first()
    page.goto(reverse("runs:detail", args=[run.pk]))
    panel = page.locator("section[aria-labelledby=run-holds-heading]")
    expect(panel.get_by_text("No holds on this run", exact=True)).to_be_visible()
    panel.get_by_role("link", name="Put run on hold", exact=True).click()
    dialog = page.locator("#vr-form-dialog")
    expect(dialog).to_be_visible()
    expect(field(dialog, "Run")).to_contain_text(run.number)
    inspect(page, view, "place-run", dialog=dialog)
    day = laboratory_today().isoformat()
    field(dialog, "Last day").fill(day)
    field(dialog, "Reason").fill("Example calibrator lot under review.")
    dialog.get_by_role("button", name="Create hold", exact=True).click()
    expect(dialog).to_be_hidden()
    hold = Hold.objects.get()
    assert hold.run_id == run.pk
    expect(page).to_have_url(re.compile(re.escape(reverse("holds:detail", args=[hold.pk])) + "$"))
    expect(page.get_by_text("Each order while it stays on the run", exact=True)).to_be_visible()
    page.get_by_role("link", name="Reports for this run", exact=True).click()
    expect(page).to_have_url(re.compile(rf"\?run={run.pk}$"))
    expect(page.get_by_text(f"Run: {run.number}").first).to_be_attached()
    page.goto(reverse("runs:detail", args=[run.pk]))
    expect(panel.get_by_role("link", name=str(hold), exact=True)).to_be_visible()
