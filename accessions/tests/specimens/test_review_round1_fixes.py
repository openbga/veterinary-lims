"""Tests beside the fixes of the specimens review, round 1 (S-01, S-02, S-03, Q03): the
accession's collection date a form showed is a claim the save compares under the accession's
lock; a correction of the accession keeps its specimens' own dates consistent; the history names a
specimen type as it was then. Synthetic data only."""

import datetime
import re

import pytest
from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils import timezone

from accessions.days import laboratory_date
from accessions.services import correct_accession
from accessions.specimen_models import Specimen
from accessions.specimens import correct_specimen
from catalog.services import update_specimen_type
from core.models import AuditEvent


def shown(client, url):
    page = client.get(url).content.decode()
    return re.search(r'name="shown" value="([^"]+)"', page).group(1)


def move_collection(cs, accession, day, reason="Collection date misread"):
    accession.refresh_from_db()
    return correct_accession(
        actor=cs,
        accession_id=accession.pk,
        expected_revision=accession.revision,
        reason=reason,
        collected_on=day,
    )


# --- S-01: the accession's collection date the form showed -------------------------------------


@pytest.mark.django_db
def test_a_date_given_without_the_accessions_date_shown_saves_nothing(add, accession):
    other = accession.collected_on - datetime.timedelta(days=1)
    with pytest.raises(ValidationError) as refused:
        add(collected_on=other, collected_shown=None)
    assert "collected_on" in refused.value.message_dict
    assert not Specimen.objects.exists()


@pytest.mark.django_db
def test_a_date_given_against_an_older_accession_date_saves_nothing(add, cs, accession):
    drawn = accession.collected_on
    move_collection(cs, accession, drawn - datetime.timedelta(days=2))
    with pytest.raises(ValidationError, match="collection date is now"):
        add(collected_on=drawn, collected_shown=drawn)
    assert not Specimen.objects.exists()


@pytest.mark.django_db
def test_a_correction_with_a_stale_accession_date_saves_nothing(add, cs, accession):
    specimen = add()
    drawn = accession.collected_on
    move_collection(cs, accession, drawn - datetime.timedelta(days=2))
    with pytest.raises(ValidationError, match="collection date is now"):
        correct_specimen(
            actor=cs,
            specimen_id=specimen.pk,
            expected_revision=1,
            reason="Two tubes",
            containers=2,
            collected_on=drawn,
            collected_shown=drawn,
        )
    stored = Specimen.objects.get()
    assert (stored.containers, stored.collected_on, stored.revision) == (1, None, 1)


@pytest.mark.django_db
def test_a_correction_without_a_date_needs_no_claim_and_leaves_the_date(add, cs, accession):
    own = accession.collected_on - datetime.timedelta(days=1)
    specimen = add(collected_on=own)
    corrected = correct_specimen(
        actor=cs, specimen_id=specimen.pk, expected_revision=1, reason="Two tubes", containers=2
    )
    assert (corrected.containers, corrected.collected_on) == (2, own)


@pytest.mark.django_db
def test_the_add_page_refused_for_a_stale_date_keeps_the_typing_and_saves_on_the_next_try(
    client, cs, accession, serum
):
    client.force_login(cs)
    url = reverse("accessions:specimen-add", args=[accession.pk])
    drawn = accession.collected_on
    data = {
        "subject": accession.subjects.get().pk,
        "specimen_type": serum.pk,
        "containers": "3",
        "collected_on": drawn.isoformat(),
        "coolant_state": "cold",
        "decision": "accepted",
        "shown": shown(client, url),
    }
    corrected = move_collection(cs, accession, drawn - datetime.timedelta(days=2))
    response = client.post(url, data)
    assert response.status_code == 200
    form = response.context["form"]
    assert "collected_on" in form.errors
    assert form.data["containers"] == "3"
    assert corrected.collected_on.isoformat() in str(form.errors["collected_on"])
    assert not Specimen.objects.exists()
    # Drawn again, the page claims the accession's date as it is now; saving the accession's date
    # stores none of its own.
    page = response.content.decode()
    data["shown"] = re.search(r'name="shown" value="([^"]+)"', page).group(1)
    data["collected_on"] = corrected.collected_on.isoformat()
    assert client.post(url, data).status_code == 302
    stored = Specimen.objects.get()
    assert (stored.containers, stored.collected_on) == (3, None)


# --- S-02: a day of receipt before a specimen's own collection date ----------------------------


@pytest.mark.django_db
def test_moving_receipt_before_a_specimens_own_date_is_refused_naming_it(
    cs, receive, rex, add, today
):
    received = timezone.now()
    accession = receive(
        animals=[rex], collected_on=today - datetime.timedelta(days=5), received_at=received
    )
    own = laboratory_date(received) - datetime.timedelta(days=1)
    specimen = add(accession_id=accession.pk, subject=accession.subjects.get().pk, collected_on=own)
    with pytest.raises(ValidationError) as refused:
        correct_accession(
            actor=cs,
            accession_id=accession.pk,
            expected_revision=accession.revision,
            reason="Receipt time typed wrong",
            received_at=received - datetime.timedelta(days=3),
        )
    assert specimen.code in str(refused.value.message_dict["received_at"])
    accession.refresh_from_db()
    assert (accession.revision, accession.received_at) == (1, received)
    assert not AuditEvent.objects.filter(action="accession.corrected").exists()


@pytest.mark.django_db
def test_moving_receipt_to_the_specimens_own_day_is_accepted(cs, receive, rex, add, today):
    received = timezone.now()
    accession = receive(
        animals=[rex], collected_on=today - datetime.timedelta(days=5), received_at=received
    )
    own = laboratory_date(received) - datetime.timedelta(days=1)
    add(accession_id=accession.pk, subject=accession.subjects.get().pk, collected_on=own)
    corrected = correct_accession(
        actor=cs,
        accession_id=accession.pk,
        expected_revision=accession.revision,
        reason="Receipt time typed wrong",
        received_at=received - datetime.timedelta(days=1),
    )
    assert laboratory_date(corrected.received_at) >= own


# --- S-03: an own date the corrected collection date now equals --------------------------------


@pytest.mark.django_db
def test_an_own_date_equal_to_the_corrected_date_is_cleared_and_recorded(
    cs, receive, rex, add, today
):
    accession = receive(animals=[rex], collected_on=today - datetime.timedelta(days=5))
    own = today - datetime.timedelta(days=3)
    other = today - datetime.timedelta(days=4)
    subject = accession.subjects.get().pk
    follows = add(accession_id=accession.pk, subject=subject, collected_on=own)
    keeps = add(accession_id=accession.pk, subject=subject, collected_on=other)
    move_collection(cs, accession, own, reason="Date on the form read wrong")
    follows.refresh_from_db()
    keeps.refresh_from_db()
    assert (follows.collected_on, follows.revision) == (None, 2)
    assert (keeps.collected_on, keeps.revision) == (other, 1)
    event = AuditEvent.objects.get(object_id=str(follows.pk), action="specimen.corrected")
    assert event.before["collected_on"] == own.isoformat()
    assert event.after["collected_on"] is None
    assert "Date on the form read wrong" in event.reason
    assert not AuditEvent.objects.filter(
        object_id=str(keeps.pk), action="specimen.corrected"
    ).exists()


@pytest.mark.django_db
def test_a_correction_of_other_details_leaves_the_specimens_alone(cs, receive, rex, add, today):
    accession = receive(animals=[rex], collected_on=today - datetime.timedelta(days=5))
    own = today - datetime.timedelta(days=3)
    specimen = add(accession_id=accession.pk, subject=accession.subjects.get().pk, collected_on=own)
    correct_accession(
        actor=cs,
        accession_id=accession.pk,
        expected_revision=accession.revision,
        reason="Reference typed wrong",
        client_reference="REF-1",
    )
    specimen.refresh_from_db()
    assert (specimen.collected_on, specimen.revision) == (own, 1)


# --- Q03: a specimen type by the name it had then ----------------------------------------------


@pytest.mark.django_db
def test_the_history_names_a_type_as_it_was_then(client, cs, sup, add, serum, edta):
    specimen = add()
    correct_specimen(
        actor=cs,
        specimen_id=specimen.pk,
        expected_revision=1,
        reason="Wrong tube type",
        specimen_type=edta.pk,
        type_shown=edta.name,
    )
    was_serum, was_edta = serum.name, edta.name
    for record, name in ((serum, "Serum, renamed"), (edta, "EDTA blood, renamed")):
        update_specimen_type(
            actor=sup,
            specimen_type_id=record.pk,
            expected_revision=record.revision,
            reason="Renamed",
            name=name,
        )
    event = AuditEvent.objects.get(action="specimen.corrected")
    assert (event.before["specimen_type_name"], event.after["specimen_type_name"]) == (
        was_serum,
        was_edta,
    )
    client.force_login(cs)
    page = client.get(reverse("accessions:specimen-detail", args=[specimen.pk]))
    changes = [row for entry in page.context["history"] for row in entry["changes"]]
    assert ("Specimen type", was_serum, was_edta) in changes
