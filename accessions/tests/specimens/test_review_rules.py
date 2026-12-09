"""Independent review (2026-12-08, specimens): what a specimen may reference, decisions and
corrections, typed service arguments, state that changes while a form is open, and dates.
Synthetic data only."""

import datetime
import decimal
import re

import pytest
from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils import timezone

from accessions.days import laboratory_date, laboratory_today
from accessions.services import correct_accession
from accessions.specimen_models import Decision, RejectionReason, Specimen
from accessions.specimens import (
    ALREADY_DECIDED,
    COLLECTED_AFTER_RECEIPT,
    NO_CHANGE,
    NOT_UNDECIDED,
    ONLY_DEVIATION,
    ONLY_REJECTED,
    SUBJECT_NOT_ON_ACCESSION,
    correct_specimen,
    decide_specimen,
    update_rejection_reason,
)
from catalog.models import SpecimenType
from core.models import AuditEvent


def shown(client, url):
    page = client.get(url).content.decode()
    return re.search(r'name="shown" value="([^"]+)"', page).group(1)


def messages_of(error):
    return error.message_dict if hasattr(error, "message_dict") else {"__all__": error.messages}


@pytest.fixture
def other_accession(receive, rex):
    return receive(animals=[rex])


@pytest.fixture
def specimen(add):
    return add()


# --- What a specimen may reference --------------------------------------------------------------


@pytest.mark.django_db
def test_a_subject_of_another_accession_is_refused_by_service_form_and_database(
    client, cs, add, accession, other_accession, specimen, serum
):
    foreign = other_accession.subjects.get()
    with pytest.raises(ValidationError) as refused:
        add(subject=foreign.pk)
    assert messages_of(refused.value)["subject"] == [SUBJECT_NOT_ON_ACCESSION]
    with pytest.raises(ValidationError):
        add(subject=foreign)  # the instance, too
    with pytest.raises(ValidationError):
        correct_specimen(
            actor=cs, specimen_id=specimen.pk, expected_revision=1, reason="r", subject=foreign.pk
        )
    # The page: the subject list is the accession's.
    client.force_login(cs)
    url = reverse("accessions:specimen-add", args=[accession.pk])
    token = shown(client, url)
    response = client.post(
        url,
        {
            "subject": foreign.pk,
            "specimen_type": serum.pk,
            "containers": "1",
            "collected_on": accession.collected_on.isoformat(),
            "coolant_state": "cold",
            "decision": "accepted",
            "shown": token,
        },
    )
    assert response.status_code == 200 and "subject" in response.context["form"].errors
    assert Specimen.objects.count() == 1


@pytest.mark.django_db
def test_retired_type_and_reason_are_refused_when_newly_chosen(
    client, cs, sup, add, accession, specimen, serum, edta, leaked, unlabelled
):
    SpecimenType.objects.filter(pk=edta.pk).update(is_active=False)
    RejectionReason.objects.filter(pk=unlabelled.pk).update(is_active=False)
    with pytest.raises(ValidationError) as refused:
        add(specimen_type=edta.pk)
    assert "specimen_type" in messages_of(refused.value)
    with pytest.raises(ValidationError) as refused:
        add(decision="rejected", rejection_reason=unlabelled.pk, rejection_note="n")
    assert "rejection_reason" in messages_of(refused.value)
    with pytest.raises(ValidationError):
        decide_specimen(
            actor=cs,
            specimen_id=specimen.pk,
            expected_revision=1,
            decision="rejected",
            rejection_reason=unlabelled.pk,
            reason_shown=unlabelled.label,
            rejection_note="n",
        )
    with pytest.raises(ValidationError):
        correct_specimen(
            actor=cs,
            specimen_id=specimen.pk,
            expected_revision=1,
            reason="r",
            specimen_type=edta.pk,
            type_shown=edta.name,
        )
    assert Specimen.objects.get().revision == 1
    # Through the page: neither is offered, and a posted retired one is a form error.
    client.force_login(cs)
    url = reverse("accessions:specimen-add", args=[accession.pk])
    page = client.get(url).content.decode()
    assert f'value="{edta.pk}"' not in page.split('name="specimen_type"')[1].split("</select>")[0]
    token = shown(client, url)
    response = client.post(
        url,
        {
            "subject": accession.subjects.get().pk,
            "specimen_type": edta.pk,
            "containers": "1",
            "collected_on": accession.collected_on.isoformat(),
            "coolant_state": "cold",
            "decision": "accepted",
            "shown": token,
        },
    )
    assert response.status_code == 200 and response.context["form"].errors
    assert Specimen.objects.count() == 1


@pytest.mark.django_db
def test_fields_of_another_decision_are_refused_by_the_service(cs, add, specimen, leaked):
    for decision, extra, field, message in (
        (
            "accepted",
            {"rejection_reason": leaked.pk, "reason_shown": leaked.label},
            "rejection_reason",
            ONLY_REJECTED,
        ),
        ("accepted", {"rejection_note": "n"}, "rejection_note", ONLY_REJECTED),
        ("accepted", {"deviation": "d"}, "deviation", ONLY_DEVIATION),
        ("accepted", {"client_consulted": True}, "client_consulted", ONLY_DEVIATION),
        (
            "rejected",
            {
                "rejection_reason": leaked.pk,
                "reason_shown": leaked.label,
                "rejection_note": "n",
                "report_statement": "s",
            },
            "report_statement",
            ONLY_DEVIATION,
        ),
        (
            "deviation",
            {"deviation": "d", "report_statement": "s", "rejection_note": "n"},
            "rejection_note",
            ONLY_REJECTED,
        ),
    ):
        with pytest.raises(ValidationError) as refused:
            decide_specimen(
                actor=cs, specimen_id=specimen.pk, expected_revision=1, decision=decision, **extra
            )
        assert messages_of(refused.value).get(field) == [message], (decision, extra)
    assert Specimen.objects.get().decision == Decision.PENDING


@pytest.mark.django_db
def test_values_posted_for_fields_a_form_does_not_offer_change_nothing(
    client, cs, specimen, edta, leaked
):
    """The decide form offers only the decision; a posted animal, type, containers, place or
    identifier changes nothing. The decide form refuses `pending`."""
    client.force_login(cs)
    url = reverse("accessions:specimen-decide", args=[specimen.pk])
    token = shown(client, url)
    response = client.post(url, {"decision": "pending", "expected_revision": "1", "shown": token})
    assert response.status_code == 200 and "decision" in response.context["form"].errors
    response = client.post(
        url,
        {
            "decision": "accepted",
            "expected_revision": "1",
            "shown": token,
            "specimen_type": edta.pk,
            "containers": "7",
            "sequence": "9",
            "code": "HACK-1",
            "decided_by": "1",
        },
    )
    assert response.status_code == 302
    stored = Specimen.objects.get()
    assert (stored.decision, stored.containers, stored.sequence, stored.specimen_type_id) == (
        "accepted",
        1,
        1,
        specimen.specimen_type_id,
    )
    assert stored.code == f"{specimen.accession.number}-1"
    assert stored.decided_by_id == cs.pk


# --- Decisions and corrections ------------------------------------------------------------------


@pytest.mark.django_db
def test_transitions_and_history_keep_every_earlier_value(cs, add, specimen, leaked):
    s = specimen
    decide_specimen(actor=cs, specimen_id=s.pk, expected_revision=1, decision="accepted")
    with pytest.raises(ValidationError) as refused:
        decide_specimen(actor=cs, specimen_id=s.pk, expected_revision=2, decision="rejected")
    assert ALREADY_DECIDED in refused.value.messages
    with pytest.raises(ValidationError) as refused:
        correct_specimen(
            actor=cs, specimen_id=s.pk, expected_revision=2, reason="r", decision="pending"
        )
    assert messages_of(refused.value)["decision"] == [NOT_UNDECIDED]
    # accepted -> rejected -> deviation -> accepted, each with its reason
    correct_specimen(
        actor=cs,
        specimen_id=s.pk,
        expected_revision=2,
        reason="leaked on the bench",
        decision="rejected",
        rejection_reason=leaked.pk,
        reason_shown=leaked.label,
        rejection_note="Tube found empty",
    )
    correct_specimen(
        actor=cs,
        specimen_id=s.pk,
        expected_revision=3,
        reason="client asked to go ahead",
        decision="deviation",
        deviation="Warm on arrival",
        client_consulted=True,
        client_asked=True,
        report_statement="Potassium may be affected",
        rejection_reason=None,
        rejection_note="",
    )
    correct_specimen(
        actor=cs,
        specimen_id=s.pk,
        expected_revision=4,
        reason="deviation entered on the wrong specimen",
        decision="accepted",
        deviation="",
        client_consulted=False,
        client_asked=False,
        report_statement="",
    )
    events = list(
        AuditEvent.objects.filter(object_type="accessions.specimen", object_id=str(s.pk)).order_by(
            "occurred_at"
        )
    )
    assert [e.action for e in events] == [
        "specimen.added",
        "specimen.decided",
        "specimen.corrected",
        "specimen.corrected",
        "specimen.corrected",
    ]
    befores = [e.before for e in events[1:]]
    assert befores[1]["decision"] == "accepted"
    assert befores[2]["rejection_reason_label"] == leaked.label
    assert befores[2]["rejection_note"] == "Tube found empty"
    assert befores[3]["deviation"] == "Warm on arrival"
    assert befores[3]["report_statement"] == "Potassium may be affected"
    assert befores[3]["client_asked"] is True
    assert [e.reason for e in events[2:]] == [
        "leaked on the bench",
        "client asked to go ahead",
        "deviation entered on the wrong specimen",
    ]
    stored = Specimen.objects.get(pk=s.pk)
    assert stored.decision == "accepted" and stored.rejection_reason_id is None


@pytest.mark.django_db
def test_a_no_change_correction_through_the_page_is_refused(client, cs, specimen):
    client.force_login(cs)
    url = reverse("accessions:specimen-correct", args=[specimen.pk])
    page = client.get(url)
    form = page.context["form"]
    data = {}
    for name, field in form.fields.items():
        value = form.initial.get(name, field.initial)
        if value is None:
            continue
        if isinstance(value, list):
            data[name] = value
        elif isinstance(value, bool):
            if value:
                data[name] = "on"
        else:
            data[name] = getattr(value, "isoformat", lambda v=value: str(v))()
    data["shown"] = shown(client, url)
    data["reason"] = "nothing really"
    response = client.post(url, data)
    assert response.status_code == 200
    assert NO_CHANGE in response.content.decode()
    assert Specimen.objects.get().revision == 1


@pytest.mark.django_db
@pytest.mark.parametrize(
    "kwargs",
    [
        {"containers": True},
        {"containers": 2.0},
        {"containers": decimal.Decimal("2")},
        {"containers": "2"},
        {"collected_on": timezone.now()},
        {"collected_on": "2026-01-01"},
        {"coolant_state": ["cold"]},
        {"container_problems": "broken"},
        {"container_problems": ["broken", "nope"]},
        {"subject": "1"},
        {"subject": True},
        {"specimen_type": 1.0, "type_shown": "Serum"},
        {"type_shown": 5, "specimen_type": None},
    ],
)
def test_service_arguments_are_typed_on_add(add, kwargs):
    with pytest.raises(ValidationError):
        add(**kwargs)
    assert not Specimen.objects.exists()


@pytest.mark.django_db
@pytest.mark.parametrize(
    "kwargs",
    [
        {"expected_revision": True},
        {"expected_revision": "1"},
        {"specimen_id": "1"},
        {"decision": 1},
        {"decision": "deviation", "deviation": "d", "report_statement": "s", "client_consulted": 1},
        {"decision": "deviation", "deviation": b"d", "report_statement": "s"},
        {"decision": "rejected", "rejection_reason": "1", "rejection_note": "n"},
    ],
)
def test_service_arguments_are_typed_on_decide(cs, specimen, kwargs):
    values = {
        "actor": cs,
        "specimen_id": specimen.pk,
        "expected_revision": 1,
        "decision": "accepted",
    }
    values.update(kwargs)
    with pytest.raises(ValidationError):
        decide_specimen(**values)
    assert Specimen.objects.get().revision == 1


@pytest.mark.django_db
def test_container_problems_from_a_generator_are_read_once(add):
    calls = []

    def problems():
        calls.append(1)
        yield "leaked"
        yield "broken"
        yield "leaked"

    specimen = add(container_problems=problems())
    assert specimen.container_problems == ["broken", "leaked"] and calls == [1]


# --- State that changes while a form is open -----------------------------------------------------


@pytest.mark.django_db
def test_accession_collection_date_corrected_while_the_add_form_is_open(
    client, cs, accession, serum, today
):
    """The add form shows the accession's collection date as the specimen's ("change it only when
    this specimen was collected on another day"). The accession's date is corrected while the form
    is open; the person saves without touching the date. Expected (rule 6): the save is refused as
    out of date, or the specimen follows the accession (no own date). Observed: the specimen is
    saved with the accession's old date as its own collection date."""
    client.force_login(cs)
    url = reverse("accessions:specimen-add", args=[accession.pk])
    page = client.get(url)
    drawn_date = page.context["form"].initial["collected_on"]
    token = shown(client, url)
    corrected = correct_accession(
        actor=cs,
        accession_id=accession.pk,
        expected_revision=accession.revision,
        reason="collection date misread",
        collected_on=today - datetime.timedelta(days=2),
    )
    response = client.post(
        url,
        {
            "subject": accession.subjects.get().pk,
            "specimen_type": serum.pk,
            "containers": "1",
            "collected_on": drawn_date.isoformat(),
            "coolant_state": "cold",
            "decision": "accepted",
            "shown": token,
        },
    )
    stored = Specimen.objects.filter(accession=accession).first()
    refused = response.status_code == 200 and response.context["form"].errors
    assert refused or (stored is not None and stored.collected_on is None), (
        f"specimen saved with own collection date {stored.collected_on} although the person kept "
        f"the accession's date as shown; the accession's date is now {corrected.collected_on}"
    )


@pytest.mark.django_db
def test_accession_collection_date_corrected_while_a_correction_form_is_open(
    client, cs, accession, specimen, today
):
    """A correction form is opened to change the containers only; meanwhile the accession's
    collection date is corrected. Expected (rule 6): refused as out of date, or the containers
    corrected and the specimen still following the accession's date. Observed: the correction
    also gives the specimen the accession's old date as its own, which nobody typed."""
    client.force_login(cs)
    url = reverse("accessions:specimen-correct", args=[specimen.pk])
    page = client.get(url)
    form = page.context["form"]
    token = shown(client, url)
    correct_accession(
        actor=cs,
        accession_id=accession.pk,
        expected_revision=accession.revision,
        reason="collection date misread",
        collected_on=today - datetime.timedelta(days=3),
    )
    response = client.post(
        url,
        {
            "subject": form.initial["subject"],
            "specimen_type": form.initial["specimen_type"],
            "containers": "2",
            "collected_on": form.initial["collected_on"].isoformat(),
            "coolant_state": form.initial["coolant_state"],
            "decision": "pending",
            "expected_revision": "1",
            "reason": "two tubes, not one",
            "shown": token,
        },
    )
    stored = Specimen.objects.get(pk=specimen.pk)
    refused = response.status_code == 200 and stored.revision == 1
    assert refused or stored.collected_on is None, (
        f"the containers-only correction stored own collection date {stored.collected_on}"
    )


@pytest.mark.django_db
def test_accession_receipt_moved_before_a_specimens_own_collection_date(
    cs, receive, rex, add, today
):
    """A specimen's own collection date may not follow the laboratory's day of receipt
    (accessions.specimens COLLECTED_AFTER_RECEIPT). Correcting the accession's received time to
    an earlier day leaves an existing specimen collected after receipt. Expected: the accession
    correction is refused (or the specimen's date otherwise kept consistent). Observed: accepted."""
    received = timezone.now()
    accession = receive(
        animals=[rex], collected_on=today - datetime.timedelta(days=5), received_at=received
    )
    own = laboratory_date(received) - datetime.timedelta(days=1)
    specimen = add(accession_id=accession.pk, subject=accession.subjects.get().pk, collected_on=own)
    assert specimen.collected_on == own
    earlier = received - datetime.timedelta(days=3)
    try:
        correct_accession(
            actor=cs,
            accession_id=accession.pk,
            expected_revision=accession.revision,
            reason="receipt time typed wrong",
            received_at=earlier,
        )
    except ValidationError:
        return
    specimen.refresh_from_db()
    accession.refresh_from_db()
    assert specimen.collected_on <= laboratory_date(accession.received_at), (
        f"{COLLECTED_AFTER_RECEIPT} specimen {specimen.code} collected {specimen.collected_on}, "
        f"accession received {laboratory_date(accession.received_at)}"
    )


@pytest.mark.django_db
def test_correcting_a_rejected_specimen_whose_reason_was_retired_meanwhile(
    client, cs, sup, add, leaked
):
    specimen = add(decision="rejected", rejection_reason=leaked.pk, rejection_note="dry tube")
    client.force_login(cs)
    url = reverse("accessions:specimen-correct", args=[specimen.pk])
    form = client.get(url).context["form"]
    token = shown(client, url)
    update_rejection_reason(
        actor=sup, reason_id=leaked.pk, expected_revision=1, reason="retired", is_active=False
    )
    response = client.post(
        url,
        {
            "subject": form.initial["subject"],
            "specimen_type": form.initial["specimen_type"],
            "containers": "3",
            "collected_on": form.initial["collected_on"].isoformat(),
            "coolant_state": form.initial["coolant_state"],
            "decision": "rejected",
            "rejection_reason": leaked.pk,
            "rejection_note": "dry tube",
            "expected_revision": "1",
            "reason": "three tubes",
            "shown": token,
        },
    )
    assert response.status_code == 302
    stored = Specimen.objects.get()
    assert (stored.containers, stored.rejection_reason_id) == (3, leaked.pk)


# --- Dates ---------------------------------------------------------------------------------------


@pytest.mark.django_db
def test_collection_dates_future_after_receipt_and_before_birth(add, accession, today):
    lab_today = laboratory_today()
    for day, field in (
        (lab_today + datetime.timedelta(days=1), "collected_on"),
        (laboratory_date(accession.received_at) + datetime.timedelta(days=1), "collected_on"),
        (datetime.date(2019, 12, 31), "collected_on"),  # Rex was born 2020-01-01
    ):
        with pytest.raises(ValidationError) as refused:
            add(collected_on=day)
        assert field in messages_of(refused.value), day
    assert add(collected_on=datetime.date(2020, 1, 1)).collected_on == datetime.date(2020, 1, 1)


@pytest.mark.django_db
def test_accession_date_corrected_onto_a_specimens_own_date(cs, receive, rex, add, today):
    """A specimen's own collection date is "kept only when it differs from the accession's"
    (Specimen.collected_on help; accessions.specimens._check_collection). Correcting the
    accession's collection date to that day leaves the specimen holding a copy equal to the
    accession's. Expected: the specimen follows the accession (no own date). Observed: the copy
    stays."""
    accession = receive(animals=[rex], collected_on=today - datetime.timedelta(days=5))
    own = today - datetime.timedelta(days=3)
    specimen = add(accession_id=accession.pk, subject=accession.subjects.get().pk, collected_on=own)
    correct_accession(
        actor=cs,
        accession_id=accession.pk,
        expected_revision=accession.revision,
        reason="collection date misread",
        collected_on=own,
    )
    specimen.refresh_from_db()
    assert specimen.collected_on is None, (
        f"own date {specimen.collected_on} kept although it equals the accession's"
    )


@pytest.mark.django_db
def test_a_record_of_another_kind_is_not_taken_as_an_id(
    cs, add, accession, specimen, serum, leaked
):
    """Earlier review R2-04's class: an instance of another model whose key coincides."""
    subject = accession.subjects.get()
    for kwargs in (
        {"subject": accession},
        {"specimen_type": leaked, "type_shown": serum.name},
        {"accession_id": subject},
        {
            "decision": "rejected",
            "rejection_reason": serum,
            "rejection_note": "n",
            "reason_shown": leaked.label,
        },
    ):
        with pytest.raises(ValidationError):
            add(**kwargs)
    with pytest.raises(ValidationError):
        decide_specimen(actor=cs, specimen_id=accession, expected_revision=1, decision="accepted")
    assert Specimen.objects.count() == 1


@pytest.mark.django_db
def test_a_reason_id_of_another_kind_is_refused(sup, specimen, leaked):
    with pytest.raises(ValidationError):
        update_rejection_reason(
            actor=sup, reason_id=specimen, expected_revision=1, reason="r", label="Other"
        )
    assert RejectionReason.objects.get().label == leaked.label
