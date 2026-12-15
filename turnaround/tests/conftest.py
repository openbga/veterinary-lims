"""TURNAROUND_TEST_CLOCK sets the time for Django's timezone.now().

The order trigger stamps first completions with PostgreSQL's clock_timestamp().
"""

import os
from datetime import time

import pytest
from django.utils import timezone


@pytest.fixture(autouse=True)
def turnaround_clock(monkeypatch):
    clock = os.environ.get("TURNAROUND_TEST_CLOCK")
    if clock:
        requested = time.fromisoformat(clock)
        real_now = timezone.now
        start = real_now()
        pinned = start.replace(
            hour=requested.hour, minute=requested.minute, second=0, microsecond=0
        )
        monkeypatch.setattr(timezone, "now", lambda: pinned + (real_now() - start))
