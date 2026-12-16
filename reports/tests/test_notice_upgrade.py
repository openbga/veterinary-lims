"""The notice upgrade preserves security mail and cannot undo a client's choice."""

import pytest
from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.utils import timezone

from accounts import security_notices
from core.concurrency import record_token
from jobs.models import Notice, NoticeStatus
from reports import notice_preferences
from reports.models import ReportNoticePreference

pytestmark = pytest.mark.django_db(transaction=True)


def test_existing_account_notice_survives_and_an_opt_out_prevents_downgrade(make_user, clinic):
    previous = ("jobs", "0001_initial")
    latest = MigrationExecutor(connection).loader.graph.leaf_nodes()
    account = make_user("original-user", client=clinic)
    try:
        MigrationExecutor(connection).migrate([previous])
        Notice.objects.create(
            recipient=account,
            topic=security_notices.TOPIC,
            object_id=account.pk,
            reference=security_notices.REFERENCE,
            events=[security_notices.CODES_REPLACED],
            status=NoticeStatus.WAITING,
            next_attempt_at=timezone.now(),
        )
        original = Notice.objects.values().get()
        MigrationExecutor(connection).migrate(latest)
        assert Notice.objects.values().get() == original
        with pytest.raises(IntegrityError, match="notice_account_or_report"), transaction.atomic():
            Notice.objects.update(recipient=None)
        choice = notice_preferences.preference(account)
        assert choice.enabled and not ReportNoticePreference.objects.exists()
        notice_preferences.save(actor=account, enabled=False, expected_state=record_token(choice))
        with pytest.raises(IntegrityError, match="manage.py migrate"):
            MigrationExecutor(connection).migrate([previous])
        assert ReportNoticePreference.objects.get().enabled is False
        assert Notice.objects.values().get() == original
    finally:
        MigrationExecutor(connection).migrate(latest)
