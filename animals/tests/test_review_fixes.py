"""The cases next to each finding of the independent review (AN-01 to AN-11, Q-01), so each fix
holds beyond the one case the review reported."""

import html
from datetime import date
from decimal import Decimal

import pytest
from django.core.exceptions import ValidationError
from django.db import DatabaseError, IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.urls import reverse

from animals.models import Animal, AnimalIdentifier, Breed, Species
from animals.selectors import identifier_key, search_animals
from animals.services import (
    DuplicateIdentifier,
    add_identifier,
    create_animal,
    update_animal,
    update_identifier,
    update_species,
)
from animals.tests.test_animal_views import edit_data, new_data
from animals.tests.test_review_animal_concurrency import after_pending_change
from clients.models import OrganizationType
from clients.services import update_client
from core.models import AuditEvent

db = pytest.mark.django_db
committed = pytest.mark.django_db(transaction=True)


def offered(response):
    return response.context["form"]["confirm_duplicates_offered"].value()


def confirmed_of(identifier):
    event = AuditEvent.objects.filter(
        object_type="animals.animalidentifier", object_id=str(identifier.pk)
    ).order_by("-occurred_at")[0]
    return event.after.get("confirmed_duplicate_of")


# --- AN-01: a confirmation covers the holders the person was shown ------------------------------


@db
def test_a_confirmation_of_the_shown_holder_saves_and_records_only_it(client, keeper, clinic, dog):
    holder, target = (create_animal(actor=keeper, client_id=clinic.pk, species=dog) for _ in "ab")
    add_identifier(actor=keeper, animal_id=holder.pk, scheme="ear_tag", value="T 09")
    client.force_login(keeper)
    url = reverse("animal:identifier-add", args=[target.pk])
    data = {"scheme": "ear_tag", "value": "t-09"}
    first = client.post(url, data)
    assert offered(first) == str(holder.pk)
    again = client.post(
        url, {**data, "confirm_duplicates_offered": offered(first), "confirm_duplicates": "on"}
    )
    assert again.status_code == 302
    assert confirmed_of(target.identifiers.get()) == [holder.number]


@db
def test_a_new_holder_asks_again_with_the_box_cleared_and_both_shown(client, keeper, clinic, dog):
    first_holder, target, second_holder = (
        create_animal(actor=keeper, client_id=clinic.pk, species=dog) for _ in "abc"
    )
    add_identifier(actor=keeper, animal_id=first_holder.pk, scheme="ear_tag", value="T 09")
    client.force_login(keeper)
    url = reverse("animal:identifier-add", args=[target.pk])
    data = {"scheme": "ear_tag", "value": "T09"}
    first = client.post(url, data)
    add_identifier(
        actor=keeper,
        animal_id=second_holder.pk,
        scheme="ear_tag",
        value="T 0 9",
        confirm_duplicates=[first_holder.pk],
    )
    again = client.post(
        url, {**data, "confirm_duplicates_offered": offered(first), "confirm_duplicates": "on"}
    )
    body = html.unescape(again.content.decode())
    assert again.status_code == 200 and not target.identifiers.exists()
    assert first_holder.number in body and second_holder.number in body
    assert set(offered(again).split()) == {str(first_holder.pk), str(second_holder.pk)}
    assert not again.context["form"]["confirm_duplicates"].value()  # ticked again knowingly
    third = client.post(
        url, {**data, "confirm_duplicates_offered": offered(again), "confirm_duplicates": "on"}
    )
    assert third.status_code == 302
    assert confirmed_of(target.identifiers.get()) == sorted(
        [first_holder.number, second_holder.number]
    )


@db
def test_a_shown_holder_deactivated_meanwhile_saves_without_a_confirmation(
    client, keeper, clinic, dog
):
    holder, target = (create_animal(actor=keeper, client_id=clinic.pk, species=dog) for _ in "ab")
    add_identifier(actor=keeper, animal_id=holder.pk, scheme="ear_tag", value="T 09")
    client.force_login(keeper)
    url = reverse("animal:identifier-add", args=[target.pk])
    data = {"scheme": "ear_tag", "value": "T 09"}
    first = client.post(url, data)
    update_animal(
        actor=keeper, animal_id=holder.pk, expected_revision=1, reason="Sold", is_active=False
    )
    again = client.post(
        url, {**data, "confirm_duplicates_offered": offered(first), "confirm_duplicates": "on"}
    )
    assert again.status_code == 302
    assert confirmed_of(target.identifiers.get()) is None


@db
@pytest.mark.parametrize("shown", ["", "abc", "0", "99999999"])
def test_a_confirmation_naming_no_shown_holder_asks_again(client, keeper, clinic, dog, shown):
    holder, target = (create_animal(actor=keeper, client_id=clinic.pk, species=dog) for _ in "ab")
    add_identifier(actor=keeper, animal_id=holder.pk, scheme="ear_tag", value="T 09")
    client.force_login(keeper)
    url = reverse("animal:identifier-add", args=[target.pk])
    data = {"scheme": "ear_tag", "value": "T 09"}
    again = client.post(
        url, {**data, "confirm_duplicates_offered": shown, "confirm_duplicates": "on"}
    )
    assert again.status_code == 200 and not target.identifiers.exists()


@db
def test_every_service_asks_again_for_a_holder_outside_the_confirmation(keeper, clinic, dog):
    holder, other, target = (
        create_animal(actor=keeper, client_id=clinic.pk, species=dog) for _ in "abc"
    )
    add_identifier(actor=keeper, animal_id=holder.pk, scheme="ear_tag", value="T 09")
    with pytest.raises(DuplicateIdentifier):
        create_animal(
            actor=keeper,
            client_id=clinic.pk,
            species=dog,
            identifiers=[("ear_tag", "T09")],
            confirm_duplicates=[other.pk],
        )
    with pytest.raises(DuplicateIdentifier):
        add_identifier(
            actor=keeper,
            animal_id=target.pk,
            scheme="ear_tag",
            value="T09",
            confirm_duplicates=[other.pk],
        )
    tag = add_identifier(
        actor=keeper,
        animal_id=target.pk,
        scheme="ear_tag",
        value="T09",
        confirm_duplicates=[holder.pk],
    )
    tag = update_identifier(
        actor=keeper, identifier_id=tag.pk, expected_revision=1, reason="Wrong", is_active=False
    )
    with pytest.raises(DuplicateIdentifier):
        update_identifier(
            actor=keeper,
            identifier_id=tag.pk,
            expected_revision=tag.revision,
            reason="Right after all",
            is_active=True,
            confirm_duplicates=[other.pk],
        )


@db
def test_reactivating_an_animal_asks_again_for_a_holder_outside_the_confirmation(
    keeper, clinic, dog
):
    returning, holder, other = (
        create_animal(actor=keeper, client_id=clinic.pk, species=dog) for _ in "abc"
    )
    add_identifier(actor=keeper, animal_id=returning.pk, scheme="ear_tag", value="T 09")
    returning = update_animal(
        actor=keeper, animal_id=returning.pk, expected_revision=1, reason="Away", is_active=False
    )
    add_identifier(actor=keeper, animal_id=holder.pk, scheme="ear_tag", value="T09")
    with pytest.raises(DuplicateIdentifier):
        update_animal(
            actor=keeper,
            animal_id=returning.pk,
            expected_revision=returning.revision,
            reason="Back",
            is_active=True,
            confirm_duplicates=[other.pk],
        )
    back = update_animal(
        actor=keeper,
        animal_id=returning.pk,
        expected_revision=returning.revision,
        reason="Back",
        is_active=True,
        confirm_duplicates=[holder.pk],
    )
    event = AuditEvent.objects.filter(action="animal.updated", object_id=str(back.pk)).latest(
        "occurred_at"
    )
    assert event.after["confirmed_duplicate_of"] == [holder.number]


# --- AN-02: the organization's kind is read under the change's lock -----------------------------


@committed
def test_owner_name_after_a_producer_becomes_a_practice_is_accepted(keeper, clinic, dog):
    clinic.organization_type = OrganizationType.PRODUCER
    clinic.save()
    animal = create_animal(actor=keeper, client_id=clinic.pk, species=dog)

    def change():
        update_client(
            actor=keeper,
            client_id=clinic.pk,
            expected_revision=clinic.revision,
            reason="Correct organization type",
            organization_type=OrganizationType.MIXED_PRACTICE,
        )

    saved = after_pending_change(
        change,
        lambda: update_animal(
            actor=keeper,
            animal_id=animal.pk,
            expected_revision=1,
            reason="Record supplied owner",
            owner_name="Invented Owner",
        ),
    )
    assert saved.owner_name == "Invented Owner" and saved.revision == 2


@committed
def test_creating_with_an_owner_name_waits_for_the_kind_change_and_refuses(keeper, clinic, dog):
    clinic.organization_type = OrganizationType.COMPANION_PRACTICE
    clinic.save()

    def change():
        update_client(
            actor=keeper,
            client_id=clinic.pk,
            expected_revision=clinic.revision,
            reason="Correct organization type",
            organization_type=OrganizationType.PRODUCER,
        )

    with pytest.raises(ValidationError, match="practice"):
        after_pending_change(
            change,
            lambda: create_animal(
                actor=keeper, client_id=clinic.pk, species=dog, owner_name="Invented Owner"
            ),
        )
    assert not Animal.objects.exists()


@db
def test_a_kept_owner_name_stays_when_the_organization_is_no_longer_a_practice(keeper, clinic, dog):
    clinic.organization_type = OrganizationType.COMPANION_PRACTICE
    clinic.save()
    animal = create_animal(
        actor=keeper, client_id=clinic.pk, species=dog, owner_name="Invented Owner"
    )
    clinic.organization_type = OrganizationType.PRODUCER
    clinic.save()
    saved = update_animal(
        actor=keeper, animal_id=animal.pk, expected_revision=1, reason="Name", name="Rex"
    )
    assert saved.owner_name == "Invented Owner"
    with pytest.raises(ValidationError, match="practice"):
        update_animal(
            actor=keeper,
            animal_id=animal.pk,
            expected_revision=2,
            reason="Owner",
            owner_name="Another Owner",
        )


# --- AN-03: records keep the ids their history is recorded under --------------------------------


@db
@pytest.mark.parametrize("model", ["species", "breed", "animal", "identifier"])
def test_no_record_changes_its_id(keeper, clinic, dog, beagle, model):
    animal = create_animal(actor=keeper, client_id=clinic.pk, species=dog)
    tag = add_identifier(actor=keeper, animal_id=animal.pk, scheme="tattoo", value="K 4")
    record = {
        "species": Species.objects.create(code="FERRET", common_name="Ferret", group="mustelid"),
        "breed": Breed.objects.create(species=dog, name="Unused breed"),
        "animal": create_animal(actor=keeper, client_id=clinic.pk, species=dog),
        "identifier": tag,
    }[model]
    with pytest.raises(IntegrityError, match="keeps its id"), transaction.atomic():
        type(record).objects.filter(pk=record.pk).update(id=record.pk + 5000)
    assert type(record).objects.filter(pk=record.pk).exists()


@db
def test_other_changes_to_species_and_breeds_go_on(keeper, dog, beagle):
    changed = update_species(
        actor=keeper,
        species_id=dog.pk,
        expected_revision=1,
        reason="Name",
        common_name="Domestic dog",
    )
    assert changed.common_name == "Domestic dog"
    Breed.objects.filter(pk=beagle.pk).update(name="Beagle (standard)")
    with pytest.raises(IntegrityError, match="code never changes"), transaction.atomic():
        Species.objects.filter(pk=dog.pk).update(code="CANINE")


# --- AN-04 and AN-07: migrations that would lose or keep inconsistent animals --------------------


def migrate(target):
    MigrationExecutor(connection).migrate([("animals", target)])


LATEST = "0005_species_and_breed_keep_their_ids"


@committed
def test_empty_animal_tables_unapply_and_apply_again():
    try:
        migrate("0002_database_rules")
        assert "animals_animal" not in connection.introspection.table_names()
    finally:
        migrate(LATEST)
    assert "animals_animal" in connection.introspection.table_names()


@committed
def test_an_audit_event_alone_refuses_unapplying(keeper):
    event = AuditEvent.objects.create(
        actor=keeper, action="animal.created", object_type="animals.animal", object_id="41"
    )
    try:
        with pytest.raises(DatabaseError, match="0 animals, 0 identifiers and 1 audit events"):
            migrate("0002_database_rules")
        assert "animals_animal" in connection.introspection.table_names()
    finally:
        migrate(LATEST)
    assert AuditEvent.objects.filter(pk=event.pk).exists()


@committed
def test_applying_the_rules_over_mismatched_breeds_names_how_many(clinic, dog, chicken, beagle):
    from animals.tests.test_review_animal_rules import INSERT_ANIMAL, execute

    migrate("0003_animals_and_identifiers")
    try:
        execute(INSERT_ANIMAL, ["AN-000001", clinic.pk, chicken.pk, beagle.pk])
        execute(INSERT_ANIMAL, ["AN-000002", clinic.pk, chicken.pk, beagle.pk])
        execute(INSERT_ANIMAL, ["AN-000003", clinic.pk, dog.pk, beagle.pk])  # consistent
        with pytest.raises(IntegrityError, match="2 animals have a breed of another species"):
            migrate(LATEST)
        Animal.objects.filter(species=chicken).update(breed=None)
        migrate(LATEST)
        assert Animal.objects.get(number="AN-000003").breed_id == beagle.pk
    finally:
        executor = MigrationExecutor(connection)
        if ("animals", LATEST) not in executor.loader.applied_migrations:
            Animal.objects.update(breed=None)
            migrate(LATEST)


# --- AN-05: the seed on a laboratory setup_lab prepared ------------------------------------------


@committed
def test_the_seed_after_setup_records_breeds_as_written_and_leaves_out_retired_species(
    monkeypatch,
):
    from django.core.management import call_command

    from accounts.setup import setup_lab
    from core import demo
    from core.management.commands.seed_demo import DEMO_LAB_NAME
    from core.models import Lab

    monkeypatch.setenv("DEMO_PASSWORD", "review-demo-password-1234")
    monkeypatch.setenv("DEMO_ADMIN_PASSWORD", "review-admin-password-1234")
    setup_lab(
        lab_name=DEMO_LAB_NAME,
        username="synthetic_administrator",
        email="review-operator@example.invalid",
        password="Alpine-violet-river-8231",
    )
    Species.objects.filter(code="HORSE").update(is_active=False)
    call_command("seed_demo", verbosity=0)
    assert not Breed.objects.exists()
    biscuit = Animal.objects.get(name="Biscuit")
    assert (biscuit.breed_id, biscuit.breed_text) == (None, "Beagle")
    assert not Animal.objects.filter(species__code="HORSE").exists()
    assert Animal.objects.filter(name="Daisy", is_active=False).exists()
    assert not demo.is_sealed(Lab.objects.get())


# --- AN-06 and Q-01: what an identifier is compared by --------------------------------------------


@db
@pytest.mark.parametrize(
    ("first", "second", "same"),
    [
        ("Ø 17", "Æ 17", False),
        ("Ø 17", "ø-17", True),
        ("Ä 17", "A 17", False),
        ("17/B", "17-b", True),
        ("17+B", "17 B", True),
        ("Ñ.12", "n12", False),
        ("Ж 5", "ж5", True),
    ],
)
def test_identifiers_are_compared_by_their_letters_and_digits(
    keeper, clinic, dog, first, second, same
):
    animal = create_animal(actor=keeper, client_id=clinic.pk, species=dog)
    add_identifier(actor=keeper, animal_id=animal.pk, scheme="ear_tag", value=first)
    assert (identifier_key(first) == identifier_key(second)) is same
    if same:
        with pytest.raises(ValidationError, match="already has this identifier"):
            add_identifier(actor=keeper, animal_id=animal.pk, scheme="ear_tag", value=second)
    else:
        add_identifier(actor=keeper, animal_id=animal.pk, scheme="ear_tag", value=second)
        assert animal.identifiers.count() == 2


@db
def test_the_stored_key_and_the_search_follow_one_rule(keeper, clinic, dog):
    animal = create_animal(
        actor=keeper, client_id=clinic.pk, species=dog, identifiers=[("ear_tag", "Ø-17/b")]
    )
    tag = animal.identifiers.get()
    assert tag.value == "Ø-17/b" and tag.value_key == identifier_key("ø 17 B") == "Ø17B"
    for text in ("ø17", "Ø 17 b", "17/B"):
        assert list(search_animals(Animal.objects.all(), text)) == [animal], text
    assert not search_animals(Animal.objects.all(), "Æ17").exists()
    assert search_animals(Animal.objects.all(), " - / ").count() == 0  # punctuation alone


@db
def test_a_raw_insert_keeps_distinct_letters_apart_in_the_database(keeper, clinic, dog):
    animal = create_animal(actor=keeper, client_id=clinic.pk, species=dog)
    insert = (
        "INSERT INTO animals_animalidentifier (animal_id, scheme, value, is_active, revision, "
        "created_at) VALUES (%s, 'ear_tag', %s, true, 1, now())"
    )
    with connection.cursor() as cursor:
        cursor.execute(insert, [animal.pk, "Ø 17"])
        cursor.execute(insert, [animal.pk, "Æ 17"])
    with pytest.raises(IntegrityError), transaction.atomic(), connection.cursor() as cursor:
        cursor.execute(insert, [animal.pk, "ø17"])
    assert set(AnimalIdentifier.objects.values_list("value_key", flat=True)) == {"Ø17", "Æ17"}


# --- AN-08: an equal value written differently is no change ---------------------------------------


@db
@pytest.mark.parametrize(
    ("stored", "typed", "changes"),
    [("2.00", "2", False), ("2", "2.0", False), ("2.5", "2.50", False), ("2", "2.01", True)],
)
def test_an_estimated_age_written_differently_is_no_change(
    client, keeper, clinic, dog, stored, typed, changes
):
    animal = create_animal(
        actor=keeper,
        client_id=clinic.pk,
        species=dog,
        estimated_age_value=Decimal(stored),
        estimated_age_unit="weeks",
        estimated_age_given_on=date(2025, 6, 1),
    )
    client.force_login(keeper)
    data = edit_data(
        animal,
        estimated_age_value=typed,
        estimated_age_unit="weeks",
        estimated_age_given_on="2025-06-01",
    )
    response = client.post(reverse("animal:edit", args=[animal.pk]), data)
    animal.refresh_from_db()
    assert (response.status_code == 302) is changes
    assert animal.revision == (2 if changes else 1)


@db
def test_the_same_number_of_days_in_another_unit_is_a_change(keeper, clinic, dog):
    animal = create_animal(
        actor=keeper,
        client_id=clinic.pk,
        species=dog,
        estimated_age_value=Decimal("2"),
        estimated_age_unit="weeks",
        estimated_age_given_on=date(2025, 6, 1),
    )
    saved = update_animal(
        actor=keeper,
        animal_id=animal.pk,
        expected_revision=1,
        reason="As the form gave it",
        estimated_age_value=Decimal("14"),
        estimated_age_unit="days",
    )
    assert saved.revision == 2


@db
def test_an_estimated_age_is_recorded_as_it_is_stored(keeper, clinic, dog):
    animal = create_animal(
        actor=keeper,
        client_id=clinic.pk,
        species=dog,
        estimated_age_value=Decimal("3"),
        estimated_age_unit="years",
        estimated_age_given_on=date(2025, 6, 1),
    )
    event = AuditEvent.objects.get(action="animal.created", object_id=str(animal.pk))
    assert event.after["estimated_age_value"] == "3.00"


# --- AN-09 and AN-10: list order ------------------------------------------------------------------


def listed(client, **params):
    response = client.get(reverse("animal:list"), params)
    return [animal.number for animal in response.context["page_obj"]]


@db
def test_numbers_sort_by_their_sequence_both_ways(client, keeper, clinic, dog):
    for number in ("AN-1000000", "AN-000999", "AN-001000", "AN-10000000", "AN-999999"):
        Animal.objects.create(number=number, client=clinic, species=dog)
    client.force_login(keeper)
    ascending = ["AN-000999", "AN-001000", "AN-999999", "AN-1000000", "AN-10000000"]
    assert listed(client, sort="number") == ascending
    assert listed(client, sort="-number") == ascending[::-1]
    assert listed(client) == ascending[::-1]  # newest first by default


@db
def test_breeds_sort_by_what_the_list_shows_both_ways(client, keeper, clinic, dog, beagle):
    rows = {
        "AN-000001": {"breed": beagle},
        "AN-000002": {"breed_text": "akita mix"},
        "AN-000003": {"breed_text": "Collie cross"},
        "AN-000004": {},
    }
    for number, breed in rows.items():
        Animal.objects.create(number=number, client=clinic, species=dog, **breed)
    client.force_login(keeper)
    ascending = listed(client, sort="breed")
    assert ascending[:3] == ["AN-000002", "AN-000001", "AN-000003"]
    descending = listed(client, sort="-breed")
    assert [n for n in descending if n != "AN-000004"] == ["AN-000003", "AN-000001", "AN-000002"]


# --- AN-11: an identifier's surrounding spaces ----------------------------------------------------


@db
@pytest.mark.parametrize(
    ("scheme", "typed", "stored"),
    [
        ("ain", "  840 003 123 456 789 ", "840 003 123 456 789"),
        ("microchip", "\t985  112 003 456 789\n", "985  112 003 456 789"),
        ("brand", "  Lazy  K  ", "Lazy  K"),
    ],
)
def test_surrounding_spaces_go_and_inner_spaces_stay(
    client, keeper, clinic, dog, scheme, typed, stored
):
    client.force_login(keeper)
    response = client.post(
        reverse("animal:create"),
        new_data(clinic, dog, name="Spaced", identifier_scheme=scheme, identifier_value=typed),
    )
    assert response.status_code == 302
    assert Animal.objects.get(name="Spaced").identifiers.get().value == stored
