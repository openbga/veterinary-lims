"""Report-ready email through the existing outbox.

At release, read the two audiences in bulk. Group their routes by address and remember the
original ids and a keyed address digest, never the address itself. At each attempt at least one
of those same routes must still qualify at that address. An account's preference governs only
its own route, even when it and a contact share an address. The email is worded in the language
that account has chosen (core.language), read at the attempt; a contact's route is in English.
"""

import json
from collections import defaultdict

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import URLValidator, validate_email
from django.db import IntegrityError
from django.db.models import BigIntegerField, Q, Value
from django.urls import reverse
from django.utils import translation
from django.utils.crypto import constant_time_compare, salted_hmac
from django.utils.translation import gettext as _
from django.utils.translation import pgettext

from accessions.models import Accession
from accounts.acting import try_hold_access
from accounts.models import User
from accounts.single_sign_on_settings import secure_url
from clients.models import ClientContact, ClientSite, PortalAccess, Responsibility
from core import language
from core.seeding import demonstration
from jobs import outbox
from jobs.locks import AccessBusy, share_lock
from jobs.models import NoticeStatus

from .models import ReportNoticePreference, ReportNoticeRoute, ReportVersion
from .portal import portal_readers, recipient_readers
from .recipients import hold_delivery_parties

TOPIC = "reports.release"
READY = "report_ready"


class InvalidPortalURL(ValueError):
    """The configured portal address is unusable. Retry after configuration is corrected."""


def mail_enabled():
    return outbox.mail_enabled() and not demonstration()


def _accounts(version, accession, ids=None):
    """A null delivery is always the original submitter route, including legacy notices."""

    def enabled(accounts):
        if ids is not None:
            accounts = accounts.filter(pk__in=ids)
        return (
            accounts.exclude(report_notice_preference__enabled=False)
            .exclude(email="")
            .only("pk", "email")
            .order_by()
        )

    submitted = portal_readers(accession).annotate(
        delivery_id=Value(None, output_field=BigIntegerField())
    )
    return (
        enabled(submitted)
        .union(enabled(recipient_readers(version)), all=True)
        .order_by("pk", "delivery_id")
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
    for audience in (_accounts(version, accession), _contacts(accession)):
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
                    delivery_id=person.delivery_id if isinstance(person, User) else None,
                    contact=person if isinstance(person, ClientContact) else None,
                )
            )
    try:
        ReportNoticeRoute.objects.bulk_create(routes)
    except IntegrityError as exc:
        # A portal account can move after the audience query. The database refused the
        # original organization. Roll the whole release back for a fresh preview.
        diagnostic = getattr(exc.__cause__, "diag", None)
        if getattr(diagnostic, "constraint_name", None) != "reports_notice_delivery":
            raise
        raise ValidationError(
            "A recipient’s portal account changed. Check the release preview and try again."
        ) from None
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


def _address(notice, version, accession):
    accounts, contacts = {}, {}
    for route in ReportNoticeRoute.objects.filter(notice=notice, version_id=notice.object_id):
        if route.account_id:
            accounts[route.account_id, route.delivery_id] = route.address_digest
        else:
            contacts[route.contact_id] = route.address_digest
    account_ids = {pk for pk, _ in accounts}
    _hold_routes(account_ids, contacts)
    hold_delivery_parties({pk for _, pk in accounts if pk})
    for audience, original in (
        (_accounts(version, accession, account_ids), accounts),
        (_contacts(accession).filter(pk__in=contacts), contacts),
    ):
        if not original:
            continue
        for person in audience:
            route = (person.pk, person.delivery_id) if isinstance(person, User) else person.pk
            address = person.email.strip()
            if route in original and any(
                constant_time_compare(original[route], _digest(notice.object_id, address, key))
                for key in (settings.SECRET_KEY, *settings.SECRET_KEY_FALLBACKS)
            ):
                # One address can serve a submitter and an outside recipient. Keep the
                # original, more limited message even if only the submitter still qualifies.
                shared = any(delivery is not None for _, delivery in accounts)
                return address, shared, person if isinstance(person, User) else None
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
    route = _address(notice, version, accession)
    if not route:
        return None
    address, shared, account = route
    base = outbox.base_url()
    if "?" in base or not secure_url(base, loopback=settings.DEBUG):
        raise InvalidPortalURL
    try:
        URLValidator()(base)
    except ValidationError:
        raise InvalidPortalURL from None
    content = json.loads(version.content)
    names = {
        "laboratory": content["laboratory"]["name"],
        "number": content["accession"]["number"],
    }
    link = base + reverse("portal_reports:accession", kwargs={"pk": accession.pk})
    # In the language of the account the address was found through, which the portal page the
    # link opens is also in; a contact has no account and gets English.
    code = language.of_account(account)
    with translation.override(code):
        if version.amendment_id:
            subject = pgettext("email notice", "Report amended")
            lines = [_("%(laboratory)s has amended a report for accession %(number)s.") % names]
        else:
            subject = pgettext("email notice", "Report ready")
            lines = [_("%(laboratory)s has released a report for accession %(number)s.") % names]
        if not shared and (reference := content["accession"]["client_reference"]):
            lines.append(_("Your reference: %(reference)s") % {"reference": reference})
        lines.extend(["", _("Sign in to the client portal to read the report."), link])
    return outbox.Prepared(
        to=address,
        subject=subject,
        body="\n".join(lines) + "\n",
        event=READY,
        language=code,
    )
