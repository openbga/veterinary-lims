"""No retrospective sharing on upgrade, no loss of the previous submitter notice."""

import pytest
from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.utils import timezone

from accessions.models import Accession
from jobs.models import Notice, NoticeStatus
from reports import notices
from reports.models import ReportDelivery, ReportNoticeRoute, ReportVersion
from reports.portal import portal_versions
from reports.tests.delivery_examples import grant
from reports.tests.test_amendment_upgrade import previous_release
from reports.tests.test_portal import portal_account


@pytest.mark.django_db(transaction=True)
def test_existing_copy_and_notice_remain_with_the_submitter(
    cs, rex, serum, releaser, make_user, clinic, other
):
    previous = ("reports", "0005_add_on_tests")
    latest = MigrationExecutor(connection).loader.graph.leaf_nodes()
    submitter = portal_account(make_user, "original", clinic, whole=True)
    recipient = portal_account(make_user, "later", other, whole=True)
    try:
        MigrationExecutor(connection).migrate([previous])
        loader = MigrationExecutor(connection).loader
        old = loader.project_state(list(loader.applied_migrations)).apps
        version = previous_release(old, cs, rex, serum, releaser)
        notice = Notice.objects.create(
            recipient=submitter,
            topic=notices.TOPIC,
            object_id=version.pk,
            reference=version.accession.number,
            events=[notices.READY],
            status=NoticeStatus.WAITING,
            next_attempt_at=timezone.now(),
        )
        digest = notices._digest(version.pk, submitter.email)
        old.get_model("reports.ReportNoticeRoute").objects.create(
            version=version, notice_id=notice.pk, account_id=submitter.pk, address_digest=digest
        )
        before = old.get_model("reports.ReportVersion").objects.values().get()
        MigrationExecutor(connection).migrate(latest)
        assert ReportVersion.objects.values().get() == before
        route = ReportNoticeRoute.objects.get()
        assert route.delivery_id is None and route.account_id == submitter.pk
        assert route.address_digest == digest and route.notice_id == notice.pk
        assert list(portal_versions(submitter)) == [route.version]
        accession = Accession.objects.get(pk=version.accession_id)
        fresh = grant(cs, accession, other)
        assert fresh.after_number == 1 and not portal_versions(recipient).exists()
        assert not ReportDelivery.objects.exists()
        with pytest.raises(IntegrityError, match="recipient of this version"), transaction.atomic():
            ReportDelivery.objects.create(
                version_id=version.pk, recipient=fresh, organization_name=other.name
            )
        with pytest.raises(IntegrityError, match="manage.py migrate"):
            MigrationExecutor(connection).migrate([previous])
        assert (
            ReportVersion.objects.values().get() == before
            and ReportNoticeRoute.objects.get() == route
        )
    finally:
        MigrationExecutor(connection).migrate(latest)
