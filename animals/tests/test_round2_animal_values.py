"""Second-round review of identifier matching, ages and list ordering."""

from datetime import date
from decimal import Decimal

import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.urls import reverse

from animals.models import Animal, AnimalIdentifier, AnimalNumberCounter
from animals.selectors import (
    client_animals,
    identifier_holders,
    identifier_key,
    offered_animals,
    search_animals,
)
from animals.services import DuplicateIdentifier, add_identifier, create_animal, update_animal
from animals.tests.test_animal_views import edit_data, new_data
from core.models import AuditEvent

pytestmark = pytest.mark.django_db


def test_the_database_accepts_an_identifier_with_only_non_ascii_letters(clinic, dog):
    animal = Animal.objects.create(number="AN-000001", client=clinic, species=dog)
    tag = AnimalIdentifier.objects.create(animal=animal, scheme="other", value="牛-耳")
    tag.refresh_from_db()
    assert (tag.value, tag.value_key) == ("牛-耳", "牛耳")


@pytest.mark.parametrize("new_animal", [True, False], ids=["first-identifier", "add-identifier"])
def test_identifier_forms_accept_letters_from_other_scripts(
    client, keeper, clinic, dog, new_animal
):
    client.force_login(keeper)
    if new_animal:
        url = reverse("animal:create")
        data = new_data(clinic, dog, identifier_scheme="ear_tag", identifier_value="κ-Ж")
    else:
        animal = create_animal(actor=keeper, client_id=clinic.pk, species=dog)
        url = reverse("animal:identifier-add", args=[animal.pk])
        data = {"scheme": "ear_tag", "value": "κ-Ж"}
    result = client.post(url, data)
    assert result.status_code == 302, result.context["form"].errors
    tag = AnimalIdentifier.objects.get()
    assert (tag.value, tag.value_key) == ("κ-Ж", "κж")  # ruling 1: case-folded key


@pytest.mark.parametrize("digits", ["١٢", "１２"], ids=["arabic-indic", "fullwidth"])
def test_the_stored_key_and_selector_preserve_decimal_digits_from_other_scripts(
    keeper, clinic, dog, digits
):
    value = f"Ж-3/{digits}"
    animal = create_animal(
        actor=keeper, client_id=clinic.pk, species=dog, identifiers=[("ear_tag", value)]
    )
    tag = animal.identifiers.get()
    # Ruling 1: NFKC makes full-width digits ASCII; digits of another script stay themselves.
    expected = {"١٢": "ж3١٢", "１２": "ж312"}[digits]
    assert (tag.value_key, identifier_key(value)) == (expected, expected)


def test_distinct_unicode_digits_may_be_registered_on_one_animal(keeper, clinic, dog):
    animal = create_animal(
        actor=keeper,
        client_id=clinic.pk,
        species=dog,
        identifiers=[("ear_tag", "Tag-١"), ("ear_tag", "Tag-٢")],
    )
    assert set(animal.identifiers.values_list("value_key", flat=True)) == {"tag١", "tag٢"}


def test_the_database_accepts_distinct_unicode_digits_in_tags_on_one_animal(clinic, dog):
    animal = Animal.objects.create(number="AN-000001", client=clinic, species=dog)
    AnimalIdentifier.objects.create(animal=animal, scheme="ear_tag", value="Tag-١")
    AnimalIdentifier.objects.create(animal=animal, scheme="ear_tag", value="Tag-٢")
    assert animal.identifiers.count() == 2


def test_search_and_holder_lookup_respect_the_digit_in_a_tag(client, keeper, clinic, dog):
    first = create_animal(
        actor=keeper, client_id=clinic.pk, species=dog, identifiers=[("ear_tag", "Tag-١")]
    )
    second = create_animal(actor=keeper, client_id=clinic.pk, species=dog)
    AnimalIdentifier.objects.create(animal=second, scheme="ear_tag", value="Tag-٢")
    client.force_login(keeper)
    query = "tag / ١"
    response = client.get(reverse("animal:list"), {"q": query})
    assert response.status_code == 200
    results = {
        "list": list(response.context["page_obj"]),
        "search": list(search_animals(Animal.objects.all(), query)),
        "holders": identifier_holders(clinic.pk, "ear_tag", query),
    }
    assert results == {"list": [first], "search": [first], "holders": [first]}


def test_combining_acute_is_preserved_in_the_tag_and_filtered_from_the_key(keeper, clinic, dog):
    written = "e\u0301-7"
    animal = create_animal(
        actor=keeper, client_id=clinic.pk, species=dog, identifiers=[("ear_tag", written)]
    )
    tag = animal.identifiers.get()
    # Q2-01, ruling 1: NFKC composes the accent, so the decomposed and composed spellings share
    # a key; the stored value keeps the spelling as written.
    assert (tag.value, tag.value_key) == (written, "é7")
    assert identifier_key("É-7") == "é7"
    assert identifier_holders(clinic.pk, "ear_tag", "e\u0301 / 7") == [animal]


def test_capital_sharp_s_finds_the_same_identifier_as_its_lowercase(keeper, clinic, dog):
    query = "ẞ / 7"
    original = create_animal(
        actor=keeper, client_id=clinic.pk, species=dog, identifiers=[("ear_tag", "ß-7")]
    )
    target = create_animal(actor=keeper, client_id=clinic.pk, species=dog)
    results = {
        "search": list(search_animals(Animal.objects.all(), query)),
        "holders": identifier_holders(clinic.pk, "ear_tag", query),
    }
    try:
        add_identifier(actor=keeper, animal_id=target.pk, scheme="ear_tag", value=query)
    except DuplicateIdentifier as duplicate:
        results["save warning"] = duplicate.holders
    assert results == {
        "search": [original],
        "holders": [original],
        "save warning": {("ear_tag", query): [original]},
    }
    assert not target.identifiers.exists()


def test_ascii_and_other_script_case_pairs_use_the_same_key_in_all_paths(keeper, clinic, dog):
    value = "τ+ж/ø 3"
    query = "Τ Ж·Ø—3"
    animal = create_animal(
        actor=keeper, client_id=clinic.pk, species=dog, identifiers=[("ear_tag", value)]
    )
    tag = animal.identifiers.get()
    assert (tag.value, tag.value_key, identifier_key(query)) == (value, "τжø3", "τжø3")
    assert list(search_animals(Animal.objects.all(), query)) == [animal]
    assert identifier_holders(clinic.pk, "ear_tag", query) == [animal]
    with pytest.raises(ValidationError, match="already has this identifier"):
        add_identifier(actor=keeper, animal_id=animal.pk, scheme="ear_tag", value=query)
    with pytest.raises(IntegrityError, match="animal_identifier_active"), transaction.atomic():
        AnimalIdentifier.objects.create(animal=animal, scheme="ear_tag", value=query)


def test_identifier_search_ignores_a_punctuation_only_query(client, keeper, clinic, dog):
    create_animal(
        actor=keeper, client_id=clinic.pk, species=dog, identifiers=[("ear_tag", "Fold+7")]
    )
    client.force_login(keeper)
    response = client.get(reverse("animal:list"), {"q": "+"})
    assert response.status_code == 200
    assert list(response.context["page_obj"]) == []


def test_punctuation_only_identifier_is_refused_by_service_and_database(keeper, clinic, dog):
    animal = create_animal(actor=keeper, client_id=clinic.pk, species=dog)
    with pytest.raises(ValidationError):
        add_identifier(actor=keeper, animal_id=animal.pk, scheme="ear_tag", value="+/°※")
    with pytest.raises(IntegrityError, match="animal_identifier_value"), transaction.atomic():
        AnimalIdentifier.objects.create(animal=animal, scheme="ear_tag", value="+/°※")
    assert not animal.identifiers.exists()


def test_length_counts_trimmed_characters_and_preserves_inner_spacing(client, keeper, clinic, dog):
    animal = create_animal(actor=keeper, client_id=clinic.pk, species=dog)
    stored = "T\u2003\t/" + "牛" * 56
    client.force_login(keeper)
    url = reverse("animal:identifier-add", args=[animal.pk])
    accepted = client.post(url, {"scheme": "other", "value": f"\u00a0{stored}\u202f"})
    assert accepted.status_code == 302
    tag = animal.identifiers.get()
    assert (tag.value, tag.value_key) == (stored, "t" + "牛" * 56)
    assert identifier_holders(clinic.pk, "other", f" t+{'牛' * 56} ") == [animal]
    assert list(search_animals(Animal.objects.all(), "牛" * 56)) == [animal]
    event = AuditEvent.objects.get(action="animal_identifier.added", object_id=str(tag.pk))
    assert event.after["value"] == stored
    refused = client.post(url, {"scheme": "other", "value": stored + "子"})
    assert refused.status_code == 200
    assert "60 characters" in refused.context["form"].errors["value"][0]
    assert animal.identifiers.count() == 1


@pytest.mark.parametrize("scheme", ["ain", "microchip"])
def test_official_number_formats_still_reject_letters_and_non_ascii_digits(
    keeper, clinic, dog, scheme
):
    animal = create_animal(actor=keeper, client_id=clinic.pk, species=dog)
    for value in ("12345678901234A", "12345678901234٩"):
        with pytest.raises(ValidationError):
            add_identifier(actor=keeper, animal_id=animal.pk, scheme=scheme, value=value)
        with (
            pytest.raises(IntegrityError, match=f"animal_identifier_{scheme}_format"),
            transaction.atomic(),
        ):
            AnimalIdentifier.objects.create(animal=animal, scheme=scheme, value=value)
    assert not animal.identifiers.exists()


def test_signed_zero_is_an_equivalent_estimate_on_the_edit_page(client, keeper, clinic, dog):
    animal = create_animal(
        actor=keeper,
        client_id=clinic.pk,
        species=dog,
        estimated_age_value=Decimal("0.00"),
        estimated_age_unit="days",
        estimated_age_given_on=date(2025, 5, 1),
    )
    client.force_login(keeper)
    data = edit_data(
        animal,
        estimated_age_value="-0",
        estimated_age_unit="days",
        estimated_age_given_on="2025-05-01",
    )
    result = client.post(reverse("animal:edit", args=[animal.pk]), data)
    assert result.status_code == 200
    assert "Change at least one detail" in result.content.decode()
    animal.refresh_from_db()
    assert animal.revision == 1
    assert not AuditEvent.objects.filter(action="animal.updated").exists()


def test_signed_zero_does_not_add_an_age_change_to_an_unrelated_edit(client, keeper, clinic, dog):
    animal = create_animal(
        actor=keeper,
        client_id=clinic.pk,
        species=dog,
        estimated_age_value=Decimal("0.00"),
        estimated_age_unit="days",
        estimated_age_given_on=date(2025, 5, 1),
    )
    client.force_login(keeper)
    result = client.post(
        reverse("animal:edit", args=[animal.pk]),
        edit_data(
            animal,
            name="Fern",
            estimated_age_value="-0",
            estimated_age_unit="days",
            estimated_age_given_on="2025-05-01",
        ),
    )
    assert result.status_code == 302
    animal.refresh_from_db()
    event = AuditEvent.objects.get(action="animal.updated", object_id=str(animal.pk))
    detail = client.get(reverse("animal:detail", args=[animal.pk]))
    changed = [label for label, _, _ in detail.context["history"][-1]["changes"]]
    persisted = str(animal.estimated_age_value)
    assert (event.before["estimated_age_value"], event.after["estimated_age_value"], changed) == (
        persisted,
        persisted,
        ["Animal name"],
    )


def test_overlarge_decimal_estimate_returns_a_validation_error(keeper, clinic, dog):
    animal = create_animal(actor=keeper, client_id=clinic.pk, species=dog)
    with pytest.raises(ValidationError):
        update_animal(
            actor=keeper,
            animal_id=animal.pk,
            expected_revision=1,
            reason="Age as supplied",
            estimated_age_value=Decimal("1e100"),
            estimated_age_unit="days",
            estimated_age_given_on=date(2025, 5, 1),
        )
    animal.refresh_from_db()
    assert (animal.revision, animal.estimated_age_value) == (1, None)
    assert not AuditEvent.objects.filter(action="animal.updated").exists()


def test_service_numbers_sort_across_the_six_digit_boundary_in_each_listing(
    client, keeper, clinic, dog
):
    AnimalNumberCounter.objects.create(key="", last=999998)
    earlier, later = (
        create_animal(actor=keeper, client_id=clinic.pk, species=dog, name="Aster")
        for _ in range(2)
    )
    assert (earlier.number, later.number) == ("AN-999999", "AN-1000000")
    client.force_login(keeper)
    url = reverse("animal:list")
    assert list(client.get(url).context["page_obj"]) == [later, earlier]
    assert list(client.get(url, {"sort": "number"}).context["page_obj"]) == [earlier, later]
    assert list(offered_animals(clinic)) == [earlier, later]
    assert list(client_animals(clinic)) == [earlier, later]


def test_breed_sort_keeps_catalogue_and_written_case_ties_stable(
    client, keeper, clinic, dog, beagle
):
    written, catalogue, preceding, following = (
        create_animal(actor=keeper, client_id=clinic.pk, species=dog, **breed)
        for breed in (
            {"breed_text": "bEAGLE"},
            {"breed": beagle},
            {"breed_text": "akita"},
            {"breed_text": "Collie"},
        )
    )
    client.force_login(keeper)
    url = reverse("animal:list")
    ascending = client.get(url, {"sort": "breed"})
    descending = client.get(url, {"sort": "-breed"})
    assert list(ascending.context["page_obj"]) == [preceding, written, catalogue, following]
    assert list(descending.context["page_obj"]) == [following, written, catalogue, preceding]
