"""Close a month once, or append a supervisor's reasoned recount.

Hold the actor first, then a transaction advisory lock for that month (even for a
first count without a row). Read membership in one statement under the lock.
"""

from datetime import date

from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import OperationalError, connection, transaction
from django.utils import timezone

from accessions.days import laboratory_date
from accounts.acting import hold_actor, try_hold_access
from accounts.models import User
from accounts.roles import require_role
from core.audit import record_event
from core.blank_text import is_blank
from core.preferences import WRITABLE_ISOLATION
from jobs.actor import system_account
from jobs.locks import is_lock_unavailable, share_lock

from .counting import capture
from .models import Member, MonthlyRevision
from .months import following, window

MONTH_LOCK = 19564
STALE = "Someone counted this month again. Check the latest figures before trying again."


def _lock(first, *, wait):
    with connection.cursor() as cursor:
        cursor.execute("SHOW transaction_isolation")
        if cursor.fetchone()[0] not in WRITABLE_ISOLATION:
            raise ValidationError("Count monthly indicators only at READ COMMITTED isolation.")
        key = [MONTH_LOCK, first.toordinal()]
        if wait:
            cursor.execute("SELECT pg_advisory_xact_lock(%s, %s)", key)
            return True
        cursor.execute("SELECT pg_try_advisory_xact_lock(%s, %s)", key)
        return cursor.fetchone()[0]


def _append(first, actor, now, *, prior=None, reason=""):
    # An open order past its due day on the laboratory day of this count is late.
    totals, members = capture(first, following(first), laboratory_date(now))
    if prior:
        # Read again after the last lock and the potentially long scan.
        current = User.objects.filter(pk=actor.pk).first()
        if current is None:
            raise PermissionDenied
        require_role(current, "supervisor")
    revision = MonthlyRevision.objects.create(
        month=first,
        number=prior.number + 1 if prior else 1,
        counted_at=now,
        zone=settings.TIME_ZONE,
        actor=actor,
        reason=reason,
        totals=totals,
    )
    for member in members:
        member.revision_id = revision.pk
    Member.objects.bulk_create(members, batch_size=1000)
    record_event(
        actor=actor,
        action="indicators.recounted" if prior else "indicators.closed",
        obj=revision,
        before={"revision": prior.pk, "number": prior.number} if prior else {},
        after={
            "month": first.isoformat(),
            "number": revision.number,
            "counted_at": now.isoformat(),
            "zone": revision.zone,
            "records": len(members),
        },
        reason=reason,
    )
    return revision


@transaction.atomic
def recount(*, actor, month, expected_revision, reason):
    """The revision number the supervisor saw remains mandatory through a failed form."""
    require_role(actor, "supervisor")
    actor = hold_actor(actor)
    if actor is None:
        raise PermissionDenied
    require_role(actor, "supervisor")
    if type(month) is not date or month.day != 1:
        raise ValidationError("Choose a whole calendar month.")
    if type(expected_revision) is not int or expected_revision < 1:
        raise ValidationError(STALE)
    if not isinstance(reason, str) or "\x00" in reason or is_blank(reason):
        raise ValidationError({"reason": "Give a reason for counting this month again."})
    _lock(month, wait=True)
    prior = MonthlyRevision.objects.filter(month=month).first()
    now = timezone.now()
    if not prior or month >= laboratory_date(now).replace(day=1):
        raise ValidationError("Only a closed month can be counted again.")
    if prior.number != expected_revision:
        raise ValidationError(STALE)
    return _append(month, actor, now, prior=prior, reason=reason.strip())


@transaction.atomic
def _close(first, now):
    actor = system_account(nowait=True)
    if not actor or not try_hold_access([actor.pk]):
        return "busy"
    share_lock(User, [actor.pk], nowait=True, mode="key share")
    if not _lock(first, wait=False):
        return "busy"
    if MonthlyRevision.objects.filter(month=first).exists():
        return "already_closed"
    _append(first, actor, now)
    return "closed"


def close_months(*, now):
    """Start with the last twelve full months. Also catch up every missed month since
    the first close after a prolonged interruption. No existing month is revised.
    A busy account or month is left for the next run. Commit each month separately.
    """
    months = window(laboratory_date(now))
    existing = set(MonthlyRevision.objects.order_by().values_list("month", flat=True).distinct())
    first = min(existing | {months[0]})
    counts = {"closed": 0, "busy": 0, "already_closed": 0}
    while first < months[-1]:
        if first not in existing:
            try:
                result = _close(first, now)
            except OperationalError as exc:
                if not is_lock_unavailable(exc):
                    raise
                result = "busy"
            counts[result] += 1
        first = following(first)
    return counts
