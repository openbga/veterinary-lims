"""One row per report version for the dashboard and its list. One row per copy on the record."""

import json

from django.db.models import Count, Exists, OuterRef, Q

from accessions.wording import worded_copy
from clients.permissions import MANAGE_ROLES, require_client_manager
from core.lists import ListQuery

from . import display
from .delivery_forms import DeliveryFilter
from .models import DeliveryMethod, ReportDelivery, ReportRecipient, ReportVersion
from .recipients import available_routes


def _versions(user):
    require_client_manager(user)
    waiting = Q(
        deliveries__recipient__method__in=[DeliveryMethod.MAIL, DeliveryMethod.FAX],
        deliveries__recipient__revocation=None,
        deliveries__dispatch=None,
    )
    # A search by an animal joins the accession's subjects, so each copy is counted once.
    return (
        ReportVersion.objects.filter(deliveries__isnull=False)
        .only("accession", "code", "kind", "amendment", "released_at")
        .annotate(
            copies=Count("deliveries", distinct=True),
            pending=Count("deliveries", filter=waiting, distinct=True),
        )
    )


def as_released(rows):
    """Each version of one page (`rows`) with whom it is about as it was released, from its
    frozen copy: `released` = {"submitter", "owner", "subject", "kind", "more"}, the copy's
    submitting organization and owner (when it names one), its first subject's row and kind
    ("animal", "group" or "pool") and how many other subjects it reports on
    (reports.display.subjects: a pool's members are the pool, as the report's own header counts
    them), the subject with its signalment in the person's language (accessions.wording
    .worded_copy); and `kind_name`, the version's kind in that language. The copies are read in one
    query for the page; the rows themselves leave them unread."""
    copies = dict(
        ReportVersion.objects.filter(pk__in=[row.pk for row in rows]).values_list("pk", "content")
    )
    for row in rows:
        content = json.loads(copies[row.pk])
        found = display.subjects(content)
        kind, subject = found[0] if found else ("", None)
        row.released = {
            "submitter": (content.get("submitter") or {}).get("organization", ""),
            "owner": content.get("owner", ""),
            "kind": kind,
            "subject": worded_copy(subject) if subject else None,
            "more": max(len(found) - 1, 0),
        }
        row.kind_name = display.KIND_NAMES[row.kind, bool(row.amendment_id)]
    return rows


def _refine(versions, cleaned):
    if cleaned.get("show") == "pending":
        return versions.filter(pending__gt=0)
    return versions


DELIVERIES = ListQuery(
    rows=_versions,
    form_class=DeliveryFilter,
    search_fields=(
        "code",
        # The submitting organization, and any subject of the accession, as the accession reads
        # now: an animal's name (as its record has it or as the accession corrected it) or
        # number, a group's or pool's. The row shows them as the version was released
        # (as_released); a name changed since then may no longer find it.
        "accession__submitter__name",
        "accession__subjects__animal__name",
        "accession__subjects__amended_name",
        "accession__subjects__animal__number",
        "accession__subjects__group_snapshot__name",
        "accession__subjects__group_snapshot__number",
        "accession__subjects__pool__reference",
    ),
    roles=MANAGE_ROLES,
    refine=_refine,
)


def copies():
    return (
        ReportDelivery.objects.select_related(
            "version",
            "recipient__revocation",
            "dispatch__sent_by",
        )
        .defer("version__pdf", "version__content", "version__release")
        # A revoked route stays available for recording a copy sent before the revocation.
        .annotate(available=Exists(available_routes().filter(pk=OuterRef("recipient_id"))))
        .order_by("-version__number", "pk")
    )


def history(accession):
    """A replacement has two linked entries, the revocation and the new direction."""
    events = []
    for row in (
        ReportRecipient.objects.filter(accession=accession)
        .select_related("organization", "site", "contact", "added_by", "revocation__revoked_by")
        .order_by("pk")
    ):
        label = f"{row.label} · {row.get_method_display()}"
        action = "Replacement added" if row.replaces_id else "Recipient added"
        events.append(
            {
                "title": f"{action} · {label}",
                "action": "reportrecipient.added",
                "at": row.added_at,
                "actor": row.added_by,
                "detail": row.destination,
                "reason": row.note,
            }
        )
        if hasattr(row, "revocation"):
            change = row.revocation
            events.append(
                {
                    "title": f"Recipient revoked · {label}",
                    "action": "reportrecipient.revoked",
                    "at": change.revoked_at,
                    "actor": change.revoked_by,
                    "reason": change.reason,
                    "detail": "",
                }
            )
    return sorted(events, key=lambda event: event["at"])
