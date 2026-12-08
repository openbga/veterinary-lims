"""The cases next to each point of the second review round's rulings: one identifier matching
rule computed by the application (1), signed confirmations (2, in test_review_fixes), migration
guards that lock before counting and refuse before any rule is dropped (3), a seed that leaves out
what the laboratory's configuration refuses (4), and estimated ages normalized once (5)."""

import io
from datetime import date
from decimal import Decimal

import pytest
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import DatabaseError, IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.urls import reverse

from animals.models import Animal, AnimalIdentifier, Species, identifier_key
from animals.selectors import identifier_holders, search_animals
from animals.services import add_identifier, create_animal, update_animal
from animals.tests.test_animal_views import new_data
from core.models import AuditEvent

db = pytest.mark.django_db
committed = pytest.mark.django_db(transaction=True)


# --- 1. One matching rule, computed by the application ------------------------------------------


@pytest.mark.parametrize(
    ("first", "second", "same"),
    [
        ("ß-7", "ẞ 7", True),  # case folding
        ("SS7", "ß7", True),
        ("\u00e97", "e\u03017", True),  # composed and decomposed accents
        ("Ｔ１２", "t12", True),  # full-width letters and digits
        ("ﬁ 1", "FI1", True),  # a compatibility ligature
        ("١٢", "12", False),  # digits of another script stay themselves
        ("١٢", "٢١", False),
        ("A/B+C", "a b c", True),  # punctuation and spaces ignored
        ("Ø 17", "Æ 17", False),
    ],
)
def test_the_matching_rule(first, second, same):
    assert (identifier_key(first) == identifier_key(second)) is same


@db
def test_a_value_without_a_letter_or_digit_is_refused_on_every_path(client, keeper, clinic, dog):
    animal = create_animal(actor=keeper, client_id=clinic.pk, species=dog)
    with pytest.raises(ValidationError, match="at least one letter or digit"):
        add_identifier(actor=keeper, animal_id=animal.pk, scheme="other", value="— / +")
    with pytest.raises(ValidationError, match="at least one letter or digit"):
        create_animal(actor=keeper, client_id=clinic.pk, species=dog, identifiers=[("brand", "°※")])
    client.force_login(keeper)
    response = client.post(
        reverse("animal:create"),
        new_data(clinic, dog, name="Dots", identifier_scheme="other", identifier_value="..."),
    )
    assert "at least one letter or digit" in response.content.decode()
    assert not AnimalIdentifier.objects.exists()


@db
def test_letters_of_any_script_alone_are_an_identifier(keeper, clinic, dog):
    animal = create_animal(
        actor=keeper, client_id=clinic.pk, species=dog, identifiers=[("brand", "ЖК-牛")]
    )
    tag = animal.identifiers.get()
    assert (tag.value, tag.value_key) == ("ЖК-牛", "жк牛")
    assert identifier_holders(clinic.pk, "brand", "ЖК 牛") == [animal]
    assert identifier_holders(clinic.pk, "brand", "жк 牛", exclude_animal=animal) == []
    assert list(search_animals(Animal.objects.all(), "жк")) == [animal]


@db
def test_a_key_too_long_to_compare_is_refused(keeper, clinic, dog):
    animal = create_animal(actor=keeper, client_id=clinic.pk, species=dog)
    expanding = "ﷺ" * 17  # one character that NFKC writes as 15 letters: 255 in all
    with pytest.raises(ValidationError, match="too long to compare"):
        add_identifier(actor=keeper, animal_id=animal.pk, scheme="other", value=expanding)


@db
def test_identifier_search_uses_the_key_only_and_names_and_numbers_are_unaffected(
    keeper, clinic, dog
):
    tagged = create_animal(
        actor=keeper, client_id=clinic.pk, species=dog, identifiers=[("ear_tag", "Fold+7")]
    )
    named = create_animal(actor=keeper, client_id=clinic.pk, species=dog, name="Bow+Tie")
    animals = Animal.objects.all()
    assert list(search_animals(animals, "+")) == [named]  # by name only
    assert list(search_animals(animals, "FOLD 7")) == [tagged]
    assert list(search_animals(animals, "fold7")) == [tagged]
    assert list(search_animals(animals, tagged.number)) == [tagged]
    assert not search_animals(animals, "Fold+8").exists()


@db
@pytest.mark.parametrize("scheme", ["ain", "microchip"])
def test_official_formats_take_ascii_digits_only(keeper, clinic, dog, scheme):
    animal = create_animal(actor=keeper, client_id=clinic.pk, species=dog)
    for value in ("８４０００３１２３４５６７８９", "840٠٠٣١٢٣٤٥٦٧٨٩"):
        with pytest.raises(ValidationError):
            add_identifier(actor=keeper, animal_id=animal.pk, scheme=scheme, value=value)
    assert not animal.identifiers.exists()


@db
def test_equivalent_spellings_are_one_identifier_on_one_animal_and_a_duplicate_across_animals(
    keeper, clinic, dog
):
    from animals.services import DuplicateIdentifier

    first = create_animal(
        actor=keeper, client_id=clinic.pk, species=dog, identifiers=[("ear_tag", "Straße 7")]
    )
    with pytest.raises(ValidationError, match="already has this identifier"):
        add_identifier(actor=keeper, animal_id=first.pk, scheme="ear_tag", value="STRASSE-7")
    second = create_animal(actor=keeper, client_id=clinic.pk, species=dog)
    with pytest.raises(DuplicateIdentifier):
        add_identifier(actor=keeper, animal_id=second.pk, scheme="ear_tag", value="strasse7")


# --- 3. Migration guards --------------------------------------------------------------------------


LATEST = "0005_species_and_breed_keep_their_ids"


def migrate(target):
    MigrationExecutor(connection).migrate([("animals", target)])


def applied():
    return {
        name
        for app, name in MigrationExecutor(connection).loader.applied_migrations
        if app == "animals"
    }


@committed
@pytest.mark.parametrize("target", ["0004_animal_database_rules", "0003_animals_and_identifiers"])
def test_a_refused_unapply_keeps_every_rule_working(keeper, clinic, dog, target):
    animal = create_animal(actor=keeper, client_id=clinic.pk, species=dog)
    try:
        with pytest.raises(DatabaseError, match="Refusing to unapply animals.0005"):
            migrate(target)
        assert LATEST in applied()
        with pytest.raises(IntegrityError, match="never changes"), transaction.atomic():
            Animal.objects.filter(pk=animal.pk).update(number="AN-000099")
        with pytest.raises(IntegrityError, match="keeps its id"), transaction.atomic():
            Species.objects.filter(pk=dog.pk).update(id=dog.pk + 1000)
    finally:
        migrate(LATEST)


@committed
def test_empty_tables_unapply_every_animal_migration_and_apply_again():
    try:
        for target in (
            "0004_animal_database_rules",
            "0003_animals_and_identifiers",
            "0002_database_rules",
        ):
            migrate(target)
            assert target in applied()
    finally:
        migrate(LATEST)
    assert LATEST in applied()


# --- 4. The seed on a laboratory's own configuration ----------------------------------------------


@committed
def test_the_seed_leaves_out_and_counts_what_the_configuration_refuses(monkeypatch):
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
    Species.objects.filter(code="HORSE").update(is_active=False)  # Comet and Maple
    Species.objects.filter(code="DOG").update(neutered_sex_values=False)  # Biscuit
    species = list(Species.objects.order_by("pk").values())
    output = io.StringIO()
    call_command("seed_demo", verbosity=1, stdout=output)
    assert "Left out 3 example animals" in output.getvalue()
    names = set(Animal.objects.values_list("name", flat=True))
    assert {"Comet", "Maple", "Biscuit"}.isdisjoint(names)
    assert {"Juniper", "Pepper", "Clover", "Daisy"} <= names
    assert list(Species.objects.order_by("pk").values()) == species
    assert not demo.is_sealed(Lab.objects.get())
    # Nothing of a left-out animal remains: no number taken for it shows, no event names it.
    assert not AuditEvent.objects.filter(after__name__in=["Comet", "Maple", "Biscuit"]).exists()


# --- 5. Estimated ages ----------------------------------------------------------------------------


@db
@pytest.mark.parametrize(
    "value",
    [
        Decimal("NaN"),
        Decimal("Infinity"),
        Decimal("-Infinity"),
        Decimal("1e100"),
        "abc",
        Decimal("10000"),
    ],
)
def test_an_unusable_estimate_is_an_ordinary_validation_error(keeper, clinic, dog, value):
    animal = create_animal(actor=keeper, client_id=clinic.pk, species=dog)
    estimate = dict(estimated_age_unit="days", estimated_age_given_on=date(2025, 5, 1))
    with pytest.raises(ValidationError):
        update_animal(
            actor=keeper,
            animal_id=animal.pk,
            expected_revision=1,
            reason="Age",
            estimated_age_value=value,
            **estimate,
        )
    with pytest.raises(ValidationError):
        create_animal(
            actor=keeper, client_id=clinic.pk, species=dog, estimated_age_value=value, **estimate
        )
    assert Animal.objects.count() == 1


@db
@pytest.mark.parametrize(
    ("value", "stored"),
    [
        (Decimal("-0"), "0.00"),
        (Decimal("-0.00"), "0.00"),
        (Decimal("9999.99"), "9999.99"),
        (Decimal("3"), "3.00"),
    ],
)
def test_an_estimate_is_recorded_as_stored(keeper, clinic, dog, value, stored):
    animal = create_animal(
        actor=keeper,
        client_id=clinic.pk,
        species=dog,
        estimated_age_value=value,
        estimated_age_unit="days",
        estimated_age_given_on=date(2025, 5, 1),
    )
    animal.refresh_from_db()
    event = AuditEvent.objects.get(action="animal.created", object_id=str(animal.pk))
    assert (str(animal.estimated_age_value), event.after["estimated_age_value"]) == (stored, stored)


@db
def test_more_places_than_the_column_keeps_is_refused_not_rounded(keeper, clinic, dog):
    with pytest.raises(ValidationError, match="decimal places"):
        create_animal(
            actor=keeper,
            client_id=clinic.pk,
            species=dog,
            estimated_age_value=Decimal("2.001"),
            estimated_age_unit="weeks",
            estimated_age_given_on=date(2025, 5, 1),
        )
