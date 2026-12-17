"""Version boundaries, immediate withdrawal, delivery history and attributable changes."""

import json
from datetime import timedelta
from functools import partial
from unittest.mock import patch

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, connection, transaction
from django.urls import reverse
from django.utils import timezone

from accessions.models import Status
from accessions.services import cancel_accession
from accessions.tests.test_add_ons import record
from accessions.tests.test_order_concurrency import race
from assistants import lookups
from assistants.schema import Context
from clients.models import Client, ClientContact, ClientSite, PortalAccess
from core.models import AccessKind, AccessRecord, AuditEvent
from jobs.models import Notice
from reports import portal, recipients
from reports.models import (
    RecipientRevocation,
    ReportDelivery,
    ReportDispatch,
    ReportRecipient,
    ReportVersion,
)
from reports.tests.conftest import finish, pdf_text
from reports.tests.delivery_examples import current_claim, grant, publish, revoke
from reports.tests.test_amendments import amend
from reports.tests.test_portal import portal_account

MAIL = "17 Synthetic Street\nExample City, IL 62701"
FAX = "555-0195"


def dispatch(actor, delivery, **kwargs):
    return recipients.record_dispatch(
        actor=actor,
        delivery_id=delivery.pk,
        shown=kwargs.pop("shown", recipients.dispatch_token(actor, delivery)),
        **kwargs,
    )


def listed(client, **params):
    response = client.get(reverse("portal_reports:accessions"), params)
    assert response.status_code == 200
    return list(response.context["page_obj"].object_list)


def detail(accession):
    return reverse("portal_reports:accession", args=[accession.pk])


def file(version):
    return reverse("portal_reports:pdf", args=[version.pk])


@pytest.fixture
def reader(make_user, other):
    return portal_account(make_user, "shared-reader", other, whole=True)


@pytest.fixture
def local(other):
    return ClientSite.objects.create(client=other, name="East clinic")


@pytest.fixture
def named(other):
    return ClientContact.objects.create(
        client=other,
        name="Example Recipient",
        email="recipient@example.invalid",
    )


@pytest.fixture
def manual(cs, accession, other):
    return grant(cs, accession, other, "mail", destination=MAIL)


def test_sharing_a_later_version_never_shares_its_predecessor_or_revives_on_readd(
    client,
    make_user,
    reader,
    clinic,
    accession,
    reviewed_order,
    second,
    other,
    releaser,
    cs,
    tech,
    sup,
):
    original = publish(releaser, accession)
    first = grant(cs, accession, other)
    assert first.after_number == 1
    client.force_login(reader)
    assert not listed(client)
    assert client.get(detail(accession)).status_code == 404
    assert not portal.home_figures(reader).new
    with pytest.raises(ValidationError, match="Nothing new"):
        publish(releaser, accession)
    finish(second, tech, releaser)
    final = publish(releaser, accession)
    assert final.deliveries.get().recipient == first
    assert [row.report_pk for row in listed(client, show="new")] == [final.pk]
    page = client.get(detail(accession))
    assert [row.pk for row in page.context["versions"]] == [final.pk]
    assert original.code.encode() not in page.content
    assert client.get(file(original)).status_code == 404
    assert client.head(file(final)).status_code == 405
    assert not AccessRecord.objects.filter(kind=AccessKind.FILE).exists()
    assert client.get(file(final)).content == bytes(final.pdf)
    assert portal.home_figures(reader).new == 0
    revoke(cs, accession, first)
    assert not listed(client, q=accession.number)
    assert not portal.portal_versions(reader).exists()
    assert client.get(detail(accession)).status_code == client.get(file(final)).status_code == 404
    fresh = grant(cs, accession, other)
    assert fresh.pk != first.pk and fresh.after_number == 2
    assert not listed(client)
    assert client.get(file(final)).status_code == 404
    amend(sup, accession, details={"client_reference": "Updated example"})
    amended = publish(releaser, accession)
    assert amended.amendment_id and amended.deliveries.get().recipient == fresh
    assert [v.pk for v in client.get(detail(accession)).context["versions"]] == [amended.pk]
    assert [r.report_pk for r in listed(client, q="Updated example")] == [amended.pk]
    assert client.get(file(final)).status_code == 404
    assert AccessRecord.objects.filter(kind=AccessKind.FILE).get().object_id == str(final.pk)
    client.force_login(portal_account(make_user, "submitter", clinic, whole=True))
    assert [r.pk for r in client.get(detail(accession)).context["versions"]] == [
        amended.pk,
        final.pk,
        original.pk,
    ]


def test_assistant_look_ups_show_a_recipient_what_its_portal_shows(
    settings,
    make_user,
    reader,
    clinic,
    accession,
    reviewed_order,
    other,
    releaser,
    cs,
    sup,
    specimen,
    titre,
):
    settings.PUBLIC_URL = "https://lab.example"
    original = publish(releaser, accession)
    grant(cs, accession, other)
    amend(sup, accession, details={"client_reference": "Updated example"})
    shared = publish(releaser, accession)
    # An add-on test: the work is in progress again, with nothing new released.
    record(cs, specimen, titre)
    accession.refresh_from_db()
    assert accession.status == Status.PRELIMINARY
    submitter = portal_account(make_user, "submitter", clinic, whole=True)
    for account, codes, status in (
        (reader, [shared.code], "Amended"),
        (submitter, [shared.code, original.code], "Preliminary"),
    ):
        context = Context(account, frozenset())
        rows = lookups.portal_accession_list(context, {"offset": 0, "limit": 25}).data
        shown = lookups.portal_report_versions(context, {"number": accession.number}).data
        assert [(row["current_report"], row["status"]) for row in rows] == [(shared.code, status)]
        assert [version["code"] for version in shown["versions"]] == codes
        assert shown["status"] == status and shown["versions"][0]["current"]
        # The same versions as the account's portal page.
        page = portal.portal_scope(account).versions.filter(accession=accession)
        assert sorted(codes) == sorted(page.values_list("code", flat=True))


def test_a_site_and_a_contact_both_apply_even_with_a_whole_organization_grant(
    client,
    make_user,
    accession,
    reviewed_order,
    releaser,
    other,
    local,
    named,
    cs,
):
    remote = ClientSite.objects.create(client=other, name="West clinic")
    named.sites.add(local)
    grant(cs, accession, other, site_id=local.pk, contact_id=named.pk)
    version = publish(releaser, accession)
    for name, options, linked, allowed in (
        ("whole", {"whole": True}, True, True),
        ("local", {"sites": [local]}, True, True),
        ("missing-link", {"whole": True}, False, False),
        ("different-site", {"sites": [remote]}, True, False),
        ("expired-grant", {"whole": True, "ended": True}, True, False),
        ("same-site", {"sites": [local]}, False, False),
        ("none", {"grant": False}, False, False),
    ):
        account = portal_account(make_user, name, other, **options)
        if linked:
            PortalAccess.objects.filter(user=account).update(contact=named)
        client.force_login(account)
        assert bool(listed(client, q=accession.number)) is allowed
        assert (client.get(file(version)).status_code == 200) is allowed
        assert (client.get(detail(accession)).status_code == 200) is allowed
    assert AccessRecord.objects.filter(kind=AccessKind.FILE).count() == 2


@pytest.mark.parametrize(
    "change", ["site", "contact", "organization", "served", "expiry", "move", "unlink"]
)
def test_current_party_and_grant_rechecked_on_every_read(
    change,
    client,
    accession,
    reviewed_order,
    releaser,
    cs,
    other,
    named,
    local,
    reader,
    clinic,
):
    PortalAccess.objects.filter(user=reader).update(contact=named)
    grant(cs, accession, other, site_id=local.pk, contact_id=named.pk)
    version = publish(releaser, accession)
    client.force_login(reader)
    assert listed(client) and portal.home_figures(reader).new == 1
    if change == "served":
        named.sites.add(ClientSite.objects.create(client=other, name="Elsewhere"))
    elif change == "expiry":
        PortalAccess.objects.filter(user=reader).update(ends_at=timezone.now() - timedelta(days=1))
    elif change == "move":
        type(reader).objects.filter(pk=reader.pk).update(client=clinic)
        reader.refresh_from_db()
    elif change == "unlink":
        PortalAccess.objects.filter(user=reader).update(contact=None)
    else:
        party = {"site": local, "contact": named, "organization": other}[change]
        type(party).objects.filter(pk=party.pk).update(is_active=False)
    assert not listed(client, status="final")
    assert not portal.home_figures(reader).new
    assert client.get(detail(accession)).status_code == client.get(file(version)).status_code == 404
    assert not AccessRecord.objects.filter(kind=AccessKind.FILE).exists()


def test_no_site_requires_whole_access_and_manual_methods_never_open_the_portal(
    client,
    accession,
    reviewed_order,
    releaser,
    cs,
    other,
    reader,
    manual,
    local,
    make_user,
    sup,
):
    grant(cs, accession, other, "fax", site_id=local.pk, destination=FAX)
    version = publish(releaser, accession)
    assert not portal.portal_versions(reader).exists()
    assert not Notice.objects.filter(recipient=reader).exists()
    client.force_login(reader)
    assert client.get(file(version)).status_code == 404
    assert not listed(client) and not portal.home_figures(reader).new
    limited = portal_account(make_user, "limited", other, sites=[local])
    grant(cs, accession, other)
    amend(sup, accession, details={"client_reference": "Corrected reference"})
    amended = publish(releaser, accession)
    assert list(portal.portal_versions(reader)) == [amended]
    assert not portal.portal_versions(limited).exists()


def test_release_preview_stale_grants_party_changes_and_rollback(
    client,
    cs,
    accession,
    reviewed_order,
    releaser,
    other,
    local,
    reader,
):
    client.force_login(releaser)
    url = reverse("reports:release", args=[accession.pk])
    before = client.get(url).context["form"]["shown"].value()
    row = grant(cs, accession, other, site_id=local.pk)
    refused = client.post(url, {"shown": before})
    assert recipients.CHANGED in refused.content.decode() and not ReportVersion.objects.exists()
    assert local.name in refused.content.decode()
    shown = refused.context["form"]["shown"].value()
    ClientSite.objects.filter(pk=local.pk).update(name="Changed after the preview")
    assert recipients.CHANGED in client.post(url, {"shown": shown}).content.decode()
    ClientSite.objects.filter(pk=local.pk).update(is_active=False)
    page = client.get(url)
    assert not page.context["refusals"]
    assert "The site is inactive or belongs to another organization." in page.content.decode()
    ClientSite.objects.filter(pk=local.pk).update(is_active=True)
    with patch("reports.services.record_event", side_effect=RuntimeError("audit failed")):
        with pytest.raises(RuntimeError, match="audit failed"):
            publish(releaser, accession)
    assert not Notice.objects.exists() and not ReportVersion.objects.exists()
    assert not ReportDelivery.objects.exists()
    with patch("reports.recipients.record_event", side_effect=RuntimeError("audit failed")):
        with pytest.raises(RuntimeError):
            revoke(cs, accession, row)
    assert not RecipientRevocation.objects.exists()


def test_details_and_search_remain_frozen_through_unreleased_corrections_and_add_on(
    client,
    cs,
    sup,
    accession,
    reviewed_order,
    releaser,
    other,
    reader,
    specimen,
    titre,
    tech,
):
    grant(cs, accession, other)
    first = publish(releaser, accession)
    original = json.loads(first.content)
    assert original["submitter"]["site"] == ""
    subject = accession.subjects.get()
    amend(
        sup,
        accession,
        details={"client_reference": "Never shown yet"},
        animals={subject.pk: {"amended_name": "Not released yet"}},
    )
    client.force_login(reader)
    assert not listed(client, q="Never shown") and not listed(client, q="Not released")
    page = client.get(detail(accession))
    assert b"Never shown" not in page.content and b"Not released yet" not in page.content
    assert listed(client)[0].public_reference == original["accession"]["client_reference"]
    amended = publish(releaser, accession)
    assert listed(client, q="Never shown")[0].report_pk == amended.pk
    (added,) = record(cs, specimen, titre)
    assert listed(client, status="amended") and not listed(client, show="laboratory")
    assert portal.home_figures(reader).at_laboratory == 0
    finish(added, tech, releaser)
    last = publish(releaser, accession)
    assert (
        last.is_final and last.deliveries.get().recipient_id == first.deliveries.get().recipient_id
    )
    assert [v.pk for v in client.get(detail(accession)).context["versions"]] == [
        last.pk,
        amended.pk,
        first.pk,
    ]


def test_no_live_fallback_for_null_or_absent_fields_in_a_shared_copy(
    client,
    accession,
    reviewed_order,
    other,
    cs,
    releaser,
    reader,
    sup,
    rex,
):
    from reports.content import read_accession

    grant(cs, accession, other)
    reading = read_accession(accession.pk)
    # An older copy may lack a scalar or a subject. Exercise the public projection directly
    # without altering an immutable release or depending on a particular legacy migration.
    reading.content["accession"].update(client_reference=None, collected_on=None, received_at=None)
    reading.content["submitter"]["site"] = None
    reading.content["animals"] = []
    with (
        patch("reports.services.read_accession", return_value=reading),
        patch("reports.tests.delivery_examples.read_accession", return_value=reading),
        patch("reports.services.pdf.render", return_value=b"%PDF-1.4 synthetic earlier format"),
    ):
        publish(releaser, accession)
    amend(sup, accession, details={"client_reference": "Private later reference"})
    client.force_login(reader)
    assert not listed(client, q="Private later") and not listed(client, q=rex.name)
    assert not listed(client, q=rex.number)
    row = listed(client)[0]
    assert row.public_collected is row.public_received is row.public_reference is None
    assert row.public_site is None and row.listed_subjects == []


def test_pending_queue_distinct_versions_partial_dispatch_and_frozen_destinations(
    client,
    accession,
    reviewed_order,
    second,
    tech,
    cs,
    releaser,
    other,
    manual,
):
    fax = grant(cs, accession, other, "fax", destination=FAX)
    first = publish(releaser, accession)
    finish(second, tech, releaser)
    last = publish(releaser, accession)
    client.force_login(cs)

    def waiting(expected):
        dashboard = client.get(reverse("dashboard"))
        count = next(
            row
            for row in dashboard.context["figures"]
            if row["key"] == "reports.pending_deliveries"
        )
        assert count["count"] == len(expected) and count["oldest_at"] == (
            expected[0].released_at if expected else None
        )
        shown = client.get(count["url"])
        assert shown.status_code == 200 and shown.context["page_obj"].paginator.count == len(
            expected
        )
        versions = list(shown.context["page_obj"])
        assert [row.pk for row in versions] == [v.pk for v in expected]
        assert all({"pdf", "content", "release"} <= row.get_deferred_fields() for row in versions)
        return versions

    assert [v.pending for v in waiting([first, last])] == [2, 2]
    first_mail = first.deliveries.get(recipient=manual)
    for invalid in [first.released_at - timedelta(seconds=1), timezone.now() + timedelta(hours=1)]:
        with pytest.raises(ValidationError):
            dispatch(cs, first_mail, sent_at=invalid)
    when = timezone.now()
    sent = dispatch(cs, first_mail, sent_at=when)
    assert sent.sent_by == cs and sent.sent_at == when
    with pytest.raises(ValidationError, match="already"):
        dispatch(cs, first_mail)
    assert [v.pending for v in waiting([first, last])] == [1, 2]
    dispatch(cs, first.deliveries.get(recipient=fax))
    waiting([last])
    revoke(cs, accession, fax)
    assert waiting([last])[0].pending == 1
    with pytest.raises(ValidationError, match="revoked"):
        dispatch(cs, last.deliveries.get(recipient=fax))
    with patch("reports.recipients.record_event", side_effect=RuntimeError("audit failed")):
        with pytest.raises(RuntimeError):
            dispatch(cs, last.deliveries.get(recipient=manual))
    assert ReportDispatch.objects.count() == 2
    dispatch(cs, last.deliveries.get(recipient=manual))
    waiting([])
    # A copy sent before the revocation is still recorded.
    late_fax = last.deliveries.get(recipient=fax)
    assert dispatch(cs, late_fax, sent_at=last.released_at).delivery == late_fax
    Client.objects.filter(pk=other.pk).update(name="New directory name")
    screen = client.get(reverse("reports:recipients", args=[accession.pk]))
    assert screen.status_code == 200 and other.name in screen.content.decode()
    assert "17 Synthetic Street" in screen.content.decode()
    audit = json.dumps(
        list(
            AuditEvent.objects.filter(action__startswith="report").values(
                "after", "before", "reason"
            )
        )
    )
    for secret in (FAX, "17 Synthetic Street", other.name):
        assert secret not in audit
        assert secret not in first.content + first.release + " ".join(pdf_text(first.pdf))


def test_staff_forms_role_checks_and_signed_recipient_replacement(
    client,
    accession,
    reviewed_order,
    releaser,
    cs,
    tech,
    reader,
    other,
    local,
):
    add = reverse("reports:recipient-add", args=[accession.pk])
    record_url = reverse("reports:recipients", args=[accession.pk])
    client.force_login(cs)
    assert (
        b"Report recipients"
        in client.get(reverse("accessions:detail", args=[accession.pk])).content
    )
    token = client.get(add).context["form"]["shown"].value()
    payload = {"organization": other.pk, "site": local.pk, "method": "mail", "shown": token}
    invalid = client.post(add, payload)
    assert "destination" in invalid.context["form"].errors
    assert client.post(add, {**payload, "destination": MAIL}).url == record_url
    old = ReportRecipient.objects.get()
    replay = client.post(add, {**payload, "destination": MAIL})
    assert replay.status_code == 200 and recipients.STALE in replay.content.decode()
    version = publish(releaser, accession)
    copy = version.deliveries.get()
    change = reverse("reports:recipient-replace", args=[accession.pk, old.pk])
    revoke_url = reverse("reports:recipient-revoke", args=[accession.pk, old.pk])
    sent = reverse("reports:delivery-record", args=[copy.pk])
    for outsider in (reader, tech, releaser):
        client.force_login(outsider)
        for url in [add, record_url, change, revoke_url, sent, reverse("reports:deliveries")]:
            assert client.get(url).status_code == 403
            if url != record_url and url != reverse("reports:deliveries"):
                assert client.post(url, payload).status_code == 403
    client.force_login(cs)
    token = client.get(sent).context["form"]["shown"].value()
    assert "confirmed" in client.post(sent, {"shown": token}).context["form"].errors
    assert (
        client.post(sent, {"shown": token, "confirmed": "on", "sent_by": tech.pk}).status_code
        == 302
    )
    assert ReportDispatch.objects.get().sent_by == cs
    new_token = client.get(change).context["form"]["shown"].value()
    data = {**payload, "shown": new_token, "method": "fax", "destination": FAX}
    assert "reason" in client.post(change, data).context["form"].errors
    assert client.post(change, {**data, "reason": "Changed instructions."}).status_code == 302
    replacement = ReportRecipient.objects.get(replaces=old)
    assert replacement.method == "fax" and replacement.after_number == 1
    assert copy.recipient.destination == MAIL
    assert client.get(revoke_url).status_code == 404
    assert b"Changed instructions." in client.get(record_url).content


def test_inactive_foreign_duplicate_and_cancelled_recipient_requests_are_refused(
    accession,
    other,
    cs,
    site,
    vet,
    clinic,
    named,
    local,
    tech,
):
    named.sites.add(ClientSite.objects.create(name="Elsewhere", client=other))
    closed = Client.objects.create(name="Inactive", is_active=False)
    for organization, options in (
        (clinic, {}),
        (closed, {}),
        (other, {"contact_id": vet.pk}),
        (other, {"site_id": site.pk}),
        (other, {"site_id": local.pk, "contact_id": named.pk}),
        (other, {"destination": MAIL}),
        (other, {"method": "fax", "destination": "\u00a0"}),
        (other, {"method": "email"}),
        (other, {"shown": "forged"}),
    ):
        with pytest.raises(ValidationError):
            grant(cs, accession, organization, **options)
    with pytest.raises(PermissionDenied):
        grant(tech, accession, other)
    row = grant(cs, accession, other)
    with pytest.raises(ValidationError, match="already"):
        grant(cs, accession, other)
    with pytest.raises(ValidationError, match="reason"):
        revoke(cs, accession, row, reason=" ")
    cancel_accession(
        actor=cs, accession_id=accession.pk, expected_revision=accession.revision, reason="No work."
    )
    with pytest.raises(ValidationError, match="cancelled"):
        grant(cs, accession, other, "mail", destination=MAIL)


def test_database_rejects_mutated_history_and_backdated_delivery(
    accession,
    reviewed_order,
    releaser,
    cs,
    other,
    manual,
):
    first = publish(releaser, accession)
    copy = first.deliveries.get()
    sent = dispatch(cs, copy)
    stopped = revoke(cs, accession, manual)
    fresh = grant(cs, accession, other)
    with pytest.raises(IntegrityError, match="recipient of this version"), transaction.atomic():
        ReportDelivery.objects.create(
            version=first,
            recipient=fresh,
            organization_name=other.name,
        )
    for row in (manual, copy, sent, stopped):
        for sql in ["UPDATE {} SET id = id WHERE id = %s", "DELETE FROM {} WHERE id = %s"]:
            with pytest.raises(IntegrityError, match="history"), transaction.atomic():
                with connection.cursor() as cursor:
                    cursor.execute(sql.format(row._meta.db_table), [row.pk])


@pytest.mark.django_db(transaction=True)
def test_release_and_recipient_change_serialize_and_duplicate_dispatch_is_refused(
    cs,
    accession,
    reviewed_order,
    releaser,
    other,
    manual,
):
    token = current_claim(accession)
    route, result = race(
        partial(grant, cs, accession, other, "fax", destination=FAX),
        partial(publish, releaser, accession, token),
    )
    assert isinstance(result, ValidationError) and recipients.CHANGED in result.messages
    assert not ReportVersion.objects.exists()
    first = publish(releaser, accession)
    copy = first.deliveries.get(recipient=route)
    once, again = race(partial(dispatch, cs, copy), partial(dispatch, cs, copy))
    assert once.delivery_id == copy.pk and isinstance(again, ValidationError)
    assert ReportDispatch.objects.count() == 1


def test_release_cannot_commit_with_a_missing_copy(accession, reviewed_order, releaser, manual):
    with (
        patch("reports.recipients.freeze"),
        pytest.raises(IntegrityError, match="every recipient"),
        transaction.atomic(),
    ):
        publish(releaser, accession)
        with connection.cursor() as cursor:
            cursor.execute("SET CONSTRAINTS reports_all_deliveries IMMEDIATE")
    assert not ReportVersion.objects.exists()
    assert not Notice.objects.exists()
    assert not AuditEvent.objects.filter(action="reportversion.released").exists()


def test_an_unavailable_recipient_gets_no_copy_and_the_release_says_why(
    client, cs, accession, reviewed_order, releaser, other, local, reader
):
    shared = grant(cs, accession, other, site_id=local.pk, note="Requested by the owner")
    kept = grant(cs, accession, other, "mail", destination=MAIL)
    added = AuditEvent.objects.get(action="reportrecipient.added", object_id=str(shared.pk))
    assert shared.note == added.reason == "Requested by the owner"
    ClientSite.objects.filter(pk=local.pk).update(is_active=False)
    client.force_login(releaser)
    url = reverse("reports:release", args=[accession.pk])
    shown = client.get(url).context["form"]["shown"].value()
    response = client.post(url, {"shown": shown}, follow=True)
    version = ReportVersion.objects.get()
    assert [row.recipient for row in version.deliveries.all()] == [kept]
    notes = [str(m) for m in response.context["messages"]]
    assert any(
        "No copy for" in note and "The site is inactive" in note and local.name in note
        for note in notes
    )
    released = AuditEvent.objects.get(action="reportversion.released")
    assert released.after["skipped"] == [shared.pk] and released.after["deliveries"] == 1
    assert not portal.portal_versions(reader).exists()
    with pytest.raises(IntegrityError, match="available recipient"), transaction.atomic():
        ReportDelivery.objects.create(
            version=version, recipient=shared, organization_name=other.name, site_name=local.name
        )
