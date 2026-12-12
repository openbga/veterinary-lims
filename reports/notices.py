"""Report-ready email through the existing outbox.

At release, read the two audiences in bulk. Group their routes by address and remember the
original ids and a keyed address digest, never the address itself. At each attempt at least one
of those same routes must still qualify at that address. An account's preference governs only
its own route, even when it and a contact share an address.
"""

import json
from collections import defaultdict

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import URLValidator, validate_email
from django.db.models import Q
from django.urls import reverse
from django.utils.crypto import constant_time_compare, salted_hmac

from accessions.models import Accession
from accounts.acting import try_hold_access
from accounts.models import User
from accounts.single_sign_on_settings import secure_url
from clients.models import ClientContact, ClientSite, PortalAccess, Responsibility
from core.seeding import demonstration
from jobs import outbox
from jobs.locks import AccessBusy, share_lock
from jobs.models import NoticeStatus

from .models import ReportNoticePreference, ReportNoticeRoute, ReportVersion
from .portal import portal_readers

TOPIC = "reports.release"
READY = "report_ready"


class InvalidPortalURL(ValueError):
    """The configured portal address is unusable. Retry after configuration is corrected."""


def mail_enabled():
    return outbox.mail_enabled() and not demonstration()


def _accounts(accession):
    return (
        portal_readers(accession)
        .exclude(report_notice_preference__enabled=False)
        .exclude(email="")
        .only("pk", "email")
        .order_by("pk")
    )


def _contacts(accession):
    serves = Q(sites__isnull=True)
    if accession.submitter_site_id:
        serves |= Q(
            sites__pk=accession.submitter_site_id,
            sites__client_id=accession.submitter_id,
            sites__is_active=True,
        )
    return (
        ClientContact.objects.filter(
            serves,
            client_id=accession.submitter_id,
            is_active=True,
            responsibilities__contains=[Responsibility.RESULTS],
        )
        .exclude(email="")
        .only("pk", "email")
        .order_by("pk")
    )


def _digest(version_id, address, secret=None):
    return salted_hmac(
        "reports.notice.address",
        f"{version_id}|{address.strip().casefold()}",
        secret=secret,
        algorithm="sha256",
    ).hexdigest()


def record(version, *, has_demonstration_specimen):
    """Called once from release_report, with the accession locked, before commit."""
    accession = version.accession
    groups = defaultdict(list)
    for audience in (_accounts(accession), _contacts(accession)):
        for person in audience:
            address = person.email.strip()
            try:
                validate_email(address)
            except ValidationError:
                continue  # a missing or malformed address is never a reason to refuse release
            groups[address.casefold()].append(person)
    if not groups:
        return 0
    # Accounts were added first. A contact-only group has no recipient account.
    notices = outbox.record_many(
        recipients=[group[0] if isinstance(group[0], User) else None for group in groups.values()],
        topic=TOPIC,
        object_id=version.pk,
        reference=accession.number,
        events=[READY],
        suppress=has_demonstration_specimen or not mail_enabled(),
    )
    routes = []
    for notice, (address, group) in zip(notices, groups.items(), strict=True):
        digest = _digest(version.pk, address)
        for person in group:
            routes.append(
                ReportNoticeRoute(
                    notice=notice,
                    version=version,
                    address_digest=digest,
                    account=person if isinstance(person, User) else None,
                    contact=person if isinstance(person, ClientContact) else None,
                )
            )
    ReportNoticeRoute.objects.bulk_create(routes)
    outbox.send_after_commit(n.pk for n in notices if n.status == NoticeStatus.WAITING)
    return len(notices)


def _hold_routes(accounts, contacts):
    """Hold the rows the eligibility queries read until the attempt commits. Writers of
    portal grants also close the account's gate. A first preference locks the account, and
    every change to a contact's sites locks that contact (clients.services.update_contact)."""
    if accounts:
        if not try_hold_access(accounts):
            raise AccessBusy
        share_lock(User, accounts, nowait=True)
        share_lock(ReportNoticePreference, accounts, nowait=True)
        grants = PortalAccess.objects.filter(user_id__in=accounts).values_list("pk", flat=True)
        held = share_lock(PortalAccess, grants, nowait=True)
        links = PortalAccess.sites.through
        share_lock(
            links,
            links.objects.filter(portalaccess_id__in=held).values_list("pk", flat=True),
            nowait=True,
        )
    if contacts:
        share_lock(ClientContact, contacts, nowait=True)
        links = ClientContact.sites.through
        share_lock(
            links,
            links.objects.filter(clientcontact_id__in=contacts).values_list("pk", flat=True),
            nowait=True,
        )


def _address(notice, accession):
    accounts, contacts = {}, {}
    for route in ReportNoticeRoute.objects.filter(notice=notice, version_id=notice.object_id):
        if route.account_id:
            accounts[route.account_id] = route.address_digest
        else:
            contacts[route.contact_id] = route.address_digest
    _hold_routes(accounts, contacts)
    for audience, original in ((_accounts(accession), accounts), (_contacts(accession), contacts)):
        for person in audience.filter(pk__in=original):
            address = person.email.strip()
            if any(
                constant_time_compare(original[person.pk], _digest(notice.object_id, address, key))
                for key in (settings.SECRET_KEY, *settings.SECRET_KEY_FALLBACKS)
            ):
                return address
    return None


def prepare(notice):
    """Check this release's original routes again under lock and word a single plain email."""
    if notice.events != [READY] or demonstration():
        return None
    version = ReportVersion.objects.filter(pk=notice.object_id).first()
    if version is None or not share_lock(Accession, [version.accession_id], nowait=True):
        return None
    # A manual release after seeding a nonempty lab may have no public demo marker.
    # An added specimen takes the same accession lock, so this holds through the send.
    accession = (
        Accession.objects.filter(pk=version.accession_id)
        .exclude(specimens__is_demonstration=True)
        .only("number", "submitter", "submitter_site")
        .first()
    )
    if accession is None or notice.reference != accession.number:
        return None
    share_lock(ClientSite, [accession.submitter_site_id], nowait=True)
    address = _address(notice, accession)
    if not address:
        return None
    base = outbox.base_url()
    if "?" in base or not secure_url(base, loopback=settings.DEBUG):
        raise InvalidPortalURL
    try:
        URLValidator()(base)
    except ValidationError:
        raise InvalidPortalURL from None
    content = json.loads(version.content)
    laboratory = content["laboratory"]["name"]
    details = content["accession"]
    action = "amended" if version.amendment_id else "released"
    lines = [f"{laboratory} has {action} a report for accession {details['number']}."]
    if reference := details["client_reference"]:
        lines.append(f"Your reference: {reference}")
    link = base + reverse("portal_reports:accession", kwargs={"pk": accession.pk})
    lines.extend(["", "Sign in to the client portal to read the report.", link])
    return outbox.Prepared(
        to=address,
        subject="Report amended" if version.amendment_id else "Report ready",
        body="\n".join(lines) + "\n",
        event=READY,
    )
