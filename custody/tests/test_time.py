"""Both spellings of a local minute preserve the instant meant in the repeated clock hour."""

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest
from django.core.exceptions import ValidationError
from django.utils import timezone

from accessions.specimen_models import Specimen
from custody import services
from custody.chain import Chain
from custody.forms import TransferTime
from reports.tests.conftest import pdf_text

from .examples import signed, url


@pytest.mark.parametrize("active_zone", ["America/New_York", "UTC"])
@pytest.mark.parametrize("separator", ["T", " "])
def test_clocks_change_and_an_unchanged_correction_keeps_the_original_instant(
    active_zone, separator, settings, monkeypatch
):
    settings.TIME_ZONE = "America/New_York"
    with timezone.override(active_zone):
        monkeypatch.setattr(timezone, "now", lambda: datetime(2026, 11, 2, tzinfo=UTC))
        field = TransferTime()
        minute = f"2026-11-01{separator}01:30"
        assert field.clean(minute) == datetime(2026, 11, 1, 6, 30, tzinfo=UTC)
        field.stored = datetime(2026, 11, 1, 5, 30, tzinfo=UTC)
        assert field.prepare_value(field.stored) == datetime(2026, 11, 1, 1, 30)
        assert field.clean(minute) == field.stored
        with pytest.raises(ValidationError):
            field.clean(f"2026-03-08{separator}02:30")


@pytest.mark.django_db
@pytest.mark.confirmation
def test_visible_transfer_signing_and_designation_times_match_the_pdf_when_clocks_repeat(
    client, accession, specimen, cs, settings, monkeypatch
):
    settings.TIME_ZONE = "America/New_York"
    with timezone.override("UTC"):
        now = datetime(2026, 11, 1, 5, 40, tzinfo=UTC)
        monkeypatch.setattr(timezone, "now", lambda: now)
        client.force_login(cs)
        legal = services.mark_case(
            actor=cs, accession_id=accession.pk, shown=services.claim(cs, accession)
        )
        minute = "2026-11-01T01:30"
        first = signed(client, url("record", legal, specimen), occurred_at=minute)
        now = datetime(2026, 11, 1, 6, 40, tzinfo=UTC)
        client.force_login(cs)
        correction = signed(
            client,
            url("correct", legal, specimen, first),
            occurred_at=minute,
            seal="EX-17",
            reason="Corrected reference",
        )
        last = signed(
            client,
            url("record", legal, specimen),
            occurred_at=minute,
            handed_by=first.handed_to,
            handed_to="Next Example",
        )
        assert (
            first.occurred_at == correction.occurred_at == datetime(2026, 11, 1, 5, 30, tzinfo=UTC)
        )
        assert last.occurred_at == datetime(2026, 11, 1, 6, 30, tzinfo=UTC)
        detail = client.get(url("detail", legal)).content.decode()
        pdf = "\n".join(pdf_text(client.get(url("pdf", legal)).content))
        # Check the visible text, separately from the machine-readable datetime attribute.
        for time, count in (
            ("01:30:00-04:00", 2),
            ("01:30:00-05:00", 1),
            ("01:40:00-04:00", 2),
            ("01:40:00-05:00", 2),
        ):
            stamp = f"2026-11-01 {time}"
            assert detail.count(f">{stamp}</time>") == count
            assert pdf.count(stamp) == count


def test_service_rejects_an_impossible_clock_reading_and_preserves_another_zones_instant():
    def entry(when):
        return services._event(
            Chain(Specimen(pk=1, accession_id=2)),
            None,
            handed_by="First Example",
            handed_to="Last Example",
            occurred_at=when,
            seal="EX-20",
            reason="",
        )

    minute = datetime(2025, 3, 9, 2, 30)
    with pytest.raises(ValidationError, match="clock time does not exist"):
        entry(minute.replace(tzinfo=ZoneInfo("America/New_York")))
    real = minute.replace(tzinfo=ZoneInfo("Europe/Paris"))
    assert entry(real).occurred_at == datetime(2025, 3, 9, 1, 30, tzinfo=UTC)
