"""The send-out list and both dashboard figures read the same current referral."""

from datetime import timedelta

from django.conf import settings
from django.db.models import (
    CharField,
    DateField,
    DateTimeField,
    Exists,
    ExpressionWrapper,
    F,
    Func,
    OuterRef,
    Q,
    Value,
)
from django.db.models.fields.json import KeyTextTransform, KeyTransform
from django.db.models.functions import Cast

from accessions.days import laboratory_today
from accessions.models import Status
from accessions.order_models import OrderStatus
from accounts.roles import require_staff
from attachments.models import Attachment
from core.lists import ListQuery

from .forms import SendOutFilter
from .models import Referral


def current():
    newer = Referral.objects.filter(order_id=OuterRef("order_id"), number__gt=OuterRef("number"))
    return Referral.objects.filter(~Exists(newer))


def with_withdrawals():
    withdrawn = Attachment.objects.filter(
        owner_type=Referral._meta.label_lower,
        owner_id=Cast(OuterRef("pk"), output_field=CharField()),
        withdrawn_at__isnull=False,
    )
    return current().annotate(withdrawn=Exists(withdrawn))


def send_outs(user):
    require_staff(user)
    test = KeyTransform("test", "order__test_revision__content")
    return (
        with_withdrawals()
        # The accession's submitter and owner, and the specimen's subject with what its name and
        # signalment read (animal, copied species and breed, pool), come with each row.
        .select_related(
            "laboratory",
            "order__accession__submitter",
            "order__accession__owner",
            "order__specimen__subject__animal",
            "order__specimen__subject__species",
            "order__specimen__subject__breed",
            "order__specimen__subject__pool",
            "order__test_revision",
        )
        .annotate(
            test_code=KeyTextTransform("code", test),
            test_name=KeyTextTransform("name", test),
        )
        .annotate(
            due_day=ExpressionWrapper(
                F("shipped_on") + F("laboratory__deadline_days"), output_field=DateField()
            ),
        )
        # PostgreSQL date + interval gives a local timestamp without a zone.
        # Resolve the first overdue midnight in the laboratory's zone, including DST.
        .annotate(
            overdue_since=Func(
                Value(settings.TIME_ZONE),
                F("due_day") + timedelta(days=1),
                function="timezone",
                output_field=DateTimeField(),
            )
        )
    )


def filter_state(rows, cleaned):
    cancelled = Q(order__status=OrderStatus.CANCELLED) | Q(
        order__accession__status=Status.CANCELLED
    )
    state = cleaned.get("state")
    if state == "cancelled":
        return rows.filter(cancelled)
    rows = rows.exclude(cancelled)
    if state == "unshipped":
        return rows.filter(shipped_on__isnull=True)
    if state in ("waiting", "overdue"):
        waiting = rows.filter(
            Q(received_on__isnull=True) | Q(withdrawn=True), shipped_on__isnull=False
        )
        return waiting.filter(due_day__lt=laboratory_today()) if state == "overdue" else waiting
    if state == "received":
        return rows.filter(received_on__isnull=False, withdrawn=False)
    return rows


SEND_OUTS = ListQuery(
    rows=send_outs,
    form_class=SendOutFilter,
    search_fields=(
        "order__accession__number",
        "order__specimen__code",
        "laboratory_name",
        "laboratory__code",
        "tracking_number",
        "outside_accession",
        "test_code",
        "test_name",
        # The submitting organization, and the specimen's own subject: an animal's name (as its
        # record has it or as the accession corrected it) or number, a group's or pool's.
        "order__accession__submitter__name",
        "order__specimen__subject__animal__name",
        "order__specimen__subject__amended_name",
        "order__specimen__subject__animal__number",
        "order__specimen__subject__group_snapshot__name",
        "order__specimen__subject__group_snapshot__number",
        "order__specimen__subject__pool__reference",
    ),
    filter_fields={"laboratory": "laboratory"},
    refine=filter_state,
)
