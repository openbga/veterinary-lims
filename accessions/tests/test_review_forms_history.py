"""Stale form choices, receipt attribution and preservation of the original receipt timestamp."""

import datetime as dt

import pytest
from django.urls import reverse
from django.utils import timezone

from accessions.models import Accession
from accessions.services import correct_accession
from core.models import AuditEvent

from .test_views import correct_data, receive_data, receive_url

pytestmark = pytest.mark.django_db


@pytest.mark.parametrize(
    "field", ["submitter", "owner", "submitter_site", "veterinarian", "bill_to", "animals"]
)
def test_rejected_selection_preserves_typed_receipt(
    field, client, cs, clinic, site, vet, rex, farm, other
):
    url = receive_url(clinic, owner=farm.pk)
    client.force_login(cs)
    assert client.get(url).status_code == 200
    reference = "Review-unchanged-draft"
    data = receive_data(
        cs,
        clinic,
        timezone.now(),
        client_reference=reference,
        submitter_site=site.pk,
        veterinarian=vet.pk,
        bill_to=other.pk,
        animals=[rex.pk],
    )
    choice = dict(
        submitter=clinic,
        owner=farm,
        submitter_site=site,
        veterinarian=vet,
        bill_to=other,
        animals=rex,
    )[field]
    type(choice).objects.filter(pk=choice.pk).update(is_active=False)
    response = client.post(url, data)
    assert response.status_code == 200
    assert field in response.context["form"].errors
    assert not Accession.objects.exists()
    assert reference in response.content.decode()


def test_historical_receiver_can_stay_on_unrelated_correction(client, cs, make_user, rex, receive):
    receiver = make_user("historical-receiver", "client_services")
    row = receive(animals=[rex.pk], received_by=receiver)
    receiver.is_active = False
    receiver.save(update_fields=["is_active"])
    client.force_login(cs)
    response = client.post(
        reverse("accessions:correct", args=[row.pk]),
        correct_data(row, client_reference="Revised reference"),
    )
    assert response.status_code == 302, response.context["form"].errors
    row.refresh_from_db()
    assert (row.client_reference, row.received_by_id) == ("Revised reference", receiver.pk)


def test_receiver_chooser_excludes_people_who_cannot_be_recorded(client, cs, clinic, make_user):
    nonreceiver = make_user("unassigned-person")
    client.force_login(cs)
    response = client.get(receive_url(clinic))
    offered = response.context["form"].fields["received_by"].queryset
    assert offered.filter(pk=cs.pk).exists()
    assert not offered.filter(pk=nonreceiver.pk).exists()


def test_history_keeps_original_instant_at_database_precision(cs, receive, rex):
    moment = dt.datetime(2025, 3, 12, 18, 33, 1, 987654, dt.UTC)
    row = receive(animals=[rex.pk], collected_on=moment.date(), received_at=moment)
    correct_accession(
        actor=cs,
        accession_id=row.pk,
        expected_revision=1,
        reason="Correct receipt time",
        received_at=moment + dt.timedelta(minutes=15),
    )
    receipt = AuditEvent.objects.get(action="accession.received")
    change = AuditEvent.objects.get(action="accession.corrected")
    for payload in [receipt.after, change.before]:
        assert dt.datetime.fromisoformat(payload["received_at"]) == moment


@pytest.mark.parametrize("operation", ["receive", "correct", "cancel"])
def test_protected_values_repeated_in_submission_text_stay_out_of_history(
    operation, cs, receive, rex, vet
):
    from accessions.services import cancel_accession

    name = "Morgan Reviewfixture"
    licence = "SYN-RV-74021"
    history = f"Owner {name} requests a call. Contact the referring vet at {vet.email}."
    reason = f"Received a second form signed under licence {licence}."
    record = receive(
        animals=[rex.pk],
        owner_name=name,
        veterinarian=vet,
        veterinarian_licence=licence,
        history=history if operation == "receive" else "",
    )
    if operation == "correct":
        correct_accession(
            actor=cs, accession_id=record.pk, expected_revision=1, reason=reason, history=history
        )
    elif operation == "cancel":
        cancel_accession(actor=cs, accession_id=record.pk, expected_revision=1, reason=reason)
    actions = {
        "receive": "accession.received",
        "correct": "accession.corrected",
        "cancel": "accession.cancelled",
    }
    event = AuditEvent.objects.get(object_type="accessions.accession", action=actions[operation])
    # Ruling H03: the fields that hold a person's name or details (the licence number and the
    # owner's name) are kept out of the history; the clinical history and the reasons are
    # recorded as written, so their earlier wording stays in the history. The forms ask people
    # not to repeat a person's name or contact details there.
    states = [state for state in (event.before, event.after) if state]
    for state in states:
        assert "veterinarian_licence" not in state and "owner_name" not in state
    if operation == "receive":
        assert event.after["history"] == history
        assert event.after["veterinarian_licence_given"] and event.after["owner_name_given"]
    elif operation == "correct":
        assert (event.before["history"], event.after["history"]) == ("", history)
        assert event.reason == reason
    else:
        assert event.reason == reason
        assert licence not in str(states) and name not in str(states)


def test_the_forms_ask_people_not_to_repeat_personal_details_in_kept_text(cs, receive, rex):
    from accessions.forms import CancelForm, CorrectForm, NumberingForm, ReceiveForm
    from accessions.models import PERSON_NOTE

    row = receive(animals=[rex.pk])
    receipt = ReceiveForm(submitter=row.submitter)
    assert PERSON_NOTE in receipt.fields["history"].help_text
    correction = CorrectForm(instance=row)
    for name in ("history", "reason"):
        assert PERSON_NOTE in correction.fields[name].help_text
    assert PERSON_NOTE in CancelForm().fields["reason"].help_text
    assert PERSON_NOTE in NumberingForm().fields["reason"].help_text


def test_inline_receipt_service_uses_owner_and_age_anchor_from_submission(receive, clinic, dog):
    from decimal import Decimal

    collected = dt.date(2025, 5, 14)
    row = receive(
        collected_on=collected,
        owner_name="Robin Fixture",
        new_animals=[
            dict(
                species=dog,
                client_id=clinic.pk,
                owner_name="Different Fixture",
                estimated_age_value=Decimal("10.00"),
                estimated_age_unit="days",
                estimated_age_given_on=collected + dt.timedelta(days=2),
            )
        ],
    )
    subject = row.subjects.select_related("animal").get()
    assert (subject.animal.owner_name, subject.animal.estimated_age_given_on, subject.age_days) == (
        row.owner_name,
        collected,
        Decimal("10"),
    )
