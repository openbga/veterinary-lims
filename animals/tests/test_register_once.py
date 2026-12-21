"""Register an animal once, recognise it again: the New animal form's age choice, the identifier
schemes usual for the species first, the read-only identifier check (only the organization's own
animals, nothing recorded), the side-by-side comparison when an identifier is already held, the
namesake warning (same name, species and owner, no identifier to tell them apart) and the
Animals list's signalment tags with the age today."""

import datetime
import html
import json
import re

import pytest
from django.urls import reverse
from django.utils import timezone

from animals.forms import AnimalForm, IdentifierForm, scheme_choices
from animals.models import AIN_PATTERN, DIGIT_COUNTS, MICROCHIP_PATTERN, Animal, Species
from animals.selectors import namesakes
from animals.services import create_animal
from animals.vocabulary import USUAL_SCHEMES
from clients.models import Client
from core.models import AuditEvent

pytestmark = pytest.mark.django_db

CHIP = "985112003456789"
CREATE = reverse("animal:create")
CHECK = reverse("animal:identifier-check")
AGE_VALUE = "estimated_age_value"


@pytest.fixture
def cs(make_user):
    return make_user("cs", "client_services")


@pytest.fixture
def practice(db):
    return Client.objects.create(
        name="Example Animal Hospital",
        account_number="EXHOSP",
        organization_type="companion_practice",
    )


@pytest.fixture
def cattle(db):
    return Species.objects.create(code="BOVINE", common_name="Cattle", group="bovine")


@pytest.fixture
def ranger(cs, practice, dog, beagle):
    return create_animal(
        actor=cs,
        client_id=practice.pk,
        species=dog,
        breed=beagle,
        name="Ranger",
        sex="male_castrated",
        owner_name="Quincy Placeholder",
        markings="Tricolour, white blaze",
        birth_date=datetime.date(2019, 5, 1),
        identifiers=[("microchip", CHIP)],
    )


def words(response):
    page = html.unescape(response.content.decode())
    return " ".join(re.sub(r"<[^>]+>", " ", page).split())


def new_data(client, species, **changes):
    return {"client": client.pk, "species": species.pk, "sex": "unknown", **changes}


# --- Age choice --------------------------------------------------------------------------------


def test_the_age_choice_is_offered_and_starts_at_date_of_birth(client, cs):
    client.force_login(cs)
    page = client.get(CREATE).content.decode()
    assert "How is the age known?" in page
    assert re.search(r'value="birth"[^>]*checked|checked[^>]*value="birth"', page)
    for label in ("Date of birth known", "Estimated age only", "Not known"):
        assert label in page
    days = re.search(r'data-days-per-unit="([^"]+)"', page).group(1)
    assert json.loads(html.unescape(days))["years"] == "365.25"


def test_a_date_of_birth_saves_without_an_estimate(client, cs, clinic, dog):
    client.force_login(cs)
    data = new_data(clinic, dog, age_known="birth", birth_date="2024-03-02")
    assert client.post(CREATE, data).status_code == 302
    animal = Animal.objects.get()
    assert animal.birth_date == datetime.date(2024, 3, 2) and animal.estimated_age_value is None


def test_an_estimate_saves_without_a_date_of_birth(client, cs, clinic, dog):
    client.force_login(cs)
    data = new_data(
        clinic, dog, age_known="estimate", estimated_age_value="7", estimated_age_unit="years"
    )
    assert client.post(CREATE, data).status_code == 302
    animal = Animal.objects.get()
    assert animal.birth_date is None and animal.estimated_age_given_on == timezone.localdate()


@pytest.mark.parametrize(
    "known, given, field",
    [
        (
            "birth",
            {"estimated_age_value": "7", "estimated_age_unit": "years"},
            "estimated_age_value",
        ),
        ("estimate", {"birth_date": "2024-03-02"}, "birth_date"),
        ("unknown", {"birth_date": "2024-03-02"}, "birth_date"),
    ],
)
def test_a_value_for_the_way_not_chosen_is_refused_and_kept(
    client, cs, clinic, dog, known, given, field
):
    # Only possible without JavaScript, where every field shows.
    client.force_login(cs)
    response = client.post(CREATE, new_data(clinic, dog, name="Pip", age_known=known, **given))
    assert response.status_code == 200 and not Animal.objects.exists()
    assert "You chose" in response.context["form"].errors[field][0]
    assert "Pip" in response.content.decode()


def test_without_the_choice_the_form_takes_the_fields_as_before(client, cs, clinic, dog):
    client.force_login(cs)
    assert client.post(CREATE, new_data(clinic, dog, birth_date="2024-03-02")).status_code == 302


def test_the_edit_form_starts_at_the_way_the_age_is_recorded(client, cs, clinic, dog):
    animal = create_animal(
        actor=cs,
        client_id=clinic.pk,
        species=dog,
        sex="unknown",
        estimated_age_value="3",
        estimated_age_unit="months",
        estimated_age_given_on=datetime.date(2026, 1, 5),
    )
    form = AnimalForm(instance=animal)
    assert form.fields["age_known"].initial == "estimate"
    bare = create_animal(actor=cs, client_id=clinic.pk, species=dog, sex="unknown")
    assert AnimalForm(instance=bare).fields["age_known"].initial == "unknown"


def test_the_receipts_new_animal_rows_keep_the_plain_age_fields():
    from accessions.forms import NewAnimalForm

    form = NewAnimalForm(organizations=[])
    assert "age_known" not in form.fields
    assert form.fields["identifier_scheme"].choices[0] == ("", "No identifier yet")
    assert all(
        isinstance(choices, str) for _value, choices in form.fields["identifier_scheme"].choices
    )


# --- Schemes usual for the species -------------------------------------------------------------


def test_usual_schemes_name_real_schemes_and_groups():
    from animals.models import IdentifierScheme, TaxonomicGroup

    for group, schemes in USUAL_SCHEMES.items():
        assert group in TaxonomicGroup.values
        assert set(schemes) <= set(IdentifierScheme.values) and len(set(schemes)) == len(schemes)


def test_the_schemes_usual_for_the_species_come_first(dog, cattle, chicken):
    dogs = scheme_choices(dog)
    assert dogs[1][0] == "Usual for dog" and dogs[1][1][0][0] == "microchip"
    assert dogs[2][0] == "Other schemes" and "microchip" not in dict(dogs[2][1])
    cows = scheme_choices(cattle)
    assert [value for value, _label in cows[1][1]][:2] == ["ain", "ear_tag"]
    # Every scheme is still offered, once.
    offered = [value for value, _label in cows[1][1] + cows[2][1]]
    assert sorted(offered) == sorted(value for value, _label in scheme_choices()[1:])
    # A species with no usual scheme lists them all in their own order.
    assert scheme_choices(chicken) == scheme_choices()


def test_the_form_orders_the_schemes_for_the_posted_species_and_says_so_for_the_script(
    client, cs, clinic, cattle, dog
):
    form = AnimalForm(new_data(clinic, cattle, identifier_scheme="ain"))
    assert form.fields["identifier_scheme"].choices[1][0] == "Usual for cattle"
    usual = json.loads(form.fields["species"].widget.attrs["data-usual-schemes"])
    assert usual[str(cattle.pk)]["schemes"][0] == "ain"
    assert usual[str(dog.pk)]["label"] == "Usual for dog"
    # A scheme from "Other schemes" still validates.
    form = AnimalForm(new_data(clinic, cattle, identifier_scheme="tattoo", identifier_value="T 41"))
    assert form.is_valid(), form.errors


def test_the_add_identifier_form_lists_the_animals_usual_schemes_first(client, cs, ranger):
    client.force_login(cs)
    response = client.get(reverse("animal:identifier-add", args=[ranger.pk]))
    choices = response.context["form"].fields["scheme"].choices
    assert choices[0] == ("", "Choose a scheme") and choices[1][0] == "Usual for dog"
    assert f'data-animal="{ranger.pk}"' in response.content.decode()


def test_the_digit_counts_say_what_the_patterns_check():
    for scheme, pattern in (("ain", AIN_PATTERN), ("microchip", MICROCHIP_PATTERN)):
        fewest, most = DIGIT_COUNTS[scheme]
        assert re.fullmatch(pattern, "1" * fewest) and re.fullmatch(pattern, "1" * most)
        assert not re.fullmatch(pattern, "1" * (fewest - 1))
        assert not re.fullmatch(pattern, "1" * (most + 1))
    form = IdentifierForm()  # no preview without the animal it is for
    assert "data-identifier-check" not in form.fields["value"].widget.attrs


# --- The as-typed identifier check -------------------------------------------------------------


def check(http, **params):
    response = http.get(CHECK, params)
    assert response.status_code == 200
    return response


def test_the_check_names_the_organizations_animal_holding_it_side_by_side(
    client, cs, ranger, practice
):
    client.force_login(cs)
    response = check(client, client=practice.pk, scheme="microchip", value="985 112 003 456 789")
    text = words(response)
    assert "Already held in this organization" in text
    assert "AN-000001 Ranger" in text and "Beagle" in text and "Castrated male" in text
    assert "Quincy Placeholder" in text and "Tricolour, white blaze" in text
    assert "Use AN-000001 Ranger" in text
    assert reverse("animal:detail", args=[ranger.pk]) in response.content.decode()
    assert "no-cache" in response["Cache-Control"] or "max-age=0" in response["Cache-Control"]


def test_the_check_reveals_no_other_organizations_animal(client, cs, ranger, clinic):
    client.force_login(cs)
    for params in (
        {"client": clinic.pk, "scheme": "microchip", "value": CHIP},
        {"client": 999999, "scheme": "microchip", "value": CHIP},
        {"client": "x", "scheme": "microchip", "value": CHIP},
        {"scheme": "microchip", "value": CHIP},
    ):
        response = check(client, **params)
        assert response.content.decode().strip() == "", params
        assert "Ranger" not in response.content.decode()


def test_the_check_needs_the_same_scheme_and_an_active_holder(client, cs, ranger, practice):
    client.force_login(cs)
    assert words(check(client, client=practice.pk, scheme="ain", value=CHIP)) == ""
    assert words(check(client, client=practice.pk, scheme="bogus", value=CHIP)) == ""
    assert words(check(client, client=practice.pk, scheme="microchip", value="  ")) == ""
    assert words(check(client, client=practice.pk, scheme="microchip", value="x" * 300)) == ""
    Animal.objects.filter(pk=ranger.pk).update(is_active=False)
    assert words(check(client, client=practice.pk, scheme="microchip", value=CHIP)) == ""


def test_the_check_for_an_animal_leaves_it_out_and_uses_its_organization(
    client, cs, ranger, practice, dog
):
    client.force_login(cs)
    other = create_animal(actor=cs, client_id=practice.pk, species=dog, sex="unknown", name="Bo")
    assert words(check(client, animal=ranger.pk, scheme="microchip", value=CHIP)) == ""
    response = check(client, animal=other.pk, client=999, scheme="microchip", value=CHIP)
    assert "Open AN-000001 Ranger" in words(response)


def test_the_check_is_refused_to_those_who_cannot_record_animals(
    client, make_user, ranger, practice
):
    params = {"client": practice.pk, "scheme": "microchip", "value": CHIP}
    for account in (make_user("reader", "pathologist"), make_user("portal", client=practice)):
        client.force_login(account)
        response = client.get(CHECK, params)
        assert response.status_code == 403 and b"Ranger" not in response.content
    client.logout()
    assert client.get(CHECK, params).status_code == 302


def test_the_check_records_nothing_and_escapes_what_was_typed(client, cs, ranger, practice):
    client.force_login(cs)
    before = AuditEvent.objects.count()
    # Punctuation is left out of the comparison, so this still matches, and it is shown escaped.
    page = check(client, client=practice.pk, scheme="microchip", value=f'{CHIP}<">').content
    assert b'<">' not in page and b"&lt;&quot;&gt;" in page
    assert AuditEvent.objects.count() == before


def test_the_check_reads_in_bounded_queries(
    client, cs, practice, dog, django_assert_max_num_queries
):
    for n in range(6):
        animal = Animal.objects.create(
            number=f"AN-0090{n:02d}", client=practice, species=dog, name=f"Pup {n}"
        )
        animal.identifiers.create(scheme="client_own", value="7", created_by=cs)
    client.force_login(cs)
    with django_assert_max_num_queries(12):
        response = check(client, client=practice.pk, scheme="client_own", value="7")
    assert "held by 6 active animals; the first 3 are shown" in words(response)


# --- Comparison when the save finds the identifier held ----------------------------------------


def test_a_duplicate_on_save_sets_the_two_animals_side_by_side(client, cs, ranger, practice, dog):
    client.force_login(cs)
    data = new_data(
        practice,
        dog,
        name="Ranger Two",
        sex="male",
        owner_name="Rowan Placeholder",
        identifier_scheme="microchip",
        identifier_value=CHIP,
    )
    response = client.post(CREATE, data)
    assert response.status_code == 200 and Animal.objects.count() == 1
    text = words(response)
    assert "This entry" in text and "Rowan Placeholder" in text and "Quincy Placeholder" in text
    assert "Use AN-000001 Ranger" in text
    assert "different animal: save anyway" in text


def test_a_duplicate_on_add_identifier_compares_the_stored_animals(
    client, cs, ranger, practice, dog
):
    other = create_animal(actor=cs, client_id=practice.pk, species=dog, sex="female", name="Bo")
    client.force_login(cs)
    response = client.post(
        reverse("animal:identifier-add", args=[other.pk]), {"scheme": "microchip", "value": CHIP}
    )
    text = words(response)
    assert "This entry" in text and "Female" in text and "Castrated male" in text
    assert "Open AN-000001 Ranger" in text and "Use AN-" not in text


# --- Namesakes ----------------------------------------------------------------------------------


def confirmed(data, token):
    return {**data, "confirm_namesakes_offered": token, "confirm_namesakes": "on"}


@pytest.fixture
def daisy(cs, practice, dog):
    return create_animal(
        actor=cs,
        client_id=practice.pk,
        species=dog,
        sex="female",
        name="Daisy",
        owner_name="Quincy Placeholder",
    )


def test_namesakes_are_the_same_name_species_and_owner_with_nothing_to_tell_them_apart(
    cs, daisy, practice, dog, chicken, clinic
):
    assert namesakes(practice.pk, dog.pk, " daisy ", "quincy placeholder") == [daisy]
    assert namesakes(practice.pk, dog.pk, "Daisy", "Someone Else") == []
    assert namesakes(practice.pk, chicken.pk, "Daisy", "Quincy Placeholder") == []
    assert namesakes(clinic.pk, dog.pk, "Daisy", "Quincy Placeholder") == []
    assert namesakes(practice.pk, dog.pk, "", "Quincy Placeholder") == []
    # The new one has an identifier and Daisy has none: still nothing tells them apart.
    assert namesakes(practice.pk, dog.pk, "Daisy", "Quincy Placeholder", identified=True) == [daisy]
    daisy.identifiers.create(scheme="microchip", value="123456789", created_by=cs)
    assert namesakes(practice.pk, dog.pk, "Daisy", "Quincy Placeholder", identified=True) == []
    assert namesakes(practice.pk, dog.pk, "Daisy", "Quincy Placeholder") == [daisy]
    Animal.objects.filter(pk=daisy.pk).update(is_active=False)
    assert namesakes(practice.pk, dog.pk, "Daisy", "Quincy Placeholder") == []


def test_a_namesake_is_shown_and_saved_only_when_confirmed(client, cs, daisy, practice, dog):
    client.force_login(cs)
    data = new_data(practice, dog, name="DAISY", owner_name="Quincy Placeholder", sex="female")
    first = client.post(CREATE, data)
    assert first.status_code == 200 and Animal.objects.count() == 1
    text = words(first)
    assert "same name, species and owner" in text and "Use AN-000001 Daisy" in text
    assert "Not the animal with the same name: save anyway" in text
    token = first.context["form"]["confirm_namesakes_offered"].value()
    # Not ticked, or a token that is not the one issued: shown again.
    assert client.post(CREATE, {**data, "confirm_namesakes_offered": token}).status_code == 200
    forged = {**data, "confirm_namesakes_offered": "x", "confirm_namesakes": "on"}
    assert client.post(CREATE, forged).status_code == 200 and Animal.objects.count() == 1
    done = client.post(
        CREATE, {**data, "confirm_namesakes_offered": token, "confirm_namesakes": "on"}
    )
    assert done.status_code == 302 and Animal.objects.count() == 2


def test_a_namesake_confirmation_does_not_cover_a_new_namesake(client, cs, daisy, practice, dog):
    client.force_login(cs)
    data = new_data(practice, dog, name="Daisy", owner_name="Quincy Placeholder")
    token = client.post(CREATE, data).context["form"]["confirm_namesakes_offered"].value()
    create_animal(
        actor=cs,
        client_id=practice.pk,
        species=dog,
        sex="unknown",
        name="Daisy",
        owner_name="Quincy Placeholder",
    )
    again = client.post(
        CREATE, {**data, "confirm_namesakes_offered": token, "confirm_namesakes": "on"}
    )
    assert again.status_code == 200 and Animal.objects.count() == 2
    assert "2 active animals" in words(again)


def test_a_confirmation_is_one_persons(client, make_user, cs, daisy, practice, dog):
    client.force_login(cs)
    data = new_data(practice, dog, name="Daisy", owner_name="Quincy Placeholder")
    token = client.post(CREATE, data).context["form"]["confirm_namesakes_offered"].value()
    client.force_login(make_user("other", "client_services"))
    again = client.post(
        CREATE, {**data, "confirm_namesakes_offered": token, "confirm_namesakes": "on"}
    )
    assert again.status_code == 200 and Animal.objects.count() == 1


def test_no_namesake_box_until_one_is_found(client, cs, daisy, practice, dog):
    client.force_login(cs)
    assert 'name="confirm_namesakes"' not in client.get(CREATE).content.decode()
    data = new_data(practice, dog, name="Daisy", owner_name="Rowan Placeholder")
    assert client.post(CREATE, data).status_code == 302


# --- Animals list ------------------------------------------------------------------------------


def test_the_list_shows_signalment_tags_with_the_age_today(client, cs, ranger):
    client.force_login(cs)
    page = client.get(reverse("animal:list")).content.decode()
    tags = re.search(r'<ul class="vr-signalment" aria-label="Signalment today">(.*?)</ul>', page)
    items = re.findall(r"<li[^>]*>(.*?)</li>", tags.group(1))
    assert items == ["Dog", "Beagle", "Castrated male", ranger.age_today.capitalize()]
    assert ranger.age_today.endswith("years")


# --- From the review ---------------------------------------------------------------------------


def test_the_edit_form_refuses_a_value_for_the_way_not_chosen(client, cs, ranger):
    client.force_login(cs)
    data = {
        "name": "Ranger",
        "species": ranger.species_id,
        "sex": ranger.sex,
        "age_known": "estimate",
        "birth_date": "2019-05-01",
        "estimated_age_value": "7",
        "estimated_age_unit": "years",
        "owner_name": ranger.owner_name,
        "expected_revision": ranger.revision,
        "reason": "Age re-estimated",
        "is_active": "on",
    }
    response = client.post(reverse("animal:edit", args=[ranger.pk]), data)
    assert response.status_code == 200
    assert "You chose Estimated age only" in response.context["form"].errors["birth_date"][0]
    assert Animal.objects.get(pk=ranger.pk).birth_date == datetime.date(2019, 5, 1)


def test_the_check_with_an_animal_that_is_not_one_shows_nothing(client, cs, ranger):
    client.force_login(cs)
    for animal in ("999999", "x", "-1"):
        assert words(check(client, animal=animal, scheme="microchip", value=CHIP)) == ""


def test_an_estimate_given_today_shows_its_age_in_the_comparison(client, cs, ranger, practice, dog):
    client.force_login(cs)
    data = new_data(
        practice,
        dog,
        age_known="estimate",
        estimated_age_value="2",
        estimated_age_unit="years",
        identifier_scheme="microchip",
        identifier_value=CHIP,
    )
    response = client.post(CREATE, data)
    assert response.context["entry"].age_today == "about 2 years"


def test_a_confirmed_namesake_then_a_duplicate_keeps_the_namesake_confirmed(
    client, cs, daisy, ranger, practice, dog
):
    client.force_login(cs)
    data = new_data(
        practice,
        dog,
        name="Daisy",
        owner_name="Quincy Placeholder",
        identifier_scheme="microchip",
        identifier_value=CHIP,
    )
    token = client.post(CREATE, data).context["form"]["confirm_namesakes_offered"].value()
    held = client.post(CREATE, confirmed(data, token))
    assert held.status_code == 200 and "is held by" in words(held)
    form = held.context["form"]
    assert form["confirm_namesakes"].value() and form["confirm_namesakes_offered"].value() == token
    offered = form["confirm_duplicates_offered"].value()
    done = client.post(
        CREATE,
        {
            **confirmed(data, token),
            "confirm_duplicates_offered": offered,
            "confirm_duplicates": "on",
        },
    )
    assert done.status_code == 302 and Animal.objects.filter(name="Daisy").count() == 2


def test_more_namesakes_than_shown_says_so(client, cs, practice, dog):
    for _n in range(4):
        create_animal(actor=cs, client_id=practice.pk, species=dog, sex="unknown", name="Daisy")
    client.force_login(cs)
    response = client.post(CREATE, new_data(practice, dog, name="Daisy"))
    assert "4 active animals" in words(response) and "the first 3 are shown" in words(response)
