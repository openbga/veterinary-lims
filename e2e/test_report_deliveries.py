"""Staff name a site, record a physical copy and stop sharing a released version."""

import re
from datetime import timedelta
from urllib.parse import urlencode

import pytest
from conftest import View
from django.db.models.functions import Now
from django.urls import reverse
from helpers import contrast_failures, field, native_select, pick, sign_in, theme_samples
from playwright.sync_api import Locator, Page, expect
from subject_lines import check_names_layout
from test_kept_typing import INACTIVITY, KEPT, open_session
from test_phone_layout import check
from test_portal_reports import download_of, open_reports, row_of, search

pytestmark = pytest.mark.django_db(transaction=True)
REFERENCE = "CAH-8821"
STAFF = "demo_client_services"
ADDRESS = "18 Example Lane, Sample, IL"


def _inspect(page: Page, view: View, where: str):
    expect(page.locator("html")).to_have_attribute("data-bs-theme", view.theme)
    issues = list(contrast_failures(theme_samples(page)))
    if view.phone:
        for width in (320, 360, 430, view.viewport["width"]):
            page.set_viewport_size({**view.viewport, "width": width})
            check(page, f"{where} {width}", issues)
    else:
        assert page.evaluate("document.documentElement.scrollWidth") <= view.viewport["width"]
    assert not issues, issues


def _check_status_layout(page: Page, view: View, status: Locator, detail: Locator):
    expect(status).to_be_visible()
    expect(detail).to_be_visible()
    widths = (360, 430, view.viewport["width"]) if view.phone else (view.viewport["width"],)
    for width in widths:
        page.set_viewport_size({**view.viewport, "width": width})
        lines = status.evaluate(
            """badge => {
                const text = document.createRange();
                text.selectNodeContents(badge.lastChild);
                return text.getClientRects().length;
            }"""
        )
        assert lines == 1, f"{status.inner_text()} wraps at {width}px in {view.theme}"
        badge, note = status.bounding_box(), detail.bounding_box()
        assert badge and note
        assert badge["y"] + badge["height"] <= note["y"], (
            f"{status.inner_text()} must be above its details at {width}px in {view.theme}"
        )


def _names_on_the_list(page: Page, view: View, version, queue: str):
    """The row names whom the version is about as it was released (its frozen copy): the
    submitter and the first subject with its tags under the report number, and search finds it
    by the submitter's name and the animal's number."""
    import json

    from reports.display import subjects

    content = json.loads(version.content)
    found = subjects(content)
    kind, first = found[0]
    submitter = content["submitter"]["organization"]
    for text in (first["number"], submitter):
        page.goto(queue + "&" + urlencode({"q": text}))
        expect(page.get_by_role("link", name=version.code, exact=True)).to_be_visible()
    header = page.locator("table[aria-label='Report deliveries'] tbody th").filter(
        has=page.get_by_role("link", name=version.code, exact=True)
    )
    expect(header).to_contain_text(submitter)
    expect(header).to_contain_text(first["number"])
    if kind == "animal" and first.get("name"):
        expect(header).to_contain_text(first["name"])
    expect(header.locator(".vr-signalment-species")).to_have_text(first["species"])
    if len(found) > 1:
        expect(header).to_contain_text(f"and {len(found) - 1} more")
    check_names_layout(page, view, header, "Report deliveries")
    page.goto(queue)


def _help(page, dialog, slug, phrase):
    dialog.get_by_role("button", name="Help", exact=True).click()
    article = page.locator(f'#vr-documentation [data-vr-documentation-id="reports-{slug}"]')
    expect(article).to_be_visible()
    expect(article).to_contain_text(phrase)
    page.locator("#vr-documentation").get_by_role("button", name="Close documentation").click()
    expect(article).to_be_hidden()
    expect(dialog).to_be_visible()


def test_record_and_revoke_a_shared_report(page: Page, demo, view: View, mailoutbox):
    from accessions.models import Accession
    from accounts.models import User
    from clients.models import ClientSite
    from jobs.models import NoticeStatus, NotSentReason
    from reports.models import ReportDispatch, ReportNoticeRoute, ReportRecipient, ReportVersion
    from reports.tests.delivery_examples import grant

    accession = Accession.objects.get(client_reference=REFERENCE)
    staff = User.objects.get(username=STAFF)
    farm = User.objects.get(username="demo_client_farm")
    north = ClientSite.objects.get(client=farm.client, code="NORTH")
    organization = f"{farm.client.name} ({farm.client.account_number})"
    site = f"{north.name} ({north.code})"
    recipients = reverse("reports:recipients", args=[accession.pk])
    queue = reverse("reports:deliveries") + "?show=pending"
    sign_in(page, STAFF, demo.password)
    page.goto(reverse("accessions:detail", args=[accession.pk]))
    page.get_by_role("link", name="Report recipients", exact=True).click()
    expect(page.get_by_text("No additional recipients", exact=True)).to_be_visible()
    add = page.get_by_role("link", name="Add recipient", exact=True)
    add.focus()
    page.keyboard.press("Enter")
    dialog = page.locator("#vr-form-dialog")
    expect(dialog).to_be_visible()
    expect(dialog.locator("#vr-form-title")).to_have_text("Add recipient")
    _help(page, dialog, "recipient-add", "Check who should receive reports")
    page.keyboard.press("Escape")
    expect(add).to_be_focused()
    page.keyboard.press("Enter")
    pick(field(dialog, "Organization"), label=organization)
    pick(field(dialog, "Recipient site"), label=f"{site} · {organization}")
    pick(field(dialog, "Delivery method"), label="Portal")
    _inspect(page, view, "Add recipient")
    dialog.get_by_role("button", name="Add recipient", exact=True).click()
    expect(dialog).to_be_hidden()
    shared = ReportRecipient.objects.get(accession=accession, method="portal")
    assert shared.site_id == north.pk
    grant(staff, accession, farm.client, "mail", destination=ADDRESS)
    page.context.clear_cookies()
    sign_in(page, "demo_pathologist", demo.password)
    page.goto(reverse("reports:release", args=[accession.pk]))
    expect(page.get_by_role("heading", name="Additional report recipients")).to_be_visible()
    expect(page.get_by_text(shared.label + " · Portal", exact=True)).to_be_visible()
    expect(page.get_by_text(ADDRESS)).to_have_count(0)
    _inspect(page, view, "Release")
    page.get_by_role("button", name="Release report", exact=True).click()
    expect(page).to_have_url(re.compile(r"/reports/versions/\d+/$"))
    version = ReportVersion.objects.get(accession=accession)
    notice = ReportNoticeRoute.objects.get(account=farm, version=version).notice
    assert notice.status == NoticeStatus.NOT_SENT and not notice.attempts
    assert notice.not_sent_reason == NotSentReason.MAIL_OFF and not mailoutbox
    page.context.clear_cookies()
    sign_in(page, STAFF, demo.password)
    page.goto(queue)
    expect(page.get_by_role("link", name=version.code, exact=True)).to_be_visible()
    _names_on_the_list(page, view, version, queue)
    _inspect(page, view, "Pending list")
    page.get_by_role("link", name=f"Delivery record for {version.code}").click()
    expect(page.get_by_text("Shared in portal", exact=True)).to_be_visible()
    _inspect(page, view, "Report recipients")
    page.get_by_role("link", name=re.compile(r"^Record delivery of ")).click()
    expect(dialog).to_contain_text(ADDRESS)
    _help(page, dialog, "delivery-record", "Record when you sent it")
    _inspect(page, view, "Record delivery")
    save = dialog.get_by_role("button", name="Record delivery", exact=True)
    save.click()
    expect(dialog.get_by_text("Confirm only after you have sent this copy.").first).to_be_visible()
    confirmation = dialog.get_by_role(
        "checkbox", name="I sent this report to the destination shown."
    )
    expect(confirmation).to_be_enabled()
    confirmation.press("Space")
    expect(confirmation).to_be_checked()
    expect(confirmation).to_have_value("on")
    expect(save).to_be_enabled()
    save.press("Enter")
    expect(dialog).to_be_hidden()
    delivery_rows = page.locator("table[aria-labelledby=delivery-heading] tbody tr")
    mail_row = delivery_rows.filter(has_text=ADDRESS)
    sent = mail_row.get_by_text("Sent", exact=True)
    attribution = mail_row.get_by_text(staff.get_full_name(), exact=False)
    expect(attribution.locator("time")).to_have_attribute("datetime", re.compile(r"^\d{4}-"))
    _check_status_layout(page, view, sent, attribution)
    _inspect(page, view, "Sent delivery")
    assert ReportDispatch.objects.get(delivery__version=version).sent_by == staff

    ClientSite.objects.filter(pk=north.pk).update(is_active=False)
    page.reload()
    portal_copy = delivery_rows.filter(has=page.get_by_text("Portal", exact=True))
    unavailable = portal_copy.get_by_text("Unavailable", exact=True)
    instruction = portal_copy.get_by_text("Do not send. Check the recipient.", exact=True)
    _check_status_layout(page, view, unavailable, instruction)
    _inspect(page, view, "Unavailable delivery")
    ClientSite.objects.filter(pk=north.pk).update(is_active=True)

    page.goto(queue)
    expect(page.get_by_text("No deliveries match these filters", exact=True)).to_be_visible()
    page.context.clear_cookies()
    sign_in(page, farm.username, demo.password)
    open_reports(page, view)
    search(page, view, REFERENCE)
    row = row_of(page, accession)
    expect(row).to_contain_text("Shared with you")
    expect(row).to_contain_text(REFERENCE)
    _inspect(page, view, "Shared report")
    row.get_by_role("link", name=accession.number, exact=True).click()
    detail = page.url
    expect(page.get_by_text("Shared with you", exact=True)).to_be_visible()
    expect(page.get_by_text(f"Client reference {REFERENCE}")).to_be_visible()
    expect(page.get_by_text(ADDRESS)).to_have_count(0)
    name, pdf = download_of(page, page.get_by_role("link", name=f"Open report {version.code}"))
    assert name == f"{version.code}.pdf" and pdf == bytes(version.pdf)
    page.context.clear_cookies()
    sign_in(page, STAFF, demo.password)
    page.goto(recipients)
    portal_row = page.locator("table[aria-labelledby=recipients-heading] tbody tr").filter(
        has_text=site
    )
    portal_row.get_by_role("button", name="Recipient actions").click()
    portal_row.get_by_role("link", name=re.compile("^Replace recipient")).click()
    expect(native_select(field(dialog, "Recipient site"))).to_have_value(str(north.pk))
    _help(page, dialog, "recipient-replace", "Save the replacement")
    _inspect(page, view, "Replace recipient")
    page.keyboard.press("Escape")
    expect(dialog).to_be_hidden()
    portal_row.get_by_role("button", name="Recipient actions").click()
    portal_row.get_by_role("link", name=re.compile("^Revoke recipient")).click()
    expect(field(dialog, "Reason for revocation")).to_be_enabled()
    _help(page, dialog, "recipient-revoke", "Stop this instruction")
    field(dialog, "Reason for revocation").fill("Organization withdrew its request.")
    _inspect(page, view, "Revoke recipient")
    dialog.get_by_role("button", name="Revoke recipient", exact=True).click()
    expect(dialog).to_be_hidden()
    expect(page.get_by_text("Revoked", exact=True)).to_be_visible()
    page.context.clear_cookies()
    sign_in(page, farm.username, demo.password)
    assert page.request.get(detail).status == 404
    assert page.request.get(reverse("portal_reports:pdf", args=[version.pk])).status == 404
    open_reports(page, view)
    expect(row_of(page, accession)).to_have_count(0)
    assert not page.console_errors and not mailoutbox


def test_a_session_limit_restores_the_original_recipient_draft_after_a_release(page: Page, demo):
    from accessions.models import Accession
    from accounts.models import User
    from reports.models import ReportRecipient
    from reports.tests.delivery_examples import publish

    accession = Accession.objects.get(client_reference=REFERENCE)
    organization = User.objects.get(username="demo_client_farm").client
    sign_in(page, STAFF, demo.password)
    url = reverse("reports:recipient-add", args=[accession.pk])
    page.goto(url)
    form = page.locator("form:has(input[data-vr-kept])")
    pick(field(form, "Organization"), label=f"{organization.name} ({organization.account_number})")
    pick(field(form, "Delivery method"), label="Mail")
    field(form, "Mailing address or fax number").fill(ADDRESS)
    assert open_session(STAFF).update(last_active_at=Now() - INACTIVITY - timedelta(seconds=5))
    form.get_by_role("button", name="Add recipient", exact=True).click()
    expect(page).to_have_url(re.compile(r"/accounts/login/\?next="))
    expect(page.get_by_text(KEPT)).to_be_visible()
    publish(User.objects.get(username="demo_pathologist"), accession)
    sign_in(page, STAFF, demo.password, visit=False)
    expect(page).to_have_url(re.compile(re.escape(url) + "$"))
    expect(form.locator("[data-vr-kept-notice]")).to_be_visible()
    expect(field(form, "Mailing address or fax number")).to_have_value(ADDRESS)
    expect(page.get_by_text("Cannot save changes", exact=True)).to_be_visible()
    expect(form.get_by_role("button", name="Add recipient", exact=True)).to_have_count(0)
    assert not ReportRecipient.objects.filter(accession=accession).exists()
