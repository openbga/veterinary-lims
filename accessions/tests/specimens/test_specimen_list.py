"""The Specimens list (accessions.specimen_list): received specimens with their receipt decisions,
read by every staff role, with its filters in the laboratory's days and its search."""

import datetime

import pytest
from django.urls import reverse
from django.utils import timezone

from accessions.days import day_start, laboratory_today
from accessions.services import cancel_accession
from accessions.specimen_list import SPECIMEN_LIST
from accessions.specimen_selectors import received_specimens
from accessions.specimens import decide_specimen
from accounts.roles import ROLES

pytestmark = pytest.mark.django_db

URL = reverse("accessions:specimen-list")


def codes(response):
    assert response.status_code == 200
    return sorted(specimen.code for specimen in response.context["page_obj"])


@pytest.fixture
def reader(client, make_user):
    client.force_login(make_user("list-reader", "technologist"))
    return client


@pytest.fixture
def specimens(add, leaked, accession, receive, rex, edta):
    """One of each decision on the dog's accession, and a pending one on a cancelled accession."""
    pending = add()
    accepted = add(decision="accepted")
    consulted = add(
        decision="deviation",
        deviation="Under-filled tube.",
        client_consulted=True,
        client_asked=True,
        report_statement="Indices may read low.",
    )
    unconsulted = add(
        specimen_type=edta.pk,
        decision="deviation",
        deviation="Haemolysed.",
        report_statement="Potassium may read high.",
    )
    rejected = add(decision="rejected", rejection_reason=leaked.pk, rejection_note="Arrived empty.")
    gone = receive(animals=[rex])
    abandoned = add(accession_id=gone.pk, subject=gone.subjects.get().pk)
    gone.refresh_from_db()
    cancel_accession(
        actor=gone.created_by,
        accession_id=gone.pk,
        expected_revision=gone.revision,
        reason="Received twice",
    )
    return {
        "pending": pending,
        "accepted": accepted,
        "consulted": consulted,
        "unconsulted": unconsulted,
        "rejected": rejected,
        "abandoned": abandoned,
    }


def _codes(*records):
    return sorted(record.code for record in records)


def test_every_staff_role_reads_the_list(client, make_user, specimens):
    for role in ROLES:
        client.force_login(make_user(f"list-{role}", role))
        assert len(codes(client.get(URL))) == len(specimens), role


def test_no_role_portal_and_anonymous_get_nothing(client, make_user, clinic, other, specimens):
    for user in (
        make_user("list-norole"),
        make_user("list-portal-own", client=clinic),
        make_user("list-portal-other", client=other),
    ):
        client.force_login(user)
        assert client.get(URL).status_code in (403, 404), user.username
    client.logout()
    response = client.get(URL)
    assert response.status_code == 302 and "login" in response["Location"]


def test_the_columns(reader, specimens, accession):
    response = reader.get(URL)
    html = response.content.decode()
    rejected = specimens["rejected"]
    assert f'href="{reverse("accessions:specimen-detail", args=[rejected.pk])}"' in html
    assert f'href="{reverse("accessions:detail", args=[accession.pk])}"' in html
    for text in (
        rejected.code,
        accession.number,
        rejected.subject.animal.number,
        "Container leaked in transit",
        "Accepted with a deviation",
        "Not decided yet",
        "Client not consulted",
        "Cancelled",
    ):
        assert text in html, text


@pytest.mark.parametrize(
    "params, expected",
    [
        ({"decision": "pending"}, ("pending", "abandoned")),
        ({"decision": "pending", "cancelled": "no"}, ("pending",)),
        ({"cancelled": "yes"}, ("abandoned",)),
        ({"decision": "accepted"}, ("accepted",)),
        ({"decision": "testable"}, ("accepted", "consulted", "unconsulted")),
        ({"decision": "rejected"}, ("rejected",)),
        ({"decision": "deviation", "consulted": "no"}, ("unconsulted",)),
        ({"consulted": "yes"}, ("consulted",)),
    ],
)
def test_the_filters(reader, specimens, params, expected):
    assert codes(reader.get(URL, params)) == _codes(*(specimens[name] for name in expected))


def test_the_reason_filter_includes_a_retired_reason(reader, specimens, leaked, unlabelled):
    assert codes(reader.get(URL, {"reason": leaked.pk})) == _codes(specimens["rejected"])
    assert codes(reader.get(URL, {"reason": unlabelled.pk})) == []
    leaked.is_active = False
    leaked.save(update_fields=["is_active"])
    assert codes(reader.get(URL, {"reason": leaked.pk})) == _codes(specimens["rejected"])


def test_search_by_identifier_accession_and_animal(reader, specimens, accession):
    rejected = specimens["rejected"]
    assert codes(reader.get(URL, {"q": rejected.code})) == _codes(rejected)
    on_accession = codes(reader.get(URL, {"q": accession.number}))
    assert on_accession == _codes(*(s for k, s in specimens.items() if k != "abandoned"))
    assert len(codes(reader.get(URL, {"q": rejected.subject.animal.name}))) == len(specimens)
    assert codes(reader.get(URL, {"q": "no-such-specimen"})) == []


def test_received_dates_are_the_laboratorys_days(reader, add, receive, rex, today):
    """An accession received a minute before the laboratory's midnight belongs to that day,
    whatever zone the request has active."""
    day = laboratory_today() - datetime.timedelta(days=3)
    late = receive(
        animals=[rex],
        received_at=day_start(day) + datetime.timedelta(hours=23, minutes=59),
        collected_on=day,
    )
    specimen = add(accession_id=late.pk, subject=late.subjects.get().pk)
    with timezone.override("Pacific/Kiritimati"):
        on_day = codes(reader.get(URL, {"received_from": day, "received_to": day}))
        next_day = day + datetime.timedelta(days=1)
        after = codes(reader.get(URL, {"received_from": next_day, "received_to": next_day}))
    assert on_day == [specimen.code]
    assert after == []


def test_decided_dates_filter_on_the_current_decision(reader, specimens, cs):
    today = laboratory_today()
    decided = codes(reader.get(URL, {"decided_from": today, "decided_to": today}))
    assert decided == _codes(
        specimens["accepted"],
        specimens["consulted"],
        specimens["unconsulted"],
        specimens["rejected"],
    )
    pending = specimens["pending"]
    pending.refresh_from_db()
    decide_specimen(
        actor=cs,
        specimen_id=pending.pk,
        expected_revision=pending.revision,
        decision="accepted",
    )
    tomorrow = today + datetime.timedelta(days=1)
    assert codes(reader.get(URL, {"decided_from": tomorrow})) == []


@pytest.mark.parametrize(
    "params",
    [
        {"decided_from": "2026-12-10", "decided_to": "2026-12-01"},
        {"received_from": "not-a-date"},
        {"decision": "unknown"},
        {"reason": "abc"},
        {"reason": "99999999"},
        {"consulted": "maybe"},
        {"sort": "-nonsense"},
    ],
)
def test_malformed_filters_show_no_rows_and_no_server_error(reader, specimens, params):
    response = reader.get(URL, params)
    assert response.status_code in (200, 400)
    if response.status_code == 200 and "sort" not in params:
        assert codes(response) == []


@pytest.mark.parametrize(
    "sort",
    ["specimen", "-accession", "animal", "type", "-received", "decision", "-decided", "reason"],
)
def test_every_column_sorts(reader, specimens, sort):
    assert len(codes(reader.get(URL, {"sort": sort}))) == len(specimens)


def test_the_list_is_received_specimens_only():
    """The list starts from received_specimens: a specimen with no receipt decision (a derived
    one, which the derived specimens item records with no decision) is never a row."""
    sql = str(SPECIMEN_LIST.rows(None).query)
    assert '"decision" IS NOT NULL' in sql
    assert '"decision" IS NOT NULL' in str(received_specimens().query)


def test_query_count_does_not_grow_with_rows(reader, add, specimens, django_assert_max_num_queries):
    reader.get(URL)
    for _ in range(30):
        add()
    with django_assert_max_num_queries(20):
        assert len(codes(reader.get(URL))) == 25  # one page
