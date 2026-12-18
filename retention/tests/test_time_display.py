"""A repeated clock reading must identify the right instant on every retention page."""

from datetime import UTC, datetime, timedelta

import pytest
from django.utils import timezone

from catalog.tests.migration_helpers import predecessor_catalog
from retention.models import Event, Kind
from retention.tests.conftest import event, policy
from retention.tests.test_views import route


@pytest.fixture(
    params=[
        ("America/New_York", "2025-11-02", "-04:00", "-05:00"),
        ("Europe/Moscow", "2014-10-26", "+04:00", "+03:00"),  # Both occurrences are MSK.
    ],
    ids=["different-abbreviations", "same-abbreviation"],
)
def repeated_hour(request, settings, monkeypatch, transactional_db):
    zone, day, earlier, later = request.param
    settings.TIME_ZONE = zone
    instants = tuple(
        datetime.fromisoformat(f"{day}T01:30:41.123456{offset}") for offset in (earlier, later)
    )
    before = instants[0].astimezone(UTC) - timedelta(days=5)
    monkeypatch.setattr(timezone, "now", lambda: before)
    # These historical orders predate the method register. Never backdate an approval.
    with predecessor_catalog():
        yield instants


@pytest.fixture
def accession(repeated_hour, receive, rex2):
    # The alternate example has no birth date that would exclude the earlier year.
    return receive(animals=[rex2])


def stamp(instant):
    exact = instant.isoformat()
    visible = f"{instant:%Y-%m-%d %H:%M:%S}{exact[-6:]}"
    return f'<time class="d-inline-block" datetime="{exact}">{visible}</time>'


def test_reference_corrections_and_class_history_show_both_offsets(
    client, sup, tech, specimen, example_test, repeated_hour, monkeypatch
):
    test = example_test("ALPHA")
    correct = route("correct-location", specimen)
    for number, instant in enumerate(repeated_hour, 1):
        now = instant.astimezone(UTC)
        monkeypatch.setattr(timezone, "now", lambda now=now: now)
        policy(sup, test, days=number)
        original = event(tech, specimen, Kind.LOCATION, occurred_at=now, location=f"REF-{number}")
        with timezone.override("Asia/Tokyo"):
            client.force_login(sup)
            form = client.get(correct)
            local = f"{instant:%Y-%m-%dT%H:%M}"
            assert f'value="{local}"' in form.content.decode()
            assert f"Event time {stamp(instant)}" in form.content.decode()
            saved = client.post(
                correct,
                {
                    "claim": form.context["form"].initial["claim"],
                    "location": f"CORRECTED-{number}",
                    "occurred_at": local,
                    "reason": "Transposed reference",
                },
            )
            assert saved.status_code == 302
            assert Event.objects.get(corrects=original).occurred_at == now
            body = client.get(route("detail", specimen)).content.decode()
            assert f"<dt>Location date and time</dt><dd>{stamp(instant)}</dd>" in body

    with timezone.override("Asia/Tokyo"):
        classes = client.get(route("class-detail", test)).content.decode()
    for instant in repeated_hour:
        assert body.count(f"Event time {stamp(instant)}") == 2
        assert body.count(f"Entry time {stamp(instant)}") == 2
        assert classes.count(f"Entry time {stamp(instant)}") == 1


def test_withdrawal_identifies_event_separately_from_entry_in_the_second_hour(
    client, scheduled, sup, tech, specimen, repeated_hour, monkeypatch
):
    earlier, later = repeated_hour
    monkeypatch.setattr(timezone, "now", lambda: later.astimezone(UTC))
    original = event(tech, specimen, Kind.DISPOSAL, occurred_at=earlier.astimezone(UTC))
    client.force_login(sup)
    withdraw = route("withdraw", specimen)
    with timezone.override("Asia/Tokyo"):
        body = client.get(route("detail", specimen)).content.decode()
        assert f"<dt>Disposal date and time</dt><dd>{stamp(earlier)}</dd>" in body
        assert f"<dt>Entry time</dt><dd>{stamp(later)}</dd>" in body
        form = client.get(withdraw)
        assert f"Withdraw the entry for {stamp(earlier)}" in form.content.decode()
        saved = client.post(
            withdraw,
            {"claim": form.context["form"].initial["claim"], "reason": "Wrong record"},
        )
        assert saved.status_code == 302
        assert Event.objects.get(corrects=original).kind == Kind.WITHDRAWAL
        history = client.get(route("detail", specimen)).content.decode()
    assert history.count(f"Event time {stamp(earlier)}") == 1
    assert history.count(f"Entry time {stamp(later)}") == 2
