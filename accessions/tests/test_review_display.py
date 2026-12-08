"""Independent review of accession list, time display, and history privacy."""

import datetime
import json
import logging
from urllib.parse import parse_qs, urlsplit

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils.html import escape

from accessions.models import Accession
from accessions.services import cancel_accession, correct_accession
from animals.models import Animal
from animals.services import add_identifier
from core.models import AuditEvent

pytestmark = pytest.mark.django_db


def utc(year, month, day, hour, minute=0, second=0):
    return datetime.datetime(year, month, day, hour, minute, second, tzinfo=datetime.UTC)


def details(cs, clinic, **values):
    return {
        "received_by": cs.pk,
        "bill_to": clinic.pk,
        "received_at": "2025-06-15T09:00",
        "collected_on": "2025-06-15",
        "route": "courier",
        "priority": "routine",
        "purpose": "diagnostic",
        **values,
    }


def test_combined_search_counts_records_once_and_keeps_its_query_budget(
    client, cs, clinic, farm, rex, cow, dog, receive
):
    neighbor = Animal.objects.create(number="AN-000903", client=clinic, species=dog, name="Milo")
    add_identifier(actor=cs, animal_id=rex.pk, scheme="ear_tag", value="LOT 42 East")
    add_identifier(actor=cs, animal_id=cow.pk, scheme="ear_tag", value="LOT-42 West")
    matching = {
        "animals": [rex.pk, cow.pk, neighbor.pk],
        "owner": farm,
        "priority": "stat",
        "received_at": utc(2025, 6, 15, 15),
        "collected_on": datetime.date(2025, 6, 14),
    }
    receive(**(matching | {"priority": "routine"}))
    receive(**(matching | {"received_at": utc(2025, 6, 14, 15)}))
    receive(**(matching | {"animals": [neighbor.pk]}))
    receive(**(matching | {"animals": [rex.pk], "owner": None, "bill_to": farm}))
    cancelled = receive(**matching)
    cancel_accession(actor=cs, accession_id=cancelled.pk, expected_revision=1, reason="Duplicate")

    params = {
        "q": "lot-42",
        "status": "received",
        "priority": "stat",
        "client": str(farm.pk),
        "received_from": "2025-06-15",
        "received_to": "2025-06-15",
        "sort": "number",
        "per_page": "25",
    }
    url = reverse("accessions:list")
    client.force_login(cs)
    matches = [receive(**matching) for _ in range(3)]
    assert client.get(url, params).status_code == 200  # Save preferences before counting.
    with CaptureQueriesContext(connection) as few_queries:
        few = client.get(url, params)
    few_count = len(few_queries)
    assert few.context["page_obj"].paginator.count == 3

    matches.extend(receive(**matching) for _ in range(24))
    with CaptureQueriesContext(connection) as many_queries:
        first = client.get(url, params)
    assert len(many_queries) <= few_count
    page = first.context["page_obj"]
    assert page.paginator.count == 27 and page.paginator.num_pages == 2
    assert [record.pk for record in page] == [record.pk for record in matches[:25]]
    assert [subject.animal_id for subject in page[0].listed_subjects] == [
        rex.pk,
        cow.pk,
        neighbor.pk,
    ]
    assert b"of <strong>27</strong> accessions matching filters" in first.content

    next_params = params | {"page": "2"}
    second = client.get(url, next_params)
    assert [record.pk for record in second.context["page_obj"]] == [
        record.pk for record in matches[25:]
    ]
    assert b"of <strong>27</strong> accessions matching filters" in second.content
    detail_url = reverse("accessions:detail", args=[matches[-1].pk])
    link = second.content.decode().split(f'href="{detail_url}?list=', 1)[1].split('"', 1)[0]
    detail = client.get(f"{detail_url}?list={link}")
    assert parse_qs(urlsplit(detail.context["list_url"]).query) == {
        name: [value] for name, value in next_params.items()
    }

    invalid = client.get(url, params | {"priority": "urgent"})
    assert invalid.context["page_obj"].paginator.count == 0
    assert "priority" in invalid.context["filter_form"].errors
    assert b"These filters cannot be applied" in invalid.content
    assert all(record.number.encode() not in invalid.content for record in matches)


def test_receipt_day_and_history_use_the_laboratory_time_zone(client, cs, rex, receive, settings):
    settings.TIME_ZONE = "America/New_York"
    collected = datetime.date(2025, 11, 1)
    records = [
        receive(animals=[rex.pk], collected_on=collected, received_at=moment)
        for moment in (
            utc(2025, 11, 2, 3, 59, 59),
            utc(2025, 11, 2, 4),
            utc(2025, 11, 3, 4, 59, 59),
            utc(2025, 11, 3, 5),
        )
    ]
    client.force_login(cs)
    result = client.get(
        reverse("accessions:list"), {"received_from": "2025-11-02", "received_to": "2025-11-02"}
    )
    assert [record.pk for record in result.context["page_obj"]] == [records[2].pk, records[1].pk]
    assert b'datetime="2025-11-02T00:00:00-04:00">2025-11-02 00:00' in result.content
    assert b'datetime="2025-11-02T23:59:59-05:00">2025-11-02 23:59' in result.content

    corrected = correct_accession(
        actor=cs,
        accession_id=records[1].pk,
        expected_revision=1,
        reason="Checked the receiving desk clock",
        received_at=utc(2025, 11, 2, 8, 15),
    )
    detail = client.get(reverse("accessions:detail", args=[corrected.pk]))
    assert b'datetime="2025-11-02T03:15:00-05:00">2025-11-02 03:15' in detail.content
    assert ("Received", "2025-11-02 00:00", "2025-11-02 03:15") in detail.context["history"][-1][
        "changes"
    ]


def test_unedited_repeated_clock_time_does_not_block_a_reference_correction(
    client, cs, clinic, rex, receive, settings
):
    settings.TIME_ZONE = "America/New_York"
    moment = utc(2025, 11, 2, 6, 30, 41)  # The second 01:30 on the day clocks turn back.
    record = receive(animals=[rex.pk], collected_on=datetime.date(2025, 11, 2), received_at=moment)
    client.force_login(cs)
    url = reverse("accessions:correct", args=[record.pk])
    form = client.get(url)
    assert b'value="2025-11-02T01:30"' in form.content
    response = client.post(
        url,
        details(
            cs,
            clinic,
            received_at="2025-11-02T01:30",
            collected_on="2025-11-02",
            expected_revision=1,
            client_reference="Desk entry corrected",
            reason="Re-read the paper submission",
        ),
    )
    assert response.status_code == 302, response.context["form"].errors.as_data()
    record.refresh_from_db()
    assert record.received_at == moment
    assert record.client_reference == "Desk entry corrected"


def test_history_distinguishes_the_two_occurrences_of_a_repeated_clock_time(
    client, cs, rex, receive, settings
):
    settings.TIME_ZONE = "America/New_York"
    first, second = utc(2025, 11, 2, 5, 30), utc(2025, 11, 2, 6, 30)
    record = receive(animals=[rex.pk], collected_on=datetime.date(2025, 11, 2), received_at=first)
    correct_accession(
        actor=cs,
        accession_id=record.pk,
        expected_revision=1,
        received_at=second,
        reason="Reconciled the desk clock after the time change",
    )
    event = AuditEvent.objects.get(action="accession.corrected")
    assert datetime.datetime.fromisoformat(event.before["received_at"]) == first
    assert datetime.datetime.fromisoformat(event.after["received_at"]) == second

    client.force_login(cs)
    detail = client.get(reverse("accessions:detail", args=[record.pk]))
    ((label, before, after),) = detail.context["history"][-1]["changes"]
    assert label == "Received"
    assert "2025-11-02 01:30" in before and "2025-11-02 01:30" in after
    assert before != after


def test_names_references_history_and_reasons_render_as_plain_text(
    client, cs, clinic, rex, vet, site, receive
):
    clinic.name = "Clinic <East> & West"
    clinic.save(update_fields=["name"])
    rex.name = "Rex <Number One> & Rexie"
    rex.save(update_fields=["name"])
    vet.name = "Dr. Vale <Evening> & associates"
    vet.save(update_fields=["name"])
    site.name = "Intake <Wing A> & Wing B"
    site.save(update_fields=["name"])
    first_reference = 'Ref <North> & "A1"'
    new_reference = 'Ref <South> & "A2"'
    first_history = "First <note> & observation"
    last_history = "Updated <note> & observation"
    second_line = "Given by O'Vale"
    owner = "P. <West> & co-owner"
    corrected_because = "Compared <copy A> & copy B"
    cancelled_because = "Duplicate <copy A> & copy B"
    record = receive(
        animals=[rex.pk],
        veterinarian=vet,
        submitter_site=site,
        owner_name=owner,
        client_reference=first_reference,
        history=first_history,
    )
    correct_accession(
        actor=cs,
        accession_id=record.pk,
        expected_revision=1,
        reason=corrected_because,
        client_reference=new_reference,
        history=f"{last_history}\n{second_line}",
    )
    cancel_accession(
        actor=cs, accession_id=record.pk, expected_revision=2, reason=cancelled_because
    )
    client.force_login(cs)
    listing = client.get(reverse("accessions:list"), {"q": new_reference})
    detail = client.get(reverse("accessions:detail", args=[record.pk]))

    def assert_escaped(response, *values):
        body = response.content.decode()
        for value in values:
            assert escape(value) in body
            assert value not in body

    assert_escaped(listing, clinic.name, rex.name, new_reference)
    assert_escaped(
        detail,
        clinic.name,
        rex.name,
        vet.name,
        site.name,
        owner,
        first_reference,
        new_reference,
        first_history,
        last_history,
        second_line,
        corrected_because,
        cancelled_because,
    )
    assert f"{escape(last_history)}<br>{escape(second_line)}" in detail.content.decode()


def test_personal_details_stay_out_of_audit_and_request_logs_during_the_workflow(
    client, cs, clinic, dog, vet, make_user, caplog
):
    caplog.set_level(logging.INFO)
    vet.phone = "+1-202-555-0167"
    vet.save(update_fields=["phone"])
    other_vet = clinic.contacts.create(
        name="Synthetic After-hours Veterinarian",
        email="after-hours-vet@clinic.example.invalid",
        phone="+1-202-555-0178",
    )
    admin = make_user("numbering-admin", "admin", first_name="Synthetic", last_name="Operator")
    owners = ("Quinn Fictional Owner", "Vale Fictional Owner")
    licences = ("SYN-LIC-3187", "SYN-LIC-9152")
    correction_reason = "Read the second intake copy"
    cancellation_reason = "Confirmed that the submission was duplicate"
    numbering_reason = "Change the laboratory number format"
    reference = "SYNTHETIC-DESK-REFERENCE-V4"

    client.force_login(cs)
    received = client.post(
        reverse("accessions:receive", query={"submitter": clinic.pk}),
        details(
            cs,
            clinic,
            veterinarian=vet.pk,
            veterinarian_licence=licences[0],
            owner_name=owners[0],
            client_reference=reference,
            **{
                "animal-TOTAL_FORMS": "1",
                "animal-INITIAL_FORMS": "0",
                "animal-0-client": clinic.pk,
                "animal-0-species": dog.pk,
                "animal-0-sex": "female",
                "animal-0-name": "Synthetic New Animal",
            },
        ),
    )
    assert received.status_code == 302
    record = Accession.objects.get()
    assert record.subjects.get().animal.owner_name == owners[0]

    corrected = client.post(
        reverse("accessions:correct", args=[record.pk]),
        details(
            cs,
            clinic,
            expected_revision=1,
            veterinarian=other_vet.pk,
            veterinarian_licence=licences[1],
            owner_name=owners[1],
            client_reference=reference,
            reason=correction_reason,
        ),
    )
    cancelled = client.post(
        reverse("accessions:cancel", args=[record.pk]),
        {"expected_revision": 2, "reason": cancellation_reason},
    )
    client.force_login(admin)
    numbered = client.post(
        reverse("accessions:numbering"),
        {"expected_revision": 1, "number_prefix": "LAB", "reason": numbering_reason},
    )
    assert [response.status_code for response in (corrected, cancelled, numbered)] == [302] * 3
    searched = client.get(reverse("accessions:list"), {"q": reference})
    assert [item.pk for item in searched.context["page_obj"]] == [record.pk]

    events = AuditEvent.objects.filter(
        request_ref__in=[
            response["X-Request-ID"]
            for response in (
                received,
                corrected,
                cancelled,
                numbered,
            )
        ]
    )
    assert list(events.values_list("action", flat=True)) == [
        "animal.created",
        "accession.received",
        "accession.corrected",
        "accession.cancelled",
        "accession_numbering.updated",
    ]
    for action, response, actor, reason in (
        ("accession.received", received, cs, ""),
        ("accession.corrected", corrected, cs, correction_reason),
        ("accession.cancelled", cancelled, cs, cancellation_reason),
        ("accession_numbering.updated", numbered, admin, numbering_reason),
    ):
        event = events.get(action=action)
        assert (event.request_ref, event.actor_id, event.reason) == (
            response["X-Request-ID"],
            actor.pk,
            reason,
        )
    receipt = events.get(action="accession.received")
    assert receipt.after["owner_name_given"] is True
    assert receipt.after["veterinarian_licence_given"] is True
    correction = events.get(action="accession.corrected")
    assert correction.after["owner_name_changed"] is True
    assert correction.after["veterinarian_licence_changed"] is True

    personal_values = (
        *owners,
        *licences,
        vet.name,
        vet.email,
        vet.phone,
        other_vet.name,
        other_vet.email,
        other_vet.phone,
        cs.email,
        admin.email,
    )
    audit_text = json.dumps(list(events.values_list("before", "after", "reason")))
    for value in personal_values:
        assert value not in audit_text
        assert value not in caplog.text
    for value in (reference, correction_reason, cancellation_reason, numbering_reason):
        assert value not in caplog.text
    logged_ids = {
        entry.request_id for entry in caplog.records if entry.name == "veterinary_lims.request"
    }
    assert {
        response["X-Request-ID"]
        for response in (
            received,
            corrected,
            cancelled,
            numbered,
            searched,
        )
    } <= logged_ids
