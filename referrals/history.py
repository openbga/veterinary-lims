"""Order history includes each report, its confirmation and the revisions that used it. It is in the
reader's language, like a laboratory's own history; names, codes and reasons stay as recorded."""

from collections import defaultdict

from django.templatetags.tz import do_timezone
from django.utils.translation import gettext as _
from django.utils.translation import pgettext

from accessions.days import laboratory_zone
from attachments.models import Attachment
from catalog.revisions import revision_components
from core.models import AuditEvent
from runs.wording import isolated

from .models import Referral, ResultSource, ReviewSource


def _shown(value):
    if isinstance(value, bool):
        return _("Yes") if value else _("No")
    return _("No deadline") if value is None else str(value)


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
        "name": pgettext("referral laboratory", "Name"),
        "deadline_days": _("Calendar days after shipment"),
        "is_active": pgettext("referral laboratory", "Active"),
    }
    for event in events:
        before, after = event.before or {}, event.after or {}
        entries.append(
            {
                "title": _("Laboratory changed") if before else _("Laboratory added"),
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


def _numbered(title, row):
    return _("{event} · revision {number}").format(event=title, number=row.number)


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
        line = isolated(codes[component])
        used[source].append(_("{line} revision {number}").format(line=line, number=number))
    for source, key in (
        ReviewSource.objects.filter(source__order=order)
        .order_by("review_id")
        .values_list("source_id", "review__number")
    ):
        used[source].append(_("review {number}").format(number=key))
    entries = []
    zone = laboratory_zone()
    for row in rows:
        file = documents.get(str(row.pk))
        title = (
            _("Report received")
            if row.received_on
            else _("Shipment recorded")
            if row.shipped_on
            else _("Order referred")
        )
        if row.reason:
            title = _("Report replaced") if row.received_on else _("Referral corrected")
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
                "title": _numbered(title, row),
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
                    "title": _numbered(_("Report withdrawn"), row),
                    "action": "attachment.withdrawn",
                    "at": do_timezone(file.withdrawn_at, zone),
                    "actor": file.withdrawn_by,
                    "reason": file.withdrawal_reason,
                }
            )
    return entries
