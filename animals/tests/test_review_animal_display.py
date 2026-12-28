"""Regression coverage for combined animal searches, rendered records and demonstration text."""

import json
import logging
from datetime import date, timedelta
from decimal import Decimal

import pytest
from django.core.management import call_command
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils.html import escape
from pytest_django.asserts import assertContains, assertNotContains

from animals.models import Animal, AnimalIdentifier
from animals.services import create_animal, update_animal
from animals.vocabulary import Age
from clients.models import Client, ClientContact
from core.models import Announcement, AuditEvent

pytestmark = pytest.mark.django_db


@pytest.fixture
def practice():
    return Client.objects.create(
        name="Example Referral Practice",
        account_number="EXREF",
        organization_type="companion_practice",
    )


def test_identifier_search_composes_with_filters_before_counting_and_paging(
    client, keeper, clinic, practice, dog, beagle, chicken
):
    def add_matches(first, last):
        matches = Animal.objects.bulk_create(
            Animal(
                number=f"AN-{number:06d}",
                client=clinic,
                species=dog,
                breed=beagle,
                sex="female",
                name=f"Example animal {number}",
            )
            for number in range(first, last + 1)
        )
        AnimalIdentifier.objects.bulk_create(
            AnimalIdentifier(animal=animal, scheme=scheme, value=value, is_active=active)
            for animal in matches
            for scheme, value, active in (
                ("ear_tag", "Former code 914", False),
                ("tattoo", "Code-914 wing", animal == matches[0]),
            )
        )
        return matches

    first = add_matches(1, 2)
    for number, (org, species, sex, active) in enumerate(
        (
            (practice, dog, "female", True),
            (clinic, chicken, "female", True),
            (clinic, dog, "male", True),
            (clinic, dog, "female", False),
        ),
        start=100,
    ):
        animal = Animal.objects.create(
            number=f"AN-{number:06d}", client=org, species=species, sex=sex, is_active=active
        )
        AnimalIdentifier.objects.create(animal=animal, scheme="ear_tag", value="Code 914")

    client.force_login(keeper)
    url = reverse("animal:list")
    filters = {"q": "cODe--914", "species": dog.pk, "client": clinic.pk, "sex": "female"}
    filters.update(active="yes", per_page=25)
    client.get(url, filters)  # Store the page size and warm template caches before measuring.
    with CaptureQueriesContext(connection) as few:
        small = client.get(url, filters)
    few_queries = len(few)
    assert small.status_code == 200
    assert list(small.context["page_obj"]) == first[::-1]
    assert small.context["page_obj"].paginator.count == 2
    assertContains(small, "Code-914 wing")
    assertNotContains(small, "Former code 914")

    more = add_matches(3, 27)
    with CaptureQueriesContext(connection) as many:
        large = client.get(url, filters)
    assert len(many) == few_queries
    assert large.status_code == 200
    page = large.context["page_obj"]
    assert page.paginator.count == 27 and page.paginator.num_pages == 2
    assert list(page) == more[::-1]
    assertContains(large, "of <strong>27</strong> animals matching filters")
    last = client.get(url, {**filters, "page": 2})
    assert list(last.context["page_obj"]) == first[::-1]


def test_number_sort_keeps_working_after_the_six_digit_series_fills(client, keeper, clinic, dog):
    earlier, later = Animal.objects.bulk_create(
        Animal(number=number, client=clinic, species=dog) for number in ("AN-999999", "AN-1000000")
    )
    client.force_login(keeper)
    url = reverse("animal:list")
    assert list(client.get(url).context["page_obj"]) == [later, earlier]
    assert list(client.get(url, {"sort": "number"}).context["page_obj"]) == [earlier, later]


def test_breed_sort_orders_catalog_and_written_breeds_together(client, keeper, clinic, dog, beagle):
    collie, catalog, akita = Animal.objects.bulk_create(
        [
            Animal(number="AN-000001", client=clinic, species=dog, breed_text="Collie cross"),
            Animal(number="AN-000002", client=clinic, species=dog, breed=beagle),
            Animal(number="AN-000003", client=clinic, species=dog, breed_text="Akita mix"),
        ]
    )
    client.force_login(keeper)
    url = reverse("animal:list")
    ascending = client.get(url, {"sort": "breed"})
    descending = client.get(url, {"sort": "-breed"})
    assert list(ascending.context["page_obj"]) == [akita, catalog, collie]
    assert list(descending.context["page_obj"]) == [collie, catalog, akita]


def test_client_panel_counts_only_its_animals_and_links_from_the_first_ten_to_all(
    client, keeper, clinic, dog, practice
):
    practice.parent = clinic
    practice.save(update_fields=["parent"])
    own = Animal.objects.bulk_create(
        Animal(
            number=f"AN-{number:06d}",
            client=clinic,
            species=dog,
            name=f"{'Active' if active else 'Archived'} animal {rank}",
            is_active=active,
        )
        for number, (active, rank) in enumerate(
            [(False, 3), (False, 2), (False, 1), *((True, rank) for rank in range(9, 0, -1))],
            start=1,
        )
    )
    child_animal = Animal.objects.create(
        number="AN-000099", client=practice, species=dog, name="A child organization's animal"
    )

    client.force_login(keeper)
    panel = client.get(reverse("clients:client-detail", args=[clinic.pk]))
    assert panel.status_code == 200
    assert panel.context["animal_count"] == 12
    assert ("animals-heading", "Animals (12)") in panel.context["toc"]
    assert panel.context["animals"] == [*own[3:][::-1], own[2]]
    for animal in (*own[:2], child_animal):
        assertNotContains(panel, animal.number)

    all_url = reverse("animal:list", query={"client": clinic.pk})
    assertContains(panel, f'href="{all_url}"')
    assertContains(panel, "All 12 animals of <bdi>Example Clinic</bdi>")
    listing = client.get(all_url)
    assert listing.status_code == 200
    assert listing.context["page_obj"].paginator.count == 12
    assert set(listing.context["page_obj"]) == set(own)
    assertNotContains(listing, child_animal.number)


def test_animal_text_is_escaped_in_the_lists_record_history_and_duplicate_notice(
    client, keeper, practice, dog
):
    name = "<name-example> & Moss"
    breed = "<breed-example> & cross"
    owner = "<owner-example> & family"
    identifier = "<tag-example> & K9"
    markings = "<mark-example> & white blaze"
    reason = "<reason-example> & updated"
    animal = create_animal(
        actor=keeper,
        client_id=practice.pk,
        species=dog,
        name=name,
        breed_text=breed,
        owner_name=owner,
        identifiers=[("ear_tag", identifier)],
    )
    update_animal(
        actor=keeper, animal_id=animal.pk, expected_revision=1, markings=markings, reason=reason
    )
    client.force_login(keeper)
    list_page = client.get(reverse("animal:list"))
    panel = client.get(reverse("clients:client-detail", args=[practice.pk]))
    detail = client.get(reverse("animal:detail", args=[animal.pk]))
    duplicate = client.post(
        reverse("animal:create"),
        {
            "client": practice.pk,
            "species": dog.pk,
            "sex": "unknown",
            "identifier_scheme": "ear_tag",
            "identifier_value": identifier,
        },
    )
    assertContains(duplicate, "Check identifier")
    for response, values in (
        (list_page, (name, breed, identifier)),
        (panel, (name, breed, identifier)),
        (detail, (name, breed, identifier, markings, reason, owner)),
        (duplicate, (name, identifier)),
    ):
        for value in values:
            assertContains(response, escape(value))
            assertNotContains(response, value)


def test_animal_posts_keep_owner_values_out_of_every_event_and_record_data_out_of_logs(
    client, keeper, practice, dog, caplog
):
    contact = ClientContact.objects.create(
        client=practice,
        name="Synthetic Reception Contact",
        email="review-reception@example.invalid",
        phone="555-010-0198",
    )
    old_owner = "Synthetic Former Owner"
    new_owner = "Synthetic Current Owner"
    name = "Synthetic Animal For Privacy"
    first_value = "Fixture Tag 962"
    second_value = "Fixture Tattoo 307"
    reasons = ("Correct owner spelling", "Earlier tattoo reported wrong", "Tattoo confirmed")
    client.force_login(keeper)
    with caplog.at_level(logging.INFO):
        created = client.post(
            reverse("animal:create"),
            {
                "client": practice.pk,
                "species": dog.pk,
                "name": name,
                "owner_name": old_owner,
                "sex": "unknown",
                "identifier_scheme": "ear_tag",
                "identifier_value": first_value,
            },
        )
        animal = Animal.objects.get()
        changed = client.post(
            reverse("animal:edit", args=[animal.pk]),
            {
                "species": dog.pk,
                "name": name,
                "owner_name": new_owner,
                "sex": "unknown",
                "is_active": "on",
                "expected_revision": 1,
                "reason": reasons[0],
            },
        )
        added = client.post(
            reverse("animal:identifier-add", args=[animal.pk]),
            {"scheme": "tattoo", "value": second_value},
        )
        tag = animal.identifiers.get(scheme="tattoo")
        edit_url = reverse("animal:identifier-edit", args=[animal.pk, tag.pk])
        deactivated = client.post(edit_url, {"expected_revision": 1, "reason": reasons[1]})
        reactivated = client.post(
            edit_url, {"expected_revision": 2, "reason": reasons[2], "is_active": "on"}
        )
        listing = client.get(reverse("animal:list"), {"q": first_value})
        detail = client.get(reverse("animal:detail", args=[animal.pk]))

    assert all(
        response.status_code == 302
        for response in (created, changed, added, deactivated, reactivated)
    )
    assert list(listing.context["page_obj"]) == [animal]
    assertContains(detail, new_owner, count=1)
    assertNotContains(detail, old_owner)

    events = list(AuditEvent.objects.all())
    assert [event.action for event in events] == [
        "animal.created",
        "animal_identifier.added",
        "animal.updated",
        "animal_identifier.added",
        "animal_identifier.updated",
        "animal_identifier.updated",
    ]
    assert events[2].after["owner_name_changed"] is True
    assert events[1].after["value"] == first_value
    assert all(event.after["value"] == second_value for event in events[3:])
    for event in events:
        persisted = json.dumps([event.before, event.after, event.reason])
        assert '"owner_name"' not in persisted
        assert all(
            value not in persisted
            for value in (
                old_owner,
                new_owner,
                contact.name,
                contact.email,
                contact.phone,
                keeper.email,
            )
        )
    assert sum(record.name == "veterinary_lims.request" for record in caplog.records) == 7
    for value in (
        old_owner,
        new_owner,
        contact.name,
        contact.email,
        contact.phone,
        keeper.email,
        name,
        first_value,
        second_value,
        *reasons,
    ):
        assert value not in caplog.text


@pytest.mark.parametrize(
    ("unit", "exact_days", "previous_label", "label"),
    [
        ("weeks", "14", "about 13 days", "about 2 weeks"),
        ("months", "60.875", "about 8 weeks", "about 2 months"),
        ("years", "730.50", "about 23 months", "about 2 years"),
    ],
)
def test_the_age_on_the_record_crosses_exact_boundaries_on_the_estimate_date(
    client, keeper, clinic, dog, monkeypatch, unit, exact_days, previous_label, label
):
    given = date(2024, 2, 29)
    animal = create_animal(
        actor=keeper,
        client_id=clinic.pk,
        species=dog,
        estimated_age_value=Decimal("2.00"),
        estimated_age_unit=unit,
        estimated_age_given_on=given,
    )
    animal.refresh_from_db()
    previous_day = given - timedelta(days=1)
    assert animal.age_at(previous_day) == Age(Decimal(exact_days) - 1, True)
    assert animal.age_at(given) == Age(Decimal(exact_days), True)
    client.force_login(keeper)
    url = reverse("animal:detail", args=[animal.pk])
    for day, expected in ((previous_day, previous_label), (given, label)):
        monkeypatch.setattr("animals.animal_views.timezone.localdate", lambda day=day: day)
        assertContains(client.get(url), expected)


def test_fractional_estimate_and_leap_day_birth_use_exact_elapsed_days(dog, clinic):
    given = date(2024, 2, 29)
    estimate, known_birth = Animal.objects.bulk_create(
        [
            Animal(
                number="AN-000001",
                client=clinic,
                species=dog,
                estimated_age_value=Decimal("1.25"),
                estimated_age_unit="months",
                estimated_age_given_on=given,
            ),
            Animal(number="AN-000002", client=clinic, species=dog, birth_date=given),
        ]
    )
    estimate.refresh_from_db()
    known_birth.refresh_from_db()
    assert estimate.age_at(given - timedelta(days=39)) is None
    assert estimate.age_at(given - timedelta(days=38)) == Age(Decimal("0.046875"), True)
    assert estimate.age_at(date(2024, 3, 1)) == Age(Decimal("39.046875"), True)
    assert known_birth.age_at(given - timedelta(days=1)) is None
    assert known_birth.age_at(given) == Age(Decimal(0), False)
    assert known_birth.age_at(date(2024, 3, 1)) == Age(Decimal(1), False)


@pytest.mark.usefixtures("before_turnaround_announcement")
def test_demo_attribution_by_record_type_and_published_animal_roles(monkeypatch):
    monkeypatch.setenv("DEMO_PASSWORD", "synthetic-test-password-only")
    monkeypatch.setenv("DEMO_ADMIN_PASSWORD", "separate-admin-password-only")
    call_command("seed_demo", announce_accounts=True, verbosity=0)

    recorded = set(
        AuditEvent.objects.filter(object_type__startswith="animals.").values_list(
            "object_type", "actor__username"
        )
    )
    assert recorded == {
        ("animals.species", "demo_supervisor"),
        ("animals.breed", "demo_supervisor"),
        ("animals.animal", "demo_client_services"),
        ("animals.animalgroup", "demo_client_services"),
        ("animals.animalidentifier", "demo_client_services"),
    }
    published = dict(
        line.removeprefix("**").split("**: ", 1)
        for line in Announcement.objects.get(show_on_sign_in=True).body.splitlines()
        if line.startswith("**")
    )
    assert "demo_admin" not in published
    # The wording as joined with the sections, specimen types and units item, the test catalog,
    # the accessions, specimens and code maps items.
    assert published["demo_supervisor"] == (
        "laboratory supervisor: client organizations, sites, contacts, portal access, animals, "
        "specimens and their rejection reasons, species, breeds, sections, specimen types, "
        "units, tests, choice lists, accessions and code maps"
    )
    assert published["demo_client_services"] == (
        "client services: client organizations, sites, contacts, portal access, animals, "
        "accessions, specimens"
    )
    assert published["demo_technologist"] == (
        "technologist: animals; specimens and their receipt decision; results; reads client "
        "organizations, reference data and accessions"
    )
    assert published["demo_pathologist"].startswith("pathologist: results; reads ")
    assert published["demo_billing"].startswith("billing: reads ")
