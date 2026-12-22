"""Order history includes each report, its confirmation and the revisions that used it."""

from collections import defaultdict

from django.templatetags.tz import do_timezone

from accessions.days import laboratory_zone
from attachments.models import Attachment
from catalog.revisions import revision_components
from core.models import AuditEvent

from .models import Referral, ResultSource, ReviewSource


def _shown(value):
    if isinstance(value, bool):
        return "Yes" if value else "No"
    return "No deadline" if value is None else str(value)


def laboratory_history(laboratory):
    entries = []
    events = (
        AuditEvent.objects.filter(
            object_type=laboratory._meta.label_lower, object_id=str(laboratory.pk)
        )
        .select_related("actor")
        .order_by("occurred_at", "pk")
    )
    labels = {
        "name": "Name",
        "deadline_days": "Calendar days after shipment",
        "is_active": "Active",
    }
    for event in events:
        before, after = event.before or {}, event.after or {}
        entries.append(
            {
                "title": "Laboratory changed" if before else "Laboratory added",
                "action": event.action,
                "at": do_timezone(event.occurred_at, laboratory_zone()),
                "actor": event.actor,
                "reason": event.reason,
                "changes": [
                    (label, _shown(before.get(key)), _shown(after.get(key)))
                    for key, label in labels.items()
                    if before and before.get(key) != after.get(key)
                ],
            }
        )
    return entries


def referral_history(order, *, supervisor):
    rows = list(
        Referral.objects.filter(order=order)
        .select_related("recorded_by", "laboratory")
        .order_by("number")
    )
    documents = {
        file.owner_id: file
        for file in Attachment.objects.filter(
            owner_type=Referral._meta.label_lower, owner_id__in=[str(row.pk) for row in rows]
        ).select_related("withdrawn_by")
    }
    used = defaultdict(list)
    codes = {line.component_id: line.code for line in revision_components(order.test_revision)}
    for source, component, number in (
        ResultSource.objects.filter(source__order=order)
        .order_by("revision_id")
        .values_list("source_id", "revision__result__component_id", "revision__number")
    ):
        used[source].append(f"{codes[component]} revision {number}")
    for source, key in (
        ReviewSource.objects.filter(source__order=order)
        .order_by("review_id")
        .values_list("source_id", "review__number")
    ):
        used[source].append(f"review {key}")
    entries = []
    zone = laboratory_zone()
    for row in rows:
        file = documents.get(str(row.pk))
        title = (
            "Report received"
            if row.received_on
            else "Shipment recorded"
            if row.shipped_on
            else "Order referred"
        )
        if row.reason:
            title = "Report replaced" if row.received_on else "Referral corrected"
        # The audit action the same revision records (referrals.services), for its kind.
        action = (
            "referral.received"
            if row.received_on
            else "referral.shipped"
            if row.shipped_on
            else "referral.assigned"
        )
        entries.append(
            {
                "title": f"{title} · revision {row.number}",
                "action": action,
                "correction": bool(row.reason),  # Referral corrected, Report replaced
                "at": do_timezone(row.recorded_at, zone),
                "actor": row.recorded_by,
                "reason": row.reason,
                "row": row,
                "used": used[row.pk],
                "document": file if file and (supervisor or not file.is_withdrawn) else None,
            }
        )
        if file and file.is_withdrawn:
            entries.append(
                {
                    "title": f"Report withdrawn · revision {row.number}",
                    "action": "attachment.withdrawn",
                    "at": do_timezone(file.withdrawn_at, zone),
                    "actor": file.withdrawn_by,
                    "reason": file.withdrawal_reason,
                }
            )
    return entries
