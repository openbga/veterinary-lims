"""Run tests with the application's clock at a chosen UTC time of today (review round 2, R2-11:
no test may depend on the hour it runs). Not loaded by default:

    CATALOG_TEST_UTC_TIME=01:30 uv run pytest -p catalog.tests.clock_plugin <files>

Only Python's clock moves (django.utils.timezone.now); the database's stays real, as it would
when a laboratory's day and the database's UTC date differ.
"""

import datetime
import os

import pytest
from django.utils import timezone


@pytest.fixture(autouse=True)
def application_clock_at_a_fixed_utc_time(monkeypatch):
    chosen = os.environ.get("CATALOG_TEST_UTC_TIME")
    if not chosen:
        yield
        return
    hour, minute = (int(part) for part in chosen.split(":"))
    day = datetime.datetime.now(datetime.UTC).date()
    stamp = datetime.datetime.combine(day, datetime.time(hour, minute), tzinfo=datetime.UTC)
    monkeypatch.setattr(timezone, "now", lambda: stamp)
    yield
