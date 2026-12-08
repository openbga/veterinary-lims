"""Independent checks at the duplicate warning and animal edit boundaries."""

from unittest.mock import patch

import pytest
from django.core.exceptions import ValidationError
from django.urls import reverse

from animals.models import Animal
from animals.services import (
    DuplicateIdentifier,
    add_identifier,
    create_animal,
    update_animal,
    update_identifier,
)
from animals.tests.confirming import confirmed
from animals.tests.test_animal_views import edit_data
from animals.tests.test_review_animal_concurrency import after_pending_change
from core.models import AuditEvent


@pytest.fixture
def patients(keeper, clinic, dog):
    return [
        create_animal(actor=keeper, client_id=clinic.pk, species=dog, name=name)
        for name in ("Patient", "First holder", "Second holder")
    ]


def warning_fields(response):
    assert response.status_code == 200
    form = response.context["form"]
    assert "confirm_duplicates" in form.fields
    return {field.name: field.value() for field in form.hidden_fields()}


@pytest.mark.django_db
@pytest.mark.parametrize("page", ["add", "identifier reactivation", "animal reactivation"])
def test_same_size_holder_replacement_requires_a_new_notice(client, keeper, patients, page):
    target, first, replacement = patients
    value = {"scheme": "ear_tag", "value": "Gate 39"}
    if page == "add":
        url = reverse("animal:identifier-add", args=[target.pk])
        data = value.copy()
        tag = None
    else:
        tag = add_identifier(actor=keeper, animal_id=target.pk, **value)
        status = dict(actor=keeper, expected_revision=1, reason="Away", is_active=False)
        if page == "animal reactivation":
            target = update_animal(animal_id=target.pk, **status)
            url = reverse("animal:edit", args=[target.pk])
            data = edit_data(target, is_active="on")
        else:
            tag = update_identifier(identifier_id=tag.pk, **status)
            url = reverse("animal:identifier-edit", args=[target.pk, tag.pk])
            data = {"is_active": "on", "expected_revision": tag.revision, "reason": "Back"}

    old_tag = add_identifier(actor=keeper, animal_id=first.pk, **value)
    client.force_login(keeper)
    first_warning = client.post(url, data)
    hidden = warning_fields(first_warning)
    assert first.number in first_warning.content.decode()
    update_identifier(
        actor=keeper,
        identifier_id=old_tag.pk,
        expected_revision=1,
        reason="Removed",
        is_active=False,
    )
    add_identifier(actor=keeper, animal_id=replacement.pk, **value)
    events = AuditEvent.objects.count()
    again = client.post(url, {**data, **hidden, "confirm_duplicates": "on"})
    new_hidden = warning_fields(again)
    assert replacement.number in again.content.decode()
    assert not again.context["form"]["confirm_duplicates"].value()
    assert AuditEvent.objects.count() == events
    assert client.post(url, {**data, **new_hidden, "confirm_duplicates": "on"}).status_code == 302
    if page == "animal reactivation":
        action, key = "animal.updated", target.pk
    else:
        action = "animal_identifier.added" if page == "add" else "animal_identifier.updated"
        key = target.identifiers.get().pk
    event = AuditEvent.objects.filter(action=action, object_id=str(key)).latest("occurred_at")
    assert event.after["confirmed_duplicate_of"] == [replacement.number]


@pytest.mark.django_db
@pytest.mark.parametrize("retire", ["animal", "identifier"])
def test_shrinking_holder_set_audits_only_remaining_holder(client, keeper, patients, retire):
    target, first, second = patients
    data = {"scheme": "registration", "value": "Club 61"}
    add_identifier(actor=keeper, animal_id=first.pk, **data)
    # Ruling 2: a confirmation is the token of the notice the service issued, not a list of ids.
    second_tag = confirmed(
        lambda **c: add_identifier(actor=keeper, animal_id=second.pk, **data, **c)
    )
    client.force_login(keeper)
    url = reverse("animal:identifier-add", args=[target.pk])
    warning = client.post(url, data)
    hidden = warning_fields(warning)
    assert all(holder.number in warning.content.decode() for holder in (first, second))
    status = dict(actor=keeper, expected_revision=1, reason="Retired", is_active=False)
    if retire == "animal":
        update_animal(animal_id=second.pk, **status)
    else:
        update_identifier(identifier_id=second_tag.pk, **status)
    # Ruling 2: a holder gone since the notice shows the notice again, with the box cleared.
    again = client.post(url, {**data, **hidden, "confirm_duplicates": "on"})
    new_hidden = warning_fields(again)
    assert first.number in again.content.decode()
    assert second.number not in again.content.decode()
    assert not again.context["form"]["confirm_duplicates"].value()
    assert not target.identifiers.exists()
    assert client.post(url, {**data, **new_hidden, "confirm_duplicates": "on"}).status_code == 302
    event = AuditEvent.objects.get(
        action="animal_identifier.added", object_id=str(target.identifiers.get().pk)
    )
    assert event.after["confirmed_duplicate_of"] == [first.number]


@pytest.mark.django_db
def test_changed_receipt_cannot_attest_to_an_unshown_holder(client, keeper, patients):
    # Observe the view/service hand-off with a recording double. It never writes an identifier.
    target, first, other = patients
    data = {"scheme": "ear_tag", "value": "Q 51"}
    add_identifier(actor=keeper, animal_id=first.pk, **data)
    url = reverse("animal:identifier-add", args=[target.pk])
    client.force_login(keeper)
    response = client.post(url, data)
    hidden = warning_fields(response)
    assert other.number not in response.content.decode()
    hidden["confirm_duplicates_offered"] += f" {other.pk}"
    with patch(
        "animals.animal_views.add_identifier",
        side_effect=DuplicateIdentifier({("ear_tag", "Q 51"): [first]}),
    ) as capture:
        client.post(url, {**data, **hidden, "confirm_duplicates": "on"})
    attested = capture.call_args.kwargs.get("confirm_duplicates", ()) if capture.called else ()
    assert other.pk not in attested
    assert not target.identifiers.exists()


@pytest.mark.django_db
def test_changing_the_identifier_on_the_warning_requires_review(client, keeper, patients):
    target, first, _ = patients
    for value in ("Original", "Corrected"):
        add_identifier(actor=keeper, animal_id=first.pk, scheme="registration", value=value)
    url = reverse("animal:identifier-add", args=[target.pk])
    client.force_login(keeper)
    data = {"scheme": "registration", "value": "Original"}
    hidden = warning_fields(client.post(url, data))
    again = client.post(url, {**data, **hidden, "value": "Corrected", "confirm_duplicates": "on"})
    events = AuditEvent.objects.filter(
        action="animal_identifier.added",
        object_id__in=[str(pk) for pk in target.identifiers.values_list("pk", flat=True)],
    ).values_list("after__value", "after__confirmed_duplicate_of")
    assert (again.status_code, list(events)) == (200, [])
    assert "Corrected" in again.content.decode() and first.number in again.content.decode()


@pytest.mark.django_db
def test_service_checks_reactivation_after_boolean_field_conversion(keeper, patients):
    target, holder, _ = patients
    args = {"actor": keeper, "scheme": "registration", "value": "R-79"}
    add_identifier(animal_id=target.pk, **args)
    update_animal(
        actor=keeper, animal_id=target.pk, expected_revision=1, reason="Away", is_active=False
    )
    add_identifier(animal_id=holder.pk, **args)
    # One is a value accepted as true by the model field. A rejected input is safe, too.
    try:
        update_animal(
            actor=keeper, animal_id=target.pk, expected_revision=2, reason="Back", is_active=1
        )
    except ValidationError:
        pass
    target.refresh_from_db()
    back_events = AuditEvent.objects.filter(
        action="animal.updated", object_id=str(target.pk), reason="Back"
    ).count()
    assert (target.is_active, target.revision, back_events) == (False, 2, 0)


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("field", ["species", "breed", "is_active", "markings"])
def test_edit_rechecks_unversioned_change_after_waiting(
    keeper, clinic, dog, chicken, beagle, field
):
    target = create_animal(actor=keeper, client_id=clinic.pk, species=dog)
    delta = {"species": chicken, "breed": beagle, "is_active": False, "markings": "White blaze"}

    def earlier_write():
        Animal.objects.filter(pk=target.pk).update(**{field: delta[field]})

    def edit():
        return update_animal(
            actor=keeper,
            animal_id=target.pk,
            expected_revision=1,
            name="Revised",
            reason="Correct name",
        )

    if field == "markings":
        edited = after_pending_change(earlier_write, edit)
        assert edited.markings == "White blaze" and edited.name == "Revised"
    else:
        with pytest.raises(ValidationError, match="changed"):
            after_pending_change(earlier_write, edit)
        target.refresh_from_db()
        assert target.name == "" and getattr(target, field) == delta[field]


@pytest.mark.django_db(transaction=True)
def test_mixed_status_and_catalog_changes_finish_without_deadlock(keeper, clinic, dog, chicken):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from animals.services import update_species
    from animals.tests.test_review_animal_concurrency import worker
    from clients.services import update_client

    alternating = create_animal(
        actor=keeper, client_id=clinic.pk, species=dog, identifiers=[("tattoo", "Patient A")]
    )
    stable = create_animal(actor=keeper, client_id=clinic.pk, species=dog)
    tag = add_identifier(actor=keeper, animal_id=stable.pk, scheme="ear_tag", value="Patient B")
    rounds = 16
    barrier = Barrier(6, timeout=20)

    def exercise(operation):
        try:
            for n in range(rounds):
                barrier.wait()
                revision = dict(actor=keeper, expected_revision=n + 1, reason="Stress check")
                if operation == "animal":
                    update_animal(
                        animal_id=alternating.pk,
                        is_active=bool(n % 2),
                        species=dog if n % 2 else chicken,
                        **revision,
                    )
                elif operation == "client":
                    update_client(client_id=clinic.pk, name=f"Review clinic {n}", **revision)
                elif operation == "species":
                    update_species(species_id=dog.pk, common_name=f"Review species {n}", **revision)
                elif operation == "status":
                    update_identifier(identifier_id=tag.pk, is_active=bool(n % 2), **revision)
                elif operation == "add":
                    add_identifier(
                        actor=keeper, animal_id=stable.pk, scheme="tattoo", value=f"Mark {n}"
                    )
                else:
                    create_animal(
                        actor=keeper,
                        client_id=clinic.pk,
                        species=dog,
                        identifiers=[("ear_tag", f"Arrival {n}")],
                    )
        except BaseException:
            barrier.abort()
            raise

    before = AuditEvent.objects.count()
    with ThreadPoolExecutor(max_workers=6) as pool:
        futures = [
            pool.submit(worker, lambda op=op: exercise(op))
            for op in ("animal", "client", "species", "status", "add", "create")
        ]
        for future in futures:
            future.result(timeout=90)
    alternating.refresh_from_db()
    tag.refresh_from_db()
    assert alternating.is_active and tag.is_active
    assert alternating.revision == tag.revision == rounds + 1
    assert AuditEvent.objects.count() == before + 7 * rounds
