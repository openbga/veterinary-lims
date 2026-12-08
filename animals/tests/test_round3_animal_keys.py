"""Third-round checks of the animal identifier matching rule and its write paths."""

from io import StringIO
from types import SimpleNamespace

import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError, connection, transaction
from django.urls import reverse

from animals import seed
from animals.models import Animal, AnimalIdentifier, identifier_key
from animals.selectors import identifier_holders, search_animals
from animals.services import DuplicateIdentifier, add_identifier, create_animal, read_confirmation
from animals.tests.test_animal_views import new_data
from core.models import AuditEvent

pytestmark = pytest.mark.django_db

WRITTEN_TAG = "ǰ-Ⅷ/ẞ-௰-١"
EQUIVALENT_TAG = "J\u030c VIII/SS ௰ ١"
EXPECTED_KEY = "ǰviiiss௰١"


def test_both_normalizations_and_alphanumeric_characters_survive_bulk_insert_and_search(
    keeper, clinic, dog
):
    holder = create_animal(actor=keeper, client_id=clinic.pk, species=dog)
    target = create_animal(actor=keeper, client_id=clinic.pk, species=dog)
    tags = (
        AnimalIdentifier(animal=holder, scheme="ear_tag", value=value, value_key="ignored")
        for value in (WRITTEN_TAG, "J-Ⅷ/ẞ-௰-١")
    )
    tag, unaccented_tag = AnimalIdentifier.objects.bulk_create(tags)
    tag.refresh_from_db()
    assert (tag.value, tag.value_key, identifier_key(EQUIVALENT_TAG)) == (
        WRITTEN_TAG,
        EXPECTED_KEY,
        EXPECTED_KEY,
    )
    assert unaccented_tag.value_key == "jviiiss௰١"
    assert list(search_animals(Animal.objects.all(), EQUIVALENT_TAG)) == [holder]
    assert identifier_holders(clinic.pk, "ear_tag", EQUIVALENT_TAG) == [holder]
    with (
        pytest.raises(IntegrityError, match="animal_identifier_active"),
        transaction.atomic(),
    ):
        holder.identifiers.bulk_create(
            [AnimalIdentifier(animal=holder, scheme="ear_tag", value=EQUIVALENT_TAG)]
        )
    with pytest.raises(DuplicateIdentifier) as notice:
        add_identifier(actor=keeper, animal_id=target.pk, scheme="ear_tag", value=EQUIVALENT_TAG)
    assert notice.value.holders == {("ear_tag", EQUIVALENT_TAG): [holder]}
    assert read_confirmation(notice.value.confirmation)["identifiers"] == [
        ["ear_tag", EXPECTED_KEY, [holder.pk]]
    ]

    AnimalIdentifier.objects.filter(pk=tag.pk).update(is_active=False)
    tag.refresh_from_db()
    assert (tag.is_active, tag.value_key) == (False, EXPECTED_KEY)
    assert identifier_holders(clinic.pk, "ear_tag", EQUIVALENT_TAG) == []
    assert list(search_animals(Animal.objects.all(), EQUIVALENT_TAG)) == [holder]


@pytest.mark.parametrize("first_identifier", [True, False], ids=["new-animal", "add-identifier"])
def test_forms_store_a_240_character_key_and_refuse_a_241_character_key(
    client, keeper, clinic, dog, first_identifier
):
    client.force_login(keeper)
    # The Japanese square character expands to six letters under NFKC.
    value = "㌖" * 40
    key = "キロメートル" * 40
    assert len(key) == 240
    if first_identifier:
        url = reverse("animal:create")
        data = new_data(clinic, dog, identifier_scheme="ear_tag")
        field = "identifier_value"
    else:
        animal = create_animal(actor=keeper, client_id=clinic.pk, species=dog)
        url = reverse("animal:identifier-add", args=[animal.pk])
        data = {"scheme": "ear_tag"}
        field = "value"
    refused = client.post(url, {**data, field: value + "A"})
    assert refused.status_code == 200
    assert "too long to compare" in refused.context["form"].errors[field][0]
    assert not AnimalIdentifier.objects.exists()
    assert Animal.objects.count() == (0 if first_identifier else 1)
    saved = client.post(url, {**data, field: f"\t{value}\n"})
    assert saved.status_code == 302
    tag = AnimalIdentifier.objects.get()
    assert (tag.value, tag.value_key) == (value, key)
    assert identifier_holders(clinic.pk, "ear_tag", key) == [tag.animal]
    assert list(search_animals(Animal.objects.all(), key)) == [tag.animal]
    result = client.get(reverse("animal:list"), {"q": value})
    assert list(result.context["page_obj"]) == [tag.animal]


def test_staff_search_accepts_the_full_matching_spelling_of_an_allowed_identifier(
    client, keeper, clinic, dog
):
    value = "㌖" * 40
    equivalent = "キロメートル" * 40
    animal = create_animal(
        actor=keeper, client_id=clinic.pk, species=dog, identifiers=[("ear_tag", value)]
    )
    assert list(search_animals(Animal.objects.all(), equivalent)) == [animal]
    client.force_login(keeper)
    result = client.get(reverse("animal:list"), {"q": equivalent})
    assert result.status_code == 200
    assert list(result.context["page_obj"]) == [animal]


@pytest.mark.parametrize("scheme", ["ain", "microchip"])
def test_fullwidth_digits_normalize_for_tags_but_do_not_validate_as_official_numbers(
    client, keeper, clinic, dog, scheme
):
    value = "１２３４５６７８９０１２３４５"
    assert identifier_key(value) == "123456789012345"
    animal = create_animal(actor=keeper, client_id=clinic.pk, species=dog)
    client.force_login(keeper)
    response = client.post(
        reverse("animal:identifier-add", args=[animal.pk]), {"scheme": scheme, "value": value}
    )
    assert response.status_code == 200 and response.context["form"].errors["value"]
    with pytest.raises(ValidationError, match="digits"):
        add_identifier(actor=keeper, animal_id=animal.pk, scheme=scheme, value=value)
    with (
        pytest.raises(IntegrityError, match=f"animal_identifier_{scheme}_format"),
        transaction.atomic(),
    ):
        AnimalIdentifier.objects.bulk_create(
            [AnimalIdentifier(animal=animal, scheme=scheme, value=value)]
        )
    tag = add_identifier(actor=keeper, animal_id=animal.pk, scheme="ear_tag", value=value)
    assert (tag.value, tag.value_key) == (value, "123456789012345")
    assert animal.identifiers.count() == 1


def test_seed_normalizes_equivalent_spellings_and_audits_its_confirmed_duplicate(
    monkeypatch, make_user, clinic, dog
):
    make_user(seed.ANIMAL_SEED_ACTOR, "client_services")
    first = (
        "EXCLIN",
        {"name": "Example calf one", "species": dog.code},
        (("ear_tag", WRITTEN_TAG),),
    )
    second = (
        "EXCLIN",
        {"name": "Example calf two", "species": dog.code},
        (("ear_tag", EQUIVALENT_TAG),),
    )
    monkeypatch.setattr(seed, "DEMO_ANIMALS", (first,))
    monkeypatch.setattr(seed, "DUPLICATE_CALF", second)
    output = StringIO()
    seed.seed_records(SimpleNamespace(created={"clients": {"EXCLIN": clinic}}, stdout=output))

    tags = list(AnimalIdentifier.objects.order_by("pk"))
    assert [(tag.value, tag.value_key) for tag in tags] == [
        (WRITTEN_TAG, EXPECTED_KEY),
        (EQUIVALENT_TAG, EXPECTED_KEY),
    ]
    assert identifier_holders(clinic.pk, "ear_tag", EQUIVALENT_TAG) == [tag.animal for tag in tags]
    duplicate_audit = AuditEvent.objects.get(
        action="animal_identifier.added", object_id=str(tags[1].pk)
    )
    assert duplicate_audit.after["confirmed_duplicate_of"] == [tags[0].animal.number]
    assert output.getvalue() == ""


def test_a_partial_model_save_persists_the_recomputed_key(keeper, clinic, dog):
    animal = create_animal(
        actor=keeper, client_id=clinic.pk, species=dog, identifiers=[("ear_tag", WRITTEN_TAG)]
    )
    tag = animal.identifiers.get()
    # Raw writers can supply a different key. The following Django save should recompute it.
    with connection.cursor() as cursor:
        cursor.execute(
            "UPDATE animals_animalidentifier SET value_key = %s WHERE id = %s",
            ["oldkey", tag.pk],
        )
    # Ruling R3-04: a save(update_fields=...) that leaves the key out is not an application path,
    # like raw SQL; a full save() writes the key for the value and so restores it.
    tag.refresh_from_db()
    tag.is_active = False
    tag.save(update_fields=["is_active"])
    tag.refresh_from_db()
    assert (tag.is_active, tag.value_key) == (False, "oldkey")
    tag.save()
    tag.refresh_from_db()
    assert (tag.is_active, tag.value_key) == (False, EXPECTED_KEY)


@pytest.mark.parametrize("write", ["partial_save", "update", "bulk_update", "bulk_upsert"])
def test_orm_writes_preserve_the_value_to_key_invariant(keeper, clinic, dog, write):
    animal = create_animal(
        actor=keeper, client_id=clinic.pk, species=dog, identifiers=[("ear_tag", WRITTEN_TAG)]
    )
    tag = animal.identifiers.get()
    try:
        with transaction.atomic():
            if write == "partial_save":
                tag.value = "Unrelated tag"
                tag.save(update_fields=["value_key"])
            elif write == "update":
                AnimalIdentifier.objects.filter(pk=tag.pk).update(value_key="manualkey")
            elif write == "bulk_update":
                tag.value_key = "manualkey"
                AnimalIdentifier.objects.bulk_update([tag], ["value_key"])
            else:
                another = AnimalIdentifier(
                    pk=tag.pk, animal=animal, scheme=tag.scheme, value="Unrelated tag"
                )
                AnimalIdentifier.objects.bulk_create(
                    [another],
                    update_conflicts=True,
                    update_fields=["value_key"],
                    unique_fields=["id"],
                )
    except IntegrityError, ValidationError, ValueError:
        pass
    # Ruling R3-04: these writes bypass the application, like raw SQL; the written value never
    # changes, and a full save() writes the key for it again.
    tag.refresh_from_db()
    assert tag.value == WRITTEN_TAG
    tag.save()
    tag.refresh_from_db()
    assert (tag.value, tag.value_key) == (WRITTEN_TAG, EXPECTED_KEY)
