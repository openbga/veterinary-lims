"""Additional recipients belong to one accession. Every grant starts with the next version.

Writers hold the actor, the relevant organizations, sites and contacts (as in accession
corrections), then the accession. The party set comes from an unlocked read and must still
match at that point. Never go back up the lock order. The accession serializes releases,
recipient changes and recordings of dispatch.
"""

import json
from contextlib import contextmanager
from typing import NamedTuple

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connection, transaction
from django.db.models import Exists, F, OuterRef, Q
from django.utils import timezone
from django.utils.crypto import constant_time_compare, salted_hmac

from accessions.models import Accession
from accounts.acting import holding
from accounts.models import User
from clients.models import Client, ClientContact, ClientSite
from clients.permissions import require_client_manager
from core.audit import record_event
from core.preferences import WRITABLE_ISOLATION
from jobs.locks import share_lock

from .models import (
    DeliveryMethod,
    RecipientRevocation,
    ReportDelivery,
    ReportDispatch,
    ReportRecipient,
    ReportVersion,
)

CHANGED = "Report recipients changed. Check the recipients on the new preview before release."
STALE = "The accession or its recipients changed. Reload and check them before saving."
CANCELLED = "You cannot change report recipients on a cancelled accession."
INACTIVE = "The organization, site or contact is no longer available for delivery."
ALREADY_RECORDED = "This delivery has already been recorded."
STOPPED = "This recipient was revoked at {at}. Record only a copy sent before then."


def available_routes():
    """Recipients whose organization, site and contact can still take a copy, revoked or not."""
    sites = ClientContact.sites.through.objects.filter(clientcontact_id=OuterRef("contact_id"))
    return ReportRecipient.objects.filter(
        Q(site=None) | Q(site__is_active=True, site__client=F("organization")),
        Q(contact=None) | Q(contact__is_active=True, contact__client=F("organization")),
        Q(site=None) | ~Exists(sites) | Exists(sites.filter(clientsite_id=OuterRef("site_id"))),
        organization__is_active=True,
    )


def eligible_recipients():
    """The same live check for the preview, portal, notices and manual dispatch."""
    return available_routes().filter(revocation=None)


def skipped_because(row):
    """Why a current recipient gets no copy of the next release."""
    if not row.organization.is_active:
        return "The organization is inactive."
    if row.site and (not row.site.is_active or row.site.client_id != row.organization_id):
        return "The site is inactive or belongs to another organization."
    if row.contact and (not row.contact.is_active or row.contact.client_id != row.organization_id):
        return "The contact is inactive or belongs to another organization."
    return "The contact no longer serves the site."


def _current(accession_id):
    return ReportRecipient.objects.filter(accession_id=accession_id, revocation=None).order_by("pk")


def _hold(rows, *, nowait=False):
    # Immutable routes point to mutable client records. Contact changes hold the contact,
    # including while setting its served sites in clients.services.update_contact.
    share_lock(Client, [row.organization_id for row in rows], nowait=nowait)
    share_lock(ClientSite, [row.site_id for row in rows], nowait=nowait)
    contacts = share_lock(ClientContact, [row.contact_id for row in rows], nowait=nowait)
    if contacts:
        links = ClientContact.sites.through
        share_lock(
            links,
            links.objects.filter(clientcontact_id__in=contacts).values_list("pk", flat=True),
            nowait=nowait,
        )


def hold_parties(accession_id, *, additional=None):
    rows = list(_current(accession_id).only("organization", "site", "contact"))
    _hold([*rows, additional] if additional else rows)
    return [row.pk for row in rows]


def hold_delivery_parties(delivery_ids):
    """At a notice attempt the accession is held. Never wait while holding the outbox row."""
    if delivery_ids:
        _hold(
            list(ReportRecipient.objects.filter(deliveries__pk__in=delivery_ids)),
            nowait=True,
        )


def _token(purpose, data):
    return salted_hmac(
        f"reports.{purpose}", json.dumps(data, separators=(",", ":")), algorithm="sha256"
    ).hexdigest()


class Preview(NamedTuple):
    rows: list  # every current recipient; an unavailable one carries skipped_because
    ids: list
    digest: str

    @property
    def copies(self):
        """The recipients that receive this release."""
        return [row for row in self.rows if row.available]

    @property
    def skipped(self):
        return [row for row in self.rows if not row.available]


def preview(accession_id):
    """Bind the immutable route ids and exactly the live names and eligibility shown.

    This separate claim is never a change to a report or grounds to release one.
    """
    rows = list(
        _current(accession_id)
        .select_related("organization", "contact", "site")
        .annotate(available=Exists(eligible_recipients().filter(pk=OuterRef("pk"))))
    )
    state = [
        [
            row.pk,
            row.method,
            row.available,
            row.label,
            *[
                (party.name, party.revision) if party else None
                for party in (row.organization, row.site, row.contact)
            ],
        ]
        for row in rows
    ]
    for row in rows:
        row.skipped_because = "" if row.available else skipped_because(row)
    return Preview(
        rows, [row.pk for row in rows], _token("release.recipients", state) if state else ""
    )


def freeze(version, delivery):
    """Called only by release_report, before recording notices in its transaction."""
    ReportDelivery.objects.bulk_create(
        ReportDelivery(
            version=version,
            recipient=row,
            organization_name=row.organization.name,
            site_name=row.site.name if row.site else "",
            contact_name=row.contact.name if row.contact else "",
        )
        for row in delivery.copies
    )


def _latest(accession):
    return (
        ReportVersion.objects.filter(accession=accession)
        .order_by("-number")
        .values_list("number", flat=True)
        .first()
        or 0
    )


def edit_token(actor, accession, operation, target_id=None):
    """A change can stop existing deliveries. Include even a release since the page opened."""
    return _token(
        "recipient.change",
        [
            actor.pk,
            accession.pk,
            accession.revision,
            _latest(accession),
            operation,
            target_id,
            # An addition followed by a revocation can leave the active list unchanged.
            ReportRecipient.objects.filter(accession=accession).count(),
            preview(accession.pk).digest,
        ],
    )


def matches(shown, expected):
    return isinstance(shown, str) and constant_time_compare(shown, expected)


def _check(shown, expected):
    if not matches(shown, expected):
        raise ValidationError(STALE)


def _key(value, optional=False):
    if optional and value is None:
        return None
    if type(value) is not int or not 0 < value < 2**63:
        raise ValidationError("Choose a record from the list.")
    return value


def _text(name, text):
    if not isinstance(text, str) or "\x00" in text or len(text.strip()) > 500:
        raise ValidationError({name: "Use at most 500 characters."})
    return text.strip()


@contextmanager
def _manager(actor):
    if not isinstance(actor, User):
        raise PermissionDenied
    require_client_manager(actor)
    with holding(actor) as current:
        if current is None:
            raise PermissionDenied
        require_client_manager(current)
        with connection.cursor() as cursor:
            cursor.execute("SELECT current_setting('transaction_isolation')")
            if cursor.fetchone()[0] not in WRITABLE_ISOLATION:
                raise ValidationError("Record recipient changes and delivery at READ COMMITTED.")
        yield current


def _accession(accession_id):
    locked = Accession.objects.select_for_update().filter(pk=accession_id).first()
    if locked is None:
        raise ValidationError(STALE)
    if locked.is_cancelled:
        raise ValidationError(CANCELLED)
    return locked


def _edit(actor, accession_id, operation, target_id, shown, additional=None):
    held = hold_parties(_key(accession_id), additional=additional)
    accession = _accession(accession_id)
    if held != list(_current(accession_id).values_list("pk", flat=True)):
        raise ValidationError(STALE)
    if target_id is not None and _key(target_id) not in held:
        raise ValidationError(STALE)
    _check(shown, edit_token(actor, accession, operation, target_id))
    return accession


def _validate(row, accession):
    if row.organization_id == accession.submitter_id:
        raise ValidationError({"organization": "Choose an organization other than the submitter."})
    if not Client.objects.filter(pk=row.organization_id, is_active=True).exists():
        raise ValidationError({"organization": "Choose an active organization."})
    if (
        row.site_id
        and not ClientSite.objects.filter(
            pk=row.site_id, is_active=True, client_id=row.organization_id
        ).exists()
    ):
        raise ValidationError({"site": "Choose an active site of this organization."})
    if row.contact_id:
        contact = ClientContact.objects.filter(
            pk=row.contact_id, is_active=True, client_id=row.organization_id
        ).first()
        if not contact:
            raise ValidationError({"contact": "Choose an active contact of this organization."})
        if (
            row.site_id
            and contact.sites.exists()
            and not contact.sites.filter(pk=row.site_id).exists()
        ):
            raise ValidationError({"contact": "Choose a contact who serves this site."})
    if row.method not in DeliveryMethod.values:
        raise ValidationError({"method": "Choose Portal, Mail or Fax."})
    if row.method == DeliveryMethod.PORTAL:
        if row.destination:
            raise ValidationError({"destination": "Leave the destination blank for Portal."})
    elif not row.destination:
        raise ValidationError({"destination": "Enter the mailing address or fax number."})
    same = (
        _current(accession.pk)
        .filter(
            organization_id=row.organization_id,
            site_id=row.site_id,
            contact_id=row.contact_id,
            method=row.method,
        )
        .first()
    )
    if same:
        if same.pk != row.replaces_id:
            raise ValidationError("This recipient already has that delivery method.")
        if same.destination == row.destination:
            raise ValidationError("Change the recipient, delivery method or destination.")


def _stop(actor, target_id, number, reason):
    reason = _text("reason", reason)
    if not reason:
        raise ValidationError({"reason": "Give a reason for this change."})
    change = RecipientRevocation.objects.create(
        recipient_id=target_id,
        through_number=number,
        revoked_by=actor,
        reason=reason,
    )
    record_event(
        actor=actor,
        action="reportrecipient.revoked",
        obj=change,
        after={"recipient": target_id, "through_number": number},
        reason=reason,
    )
    return change


@transaction.atomic
def add_recipient(
    *,
    actor,
    accession_id,
    shown,
    organization_id,
    method,
    contact_id=None,
    site_id=None,
    destination="",
    replaces_id=None,
    reason="",
    note="",
):
    """Add or replace a direction. Never give a new recipient an earlier version. The optional
    note says, for example, who asked for it."""
    with _manager(actor) as current:
        row = ReportRecipient(
            organization_id=_key(organization_id),
            site_id=_key(site_id, True),
            contact_id=_key(contact_id, True),
            method=method,
            destination=_text("destination", destination),
            note=_text("note", note),
            added_by=current,
            replaces_id=_key(replaces_id, True),
        )
        operation = "replace" if replaces_id else "add"
        accession = _edit(current, accession_id, operation, replaces_id, shown, row)
        _validate(row, accession)
        row.accession = accession
        row.after_number = _latest(accession)
        if replaces_id:
            _stop(current, replaces_id, row.after_number, reason)
        row.added_at = timezone.now()
        row.save(force_insert=True)
        record_event(
            actor=current,
            action="reportrecipient.added",
            obj=row,
            after={
                "accession": accession.pk,
                "organization": row.organization_id,
                "contact": row.contact_id,
                "site": row.site_id,
                "method": row.method,
                "after_number": row.after_number,
                "replaces": row.replaces_id,
            },
            reason=row.note,
        )
        return row


@transaction.atomic
def revoke_recipient(*, actor, accession_id, recipient_id, shown, reason):
    with _manager(actor) as current:
        accession = _edit(current, accession_id, "revoke", _key(recipient_id), shown)
        return _stop(current, recipient_id, _latest(accession), reason)


def stopped(revocation):
    at = timezone.localtime(revocation.revoked_at)
    return STOPPED.format(at=f"{at:%Y-%m-%d %H:%M} {at.tzname()}")


def dispatch_token(actor, delivery):
    return _token(
        "delivery.record",
        [actor.pk, delivery.pk, delivery.recipient_id, delivery.version_id],
    )


@transaction.atomic
def record_dispatch(*, actor, delivery_id, shown, sent_at=None):
    """The signed-in sender records the time of the actual mailing or fax."""
    with _manager(actor) as current:
        delivery = (
            ReportDelivery.objects.select_related("recipient", "version")
            .defer("version__content", "version__release", "version__pdf")
            .filter(pk=_key(delivery_id))
            .first()
        )
        if not delivery or delivery.recipient.method == DeliveryMethod.PORTAL:
            raise ValidationError("Choose a mail or fax delivery.")
        _check(shown, dispatch_token(current, delivery))
        _hold([delivery.recipient])
        _accession(delivery.version.accession_id)
        if ReportDispatch.objects.filter(delivery=delivery).exists():
            raise ValidationError(ALREADY_RECORDED)
        if not available_routes().filter(pk=delivery.recipient_id).exists():
            raise ValidationError(INACTIVE)
        revocation = RecipientRevocation.objects.filter(recipient=delivery.recipient).first()
        now = timezone.now()
        if sent_at is None:
            sent_at = now
        if (
            not isinstance(sent_at, timezone.datetime)
            or timezone.is_naive(sent_at)
            or not delivery.version.released_at <= sent_at <= now
        ):
            raise ValidationError({"sent_at": "Enter a time from the release through now."})
        if revocation and sent_at >= revocation.revoked_at:
            # A copy sent before the revocation is still a fact to record.
            raise ValidationError({"sent_at": stopped(revocation)})
        sent = ReportDispatch.objects.create(
            delivery=delivery,
            sent_by=current,
            sent_at=sent_at,
            recorded_at=now,
        )
        record_event(
            actor=current,
            action="reportdelivery.sent",
            obj=sent,
            after={
                "delivery": delivery.pk,
                "version": delivery.version_id,
                "recipient": delivery.recipient_id,
                "method": delivery.recipient.method,
                "sent_at": sent_at.isoformat(),
            },
        )
        return sent
