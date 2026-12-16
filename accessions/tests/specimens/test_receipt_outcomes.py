"""Receipt outcomes on Laboratory indicators: counted
by the laboratory's calendar month of each specimen's current decision, with shares to one decimal
place, the five most used rejection reasons, twelve whole months, and every count equal to the
Specimens list its link opens."""

import datetime
from decimal import Decimal

import pytest
from django.urls import reverse
from django.utils import timezone

from accessions.days import day_start
from accessions.services import cancel_accession
from accessions.specimen_models import RejectionReason
from accessions.specimens import correct_specimen
from indicators.tests.receipt_tables import receipt_tables

pytestmark = pytest.mark.django_db

# Wednesday 2026-12-16, 15:00 in New York (the laboratory's zone in the settings).
NOW = day_start(datetime.date(2026, 12, 16)) + datetime.timedelta(hours=15)


@pytest.fixture
def at(monkeypatch):
    """Run what follows as if it were `moment` (a laboratory-zone instant), then back to NOW."""

    def move(moment):
        monkeypatch.setattr(timezone, "now", lambda: moment)

    move(NOW)
    return move


def lab(day, hour=12, minute=0):
    return day_start(day) + datetime.timedelta(hours=hour, minutes=minute)


@pytest.fixture
def decided(at, add, receive, rex, leaked, unlabelled, cs):
    """Decisions spread over December (current), November (previous) and earlier."""

    def specimen(moment, **decision):
        at(moment)
        accession = receive(
            animals=[rex],
            received_at=moment - datetime.timedelta(hours=1),
            collected_on=(moment - datetime.timedelta(hours=1)).date(),
        )
        made = add(accession_id=accession.pk, subject=accession.subjects.get().pk, **decision)
        at(NOW)
        return made

    accepted = {"decision": "accepted"}
    rejected = {"decision": "rejected", "rejection_reason": leaked.pk, "rejection_note": "Empty."}
    deviation = {
        "decision": "deviation",
        "deviation": "Warm.",
        "report_statement": "Counts may be affected.",
    }
    records = {
        # December: 3 decided, 1 rejected (leaked), 1 deviation; one decided at 00:10 on the 1st
        # in the laboratory's zone (still November in UTC-8 terms, December here).
        "dec_first_minute": specimen(lab(datetime.date(2026, 12, 1), 0, 10), **accepted),
        "dec_rejected": specimen(lab(datetime.date(2026, 12, 10)), **rejected),
        "dec_deviation": specimen(lab(datetime.date(2026, 12, 15)), **deviation),
        # November: 4 decided, 2 rejected (leaked twice), 0 deviation; one at 23:50 on the 30th.
        "nov_a": specimen(lab(datetime.date(2026, 11, 3)), **accepted),
        "nov_b": specimen(lab(datetime.date(2026, 11, 12)), **rejected),
        "nov_c": specimen(lab(datetime.date(2026, 11, 20)), **rejected),
        "nov_last_minute": specimen(lab(datetime.date(2026, 11, 30), 23, 50), **accepted),
        # Earlier: a month in the table only.
        "jul": specimen(lab(datetime.date(2026, 7, 7)), **rejected),
        # Not decided: never counted.
        "pending": specimen(lab(datetime.date(2026, 12, 14))),
    }
    return records


def outcomes(client, make_user):
    client.force_login(make_user("outcomes-sup", "supervisor"))
    response = client.get(reverse("dashboard"))
    assert response.context["dashboard"].key == "supervisor"
    (panel,) = [f for f in response.context["figures"] if f["key"] == "accessions.receipt_outcomes"]
    assert not panel["failed"]
    page = client.get(panel["data"]["url"])
    data = receipt_tables(page)
    for key in ("rejected_share", "deviation_share"):
        assert panel["data"]["current"][key] == data["current"][key]
    return page, data


def listed(client, url):
    response = client.get(url)
    assert response.status_code == 200
    return response.context["page_obj"].paginator.count


def test_this_month_and_last_by_the_laboratorys_calendar(client, make_user, decided):
    response, data = outcomes(client, make_user)
    current, previous = data["current"], data["previous"]
    assert current["first"] == datetime.date(2026, 12, 1) and current["last"] == NOW.date()
    assert previous["first"] == datetime.date(2026, 11, 1)
    assert previous["last"] == datetime.date(2026, 11, 30)
    assert (current["decided"], current["rejected"], current["deviation"]) == (3, 1, 1)
    assert current["rejected_share"] == Decimal("33.3")
    assert current["deviation_share"] == Decimal("33.3")
    assert (previous["decided"], previous["rejected"], previous["deviation"]) == (4, 2, 0)
    assert previous["rejected_share"] == Decimal("50.0")
    assert previous["deviation_share"] == Decimal("0.0")
    assert [(r["label"], r["count"]) for r in previous["reasons"]] == [
        ("Container leaked in transit", 2)
    ]
    html = response.content.decode()
    assert "33.3%" in html and "50.0%" in html


def test_every_count_opens_the_specimens_list_with_the_same_number(client, make_user, decided):
    _, data = outcomes(client, make_user)
    links = []
    for month in (data["current"], data["previous"], *data["months"]):
        for key in ("decided", "rejected", "deviation"):
            links.append((month[key + "_url"], month[key]))
        links.extend((row["url"], row["count"]) for row in month["reasons"])
    assert len(links) >= 3 * 14
    for url, count in links:
        assert listed(client, url) == count, url


def test_twelve_whole_months_with_no_share_where_none_was_decided(client, make_user, decided):
    _, data = outcomes(client, make_user)
    months = data["months"]
    expected = [datetime.date(2025, 12, 1)] + [datetime.date(2026, n, 1) for n in range(1, 12)]
    assert [m["first"] for m in months] == expected  # whole months: not December 2026
    july = next(m for m in months if m["first"] == datetime.date(2026, 7, 1))
    assert (july["decided"], july["rejected"], july["rejected_share"]) == (1, 1, Decimal("100.0"))
    august = next(m for m in months if m["first"] == datetime.date(2026, 8, 1))
    assert august["decided"] == 0 and august["rejected_share"] is None
    chart = data["chart"]
    assert len(chart["points"]) == 3  # July, November and the current December
    assert len(chart["lines"]) == 2  # a gap between them


def test_a_corrected_decision_counts_once_in_the_month_of_the_correction(
    client, make_user, decided, cs
):
    specimen = decided["nov_a"]
    specimen.refresh_from_db()
    correct_specimen(
        actor=cs,
        specimen_id=specimen.pk,
        expected_revision=specimen.revision,
        reason="The tube had leaked after all.",
        decision="rejected",
        rejection_reason=RejectionReason.objects.get(code="LEAKED").pk,
        reason_shown="Container leaked in transit",
        rejection_note="Found leaking on the bench.",
    )
    _, data = outcomes(client, make_user)
    assert data["previous"]["decided"] == 3  # left November
    assert (data["current"]["decided"], data["current"]["rejected"]) == (4, 2)  # counted now


def test_specimens_of_cancelled_accessions_count(client, make_user, decided, cs):
    accession = decided["dec_rejected"].accession
    accession.refresh_from_db()
    cancel_accession(
        actor=cs, accession_id=accession.pk, expected_revision=accession.revision, reason="Twice"
    )
    _, data = outcomes(client, make_user)
    assert (data["current"]["decided"], data["current"]["rejected"]) == (3, 1)
    assert listed(client, data["current"]["rejected_url"]) == 1


def test_the_five_most_used_reasons(client, make_user, at, add, receive, rex):
    reasons = [
        RejectionReason.objects.create(code=f"R{n}", label=f"Example reason {n}") for n in range(7)
    ]
    accession = receive(animals=[rex])
    subject = accession.subjects.get().pk
    for index, reason in enumerate(reasons):
        for _ in range(index + 1):  # reason 6 used most
            add(
                accession_id=accession.pk,
                subject=subject,
                decision="rejected",
                rejection_reason=reason.pk,
                rejection_note="Example.",
            )
    _, data = outcomes(client, make_user)
    shown = [(r["label"], r["count"]) for r in data["current"]["reasons"]]
    assert shown == [(f"Example reason {n}", n + 1) for n in range(6, 1, -1)]


def test_a_month_with_none_decided_shows_no_share(client, make_user, at):
    response, data = outcomes(client, make_user)
    assert sum(col.totals["decisions"] for col in response.context["columns"]) == 0
    assert data["current"]["rejected_share"] is None and data["chart"] is None
    assert b"No share" in response.content
    response = client.get(reverse("dashboard"))
    assert b"no share" in response.content
    doing = next(g for g in response.context["figure_groups"] if g["key"] == "doing")
    assert doing["clear"] is True


def test_only_the_supervisor_dashboard_shows_it(client, make_user, decided):
    for role in ("technologist", "client_services", "billing", "pathologist"):
        client.force_login(make_user(f"outcomes-{role}", role))
        response = client.get(reverse("dashboard"), {"view": "supervisor"})
        keys = {f["key"] for f in response.context["figures"]}
        assert "accessions.receipt_outcomes" not in keys, role
