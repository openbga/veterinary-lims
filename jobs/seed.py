"""Demonstration seed for scheduled jobs and email (core.seeding): one email notice that failed,
so the Administrator dashboard's Email notices that failed (jobs.dashboard) shows a count.

The notice is recorded through the outbox (jobs.outbox.record) for the demonstration's
technologist, about new recovery codes on their own account (accounts.security_notices: a notice
about no record, naming no one on the Scheduled jobs page), then marked as failed after its last
attempt, as the outbox marks one, with an error class that says it is a demonstration. Added once,
in the run that seeds the demonstration's records; nothing is sent.
"""

from datetime import UTC

from django.db import transaction
from django.utils import timezone

from accounts.models import User

from .models import Notice, NoticeStatus

DEMO_ERROR = "DemonstrationFailure"  # Notice.last_error: a class name, as the outbox records


def seed_setup(ctx):
    """No configuration of its own."""


def seed_records(ctx):
    from accounts.security_notices import CODES_REPLACED, REFERENCE, TOPIC

    from . import outbox

    if not ctx.created.get("clients"):
        return  # not the run that seeds the demonstration's records
    if Notice.objects.filter(last_error=DEMO_ERROR).exists():
        return
    recipient = User.objects.filter(username="demo_technologist").first()
    if recipient is None:
        return
    now = timezone.now()
    with transaction.atomic():
        notice = outbox.record(
            recipient=recipient,
            topic=TOPIC,
            object_id=recipient.pk,
            reference=REFERENCE,
            events=[CODES_REPLACED],
            data={"at": now.astimezone(UTC).isoformat(), "by": "self"},
        )
        Notice.objects.filter(pk=notice.pk).update(
            status=NoticeStatus.FAILED,
            not_sent_reason="",
            attempts=outbox.MAX_ATTEMPTS,
            last_attempt_at=now,
            last_error=DEMO_ERROR,
        )
