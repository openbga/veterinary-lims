"""One row per report version for the dashboard and its list. One row per copy on the record."""

from django.db.models import Count, Exists, OuterRef, Prefetch, Q, Subquery

from accessions.models import Subject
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
    # A search by an animal joins the accession's subjects, so each copy is counted once.
    return (
        ReportVersion.objects.filter(deliveries__isnull=False)
        .only(
            "accession__number",
            "accession__submitter__name",
            "accession__owner__name",
            "accession__owner_name",
            "code",
            "kind",
            "amendment",
            "released_at",
        )
        .select_related("accession__submitter", "accession__owner")
        .prefetch_related(_first_subject())
        .annotate(
            copies=Count("deliveries", distinct=True),
            pending=Count("deliveries", filter=waiting, distinct=True),
            subjects=_subject_count(),
        )
    )


def _first_subject():
    """A report covers its whole accession: the row names the accession's first subject (as
    `accession.first_subjects`, a list of one) with what its name and signalment read, and
    counts the others (_subject_count)."""
    return Prefetch(
        "accession__subjects",
        queryset=Subject.objects.select_related("animal", "species", "breed", "pool").order_by(
            "sequence"
        )[:1],
        to_attr="first_subjects",
    )


def _subject_count():
    return Subquery(
        Subject.objects.filter(accession_id=OuterRef("accession_id"))
        .order_by()
        .values("accession_id")
        .annotate(total=Count("pk"))
        .values("total")
    )


def _refine(versions, cleaned):
    if cleaned.get("show") == "pending":
        return versions.filter(pending__gt=0)
    return versions


DELIVERIES = ListQuery(
    rows=_versions,
    form_class=DeliveryFilter,
    search_fields=(
        "code",
        # The submitting organization, and any subject of the accession: an animal's name (as
        # its record has it or as the accession corrected it) or number, a group's or pool's.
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
                    "at": change.revoked_at,
                    "actor": change.revoked_by,
                    "reason": change.reason,
                    "detail": "",
                }
            )
    return sorted(events, key=lambda event: event["at"])
