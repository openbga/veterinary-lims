"""Independent supervisor receipt-outcome checks using synthetic specimens."""

from calendar import monthrange
from collections import defaultdict
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from html.parser import HTMLParser
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo

import pytest
from django.urls import reverse
from django.utils import timezone

from accessions.derived import add_derived_specimen
from accessions.services import cancel_accession
from accessions.specimen_models import Decision, DerivedKind
from accessions.specimens import (
    correct_specimen,
    create_rejection_reason,
    update_rejection_reason,
)
from core import views

pytestmark = pytest.mark.django_db
OUTCOME_COUNTS = {"decided": None, "rejected": Decision.REJECTED, "deviation": Decision.DEVIATION}


def utc(value):
    return datetime.fromisoformat(value).replace(tzinfo=UTC)


@pytest.fixture
def at(monkeypatch):
    def set_time(instant):
        monkeypatch.setattr(timezone, "now", lambda: instant)

    return set_time


@pytest.fixture
def record(at, settings, receive, rex, add):
    def specimen(instant, decision=Decision.ACCEPTED, *, reason=None, accession=None):
        at(instant)
        if accession is None:
            received = instant - timedelta(minutes=1)
            accession = receive(
                animals=[rex],
                received_at=received,
                collected_on=received.astimezone(ZoneInfo(settings.TIME_ZONE)).date(),
            )
        fields = {}
        if decision == Decision.REJECTED:
            fields.update(rejection_reason=reason.pk, rejection_note="Example rejection note.")
        elif decision == Decision.DEVIATION:
            fields.update(
                deviation="Example container condition.",
                report_statement="Example recorded deviation.",
            )
        return add(
            accession_id=accession.pk,
            subject=accession.subjects.get().pk,
            decision=decision,
            **fields,
        )

    return specimen


@pytest.fixture
def dashboard(client, sup):
    client.force_login(sup)

    def read():
        page = client.get(reverse("dashboard"))
        assert page.status_code == 200
        assert page.context["dashboard"].key == "supervisor"
        (panel,) = [
            item for item in page.context["figures"] if item["key"] == "accessions.receipt_outcomes"
        ]
        assert not panel["failed"]
        return page, panel["data"]

    return read


def linked_specimens(client, url):
    assert urlsplit(url).path == reverse("accessions:specimen-list")
    response = client.get(url)
    assert response.status_code == 200, url
    assert not response.context["filter_form"].errors, url
    page = response.context["page_obj"]
    return page.paginator.count, {row.pk for row in page}


def assert_month(client, month, start, end, specimens):
    assert (month["first"], month["last"]) == (start, end)
    for count, decision in OUTCOME_COUNTS.items():
        ids = {row.pk for row in specimens if decision is None or row.decision == decision}
        url = month[f"{count}_url"]
        expected_filters = {"decided_from": [start.isoformat()], "decided_to": [end.isoformat()]}
        if decision is not None:
            expected_filters["decision"] = [decision]
        assert parse_qs(urlsplit(url).query) == expected_filters
        assert month[count] == len(ids), (start, count)
        assert linked_specimens(client, url) == (len(ids), ids), url


def assert_reason(client, row, first, last, reason, specimens):
    assert row["label"] == reason.label
    ids = {specimen.pk for specimen in specimens}
    assert row["count"] == len(ids)
    assert parse_qs(urlsplit(row["url"]).query) == {
        "decided_from": [first.isoformat()],
        "decided_to": [last.isoformat()],
        "decision": [Decision.REJECTED],
        "reason": [str(reason.pk)],
    }
    assert linked_specimens(client, row["url"]) == (len(ids), ids)


def test_all_twelve_months_follow_local_leap_dst_and_year_boundaries(
    settings, at, record, leaked, dashboard, client
):
    settings.TIME_ZONE = "America/New_York"
    accepted, rejected, deviation = Decision.ACCEPTED, Decision.REJECTED, Decision.DEVIATION
    # Fixed UTC instants provide an oracle independent of the runtime day and month helpers.
    # Month 0 is December 2023 and month 13 is January 2025.
    examples = [
        (0, "2024-01-01T04:59:59.999999", accepted),
        (1, "2024-01-01T05:00:00", accepted),
        (2, "2024-03-01T04:59:59.999999", rejected),  # Leap day, last microsecond
        (3, "2024-03-01T05:00:00", deviation),
        (3, "2024-03-10T06:59:59.999999", accepted),  # 01:59:59.999999 EST
        (3, "2024-03-10T07:00:00", rejected),  # 03:00:00 EDT
        (3, "2024-04-01T03:59:59.999999", deviation),
        (4, "2024-04-01T04:00:00", accepted),
        (11, "2024-11-03T05:30:00", accepted),  # First 01:30
        (11, "2024-11-03T06:30:00", rejected),  # Second 01:30 after fallback
        (12, "2025-01-01T04:59:59.999999", rejected),
        (13, "2025-01-01T05:00:00", deviation),
    ]
    by_month = defaultdict(list)
    for month, instant, decision in examples:
        row = record(utc(instant), decision, reason=leaked)
        assert row.decided_at == utc(instant)
        by_month[month].append(row)
    at(utc("2025-01-01T05:00:00"))
    # The active request zone should not select which calendar the laboratory uses.
    with timezone.override("Pacific/Honolulu"):
        _, data = dashboard()
        assert len(data["months"]) == 12
        for month, shown in enumerate(data["months"], start=1):
            end = date(2024, month, monthrange(2024, month)[1])
            assert_month(client, shown, date(2024, month, 1), end, by_month[month])
        assert_month(client, data["previous"], date(2024, 12, 1), date(2024, 12, 31), by_month[12])
        assert_month(client, data["current"], date(2025, 1, 1), date(2025, 1, 1), by_month[13])
        (reason,) = data["previous"]["reasons"]
        assert_reason(client, reason, date(2024, 12, 1), date(2024, 12, 31), leaked, by_month[12])
    assert data["count"] == 2


def test_exact_half_up_shares_and_top_five_ties_with_utc_plus_fourteen(
    settings, at, record, leaked, dashboard, client, sup
):
    settings.TIME_ZONE = "Pacific/Kiritimati"
    before = utc("2026-01-31T09:59:59.999999")
    boundary = utc("2026-01-31T10:00:00")
    at(before)
    reasons = {
        label: create_rejection_reason(actor=sup, code=label.upper(), label=label)
        for label in ("Zulu", "Echo", "Delta", "Charlie", "Bravo", "Alpha")
    }
    last_rejection = record(before, Decision.REJECTED, reason=leaked)
    accession = last_rejection.accession
    previous = [last_rejection] + [record(before, accession=accession) for _ in range(15)]

    rejected = {
        label: [
            record(boundary, Decision.REJECTED, reason=reason, accession=accession)
            for _ in range(2 if label == "Zulu" else 1)
        ]
        for label, reason in reasons.items()
    }
    current = [
        *(row for rows in rejected.values() for row in rows),
        record(boundary, Decision.DEVIATION, accession=accession),
        *(record(boundary, accession=accession) for _ in range(8)),
    ]
    at(boundary + timedelta(minutes=5))
    page, data = dashboard()
    assert_month(client, data["previous"], date(2026, 1, 1), date(2026, 1, 31), previous)
    assert_month(client, data["current"], date(2026, 2, 1), date(2026, 2, 1), current)
    assert data["previous"]["rejected_share"] == Decimal("6.3")  # 100 / 16 = 6.25
    assert data["previous"]["deviation_share"] == Decimal("0.0")
    assert data["current"]["rejected_share"] == Decimal("43.8")
    assert data["current"]["deviation_share"] == Decimal("6.3")
    assert b"6.3%" in page.content
    assert [row["label"] for row in data["current"]["reasons"]] == [
        "Zulu",
        "Alpha",
        "Bravo",
        "Charlie",
        "Delta",
    ]
    for row in data["current"]["reasons"]:
        label = row["label"]
        assert_reason(
            client, row, date(2026, 2, 1), date(2026, 2, 1), reasons[label], rejected[label]
        )
    (reason,) = data["previous"]["reasons"]
    assert_reason(client, reason, date(2026, 1, 1), date(2026, 1, 31), leaked, [last_rejection])


def test_cancelled_derived_pending_and_corrected_decisions_across_a_year_boundary(
    settings, at, record, dashboard, client, cs, serum, leaked, unlabelled
):
    settings.TIME_ZONE = "America/New_York"
    earlier = utc("2024-12-31T21:00:00")
    parent = record(earlier)
    cancelled = record(earlier, Decision.DEVIATION)
    same_decision = record(earlier, Decision.REJECTED, reason=leaked)
    changed_decision = record(earlier)
    pending = record(utc("2025-01-01T16:00:00"), Decision.PENDING)
    later = utc("2025-01-02T16:00:00")
    at(later)

    derived = add_derived_specimen(
        actor=cs,
        parent_id=parent.pk,
        expected_revision=parent.revision,
        kind=DerivedKind.ALIQUOT,
        made_on=date(2025, 1, 2),
        specimen_type=serum,
        type_shown=serum.name,
    )
    cancelled.accession.refresh_from_db()
    cancel_accession(
        actor=cs,
        accession_id=cancelled.accession_id,
        expected_revision=cancelled.accession.revision,
        reason="Example accession was duplicated.",
    )
    same_decision = correct_specimen(
        actor=cs,
        specimen_id=same_decision.pk,
        expected_revision=same_decision.revision,
        rejection_reason=unlabelled.pk,
        reason_shown=unlabelled.label,
        reason="Example wording was selected incorrectly.",
    )
    changed_decision = correct_specimen(
        actor=cs,
        specimen_id=changed_decision.pk,
        expected_revision=changed_decision.revision,
        decision=Decision.REJECTED,
        rejection_reason=leaked.pk,
        reason_shown=leaked.label,
        rejection_note="Example condition found on a second check.",
        reason="Example repeat inspection.",
    )
    assert derived.decided_at is pending.decided_at is None
    assert same_decision.decided_at == earlier
    assert changed_decision.decided_at == later
    _, data = dashboard()
    assert_month(
        client,
        data["previous"],
        date(2024, 12, 1),
        date(2024, 12, 31),
        [parent, cancelled, same_decision],
    )
    assert_month(client, data["current"], date(2025, 1, 1), date(2025, 1, 2), [changed_decision])
    (previous_reason,) = data["previous"]["reasons"]
    (current_reason,) = data["current"]["reasons"]
    assert_reason(
        client, previous_reason, date(2024, 12, 1), date(2024, 12, 31), unlabelled, [same_decision]
    )
    assert_reason(
        client, current_reason, date(2025, 1, 1), date(2025, 1, 2), leaked, [changed_decision]
    )


def test_month_to_date_counts_match_links_during_a_midnight_rollover(
    settings, at, record, dashboard, client, leaked, monkeypatch
):
    settings.TIME_ZONE = "Pacific/Kiritimati"
    rejected = record(utc("2026-05-31T10:00:00"), Decision.REJECTED, reason=leaked)
    midnight = utc("2026-06-01T10:00:00")
    at(midnight - timedelta(microseconds=1))
    today = views.laboratory_today

    def capture_day_before_the_next_decisions():
        day = today()
        # The request has its date. The next day's decisions arrive before it starts counting.
        record(midnight, Decision.REJECTED, reason=leaked, accession=rejected.accession)
        record(midnight, Decision.DEVIATION, accession=rejected.accession)
        return day

    monkeypatch.setattr(views, "laboratory_today", capture_day_before_the_next_decisions)
    _, data = dashboard()
    current = data["current"]
    (reason,) = current["reasons"]
    assert current["last"] == date(2026, 6, 1)
    keys = (*OUTCOME_COUNTS, "reason")
    displayed = {key: current[key] for key in OUTCOME_COUNTS} | {"reason": reason["count"]}
    urls = {key: current[f"{key}_url"] for key in OUTCOME_COUNTS} | {"reason": reason["url"]}
    listed = {key: linked_specimens(client, urls[key]) for key in keys}
    assert listed == {
        "decided": (1, {rejected.pk}),
        "rejected": (1, {rejected.pk}),
        "deviation": (0, set()),
        "reason": (1, {rejected.pk}),
    }
    assert displayed == {key: count for key, (count, _) in listed.items()}


class ReasonLinks(HTMLParser):
    def __init__(self, urls):
        super().__init__()
        self.urls = urls
        self.names = []
        self.texts = []
        self._text = None

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            link = dict(attrs)
            if link.get("href") in self.urls:
                self.names.append(link.get("aria-label"))
                self._text = []

    def handle_data(self, text):
        if self._text is not None:
            self._text.append(text)

    def handle_endtag(self, tag):
        if tag == "a" and self._text is not None:
            self.texts.append(" ".join("".join(self._text).split()))
            self._text = None


def test_the_visible_rejection_reason_count_is_part_of_its_link(
    settings, at, record, dashboard, client, leaked
):
    settings.TIME_ZONE = "America/New_York"
    instant = utc("2026-12-10T18:00:00")
    first = record(instant, Decision.REJECTED, reason=leaked)
    second = record(instant, Decision.REJECTED, reason=leaked, accession=first.accession)
    at(instant)
    page, data = dashboard()
    (reason,) = data["current"]["reasons"]
    assert_reason(client, reason, date(2026, 12, 1), date(2026, 12, 10), leaked, [first, second])
    parser = ReasonLinks({reason["url"]})
    parser.feed(page.content.decode())
    (link_text,) = parser.texts
    assert str(reason["count"]) in link_text.split(), link_text


def test_tied_counts_for_same_worded_rejection_reasons_have_distinct_link_names(
    settings, at, record, dashboard, client, sup
):
    settings.TIME_ZONE = "America/New_York"
    instant = utc("2026-12-10T18:00:00")
    at(instant)
    wording = "Example container seal failed"
    older = create_rejection_reason(actor=sup, code="SEAL1", label=wording)
    old_specimen = record(instant, Decision.REJECTED, reason=older)
    update_rejection_reason(
        actor=sup,
        reason_id=older.pk,
        expected_revision=older.revision,
        is_active=False,
        reason="Example laboratory replaced this reason code.",
    )
    replacement = create_rejection_reason(actor=sup, code="SEAL2", label=wording)
    new_specimen = record(instant, Decision.REJECTED, reason=replacement)
    page, data = dashboard()
    reasons = data["current"]["reasons"]
    assert len(reasons) == 2
    ids = {(1, frozenset({old_specimen.pk})), (1, frozenset({new_specimen.pk}))}
    assert {
        (count, frozenset(listed))
        for row in reasons
        for count, listed in [linked_specimens(client, row["url"])]
    } == ids
    parser = ReasonLinks({row["url"] for row in reasons})
    parser.feed(page.content.decode())
    assert len(parser.names) == 2 and all(parser.names)
    assert len(set(parser.names)) == 2, parser.names
