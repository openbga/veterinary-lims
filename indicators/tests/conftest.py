"""Use the same synthetic accession, order, review and release services as report tests."""

from datetime import timedelta

import pytest
from django.utils import timezone

from accessions.days import day_start, laboratory_today
from indicators.months import following, previous
from reports.tests.conftest import *  # noqa: F403
from reports.tests.conftest import finish
from turnaround.services import save_target


@pytest.fixture
def period(monkeypatch):
    """Start last month. Move the lab clock to the next month only after making the records."""
    first = previous(laboratory_today().replace(day=1))
    instant = day_start(first) + timedelta(days=2, hours=9)
    monkeypatch.setattr(timezone, "now", lambda: instant)
    return first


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
