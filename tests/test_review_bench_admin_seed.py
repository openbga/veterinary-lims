"""Independent regression checks for the Bench and Administrator demonstration data."""

import json
import logging
from datetime import UTC, datetime, time, timedelta
from io import StringIO
from zoneinfo import ZoneInfo

import pytest
from django.core.management import call_command
from django.db.models import Q
from django.urls import reverse
from django.utils import timezone

from accessions.dashboard.seed import REFERENCES
from accessions.models import Accession, Priority
from accessions.order_selectors import open_orders
from accounts.models import User
from catalog.tests.method_helpers import db_today
from core.models import AuditEvent
from indicators.seed import REFERENCES as INDICATOR_REFERENCES
from jobs.models import Notice, NoticeStatus, NotSentReason
from jobs.outbox import MAX_ATTEMPTS
from reports.models import ReportNoticeRoute, ReportVersion
from reports.notices import READY, TOPIC
from reports.portal import portal_readers

DEMO_PASSWORD = "synthetic-test-password-only"


def _check_seed(moment, zone):
    orders = list(open_orders())
    assert len({order.test.section_id for order in orders}) >= 2
    assert any(order.priority == Priority.STAT for order in orders)
    day = moment.astimezone(zone).date()
    for order in orders:
        assert order.accession.received_at <= moment
        assert (
            order.days_waiting == (day - order.accession.received_at.astimezone(zone).date()).days
        )

    (notice,) = Notice.objects.exclude(topic=TOPIC).select_related("recipient")
    assert notice.status == NoticeStatus.FAILED
    assert notice.attempts == MAX_ATTEMPTS
    assert notice.created_at == notice.last_attempt_at == moment
    assert notice.sent_at is None
    assert "demonstration" in notice.last_error.casefold()
    assert notice.recipient.username == "demo_technologist"
    assert notice.object_id == notice.recipient_id
    assert notice.topic == "accounts.security"
    assert notice.reference == "Account"
    assert notice.events == ["recovery_codes_replaced"]
    assert set(notice.data) == {"at", "by"}
    assert datetime.fromisoformat(notice.data["at"]) == moment
    assert notice.data["by"] == "self"
    # The two versions of the practice's report, both farm versions and the herd's report each
    # reach one portal account and one contact. Neither path tries to send during seeding.
    dated = Q(accession__client_reference__in=INDICATOR_REFERENCES)
    versions = ReportVersion.objects.select_related("accession")
    billing = versions.filter(accession__client_reference__in=("DEMO-BILL-01", "DEMO-BILL-02"))
    assert billing.filter(kind="final", amendment__isnull=True).count() == billing.count() == 2
    assert not Notice.objects.filter(topic=TOPIC, object_id__in=billing.values("pk")).exists()
    published = versions.exclude(dated).exclude(pk__in=billing.values("pk"))
    assert published.filter(amendment__isnull=True).count() == 4
    assert published.filter(amendment__isnull=False).count() == 1
    assert Notice.objects.filter(topic=TOPIC).count() == 10
    # The two historical SOUTH submissions have no eligible readers or Results contacts.
    examples = ReportVersion.objects.filter(dated)
    assert examples.filter(amendment__isnull=True).count() == 2
    assert examples.filter(amendment__isnull=False).count() == 2
    for version in examples.select_related("accession"):
        assert version.accession.submitter_site.code == "SOUTH"
        assert not portal_readers(version.accession).exists()
        assert not Notice.objects.filter(topic=TOPIC, object_id=version.pk).exists()
        assert not ReportNoticeRoute.objects.filter(version=version).exists()
    for version in published.select_related("accession"):
        account, contact = Notice.objects.filter(topic=TOPIC, object_id=version.pk).order_by("pk")
        for row in (account, contact):
            assert row.status == NoticeStatus.NOT_SENT
            assert row.not_sent_reason == NotSentReason.MAIL_OFF
            assert row.attempts == 0 and row.sent_at is None
            assert row.created_at == row.last_attempt_at == moment
            assert row.reference == version.accession.number
            assert row.events == [READY] and row.data == {}
        routes = ReportNoticeRoute.objects.filter(version=version)
        assert routes.get(notice=account).account_id == account.recipient_id
        assert account.recipient.client_id == version.accession.submitter_id
        assert routes.get(notice=contact).contact.client_id == version.accession.submitter_id
        assert contact.recipient_id is None
    return orders, notice


def _open_order_keys(orders):
    return sorted(
        (order.accession.client_reference, order.test.code, order.priority) for order in orders
    )


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(
    "zone_name, local_seed, local_reset",
    [
        pytest.param(
            "Pacific/Kiritimati",
            time(23, 59, 30),
            time(0, 0, 30),
            id="seed-before-reset-after-midnight-utc-plus-14",
        ),
        pytest.param(
            "Pacific/Pago_Pago",
            time(0, 0, 30),
            time(23, 59, 30),
            id="seed-after-reset-before-midnight-utc-minus-11",
        ),
    ],
)
def test_seed_twice_then_reset_at_lab_midnight(
    settings, monkeypatch, mailoutbox, caplog, client, zone_name, local_seed, local_reset
):
    settings.TIME_ZONE = zone_name
    settings.EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
    monkeypatch.setenv("DEMO_PASSWORD", DEMO_PASSWORD)
    monkeypatch.delenv("DEMO_ADMIN_PASSWORD", raising=False)
    monkeypatch.setenv("ALLOW_DEMO_RESET", "true")
    caplog.set_level(logging.INFO)
    stdout = StringIO()

    zone = ZoneInfo(zone_name)
    # Keep both sides of local midnight within the database's approval window.
    day = db_today()
    seed_at = datetime.combine(day, local_seed, zone).astimezone(UTC)
    reset_at = datetime.combine(day, local_reset, zone).astimezone(UTC)
    if reset_at < seed_at:
        reset_at += timedelta(days=1)
    moment = seed_at
    monkeypatch.setattr(timezone, "now", lambda: moment)
    with timezone.override(UTC):
        call_command("seed_demo", verbosity=0, stdout=stdout)
        first_orders, _ = _check_seed(seed_at, zone)
        first_notices = list(Notice.objects.values_list("pk", "created_at"))
        first_routes = list(ReportNoticeRoute.objects.order_by("pk").values())
        original_audit_ids = set(AuditEvent.objects.values_list("pk", flat=True))

        moment = reset_at - timedelta(seconds=1)
        call_command("seed_demo", verbosity=0, stdout=stdout)
        assert list(Notice.objects.values_list("pk", "created_at")) == first_notices
        assert list(ReportNoticeRoute.objects.order_by("pk").values()) == first_routes
        assert set(open_orders().values_list("pk", flat=True)) == {
            order.pk for order in first_orders
        }
        assert set(AuditEvent.objects.values_list("pk", flat=True)) == original_audit_ids

        moment = reset_at
        call_command("reset_demo", interactive=False, verbosity=0, stdout=stdout)
        reset_orders, notice = _check_seed(reset_at, zone)
        assert _open_order_keys(reset_orders) == _open_order_keys(first_orders)
        assert not AuditEvent.objects.filter(pk__in=original_audit_ids).exists()
        assert not mailoutbox

    client.force_login(User.objects.get(username="demo_admin"))
    page = client.get(reverse("jobs:overview"))
    assert page.status_code == 200
    content = page.content.decode()
    assert "Account notice" in content
    assert "Report ready" in content and "Not sent" in content
    assert "10 in the last 7 days" in content
    assert notice.last_error in content
    for personal_value in (
        notice.recipient.username,
        notice.recipient.get_full_name(),
        notice.recipient.email,
        DEMO_PASSWORD,
    ):
        assert personal_value.casefold() not in content.casefold()
        assert personal_value.casefold() not in caplog.text.casefold()
        assert personal_value.casefold() not in stdout.getvalue().casefold()

    dashboard_accessions = Accession.objects.filter(client_reference__in=REFERENCES)
    audit = AuditEvent.objects.filter(
        Q(object_type="jobs.notice")
        | Q(
            object_type="accessions.accession",
            object_id__in=map(str, dashboard_accessions.values_list("pk", flat=True)),
        )
    )
    payloads = json.dumps(list(audit.values_list("before", "after", "reason"))).casefold()
    assert dashboard_accessions.count() == len(REFERENCES)
    for accession in dashboard_accessions:
        assert accession.owner_name
        assert accession.owner_name.casefold() not in payloads
        assert accession.owner_name.casefold() not in caplog.text.casefold()
        assert accession.owner_name.casefold() not in stdout.getvalue().casefold()
    assert notice.recipient.get_full_name().casefold() not in payloads
    assert notice.recipient.email.casefold() not in payloads
    assert DEMO_PASSWORD.casefold() not in payloads
