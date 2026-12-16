"""An approval is fixed at consent. Later changes do not rewrite disclosure history."""

from datetime import timedelta
from importlib import import_module

import pytest
from django.db import DatabaseError, connection, transaction
from django.utils import timezone

from assistants import base
from assistants.models import Activity, Client, Connection, Credential, Policy
from assistants.tests.test_policy import account, connect, update
from core.security_settings import in_force

pytestmark = pytest.mark.django_db


def _switch():
    rows = {row.key: row for group in in_force() for row in group.facts}
    return rows["assistant-access"]


def test_settings_name_the_person_who_switched_access_not_the_last_editor(settings):
    settings.PUBLIC_URL = "https://example.invalid"
    owner = account("first-manager", "admin")
    other = account("other-manager", "admin")
    assert _switch().value == "Off"
    update(owner, is_enabled=True, roles=["technologist"])
    update(other, idle_days=6)
    fact = _switch()
    assert fact.value == "On" and "Turned on by first-manager" in fact.note
    assert "other-manager" not in fact.note
    update(other, is_enabled=False)
    fact = _switch()
    assert fact.value == "Off" and "Turned off by other-manager" in fact.note
    settings.PUBLIC_URL = ""
    update(owner, is_enabled=True)
    assert "PUBLIC_URL" in _switch().note


def _refused(operation):
    with pytest.raises(DatabaseError), transaction.atomic():
        operation()


def test_grants_and_disclosure_history_never_expand_or_change_retroactively():
    user = account("reader", "technologist")
    approval = connect(user, tools=["whoami"])
    approvals = Connection.objects.filter(pk=approval.pk)
    with transaction.atomic():
        item = base.record(Activity.Action.APPROVAL, connection=approval)
    history = Activity.objects.filter(pk=item.pk)
    _refused(lambda: approvals.update(tools=["whoami", "find_accessions"]))
    _refused(lambda: approvals.update(expires_at=timezone.now() + timedelta(days=120)))
    _refused(lambda: approvals.update(ended_at=timezone.now(), end_reason=" "))
    _refused(lambda: history.update(operation="whoami"))
    _refused(history.delete)
    _refused(approvals.delete)
    with transaction.atomic():
        assert base.end(approval, actor=user, reason="Finished reviewing the trial.")
    _refused(lambda: approvals.update(ended_at=None, end_reason="", ended_by=None))
    assert approvals.get().ended_at
    assert history.get().operation == ""


def test_a_used_exchange_cannot_be_reset_or_reassigned():
    owner = account("exchange", "technologist")
    row = connect(owner)
    code = Credential.objects.create(
        connection=row,
        digest="0" * 64,
        kind=Credential.Kind.CODE,
        challenge="a" * 43,
        expires_at=timezone.now() + timedelta(minutes=1),
    )
    records = Credential.objects.filter(pk=code.pk)
    assert records.update(used_at=timezone.now()) == 1
    _refused(lambda: records.update(used_at=None))
    _refused(lambda: records.update(connection=connect(owner)))


def test_reversal_refuses_once_access_was_set_or_used():
    reverse = import_module("assistants.migrations.0002_protect_history").REVERSE
    owner = account("lead", "admin")
    update(owner, is_enabled=True, roles=["admin"])
    for table in (Policy, Client, Connection, Activity):
        assert table._meta.db_table.startswith("assistants_")
    _refused(lambda: connection.cursor().execute(reverse))
    assert Policy.objects.get().is_enabled
