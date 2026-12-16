"""Report-ready notices use synthetic addresses and the in-memory backend only."""

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from unittest.mock import patch

import pytest
from django.core.exceptions import ValidationError
from django.core.mail import EmailMessage
from django.db import connection, transaction
from django.urls import reverse
from django.utils import timezone

from accounts.acting import close_access
from accounts.models import User
from clients.models import ClientContact, ClientSite, PortalAccess, Responsibility
from core.concurrency import record_token
from core.models import AuditEvent
from jobs import outbox
from jobs.models import Notice, NoticeStatus, NotSentReason
from reports import notice_preferences, notices
from reports.models import ReportNoticePreference, ReportNoticeRoute, ReportVersion
from reports.portal import portal_accessions
from reports.tests.conftest import LAB_NAME, finish, release
from reports.tests.test_portal import portal_account


@pytest.fixture(autouse=True)
def local_mail(settings):
    settings.EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
    settings.PUBLIC_URL = "https://laboratory.example.invalid/"


@pytest.fixture
def accession(receive, rex, site):
    return receive(
        animals=[rex],
        submitter_site=site,
        client_reference="REF-853",
        owner_name="Synthetic Owner",
        history="Private case history",
    )


@pytest.fixture
def reader(make_user, clinic, site):
    return portal_account(make_user, "portal-reader", clinic, sites=[site])


def contact(client, email, *sites, active=True, results=True):
    row = ClientContact.objects.create(
        client=client,
        name="Synthetic Contact",
        email=email,
        phone="555-0102",
        responsibilities=[Responsibility.RESULTS if results else Responsibility.BILLING],
        is_active=active,
    )
    row.sites.set(sites)
    return row


def toggle(account, enabled):
    return notice_preferences.save(
        actor=account,
        enabled=enabled,
        expected_state=record_token(notice_preferences.preference(account)),
    )


def test_both_versions_get_their_own_minimal_messages_only_after_commit(
    reader,
    accession,
    reviewed_order,
    second,
    releaser,
    tech,
    laboratory,
    mailoutbox,
    django_capture_on_commit_callbacks,
    caplog,
):
    with django_capture_on_commit_callbacks(execute=False) as callbacks:
        first = release(releaser, accession).version
        assert not mailoutbox
        finish(second, tech, releaser)
        final = release(releaser, accession).version
        assert not mailoutbox
    assert (first.kind, final.kind) == ("preliminary", "final")
    rows = list(Notice.objects.order_by("pk"))
    assert [n.object_id for n in rows] == [first.pk, final.pk]
    assert all(
        n.topic == notices.TOPIC and n.events == [notices.READY] and not n.data for n in rows
    )
    assert all(n.status == NoticeStatus.WAITING and n.reference == accession.number for n in rows)
    laboratory.name = "Renamed Laboratory"
    laboratory.save(update_fields=["name"])
    for callback in callbacks:
        callback()
    assert Notice.objects.filter(status=NoticeStatus.SENT, attempts=1).count() == 2
    assert len(mailoutbox) == 2
    link = reverse("portal_reports:accession", args=[accession.pk])
    for message in mailoutbox:
        assert message.to == [reader.email]
        assert not message.cc and not message.bcc and not message.attachments
        assert message.subject == "Report ready"
        assert message.body == (
            f"{LAB_NAME} has released a report for accession {accession.number}.\n"
            "Your reference: REF-853\n\nSign in to the client portal to read the report.\n"
            f"https://laboratory.example.invalid{link}\n"
        )
    audits = AuditEvent.objects.filter(action="reportversion.released")
    assert [event.after["report_ready"] for event in audits] == [1, 1]
    saved = (
        json.dumps(list(Notice.objects.values()), default=str)
        + json.dumps(list(ReportNoticeRoute.objects.values()))
        + json.dumps(list(audits.values_list("after", flat=True)))
        + caplog.text
    )
    for secret in (
        reader.email,
        reader.username,
        "REF-853",
        "Rex",
        "Private case history",
        "Synthetic Owner",
        "31.5",
        "1:64",
        LAB_NAME,
    ):
        assert secret not in saved
    with pytest.raises(ValidationError):
        release(releaser, accession)
    assert Notice.objects.count() == 2


def test_accounts_match_the_portal_and_contacts_serve_this_submission_only(
    make_user,
    clinic,
    site,
    other,
    reader,
    accession,
    releaser,
    reviewed_order,
    mailoutbox,
    django_capture_on_commit_callbacks,
):
    east = ClientSite.objects.create(client=clinic, name="East", code="EAST")
    whole = portal_account(make_user, "whole", clinic, whole=True)
    off = portal_account(make_user, "off", clinic, whole=True)
    toggle(off, False)
    inactive = portal_account(make_user, "inactive", clinic, whole=True)
    User.objects.filter(pk=inactive.pk).update(is_active=False)
    missing = portal_account(make_user, "missing", clinic, whole=True)
    User.objects.filter(pk=missing.pk).update(email=" ")
    portal_account(make_user, "ended", clinic, whole=True, ended=True)
    portal_account(make_user, "not-set", clinic, grant=False)
    portal_account(make_user, "empty", clinic)
    portal_account(make_user, "another-site", clinic, sites=[east])
    portal_account(make_user, "another-clinic", other, whole=True)
    stale = make_user("moved", client=clinic)
    PortalAccess.objects.create(user=stale, client=other, whole_organization=True)
    expected = {
        u.email
        for u in User.objects.filter(client=clinic)
        if portal_accessions(u).filter(pk=accession.pk).exists() and u != off and u.email.strip()
    }
    assert expected == {whole.email, reader.email}
    contact(clinic, " group@example.invalid ")
    contact(clinic, "local@example.invalid", site, east)
    contact(clinic, "other@example.invalid", east)
    contact(clinic, "billing@example.invalid", results=False)
    contact(clinic, "", site)
    contact(clinic, "not an address")
    contact(clinic, "closed@example.invalid", active=False)
    contact(other, "other-client@example.invalid")
    with django_capture_on_commit_callbacks(execute=True):
        release(releaser, accession)
    expected.update(["group@example.invalid", "local@example.invalid"])
    assert len(mailoutbox) == len(expected)
    assert {m.to[0] for m in mailoutbox} == expected
    assert Notice.objects.filter(recipient__isnull=True).count() == 2


def test_no_site_requires_organization_wide_routes_and_no_empty_reference_line(
    receive,
    rex,
    add,
    site,
    clinic,
    reader,
    make_user,
    releaser,
    mailoutbox,
    django_capture_on_commit_callbacks,
):
    from accessions.specimen_models import RejectionReason
    from clients.models import Client

    other = Client.objects.create(name="Synthetic bill-to")
    contact(other, "accounts@example.invalid")
    portal_account(make_user, "billing", other, whole=True)
    fresh = receive(animals=[rex], bill_to=other)
    reason = RejectionReason.objects.create(code="DAMAGED", label="Broken")
    add(
        accession_id=fresh.pk,
        subject=fresh.subjects.get().pk,
        decision="rejected",
        rejection_reason=reason.pk,
        rejection_note="Damaged in transit",
    )
    whole = portal_account(make_user, "full", clinic, whole=True)
    contact(clinic, "office@example.invalid")
    contact(clinic, "local@example.invalid", site)
    with django_capture_on_commit_callbacks(execute=True):
        release(releaser, fresh)
    assert {m.to[0] for m in mailoutbox} == {whole.email, "office@example.invalid"}
    assert all("Your reference" not in m.body for m in mailoutbox)


@pytest.mark.parametrize("survivor", ["account", "contact", "none"])
def test_one_address_retains_each_original_route_but_never_adds_a_new_one(
    survivor,
    clinic,
    reader,
    site,
    reviewed_order,
    accession,
    releaser,
    mailoutbox,
):
    first = contact(clinic, " " + reader.email.upper() + " ", site)
    second = contact(clinic, reader.email)
    release(releaser, accession)
    row = Notice.objects.get()
    assert ReportNoticeRoute.objects.filter(notice=row).count() == 3
    if survivor != "account":
        toggle(reader, False)
    if survivor != "contact":
        first.sites.set([ClientSite.objects.create(client=clinic, name="Other")])
    second.email = "changed@example.invalid"
    second.save(update_fields=["email"])
    contact(clinic, reader.email)  # not a route at release
    result = outbox.attempt(row.pk)
    if survivor == "none":
        assert result == "not_sent" and not mailoutbox
    else:
        assert result == "sent" and len(mailoutbox) == 1
        assert mailoutbox[0].to[0].casefold() == reader.email


def test_an_opted_out_account_does_not_cancel_an_independent_contact(
    reader,
    clinic,
    accession,
    reviewed_order,
    releaser,
    mailoutbox,
):
    toggle(reader, False)
    person = contact(clinic, reader.email)
    release(releaser, accession)
    row = Notice.objects.get()
    assert row.recipient_id is None
    assert ReportNoticeRoute.objects.get().contact == person
    assert outbox.attempt(row.pk) == "sent"
    assert [m.to for m in mailoutbox] == [[reader.email]]


@pytest.mark.parametrize(
    "change", ["opt-out", "inactive", "moved", "email", "site", "grant", "end"]
)
def test_retries_recheck_portal_access_and_the_original_address(
    change,
    reader,
    site,
    other,
    accession,
    reviewed_order,
    releaser,
    mailoutbox,
    caplog,
):
    release(releaser, accession)
    row = Notice.objects.get()
    with patch.object(EmailMessage, "send", side_effect=OSError(reader.email)):
        assert outbox.attempt(row.pk) == "retrying"
    row.refresh_from_db()
    assert row.attempts == 1 and row.last_error == "OSError"
    assert reader.email not in caplog.text
    if change == "opt-out":
        toggle(reader, False)
    elif change == "inactive":
        User.objects.filter(pk=reader.pk).update(is_active=False)
    elif change == "moved":
        User.objects.filter(pk=reader.pk).update(client=other)
    elif change == "email":
        User.objects.filter(pk=reader.pk).update(email="new@example.invalid")
    elif change == "site":
        ClientSite.objects.filter(pk=site.pk).update(is_active=False)
    elif change == "grant":
        reader.portal_access.sites.clear()
    else:
        PortalAccess.objects.filter(user=reader).update(ends_at=timezone.now() - timedelta(days=1))
    assert outbox.deliver_due(now=row.next_attempt_at)["not_sent"] == 1
    row.refresh_from_db()
    assert row.not_sent_reason == NotSentReason.NO_LONGER_APPLIES
    assert row.attempts == 1 and not mailoutbox


@pytest.mark.parametrize("change", ["inactive", "responsibility", "address", "site", "scope"])
def test_contact_must_still_qualify_when_attempted(
    change,
    clinic,
    site,
    accession,
    reviewed_order,
    releaser,
    mailoutbox,
):
    person = contact(clinic, "clinic@example.invalid", site)
    release(releaser, accession)
    if change == "inactive":
        person.is_active = False
    elif change == "responsibility":
        person.responsibilities = [Responsibility.ORDERING]
    elif change == "address":
        person.email = "changed@example.invalid"
    elif change == "site":
        ClientSite.objects.filter(pk=site.pk).update(is_active=False)
    else:
        person.sites.set([ClientSite.objects.create(client=clinic, name="Different")])
    person.save()
    assert outbox.attempt(Notice.objects.get().pk) == "not_sent"
    assert not mailoutbox


def test_rollback_discards_the_notice_and_its_first_attempt(
    reader,
    accession,
    reviewed_order,
    releaser,
    mailoutbox,
    django_capture_on_commit_callbacks,
):
    with django_capture_on_commit_callbacks(execute=True), transaction.atomic():
        release(releaser, accession)
        assert ReportNoticeRoute.objects.count() == Notice.objects.count() == 1
        transaction.set_rollback(True)
    assert not mailoutbox
    assert not ReportVersion.objects.exists() and not Notice.objects.exists()
    assert not ReportNoticeRoute.objects.exists()
    assert not AuditEvent.objects.filter(action="reportversion.released").exists()


def test_recording_is_bounded_and_rollback_of_routes_refuses_release(
    reader,
    clinic,
    accession,
    reviewed_order,
    releaser,
    django_assert_max_num_queries,
):
    ClientContact.objects.bulk_create(
        ClientContact(
            client=clinic,
            name="Synthetic",
            email=f"contact-{i}@example.invalid",
            responsibilities=[Responsibility.RESULTS],
        )
        for i in range(40)
    )
    original = notices.record

    def bounded(version, **kwargs):
        with django_assert_max_num_queries(5):
            return original(version, **kwargs)

    with patch.object(ReportNoticeRoute.objects, "bulk_create", side_effect=RuntimeError("stop")):
        with pytest.raises(RuntimeError, match="stop"):
            release(releaser, accession)
    assert not Notice.objects.exists() and not ReportVersion.objects.exists()
    with patch.object(notices, "record", bounded):
        release(releaser, accession)
    assert ReportNoticeRoute.objects.count() == Notice.objects.count() == 41


@pytest.mark.parametrize(
    "base",
    [
        "http://unsafe.example.invalid",
        "https://name@example.invalid",
        "https://example.invalid?address=bad",
        "https://invalid/#bad",
        "https://*.example.invalid",
        "https://%2f.example.invalid",
    ],
)
def test_bad_site_addresses_retry_and_recover_using_only_configured_links(
    base,
    settings,
    reader,
    accession,
    reviewed_order,
    releaser,
    mailoutbox,
):
    release(releaser, accession)
    settings.PUBLIC_URL = base
    row = Notice.objects.get()
    assert outbox.attempt(row.pk) == "retrying"
    assert not mailoutbox
    row.refresh_from_db()
    assert row.last_error == "InvalidPortalURL"
    settings.PUBLIC_URL = "https://fixed.example.invalid"
    assert outbox.deliver_due(now=row.next_attempt_at)["sent"] == 1
    assert f"https://fixed.example.invalid/portal/accessions/{accession.pk}/" in mailoutbox[0].body


@pytest.mark.django_db(transaction=True)
def test_busy_access_and_preference_defer_without_charging_then_recheck(
    reader,
    accession,
    reviewed_order,
    releaser,
    mailoutbox,
):
    def attempt():
        try:
            return outbox.attempt(row.pk, now=row.next_attempt_at)
        finally:
            connection.close()

    with patch.object(outbox, "send_now"):
        release(releaser, accession)
    row = Notice.objects.get()
    with ThreadPoolExecutor(max_workers=1) as worker:
        with transaction.atomic():
            close_access([reader.pk])
            assert worker.submit(attempt).result(timeout=10) == "busy"
        row.refresh_from_db()
        with transaction.atomic():
            toggle(reader, False)
            assert worker.submit(attempt).result(timeout=10) == "busy"
    row.refresh_from_db()
    assert row.attempts == 0 and not mailoutbox
    assert outbox.attempt(row.pk, now=row.next_attempt_at) == "not_sent"
    assert ReportNoticePreference.objects.get().enabled is False
    assert not mailoutbox


def test_failure_retries_without_releasing_again(
    reader,
    accession,
    reviewed_order,
    releaser,
    mailoutbox,
    caplog,
    django_capture_on_commit_callbacks,
):
    with (
        patch.object(EmailMessage, "send", side_effect=TimeoutError(reader.email)),
        django_capture_on_commit_callbacks(execute=True),
    ):
        released = release(releaser, accession).version
    row = Notice.objects.get()
    assert row.status == NoticeStatus.WAITING and row.last_error == "TimeoutError"
    assert ReportVersion.objects.get() == released and not mailoutbox
    assert reader.email not in caplog.text
    assert outbox.deliver_due(now=row.next_attempt_at)["sent"] == 1
    assert [m.to for m in mailoutbox] == [[reader.email]]
    row.refresh_from_db()
    assert row.attempts == 2 and row.last_error == ""


def test_sealed_demo_release_never_attempts_mail_even_with_a_live_backend(
    reader,
    accession,
    reviewed_order,
    releaser,
    mailoutbox,
    django_capture_on_commit_callbacks,
    laboratory,
):
    from core import demo

    AuditEvent.objects.create(
        actor=releaser,
        action=demo.SEAL_ACTION,
        object_type="core.lab",
        object_id=str(laboratory.pk),
        after={"seal": demo.seal_for(laboratory, releaser)},
    )
    with django_capture_on_commit_callbacks(execute=True), patch.object(outbox, "send_now") as send:
        release(releaser, accession)
    send.assert_not_called()
    row = Notice.objects.get()
    assert row.status == NoticeStatus.NOT_SENT and row.not_sent_reason == NotSentReason.MAIL_OFF
    assert not mailoutbox and outbox.attempt(row.pk) == "skipped"


def test_a_notice_cannot_move_to_another_release(
    reader,
    accession,
    reviewed_order,
    releaser,
    second,
    tech,
    mailoutbox,
):
    first = release(releaser, accession).version
    finish(second, tech, releaser)
    final = release(releaser, accession).version
    row = Notice.objects.get(object_id=first.pk)
    Notice.objects.filter(pk=row.pk).update(object_id=final.pk)
    assert outbox.attempt(row.pk) == "not_sent"
    assert not mailoutbox


@pytest.mark.parametrize("retain_previous_key", [False, True])
def test_a_waiting_notice_must_still_verify_the_address_after_key_rotation(
    reader, accession, reviewed_order, releaser, settings, retain_previous_key, mailoutbox
):
    release(releaser, accession)
    row = Notice.objects.get()
    original = settings.SECRET_KEY
    settings.SECRET_KEY = "synthetic-rotated-key"
    settings.SECRET_KEY_FALLBACKS = [original] if retain_previous_key else []
    if retain_previous_key:
        assert outbox.attempt(row.pk) == "sent"
        assert [message.to for message in mailoutbox] == [[reader.email]]
    else:
        assert outbox.attempt(row.pk) == "not_sent"
        assert not mailoutbox


def test_a_demonstration_specimen_added_before_delivery_stops_the_waiting_notice(
    reader, accession, reviewed_order, second, releaser, add, mailoutbox
):
    release(releaser, accession)
    row = Notice.objects.get()
    assert row.status == NoticeStatus.WAITING
    add(decision="accepted", is_demonstration=True)
    assert outbox.attempt(row.pk) == "not_sent"
    assert not mailoutbox


@pytest.mark.django_db(transaction=True)
def test_busy_contact_defers_without_charging_until_the_change_is_visible(
    clinic, accession, reviewed_order, releaser, mailoutbox
):
    original = contact(clinic, "example-contact@example.invalid")
    with patch.object(outbox, "send_now"):
        release(releaser, accession)
    row = Notice.objects.get()

    def attempt():
        try:
            return outbox.attempt(row.pk)
        finally:
            connection.close()

    with ThreadPoolExecutor(max_workers=1) as worker, transaction.atomic():
        ClientContact.objects.filter(pk=original.pk).update(email="other@example.invalid")
        assert worker.submit(attempt).result(timeout=10) == "busy"
    row.refresh_from_db()
    assert row.attempts == 0 and not mailoutbox
    assert outbox.attempt(row.pk, now=row.next_attempt_at) == "not_sent"
    assert not mailoutbox
