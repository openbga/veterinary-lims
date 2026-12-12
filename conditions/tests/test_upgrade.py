"""Empty rollback, historical activation, and protection of prior records and read history."""

import pytest
from django.conf import settings
from django.db import IntegrityError, connection
from django.test import override_settings

from accessions.tests.test_order_upgrade import migrate
from conditions.models import Condition, Match, Notification, Rule
from core.models import AccessRecord, AuditEvent
from results.models import Review
from results.tests.conftest import review

pytestmark = pytest.mark.django_db(transaction=True)
TABLES = {model._meta.db_table for model in (Condition, Rule, Match, Notification)}


@pytest.fixture
def restore():
    try:
        yield
    finally:
        migrate()


def test_existing_accepted_review_is_preserved_without_backfill(
    restore, order, complete_order_of, reviewer, policy
):
    done = complete_order_of(order)
    # A registry without the app can review even when there are no condition tables.
    migrate([("conditions", None)])
    assert not TABLES.intersection(connection.introspection.table_names())
    with override_settings(
        INSTALLED_APPS=[a for a in settings.INSTALLED_APPS if a != "conditions"]
    ):
        accepted = review(reviewer, done).review
    before = list(AuditEvent.objects.order_by("pk").values())
    migrate()
    assert TABLES.issubset(connection.introspection.table_names())
    assert Review.objects.get() == accepted and not Condition.objects.exists()
    assert before == list(AuditEvent.objects.order_by("pk").values())
    policy()
    assert not Match.objects.exists()


def test_rollback_cannot_erase_a_prior_match(restore, match):
    with pytest.raises(IntegrityError, match="history exist"):
        migrate([("conditions", None)])
    assert Match.objects.get() == match
    assert TABLES.issubset(connection.introspection.table_names())


@pytest.mark.parametrize("kind", ["audit", "access"])
def test_rollback_preserves_history_when_only_a_reference_remains(restore, sup, kind):
    if kind == "audit":
        saved = AuditEvent.objects.create(
            actor=sup,
            object_type="conditions.condition",
            object_id="1",
            action="condition.published",
        )
    else:
        saved = AccessRecord.objects.create(
            account=sup,
            object_type="conditions.match",
            object_id="1",
            kind="record",
            capacity="laboratory",
        )
    with pytest.raises(IntegrityError, match="history exist"):
        migrate([("conditions", None)])
    assert type(saved).objects.filter(pk=saved.pk).exists()
    assert TABLES.issubset(connection.introspection.table_names())
