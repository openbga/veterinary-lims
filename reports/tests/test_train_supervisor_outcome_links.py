"""Cross-check the supervisor's receipt queues with reports installed and mixed release states."""

from datetime import UTC, date, datetime
from decimal import Decimal
from urllib.parse import parse_qs, urlsplit

import pytest
from django.urls import reverse
from django.utils import timezone
from django.utils.html import escape

from accessions.derived import add_derived_specimen
from accessions.models import Accession, Status
from accessions.services import cancel_accession
from accessions.specimen_models import Decision, DerivedKind
from accessions.tests.order_fixtures import order_calendar_year, place
from indicators.tests.receipt_tables import check_live_list, linked_specimens, receipt_tables
from reports.models import Kind
from reports.selectors import with_final, without_final
from reports.tests.conftest import finish, release

pytestmark = pytest.mark.django_db

NOW = datetime(2025, 6, 15, 16, tzinfo=UTC)
RISK = "accessions.deviation_unconsulted"
OUTCOMES = "accessions.receipt_outcomes"
DEVIATION_FILTERS = {
    "decision": ["deviation"],
    "consulted": ["no"],
    "cancelled": ["no"],
    "final_report": ["no"],
}


@pytest.fixture
def snapshot_time():
    return NOW.replace(year=order_calendar_year(NOW.year))


@pytest.fixture
def receipts(
    settings,
    monkeypatch,
    receive,
    rex,
    add,
    cs,
    sup,
    tech,
    releaser,
    serum,
    titre,
    make_test,
    serology,
    leaked,
    snapshot_time,
):
    settings.TIME_ZONE = "America/New_York"
    added_test = make_test("SYN-ADD", "Synthetic additional test", serology, [], [serum], actor=sup)
    pending_test = make_test("SYN-PEND", "Synthetic pending test", serology, [], [serum], actor=sup)

    def on(month, day):
        moment = snapshot_time.replace(month=month, day=day)
        monkeypatch.setattr(timezone, "now", lambda: moment)
        return moment

    def new_accession(reference, month, day, *, consulted=False):
        moment = on(month, day)
        accession = receive(
            animals=[rex],
            collected_on=moment.date(),
            received_at=moment,
            client_reference=reference,
        )
        received = add(
            accession_id=accession.pk,
            subject=accession.subjects.get().pk,
            decision=Decision.DEVIATION,
            deviation="Synthetic arrival condition.",
            report_statement="Synthetic receipt deviation.",
            client_consulted=consulted,
        )
        return accession, received

    def add_rejection(accession):
        return add(
            accession_id=accession.pk,
            subject=accession.subjects.get().pk,
            decision=Decision.REJECTED,
            rejection_reason=leaked.pk,
            rejection_note="Synthetic container leak.",
        )

    reopened, reopened_deviation = new_accession("SYN-REOPENED", 5, 1)
    old_rejection = add_rejection(reopened)
    derived = add_derived_specimen(
        actor=cs,
        parent_id=reopened_deviation.pk,
        expected_revision=reopened_deviation.revision,
        specimen_type=serum,
        type_shown=serum.name,
        kind=DerivedKind.ALIQUOT,
        made_on=date(snapshot_time.year, 5, 1),
    )
    _unreported_accession, unreported = new_accession("SYN-UNREPORTED", 5, 20)
    cancelled, cancelled_deviation = new_accession("SYN-CANCELLED", 6, 2)
    cancel_accession(
        actor=cs,
        accession_id=cancelled.pk,
        expected_revision=cancelled.revision,
        reason="Synthetic duplicate submission.",
    )
    _consulted_accession, consulted = new_accession("SYN-CONSULTED", 6, 3, consulted=True)

    final, final_deviation = new_accession("SYN-FINAL", 6, 4)
    new_rejection = add_rejection(final)
    accepted = add(
        accession_id=final.pk,
        subject=final.subjects.get().pk,
        decision=Decision.ACCEPTED,
    )
    preliminary, preliminary_deviation = new_accession("SYN-PRELIMINARY", 6, 5)

    on(snapshot_time.month, snapshot_time.day)
    for specimen in (reopened_deviation, final_deviation, preliminary_deviation):
        finish(place(tech, specimen, titre)[0], tech, releaser)
    assert release(releaser, reopened).version.kind == Kind.FINAL
    assert release(releaser, final).version.kind == Kind.FINAL
    reopened_orders = place(tech, reopened_deviation, added_test, pending_test)
    finish(
        next(order for order in reopened_orders if order.test_id == added_test.pk), tech, releaser
    )
    assert release(releaser, reopened).version.kind == Kind.PRELIMINARY
    pending = place(tech, preliminary_deviation, pending_test)[0]
    assert release(releaser, preliminary).version.kind == Kind.PRELIMINARY
    reopened.refresh_from_db()
    assert reopened.status == Status.PRELIMINARY

    return {
        "preliminary": preliminary_deviation,
        "unreported": unreported,
        "final": final_deviation,
        "reopened": reopened_deviation,
        "cancelled": cancelled_deviation,
        "consulted": consulted,
        "derived": derived,
        "accepted": accepted,
        "older_rejection": old_rejection,
        "current_rejection": new_rejection,
        "pending_order": pending,
    }


def supervisor_dashboard(client):
    response = client.get(reverse("dashboard"))
    assert response.status_code == 200
    assert response.context["dashboard"].key == "supervisor"
    figures = {row["key"]: row for row in response.context["figures"]}
    assert not figures[RISK]["failed"] and not figures[OUTCOMES]["failed"]
    return response, figures


def expect_specimens(client, url, count, expected):
    response = client.get(url)
    assert response.status_code == 200, url
    assert not response.context["filter_form"].errors, url
    page = response.context["page_obj"]
    assert page.paginator.count == count == len(expected), url
    assert {row.pk for row in page} == {row.pk for row in expected}, url


def assert_risk(client, status_page, risk, expected):
    assert risk["group"] == "risk"
    assert parse_qs(urlsplit(risk["url"]).query) == DEVIATION_FILTERS
    assert "have no final report" in risk["definition"]
    assert f'href="{escape(risk["url"])}"'.encode() in status_page.content
    assert risk["oldest_at"] == min(specimen.decided_at for specimen in expected)
    expect_specimens(client, risk["url"], risk["count"], expected)


def test_the_supervisor_risk_queue_tracks_any_final_version_instead_of_live_status(
    client, sup, receipts, releaser, tech
):
    final = [receipts[key] for key in ("final", "reopened")]
    no_final = [receipts[key] for key in ("preliminary", "unreported", "cancelled", "consulted")]
    mixed = Accession.objects.filter(pk__in=[row.accession_id for row in [*final, *no_final]])
    assert set(with_final(mixed).values_list("pk", flat=True)) == {
        row.accession_id for row in final
    }
    assert set(without_final(mixed).values_list("pk", flat=True)) == {
        row.accession_id for row in no_final
    }

    client.force_login(sup)
    page, figures = supervisor_dashboard(client)
    preliminary, unreported = receipts["preliminary"], receipts["unreported"]
    assert_risk(client, page, figures[RISK], [preliminary, unreported])
    path = reverse("accessions:specimen-list")
    for value, expected in (("yes", final), ("no", no_final)):
        expect_specimens(
            client, f"{path}?decision=deviation&final_report={value}", len(expected), expected
        )

    finish(receipts["pending_order"], tech, releaser)
    assert release(releaser, preliminary.accession).version.kind == Kind.FINAL
    after, figures_after = supervisor_dashboard(client)
    assert_risk(client, after, figures_after[RISK], [unreported])
    assert figures_after[OUTCOMES]["data"] == figures[OUTCOMES]["data"]


def test_outcome_links_keep_released_cancelled_and_consulted_rows_in_their_months(
    client, sup, receipts, leaked, snapshot_time
):
    today = snapshot_time.date()
    client.force_login(sup)
    dashboard, figures = supervisor_dashboard(client)
    summary = figures[OUTCOMES]["data"]
    assert f'href="{summary["url"]}#deviation"'.encode() in dashboard.content
    dashboard = client.get(summary["url"])
    data = receipt_tables(dashboard)
    previous_decided = [receipts[key] for key in ("reopened", "unreported", "older_rejection")]
    current_decided = [
        receipts[key]
        for key in (
            "preliminary",
            "final",
            "cancelled",
            "consulted",
            "accepted",
            "current_rejection",
        )
    ]
    assert summary["count"] == len(current_decided)
    assert sum(c.totals["decisions"] for c in dashboard.context["columns"]) == (
        len(previous_decided) + len(current_decided)
    )
    assert data["current"]["deviation_share"] == Decimal("66.7")
    assert data["previous"]["rejected_share"] == Decimal("33.3")
    assert data["months"][-1]["first"] == data["previous"]["first"] == date(today.year, 5, 1)

    for month, start, end, expected in (
        (data["current"], date(today.year, 6, 1), today, current_decided),
        (data["previous"], date(today.year, 5, 1), date(today.year, 5, 31), previous_decided),
        (data["months"][-1], date(today.year, 5, 1), date(today.year, 5, 31), previous_decided),
    ):
        assert (month["first"], month["last"]) == (start, end)
        for field in ("decided", "rejected", "deviation"):
            url = month[f"{field}_url"]
            filters = {"decided_from": [start.isoformat()], "decided_to": [end.isoformat()]}
            if field != "decided":
                filters["decision"] = [field]
            check_live_list(client, url, filters)
            assert f'href="{escape(url)}"'.encode() in dashboard.content
            selected = [row for row in expected if field == "decided" or row.decision == field]
            assert linked_specimens(client, url) == (month[field], {row.pk for row in selected})

    for key, specimen in (
        ("current", receipts["current_rejection"]),
        ("previous", receipts["older_rejection"]),
    ):
        (reason,) = data[key]["reasons"]
        assert reason["code"] == leaked.code
        url = reason["url"]
        check_live_list(
            client,
            url,
            {
                "decided_from": [data[key]["first"].isoformat()],
                "decided_to": [data[key]["last"].isoformat()],
                "decision": ["rejected"],
                "reason": [str(leaked.pk)],
            },
        )
        assert f'href="{escape(url)}"'.encode() in dashboard.content
        assert linked_specimens(client, url) == (reason["count"], {specimen.pk})
