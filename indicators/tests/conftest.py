"""Use the same synthetic accession, order, review and release services as report tests."""

from datetime import timedelta

import pytest
from django.utils import timezone

from accessions.days import day_start, laboratory_today
from catalog.tests.migration_helpers import predecessor_catalog
from indicators.months import following, previous
from reports.tests.conftest import *  # noqa: F403
from reports.tests.conftest import finish
from turnaround.services import save_target


@pytest.fixture(autouse=True)
def reviews_on_the_test_clock(monkeypatch):
    """The conditions app holds a policy for every acceptance, so review_order dates it by the
    database clock, which a patched timezone.now does not move. These tests place reviews in a
    chosen month, so an acceptance reads the test's clock instead."""
    from results import reviews

    monkeypatch.setattr(reviews, "database_time", lambda: timezone.now())


@pytest.fixture
def period(monkeypatch, transactional_db):
    """Start last month. Move the lab clock to the next month only after making the records."""
    first = previous(laboratory_today().replace(day=1))
    instant = day_start(first) + timedelta(days=2, hours=9)
    monkeypatch.setattr(timezone, "now", lambda: instant)
    # Historical orders predate the register. Use its actual predecessor schema, so the
    # database still refuses backdated approvals and the order writer keeps its other checks.
    with predecessor_catalog():
        yield first


@pytest.fixture
def counted(period, second, tech, releaser, sup, add, leaked, monkeypatch):  # noqa: F811
    from indicators import services
    from indicators.models import MonthlyRevision

    add(decision="rejected", rejection_reason=leaked.pk, rejection_note="Synthetic example.")
    finish(second, tech, releaser)
    save_target(actor=sup, test_code=second.test.code, business_days=100, expected_revision=0)
    instant = day_start(following(period)) + timedelta(minutes=3)
    monkeypatch.setattr(timezone, "now", lambda: instant)
    assert services.close_months(now=instant)["closed"] == 12
    return MonthlyRevision.objects.get(month=period)
