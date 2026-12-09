"""Run turnaround tests at either side of the laboratory's midnight."""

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
