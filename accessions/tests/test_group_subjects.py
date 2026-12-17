"""The group and counts copied on a receipt, through corrections and page reads."""

from decimal import Decimal

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, connection, transaction
from django.urls import reverse
from django.utils import timezone

from accessions.group_subjects import (
    GROUP_CHANGED,
    GROUP_NOT_OFFERED,
    GROUP_PREMISES,
    KEEP_PREMISES,
    group_copy,
    group_token,
)
from accessions.models import Accession, AccessionCounter, Subject
from accessions.selectors import collection_premises, search_accessions
from accessions.services import (
    ACCESSION_CHANGED,
    NO_CHANGE,
    OWNER_KEEPS_GROUP,
    correct_accession,
)
from accessions.tests.test_views import correct_data, drawn_value, receive_data, receive_url
from animals.groups import create_group, update_group
from animals.models import AnimalGroup
from animals.tests.test_review_animal_concurrency import after_pending_change
from clients.models import ClientSite
from core.models import AuditEvent
from results.intervals import judgement_inputs

pytestmark = pytest.mark.django_db


def counts(total=21, affected=2, dead=0):
    return dict(group_total=total, group_affected=affected, group_dead=dead)


@pytest.fixture
def premises(farm):
    return ClientSite.objects.create(client=farm, code="SOUTH", name="South yard", kind="premises")


@pytest.fixture
def herd(cs, premises, cattle):
    return create_group(
        actor=cs,
        client_id=premises.client_id,
        premises_id=premises.pk,
        name="Ivy herd",
        kind="herd",
        production_class="Dairy",
        species_id=cattle.pk,
    )


@pytest.fixture
def details(herd, farm, premises):
    return dict(
        group=herd,
        group_shown=group_token(herd),
        group_counts=counts(),
        owner=farm,
        collection_premises=premises,
        premises_shown=(premises.name, premises.premises_number, premises.location_identifier),
    )


def correction(actor, accession, **changes):
    return correct_accession(
        actor=actor,
        accession_id=accession.pk,
        expected_revision=accession.revision,
        reason="Check the submission record",
        **changes,
    )


def test_one_group_without_a_stand_in_animal(receive, details, herd, cattle, cs):
    accession = receive(**details)
    subject = accession.subjects.get()
    assert subject.kind == "group" and subject.is_group
    assert subject.group_id == herd.pk and subject.animal_id is None
    assert subject.sex == "" and subject.breed_id is None and subject.age is None
    assert (subject.number, subject.name, subject.species_name) == (
        herd.number,
        herd.name,
        cattle.common_name,
    )
    assert subject.group_snapshot == group_copy(herd)
    assert subject.group_total == Decimal(21)
    assert subject.group_dead == 0 and subject.group_affected == 2
    assert judgement_inputs(subject, accession.collected_on) == (
        cattle.pk,
        None,
        None,
        accession.collected_on,
        None,
    )
    event = AuditEvent.objects.get(action="accession.received")
    assert event.actor == cs and event.after["animals"] == []
    assert event.after["group"] == {**group_copy(herd), "group": herd.pk, **counts()}


def test_group_facts_survive_retirement_rename_and_date_correction(
    receive, details, herd, cs, premises, cattle, rex
):
    accession = receive(animals=[rex], **details)
    saved = group_copy(herd)
    renamed = update_group(
        actor=cs,
        group_id=herd.pk,
        expected_revision=1,
        reason="Current register",
        is_active=False,
        premises_id=premises.pk,
        name="Renamed group",
        species_id=cattle.pk,
        kind="pen",
        production_class="Replacement",
    )
    ClientSite.objects.filter(pk=premises.pk).update(name="Renamed yard")
    type(cattle).objects.filter(pk=cattle.pk).update(common_name="Renamed species")
    updated = correction(
        cs, accession, collected_on=accession.collected_on - timezone.timedelta(days=1)
    )
    animal, group = updated.subjects.order_by("sequence")
    assert animal.animal == rex and animal.age_days is not None
    assert group.group == renamed and group.group_snapshot == saved and group.age_days is None
    assert collection_premises(updated).site_name == "South yard"
    for term in ("ivy", herd.number.lower(), rex.name):
        assert search_accessions(Accession.objects.all(), term).get() == accession
    assert not search_accessions(Accession.objects.all(), "Renamed group").exists()


@pytest.mark.parametrize(
    "answer",
    [
        counts(None, None, None),
        counts(None, 0, 3),
        counts(3, 3, 3),
        counts(Decimal("9999999999999999999"), Decimal("9999999999999999999"), None),
    ],
)
def test_counts_are_exact_and_independently_optional(receive, details, answer):
    subject = receive(**{**details, "group_counts": answer}).subjects.get()
    for field, value in answer.items():
        assert getattr(subject, field) == value
        assert AuditEvent.objects.get(action="accession.received").after["group"][field] == value


@pytest.mark.parametrize(
    "answer",
    [
        counts(0),
        counts(-1),
        counts(affected=-1),
        counts(dead=-1),
        counts(2, 3),
        counts(1, 1, 2),
        counts(2, Decimal("0.1")),
        counts(1.0),
        counts(True),
        counts(10**19),
        counts("13"),
        counts(Decimal("NaN")),
        counts(dead=Decimal("Infinity")),
        {},
        {"group_total": 5},
    ],
)
def test_bad_counts_leave_no_number_or_history(receive, details, answer):
    with pytest.raises(ValidationError):
        receive(**{**details, "group_counts": answer})
    assert not Accession.objects.exists()
    assert not AccessionCounter.objects.exists()
    assert not AuditEvent.objects.filter(action="accession.received").exists()


def test_group_belongs_to_an_authorized_active_party_at_its_premises(
    receive, details, rex, cs, farm
):
    with pytest.raises(ValidationError, match=GROUP_PREMISES):
        receive(**{**details, "collection_premises": None})
    with pytest.raises(ValidationError, match=GROUP_NOT_OFFERED):
        receive(**{**details, "owner": None, "collection_premises": None})
    with pytest.raises(ValidationError):
        receive(group_counts=counts(), animals=[rex])
    with pytest.raises(ValidationError, match=GROUP_CHANGED):
        receive(**{**details, "group_shown": "stale"})
    accession = receive(submitter=farm, **{**details, "owner": None})
    assert accession.submitter == farm and accession.owner is None
    with pytest.raises(ValidationError, match=KEEP_PREMISES):
        correction(cs, accession, collection_premises=None)


@pytest.mark.parametrize("change", [None, "other"])
def test_an_owner_correction_that_leaves_the_group_premises_outside_asks_to_keep_the_owner(
    cs, receive, details, farm, other, change
):
    record = receive(**details)
    with pytest.raises(ValidationError) as refused:
        correction(cs, record, owner=None if change is None else other.pk)
    assert refused.value.message_dict == {"owner": [OWNER_KEEPS_GROUP]}
    record.refresh_from_db()
    assert record.owner_id == farm.pk and record.revision == 1
    assert not AuditEvent.objects.filter(action="accession.corrected").exists()


@pytest.mark.parametrize("role", ["pathologist", "billing", "technologist"])
def test_receiver_permission_on_lookup_receipt_and_correction(
    role, client, make_user, receive, details, farm
):
    actor = make_user("reader", role)
    client.force_login(actor)
    assert (
        client.get(reverse("lookup", args=["accession-groups"]), {"client": farm.pk}).status_code
        == 403
    )
    with pytest.raises(PermissionDenied):
        receive(actor=actor, **details)
    with pytest.raises(PermissionDenied):
        correction(actor, receive(**details), group_counts=counts(30))


def test_correction_is_attributable_rejects_stale_writes_and_omitted_values_stay(
    cs, receive, details
):
    original = receive(**details)
    with pytest.raises(ValidationError, match=NO_CHANGE):
        correction(cs, original, group_counts=counts())
    before = original.subjects.get()
    changed = correction(cs, original, group_counts=counts(21, 0, None))
    assert changed.revision == original.revision + 1
    with pytest.raises(ValidationError, match=ACCESSION_CHANGED):
        correction(cs, original, group_counts=counts(20, 1, None))
    event = AuditEvent.objects.get(action="accession.corrected")
    assert event.actor == cs and event.reason == "Check the submission record"
    assert event.before["group"]["group_affected"] == 2 and event.before["group"]["group_dead"] == 0
    assert (
        event.after["group"]["group_affected"] == 0 and event.after["group"]["group_dead"] is None
    )
    later = correction(cs, changed, history="Updated submission")
    kept = later.subjects.get()
    assert (
        kept.group_snapshot == before.group_snapshot
        and kept.group_affected == 0
        and kept.group_dead is None
    )


def test_failed_correction_audit_rolls_back_counts_and_revision(cs, receive, details, monkeypatch):
    record = receive(**details)

    def fail(**kwargs):
        raise RuntimeError("Audit unavailable")

    monkeypatch.setattr("accessions.services.record_event", fail)
    with pytest.raises(RuntimeError, match="Audit unavailable"):
        correction(cs, record, group_counts=counts(7))
    record.refresh_from_db()
    assert record.revision == 1 and record.subjects.get().group_total == 21


@pytest.mark.parametrize(
    "changes",
    [
        {"group_total": 0},
        {"group_dead": -1},
        {"group_affected": 22},
        {"group_dead": 22},
        {"sex": "unknown"},
        {"breed_text": "Not applicable"},
        {"age_days": 0},
        {"group_snapshot": {}},
        {"group_id": None},
    ],
)
def test_database_checks_subject_kind_frozen_identity_and_counts(receive, details, changes):
    record = receive(**details)
    with pytest.raises(IntegrityError), transaction.atomic():
        record.subjects.update(**changes)


@pytest.mark.parametrize("field", ["group_total", "group_affected", "group_dead"])
def test_database_refuses_numeric_nan_even_with_unknown_total(receive, details, field):
    subject = receive(**{**details, "group_counts": None}).subjects.get()
    with pytest.raises(IntegrityError, match="accession_group_counts"), transaction.atomic():
        with connection.cursor() as cursor:
            column = connection.ops.quote_name(field)
            cursor.execute(
                f"UPDATE accessions_subject SET {column} = 'NaN' WHERE id = %s",
                [subject.pk],
            )


def test_database_checks_the_receipt_against_the_group_and_allows_only_one(
    receive, details, herd, rex
):
    record = receive(**details)
    subject = record.subjects.get()
    with pytest.raises(IntegrityError), transaction.atomic():
        Accession.objects.filter(pk=record.pk).update(collection_premises=None)
    with pytest.raises(IntegrityError), transaction.atomic():
        record.subjects.update(animal=rex)
    subject.pk = None
    subject.sequence = 2
    with pytest.raises(IntegrityError, match="accession_one_group"), transaction.atomic():
        subject.save(force_insert=True)
    other = receive(animals=[rex])
    subject.accession = other
    with pytest.raises(IntegrityError, match="collection premises"), transaction.atomic():
        subject.save(force_insert=True)
    subject.accession = receive(
        animals=[rex], **{k: v for k, v in details.items() if not k.startswith("group")}
    )
    subject.group_snapshot["name"] = "Wrong group"
    with pytest.raises(IntegrityError, match="copies the group"), transaction.atomic():
        subject.save(force_insert=True)
    assert Subject.objects.filter(group=herd).count() == 1


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("pending", ["group", "species", "premises", "role"])
def test_receipt_waits_then_rechecks_group_and_scope(
    cs, receive, details, herd, cattle, premises, pending
):
    def change():
        if pending == "group":
            AnimalGroup.objects.filter(pk=herd.pk).update(name="Changed while receiving")
        elif pending == "species":
            type(cattle).objects.filter(pk=cattle.pk).update(is_active=False)
        elif pending == "premises":
            ClientSite.objects.filter(pk=premises.pk).update(is_active=False)
        else:
            cs.groups.clear()

    with pytest.raises(PermissionDenied if pending == "role" else ValidationError):
        after_pending_change(change, lambda: receive(**details))
    assert not Accession.objects.exists() and not AccessionCounter.objects.exists()


def test_group_choice_is_scoped_signed_and_retained_for_new_animal_rows(
    client, cs, clinic, farm, herd, premises
):
    client.force_login(cs)
    lookup = reverse("lookup", args=["accession-groups"])
    assert herd.name not in client.get(lookup, {"client": clinic.pk}).content.decode()
    assert group_token(herd) in client.get(lookup, {"client": farm.pk, "q": "ivy"}).content.decode()
    url = receive_url(clinic, owner=farm.pk)
    screen = client.get(url)
    assert b"Group at collection" in screen.content
    data = receive_data(
        cs,
        clinic,
        timezone.now(),
        group=group_token(herd),
        collection_premises=premises.pk,
        premises_claim=drawn_value(screen, "premises_claim"),
        group_total=15,
        group_affected=0,
        group_dead="",
    )
    redraw = client.post(url, {**data, "add_animal": 1})
    assert group_token(herd) in redraw.content.decode() and herd.name in redraw.content.decode()
    for invalid in ("1.2", "1e2", "-1", "0"):
        refused = client.post(url, {**data, "group_total": invalid})
        assert "group_total" in refused.context["form"].errors
    receipt = client.post(url, data)
    assert receipt.status_code == 302, receipt.context["form"].errors
    accession = Accession.objects.get()
    detail = client.get(receipt.url)
    assert (
        herd.name in detail.content.decode()
        and b"Number affected: 0" in detail.content
        and b"Number dead: Unknown" in detail.content
    )
    correct = reverse("accessions:correct", args=[accession.pk])
    screen = client.get(correct)
    update = correct_data(
        accession,
        group_total=15,
        group_affected="",
        group_dead=0,
        premises_claim=drawn_value(screen, "premises_claim"),
    )
    saved = client.post(correct, update)
    assert saved.status_code == 302, saved.context["form"].errors
    subject = accession.subjects.get()
    assert subject.group_dead == 0 and subject.group_affected is None
    assert b"Number affected" in client.get(saved.url).content


def test_changed_group_is_never_silently_resigned(client, cs, farm, herd, premises):
    client.force_login(cs)
    url = receive_url(farm)
    data = receive_data(
        cs,
        farm,
        timezone.now(),
        group=group_token(herd),
        collection_premises=premises.pk,
        premises_claim=drawn_value(client.get(url), "premises_claim"),
        group_total=20,
    )
    AnimalGroup.objects.filter(pk=herd.pk).update(production_class="Later class")
    response = client.post(url, data)
    assert GROUP_CHANGED in response.context["form"].errors["group"]
    assert "Later class" not in response.content.decode() and not Accession.objects.exists()


@pytest.mark.parametrize(
    "row_change", [{"add_animal": 1}, {"remove_animal": 0, "animal-TOTAL_FORMS": 1}]
)
@pytest.mark.parametrize("retired", [False, True])
def test_stale_group_is_never_silently_lost_while_changing_animal_rows(
    client, cs, clinic, farm, herd, premises, rex, row_change, retired
):
    client.force_login(cs)
    url = receive_url(clinic, owner=farm.pk)
    data = receive_data(
        cs,
        clinic,
        timezone.now(),
        group=group_token(herd),
        animals=[rex.pk],
        collection_premises=premises.pk,
        premises_claim=drawn_value(client.get(url), "premises_claim"),
        history="Keep my draft",
    )
    AnimalGroup.objects.filter(pk=herd.pk).update(name="Revised herd", is_active=not retired)
    response = client.post(url, {**data, **row_change})
    form = response.context["form"]
    assert set(form.errors) == {"group"}
    assert (GROUP_NOT_OFFERED if retired else GROUP_CHANGED) in form.errors["group"]
    assert "Revised herd" not in response.content.decode()
    assert "Keep my draft" in response.content.decode()
    assert (
        '<option value="unavailable" selected>'
        "Group unavailable. Choose again or clear this field.</option>"
        in str(form["group"]).replace("\n", "")
    )
    saved = client.post(url, {**data, "group": "unavailable"})
    assert "group" in saved.context["form"].errors
    assert not Accession.objects.exists()
    assert client.post(url, {**data, "group": ""}).status_code == 302
    assert Accession.objects.get().subjects.get().animal == rex


def test_frozen_premises_on_correction_and_fields_cannot_change_the_group(
    client, cs, receive, details, premises, herd, rex
):
    client.force_login(cs)
    record = receive(**details)
    ClientSite.objects.filter(pk=premises.pk).update(name="Changed yard")
    url = reverse("accessions:correct", args=[record.pk])
    page = client.get(url)
    choices = list(page.context["form"].fields["collection_premises"].choices)
    assert len(choices) == 1 and premises.name in choices[0][1]
    assert "Changed yard" not in choices[0][1]
    response = client.post(url, correct_data(record, group=group_token(herd), history="Extra"))
    assert "cannot change the group" in str(response.context["form"].errors)
    animal_only = receive(animals=[rex])
    animal_url = reverse("accessions:correct", args=[animal_only.pk])
    response = client.post(animal_url, correct_data(animal_only, group_total=7, history="Extra"))
    assert "no group" in str(response.context["form"].errors)
    assert not AuditEvent.objects.filter(action="accession.corrected").exists()


def test_the_correction_page_asks_to_keep_the_owner_of_a_group_at_its_premises(
    client, cs, receive, details, farm
):
    client.force_login(cs)
    record = receive(**details)
    url = reverse("accessions:correct", args=[record.pk])
    response = client.post(url, correct_data(record, owner="", client_reference="TYPED-REF"))
    assert response.status_code == 200
    errors = response.context["form"].errors
    assert errors["owner"] == [OWNER_KEEPS_GROUP] and "collection_premises" not in errors
    assert OWNER_KEEPS_GROUP in response.content.decode()
    assert 'value="TYPED-REF"' in response.content.decode()
    record.refresh_from_db()
    assert record.owner_id == farm.pk and record.revision == 1


def test_two_posted_choices_cannot_select_a_group_by_field_order(client, cs, herd, farm, premises):
    client.force_login(cs)
    url = receive_url(farm)
    data = receive_data(
        cs,
        farm,
        timezone.now(),
        group=[group_token(herd), group_token(herd)],
        collection_premises=premises.pk,
        premises_claim=drawn_value(client.get(url), "premises_claim"),
    )
    response = client.post(url, data)
    assert "Choose one group" in str(response.context["form"].errors)
    assert not Accession.objects.exists()


@pytest.mark.django_db(transaction=True)
def test_group_corrections_wait_and_recheck_the_receipt_revision(cs, receive, details):
    record = receive(**details)
    with pytest.raises(ValidationError, match=ACCESSION_CHANGED):
        after_pending_change(
            lambda: correction(cs, record, group_counts=counts(16, 1, 0)),
            lambda: correction(cs, record, group_counts=counts(12, 0, 0)),
        )
    assert record.subjects.get().group_total == 16
    assert AuditEvent.objects.filter(action="accession.corrected").count() == 1
