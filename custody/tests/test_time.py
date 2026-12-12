"""Both spellings of a local minute preserve the instant meant in the repeated clock hour."""

from datetime import UTC, datetime

import pytest
from django.core.exceptions import ValidationError
from django.utils import timezone

from custody.forms import TransferTime


@pytest.mark.parametrize("separator", ["T", " "])
def test_clocks_change_and_an_unchanged_correction_keeps_the_original_instant(
    separator, monkeypatch
):
    with timezone.override("America/New_York"):
        monkeypatch.setattr(timezone, "now", lambda: datetime(2026, 11, 2, tzinfo=UTC))
        field = TransferTime()
        minute = f"2026-11-01{separator}01:30"
        assert field.clean(minute) == datetime(2026, 11, 1, 6, 30, tzinfo=UTC)
        field.stored = datetime(2026, 11, 1, 5, 30, tzinfo=UTC)
        assert field.clean(minute) == field.stored
        with pytest.raises(ValidationError):
            field.clean(f"2026-03-08{separator}02:30")
