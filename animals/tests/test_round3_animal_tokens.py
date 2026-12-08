"""Verify the scope and lifetime of an animal duplicate notice using synthetic patients."""

from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

import pytest
from django.core.exceptions import ValidationError
from django.db import OperationalError, connection, connections, transaction
from django.urls import reverse

from animals import services
from animals.models import Animal, AnimalIdentifier, AnimalNumberCounter, identifier_key
from animals.services import (
    DuplicateIdentifier,
    add_identifier,
    create_animal,
    read_confirmation,
    update_animal,
    update_identifier,
)
from animals.tests.test_animal_views import new_data
from clients.models import Client
from core.models import AuditEvent

pytestmark = pytest.mark.django_db
TAG = ("ear_tag", "North 61")
OTHER = ("tattoo", "M 72")


def notice(call):
    with pytest.raises(DuplicateIdentifier) as raised:
        call()
    return raised.value.confirmation


def state():
    return [
        list(model.objects.order_by("pk").values())
        for model in (Animal, AnimalIdentifier, AnimalNumberCounter, AuditEvent)
    ]


def test_new_animal_form_issues_new_subject_token_and_records_its_holder(
    client, keeper, clinic, dog
):
    holder = create_animal(actor=keeper, client_id=clinic.pk, species=dog, identifiers=[TAG])
    client.force_login(keeper)
    url = reverse("animal:create")
    data = new_data(clinic, dog, name="Spring", identifier_scheme=TAG[0], identifier_value=TAG[1])
    before = state()
    response = client.post(url, data)
    assert response.status_code == 200 and before == state()
    token = response.context["form"]["confirm_duplicates_offered"].value()
    assert read_confirmation(token) == {
        "actor": keeper.pk,
        "organization": clinic.pk,
        "animal": "new",
        "identifiers": [[TAG[0], identifier_key(TAG[1]), [holder.pk]]],
    }
    saved = client.post(
        url, {**data, "confirm_duplicates": "on", "confirm_duplicates_offered": token}
    )
    assert saved.status_code == 302
    tag = Animal.objects.get(name="Spring").identifiers.get()
    event = AuditEvent.objects.get(action="animal_identifier.added", object_id=str(tag.pk))
    assert event.after["confirmed_duplicate_of"] == [holder.number]


@pytest.mark.parametrize("scope", ["account", "organization", "animal", "scheme", "value"])
def test_receipt_changed_scope_writes_nothing(keeper, make_user, clinic, dog, scope):
    def patient(org):
        return create_animal(actor=keeper, client_id=org.pk, species=dog)

    first, second, target = [patient(clinic) for _ in range(3)]
    org = Client.objects.create(name="Second synthetic practice")
    outside, outside_target = [patient(org) for _ in range(2)]
    for holder in [first, outside]:
        add_identifier(actor=keeper, animal_id=holder.pk, scheme=TAG[0], value=TAG[1])
    add_identifier(actor=keeper, animal_id=first.pk, scheme="brand", value=TAG[1])
    add_identifier(actor=keeper, animal_id=first.pk, scheme=TAG[0], value="North 62")
    args = dict(actor=keeper, animal_id=target.pk, scheme=TAG[0], value=TAG[1])
    token = notice(lambda: add_identifier(**args))
    args.update(
        {
            "account": {"actor": make_user("second-recorder", "technologist")},
            "organization": {"animal_id": outside_target.pk},
            "animal": {"animal_id": second.pk},
            "scheme": {"scheme": "brand"},
            "value": {"value": "North 62"},
        }[scope]
    )
    before = state()
    fresh = notice(lambda: add_identifier(**args, confirm_duplicates=True, confirmation=token))
    assert read_confirmation(fresh) != read_confirmation(token)
    assert state() == before


@pytest.mark.parametrize(
    "second_has_holder", [False, True], ids=["unheld-addition", "held-addition"]
)
def test_single_identifier_receipt_cannot_confirm_a_two_identifier_accession(
    keeper, clinic, dog, second_has_holder
):
    holder = create_animal(actor=keeper, client_id=clinic.pk, species=dog, identifiers=[TAG])
    if second_has_holder:
        create_animal(actor=keeper, client_id=clinic.pk, species=dog, identifiers=[OTHER])

    def record(pairs, **confirm):
        return create_animal(
            actor=keeper, client_id=clinic.pk, species=dog, identifiers=pairs, **confirm
        )

    token = notice(lambda: record([TAG]))
    if not second_has_holder:
        # Ruling R3-02: the confirmation covers the duplicates the notice showed; an identifier
        # nobody else holds needs none. The save goes ahead and only the duplicate tag's audit
        # names a confirmed holder.
        saved = record([TAG, OTHER], confirm_duplicates=True, confirmation=token)
        confirmed = {
            tag.scheme: AuditEvent.objects.get(
                action="animal_identifier.added", object_id=str(tag.pk)
            ).after.get("confirmed_duplicate_of")
            for tag in saved.identifiers.all()
        }
        assert confirmed == {TAG[0]: [holder.number], OTHER[0]: None}
        return
    with transaction.atomic():
        before = state()
        fresh = notice(lambda: record([TAG, OTHER], confirm_duplicates=True, confirmation=token))
        assert state() == before
        assert read_confirmation(fresh) != read_confirmation(token)


def test_accession_receipt_includes_an_unheld_identifier(keeper, clinic, dog):
    holder = create_animal(actor=keeper, client_id=clinic.pk, species=dog, identifiers=[TAG])
    token = notice(
        lambda: create_animal(
            actor=keeper, client_id=clinic.pk, species=dog, identifiers=[TAG, OTHER]
        )
    )
    # Ruling R3-02: the token signs the duplicates the notice shows; the unheld identifier needs
    # no confirmation, so it is not in it, and a confirmed save of both goes ahead.
    facts = read_confirmation(token)
    assert facts["identifiers"] == [[TAG[0], identifier_key(TAG[1]), [holder.pk]]]
    saved = create_animal(
        actor=keeper,
        client_id=clinic.pk,
        species=dog,
        identifiers=[TAG, OTHER],
        confirm_duplicates=True,
        confirmation=token,
    )
    confirmed = {
        tag.scheme: AuditEvent.objects.get(
            action="animal_identifier.added", object_id=str(tag.pk)
        ).after.get("confirmed_duplicate_of")
        for tag in saved.identifiers.all()
    }
    assert confirmed == {TAG[0]: [holder.number], OTHER[0]: None}


def test_old_receipt_valid_on_unchanged_multi_identifier_facts(keeper, clinic, dog):
    first = create_animal(actor=keeper, client_id=clinic.pk, species=dog, identifiers=[TAG])
    second = create_animal(actor=keeper, client_id=clinic.pk, species=dog, identifiers=[OTHER])

    def record(pairs, **kwargs):
        return create_animal(
            actor=keeper,
            client_id=clinic.pk,
            species=dog,
            identifiers=pairs,
            name="Synthetic accession patient",
            **kwargs,
        )

    with patch("django.core.signing.time.time", return_value=946684800):
        token = notice(lambda: record([TAG, OTHER]))
    with transaction.atomic():
        saved = record(
            [("tattoo", "m-72"), ("ear_tag", "NORTH61")],
            confirm_duplicates=True,
            confirmation=token,
        )
    for tag in saved.identifiers.all():
        event = AuditEvent.objects.get(action="animal_identifier.added", object_id=str(tag.pk))
        holder = second if tag.scheme == "tattoo" else first
        assert event.after["confirmed_duplicate_of"] == [holder.number]


@pytest.mark.parametrize(
    "operation", ["create", "add", "reactivate identifier", "reactivate animal"]
)
def test_loss_of_last_holder_invalidates_previous_confirmation(keeper, clinic, dog, operation):
    target = create_animal(actor=keeper, client_id=clinic.pk, species=dog)
    if operation.startswith("reactivate"):
        tag = add_identifier(actor=keeper, animal_id=target.pk, scheme=TAG[0], value=TAG[1])
        if operation == "reactivate animal":
            update_animal(
                actor=keeper,
                animal_id=target.pk,
                expected_revision=1,
                reason="Away",
                is_active=False,
            )
        else:
            update_identifier(
                actor=keeper,
                identifier_id=tag.pk,
                expected_revision=1,
                reason="Away",
                is_active=False,
            )
    holder = create_animal(actor=keeper, client_id=clinic.pk, species=dog, identifiers=[TAG])

    def save(**confirmation):
        if operation == "create":
            return create_animal(
                actor=keeper, client_id=clinic.pk, species=dog, identifiers=[TAG], **confirmation
            )
        if operation == "add":
            return add_identifier(
                actor=keeper, animal_id=target.pk, scheme=TAG[0], value=TAG[1], **confirmation
            )
        args = dict(
            actor=keeper, expected_revision=2, reason="Returned", is_active=True, **confirmation
        )
        if operation == "reactivate animal":
            return update_animal(animal_id=target.pk, **args)
        return update_identifier(identifier_id=tag.pk, **args)

    token = notice(save)
    update_animal(
        actor=keeper, animal_id=holder.pk, expected_revision=1, reason="Away", is_active=False
    )
    # Ruling R3-03: nobody else holds it any more, so there is nothing to confirm: the save goes
    # ahead as an ordinary save and its audit event records no confirmation.
    saved = save(confirm_duplicates=True, confirmation=token)
    if operation == "reactivate animal":
        event = AuditEvent.objects.filter(action="animal.updated", object_id=str(target.pk)).latest(
            "occurred_at"
        )
        assert saved.is_active
    else:
        tag_pk = saved.identifiers.get().pk if operation == "create" else saved.pk
        action = (
            "animal_identifier.updated"
            if operation.startswith("reactivate")
            else ("animal_identifier.added")
        )
        event = AuditEvent.objects.filter(action=action, object_id=str(tag_pk)).latest(
            "occurred_at"
        )
    assert "confirmed_duplicate_of" not in event.after


def test_new_animal_rejects_a_nonboolean_active_flag(keeper, clinic, dog):
    before = state()
    with pytest.raises(ValidationError):
        create_animal(actor=keeper, client_id=clinic.pk, species=dog, is_active="false")
    assert state() == before


@pytest.mark.django_db(transaction=True)
def test_confirmation_reads_one_committed_set_across_two_identifiers(
    keeper, clinic, dog, monkeypatch
):
    first = create_animal(actor=keeper, client_id=clinic.pk, species=dog, identifiers=[TAG])

    def record(**confirmation):
        return create_animal(
            actor=keeper, client_id=clinic.pk, species=dog, identifiers=[TAG, OTHER], **confirmation
        )

    token = notice(record)  # First tag held, second unheld.
    second = create_animal(actor=keeper, client_id=clinic.pk, species=dog, identifiers=[OTHER])

    def retire_both():
        try:
            with transaction.atomic(), connection.cursor() as cursor:
                cursor.execute("SET LOCAL lock_timeout = '1500ms'")
                for holder in (first, second):
                    update_animal(
                        actor=keeper,
                        animal_id=holder.pk,
                        is_active=False,
                        expected_revision=1,
                        reason="Retired together",
                    )
        except OperationalError as err:
            if getattr(err.__cause__, "sqlstate", None) != "55P03":
                raise
        finally:
            connections.close_all()

    # The only committed holder sets during this save are both holders or neither.
    # Use the real reads and writes, scheduling a writer immediately after the first read.
    lookup = services.identifier_holders
    with ThreadPoolExecutor(max_workers=1) as pool:

        def read_then_retire(*args, **kwargs):
            found = lookup(*args, **kwargs)
            if args[1] == TAG[0]:
                pool.submit(retire_both).result(timeout=12)
            return found

        monkeypatch.setattr(services, "identifier_holders", read_then_retire)
        try:
            saved = record(confirm_duplicates=True, confirmation=token)
        except ValidationError:
            pass
        else:
            tag_ids = [str(pk) for pk in saved.identifiers.values_list("pk", flat=True)]
            audits = AuditEvent.objects.filter(
                action="animal_identifier.added", object_id__in=tag_ids
            ).order_by("pk")
            recorded = [event.after.get("confirmed_duplicate_of", []) for event in audits]
            pytest.fail(f"Saved {saved.number} and audited holders {recorded} across the two tags")
    assert Animal.objects.count() == 2
