"""Local delivery. The receipt and its audited outcome are one transaction.

The worker holds one dispatch for the whole attempt. A savepoint rolls back a
failed handoff without releasing the dispatch to a second worker. A busy source
is deferred without counting an attempt. No payload or exception text is logged.
"""

from collections import Counter

from django.db import connection, transaction
from django.utils import timezone

from core.audit import record_event
from jobs.actor import system_account
from jobs.locks import is_lock_unavailable
from jobs.outbox import (
    BUSY_DELAY,
    LOCK_WAIT,
    MAX_ATTEMPTS,
    RETRY_DELAYS,
    SEND_BATCH,
    STOP_AFTER_FAILURES,
)

from .models import Dispatch, Handoff, State
from .services import hold_source, require_read_committed, unavailable


def _state(dispatch):
    return {
        "status": dispatch.status,
        "attempts": dispatch.attempts,
        "last_attempt_at": dispatch.last_attempt_at.isoformat()
        if dispatch.last_attempt_at
        else None,
        "next_attempt_at": dispatch.next_attempt_at.isoformat()
        if dispatch.next_attempt_at
        else None,
        "last_error": dispatch.last_error,
        "stopped": dispatch.stopped,
    }


def _handoff(dispatch, actor, now):
    return Handoff.objects.create(dispatch=dispatch, handed_off_at=now, handed_off_by=actor)


@transaction.atomic
def attempt(pk, now=None):
    require_read_committed()
    now = now or timezone.now()
    with connection.cursor() as cursor:
        cursor.execute(f"SET LOCAL lock_timeout = '{LOCK_WAIT}'")
        cursor.execute("LOCK TABLE exports_dispatch IN ROW EXCLUSIVE MODE")
    dispatch = (
        Dispatch.objects.select_for_update(of=("self",), skip_locked=True)
        .select_related("export__target", "export__version")
        .defer("export__version__pdf", "export__version__content", "export__version__release")
        .filter(pk=pk, status=State.WAITING, next_attempt_at__lte=now)
        .first()
    )
    if not dispatch:
        return "skipped"
    actor = system_account(nowait=True)
    if actor is None:
        return "skipped"
    before = _state(dispatch)
    receipt = None
    try:
        with transaction.atomic():
            hold_source(dispatch.export, nowait=True)
            stopped = unavailable(dispatch.export)
            if not stopped:
                receipt = _handoff(dispatch, actor, max(now, timezone.now()))
    except Exception as exc:
        when = max(now, timezone.now())
        if is_lock_unavailable(exc):
            dispatch.next_attempt_at = when + BUSY_DELAY
            outcome = "busy"
        else:
            dispatch.attempts += 1
            dispatch.last_error = type(exc).__name__[:80]
            dispatch.last_attempt_at = when
            if dispatch.attempts >= MAX_ATTEMPTS:
                dispatch.status = State.FAILED
                dispatch.next_attempt_at = None
                outcome = "failed"
            else:
                dispatch.next_attempt_at = when + RETRY_DELAYS[dispatch.attempts - 1]
                outcome = "retrying"
    else:
        dispatch.next_attempt_at = None
        if stopped:
            dispatch.stopped = stopped
            dispatch.status = State.STOPPED
            outcome = "stopped"
        else:
            dispatch.attempts += 1
            dispatch.last_attempt_at = receipt.handed_off_at
            dispatch.last_error = ""
            dispatch.status = State.HANDED_OFF
            outcome = "handed_off"
    dispatch.save(update_fields=list(before))
    after = _state(dispatch)
    if receipt:
        after["receipt"] = receipt.pk
    record_event(actor=actor, action=f"export.{outcome}", obj=dispatch, before=before, after=after)
    return outcome


def deliver_due(now=None):
    """Run in due order with the same batch limit and failure cutoff as email."""
    now = now or timezone.now()
    due = Dispatch.objects.filter(status=State.WAITING, next_attempt_at__lte=now)
    batch = due.order_by("next_attempt_at", "pk").values_list("pk", flat=True)[:SEND_BATCH]
    counts = Counter(handed_off=0, exports_retrying=0, exports_failed=0, exports_stopped=0)
    failures = 0
    for pk in list(batch):
        outcome = attempt(pk, now=now)
        if outcome == "skipped":
            continue
        if outcome in ("retrying", "failed", "stopped"):
            counts[f"exports_{outcome}"] += 1
        else:
            counts[outcome] += 1
        if outcome in ("retrying", "failed"):
            failures += 1
        elif outcome == "handed_off":
            failures = 0
        if failures >= STOP_AFTER_FAILURES:
            counts["exports_left"] = due.count()
            break
    return dict(counts)
