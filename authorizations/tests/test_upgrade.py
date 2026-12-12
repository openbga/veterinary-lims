"""The additive upgrade never derives personal authority from existing staff, orders or roles."""

from io import StringIO

import pytest
from django.core.exceptions import PermissionDenied
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor

from accessions.order_models import OrderedTest
from accounts.models import User
from authorizations.models import Authorization, Notice, Withdrawal
from authorizations.tests.helpers import authorize
from core.audit import record_event
from core.models import AuditEvent
from reports.models import ReportVersion
from results.tests.conftest import enter

pytestmark = pytest.mark.django_db(transaction=True)
INITIAL = ("authorizations", "0001_initial")


def migrate(target):
    MigrationExecutor(connection).migrate([target])


def test_existing_staff_and_open_orders_receive_no_grants(sup, tech, reviewer, order):
    before = list(AuditEvent.objects.order_by("pk").values())
    staff = list(User.objects.order_by("pk").values_list("pk", flat=True))
    migrate(("authorizations", None))
    assert Authorization._meta.db_table not in connection.introspection.table_names()
    migrate(INITIAL)
    assert not Authorization.objects.exists() and not Withdrawal.objects.exists()
    assert not Notice.objects.exists()
    assert list(User.objects.order_by("pk").values_list("pk", flat=True)) == staff
    assert list(AuditEvent.objects.order_by("pk").values()) == before
    assert OrderedTest.objects.get().pk == order.pk
    with pytest.raises(CommandError, match="Incomplete staff coverage"):
        call_command("check_authorizations", stdout=StringIO())
    with pytest.raises(PermissionDenied):
        enter(tech, order, {"NA": "Example"})
    authorize(sup, tech, test=order.test)
    authorize(sup, reviewer, test=order.test, action="review")
    call_command("check_authorizations", stdout=StringIO())
    with pytest.raises(IntegrityError, match="Staff authorization records exist"):
        migrate(("authorizations", None))
    assert Authorization.objects.count() == 2


def test_reverse_refuses_even_audit_history_alone(sup):
    with transaction.atomic():
        record_event(actor=sup, action="authorization.granted", obj=Authorization(pk=884))
    assert not Authorization.objects.exists()
    with pytest.raises(IntegrityError, match="Staff authorization records exist"):
        migrate(("authorizations", None))
    assert Authorization._meta.db_table in connection.introspection.table_names()


def test_demo_uses_only_explicit_grants_and_preserves_released_history(monkeypatch):
    from accessions.tests.test_check_derived_upgrade_from_main import DEMO_PASSWORD
    from authorizations.services import withdraw

    monkeypatch.setenv("DEMO_PASSWORD", DEMO_PASSWORD)
    monkeypatch.setenv("DEMO_ADMIN_PASSWORD", DEMO_PASSWORD + "-separate")
    call_command("seed_demo", stdout=StringIO())
    records = list(Authorization.objects.order_by("pk").values())
    assert len(records) == 15
    assert Authorization.objects.filter(ends_on__isnull=False).count() == 1
    call_command("check_authorizations", stdout=StringIO())
    versions = list(ReportVersion.objects.order_by("pk").values("pk", "pdf", "content_sha256"))
    assert versions
    account = User.objects.get(username="demo_technologist")
    supervisor = User.objects.get(username="demo_supervisor")
    held = Authorization.objects.get(user=account, section__code="CLINPATH")
    withdraw(actor=supervisor, authorization=held, reason="Assignment over")
    call_command("seed_demo", stdout=StringIO())
    assert list(Authorization.objects.order_by("pk").values()) == records
    assert Withdrawal.objects.get().authorization_id == held.pk
    assert (
        list(ReportVersion.objects.order_by("pk").values("pk", "pdf", "content_sha256")) == versions
    )
    with pytest.raises(CommandError, match="different personal result authorizations"):
        call_command("seed_demo", announce_accounts=True, stdout=StringIO())
