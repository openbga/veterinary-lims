"""One row per report version for the dashboard and its list. One row per copy on the record."""

from django.db.models import Count, Exists, OuterRef, Q

from clients.permissions import MANAGE_ROLES, require_client_manager
from core.lists import ListQuery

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
    return (
        ReportVersion.objects.filter(deliveries__isnull=False)
        .only("accession", "code", "kind", "amendment", "released_at")
        .annotate(copies=Count("deliveries"), pending=Count("deliveries", filter=waiting))
    )


def _refine(versions, cleaned):
    if cleaned.get("show") == "pending":
        return versions.filter(pending__gt=0)
    return versions


DELIVERIES = ListQuery(
    rows=_versions,
    form_class=DeliveryFilter,
    search_fields=("code",),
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
