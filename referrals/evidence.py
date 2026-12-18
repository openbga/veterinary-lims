"""The outside report as used by result entry, review and release."""

from django.core.exceptions import ValidationError
from django.db.models import BooleanField, Exists, F, Func, OuterRef, Q, Value

from accessions.days import laboratory_date
from accounts.roles import ROLES, has_role
from attachments.models import Attachment
from results.models import Result, ResultRevision
from results.sources import Source

from .models import Referral, ResultSource, ReviewSource
from .selectors import current, with_withdrawals
from .services import RECHECK, REPLACE, WAITING

REFUSALS = (WAITING, REPLACE, RECHECK)


def readable(user):
    # The same whole-laboratory scope as the staff order page. No client audience.
    return Referral.objects.all() if has_role(user, *ROLES) else Referral.objects.none()


def read(order, *, locked):
    rows = Referral.objects.filter(order=order)
    files = Attachment.objects.filter(owner_type=Referral._meta.label_lower)
    if locked:
        rows = rows.select_for_update()
        files = files.select_for_update()
    row = rows.first()
    if not row:
        return None
    file = files.filter(owner_id=str(row.pk)).first() if row.received_on else None
    blocked = WAITING if not file else REPLACE if file.is_withdrawn else ""
    recheck = frozenset()
    if not blocked and order.status != "ordered":
        checked = ResultSource.objects.filter(
            source=row, revision__number=F("revision__result__revision")
        ).values("revision__result_id")
        recheck = frozenset(
            Result.objects.filter(order=order)
            .exclude(pk__in=checked)
            .values_list("component_id", flat=True)
        )
    return Source(
        "referrals/_source.html", row, file, blocked, recheck, RECHECK, performed_elsewhere=True
    )


def names(review_ids):
    return ReviewSource.objects.filter(review_id__in=review_ids).values_list(
        "review_id", "source__laboratory_name"
    )


def changed(original):
    """Use the database's comparison, including the file digest, for amendments."""
    return (
        ResultRevision.objects.filter(result_id=original.result_id, number=original.result.revision)
        .filter(
            Func(
                Value(original.pk),
                F("pk"),
                function="referrals_source_changed",
                output_field=BooleanField(),
            )
        )
        .exists()
    )


def check_receipt(proposed, locked):
    if (
        current()
        .filter(order__accession=locked, shipped_on__lt=laboratory_date(proposed.received_at))
        .exists()
    ):
        raise ValidationError({"received_at": "Receipt cannot follow a recorded shipping date."})


def waiting():
    return Exists(
        with_withdrawals().filter(
            Q(received_on__isnull=True) | Q(withdrawn=True), order_id=OuterRef("pk")
        )
    )


def needs_recheck():
    # Any current line linked to an earlier report still needs confirmation.
    return Exists(
        ResultSource.objects.filter(
            revision__result__order_id=OuterRef("pk"),
            revision__number=F("revision__result__revision"),
            source__order__referral_history__number__gt=F("source__number"),
        )
    )
