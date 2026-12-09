"""The not-yet-mapped page: the laboratory's records with no map in a code system, per kind and
system, with the "Map" link that opens the new-map form filled in. Every reader opens the page;
only keepers see the link. A kind or system that is not valid is a form error, never a 500 (rule 9).

Synthetic data only.
"""

import html
from datetime import timedelta
from urllib.parse import parse_qs, urlsplit

import pytest
from django.urls import reverse

from animals.models import Species
from animals.services import add_breed
from catalog.models import Coolant, ResultKind, Section, SpecimenType, Unit
from terminology import services
from terminology.tests.conftest import READERS
from terminology.tests.pages import CREATE, UNMAPPED, content, field_value, species, text

pytestmark = pytest.mark.django_db
SYSTEM = "Example terms"


def seen(response):
    return html.unescape(content(response))


def ask(client, kind="species", system=SYSTEM, **extra):
    response = client.get(UNMAPPED, {"kind": kind, "system": system, **extra})
    assert response.status_code == 200, (kind, system, extra)
    return response


def shown(response):
    """(local code, why) of every row, in order."""
    return [(row.record.local_code, row.why) for row in response.context["rows"]]


def links(response):
    """The Map links of the page, as the query each one carries."""
    found = []
    for part in text(response).split('href="')[1:]:
        href = html.unescape(part.split('"', 1)[0])
        if href.startswith(CREATE + "?"):
            found.append({k: v[0] for k, v in parse_qs(urlsplit(href).query).items()})
    return found


@pytest.fixture
def sup(client, keeper):
    client.force_login(keeper)
    return keeper


@pytest.fixture
def records(keeper):
    """Two active species and a retired one, breeds (one with no code), and catalog records."""
    dog = species("DOG", "Dog")
    species("CAT", "Cat")
    species("OLD", "Old species", is_active=False)
    add_breed(actor=keeper, species_id=dog.pk, name="Beagle", code="BEAGLE")
    add_breed(actor=keeper, species_id=dog.pk, name="Mixed")
    SpecimenType.objects.create(code="SERUM", name="Serum", coolant=Coolant.COLD_PACKS)
    SpecimenType.objects.create(
        code="OLD-TYPE", name="Old type", coolant="ambient", is_active=False
    )
    Unit.objects.create(code="MMOL-L", symbol="mmol/L")
    return dog


def test_the_page_asks_for_a_kind_and_a_system_before_it_lists_anything(client, sup, records):
    response = client.get(UNMAPPED)
    assert response.status_code == 200
    assert response.context["rows"] is None
    assert "Show records" in seen(response)
    assert "Not yet mapped" in seen(response)
    assert "Every record is mapped" not in seen(response)


def test_the_form_offers_every_kind_but_organism(client, sup):
    response = client.get(UNMAPPED)
    offered = [value for value, _ in response.context["form"].fields["kind"].choices]
    assert "organism" not in offered
    assert {"species", "breed", "specimen_type", "test", "component", "unit"} <= set(offered)


def test_a_kind_lists_the_active_records_with_no_map(client, sup, records):
    response = ask(client)
    assert shown(response) == [("CAT", "never"), ("DOG", "never")]
    body = seen(response)
    assert "Species records that are active with no map in Example terms" in body
    assert "Old species" not in body and "Never mapped" in body
    assert response.context["rows"][0].record.name == "Cat"


def test_the_include_retired_checkbox_adds_the_retired_records(client, sup, records):
    response = ask(client, retired="on")
    assert shown(response) == [("CAT", "never"), ("DOG", "never"), ("OLD", "never")]
    body = seen(response)
    assert "Old species" in body and "Retired" in body
    assert "that are active" not in body
    assert 'name="retired"' in text(response) and "checked" in text(response)
    assert "Include retired records" in body
    # Without it the retired one stays out, and the box is not checked.
    plain = ask(client)
    assert "OLD" not in [code for code, _ in shown(plain)]


def test_a_mapped_record_is_left_out_and_an_ended_one_says_so(client, sup, records, add_map, day):
    add_map(local_code="DOG", code="D-1")
    add_map(
        local_code="CAT",
        code="C-1",
        valid_from=day - timedelta(days=90),
        valid_to=day - timedelta(days=30),
    )
    response = ask(client)
    assert shown(response) == [("CAT", "ended")]
    assert "Every map has ended" in seen(response)


def test_a_map_that_starts_later_counts_as_mapped(client, sup, records, add_map, day):
    add_map(local_code="DOG", code="D-1", valid_from=day + timedelta(days=5))
    assert shown(ask(client)) == [("CAT", "never")]


def test_a_map_that_ends_today_no_longer_covers_the_record(client, sup, records, add_map, day):
    add_map(local_code="DOG", code="D-1", valid_from=day - timedelta(days=5), valid_to=day)
    assert ("DOG", "ended") in shown(ask(client))


def test_the_system_is_compared_without_capitals_and_spaces(client, sup, records, add_map):
    add_map(local_code="DOG", system="Example terms", code="D-1")
    assert shown(ask(client, system="EXAMPLE   terms")) == [("CAT", "never")]
    assert shown(ask(client, system="  example terms ")) == [("CAT", "never")]
    # A map in another system does not cover the record.
    assert ("DOG", "never") in shown(ask(client, system="Other terms"))


def test_a_known_system_is_written_as_listed(client, sup, records, add_map):
    add_map(local_code="DOG", system="LOINC", code="D-1")
    response = ask(client, system="loinc")
    assert shown(response) == [("CAT", "never")]
    assert response.context["chosen"]["system"] == "LOINC"
    assert "no map in LOINC in use today" in seen(response)
    assert links(response) == [{"kind": "species", "local_code": "CAT", "system": "LOINC"}]


def test_each_kind_lists_its_own_records(client, sup, keeper, records, day):
    from catalog.choice_lists import add_choice_value, create_choice_list
    from catalog.lab_tests import add_component, create_test

    section = Section.objects.create(code="CLINPATH", name="Clinical pathology")
    serum = SpecimenType.objects.get(code="SERUM")
    test = create_test(
        actor=keeper,
        code="CBC",
        name="Blood count",
        section=section,
        specimen_types=[serum],
    )
    add_component(
        actor=keeper,
        test_id=test.pk,
        code="WBC",
        name="Leukocytes",
        kind=ResultKind.NUMERIC,
        unit=Unit.objects.get(code="MMOL-L"),
        decimals=1,
    )
    pos_neg = create_choice_list(actor=keeper, code="POS-NEG", name="Positive or negative")
    add_choice_value(actor=keeper, choice_list_id=pos_neg.pk, code="POS", label="Positive")
    expected = {
        "species": [("CAT", "never"), ("DOG", "never")],
        "breed": [("DOG/BEAGLE", "never"), ("", "no_code")],
        "specimen_type": [("SERUM", "never")],
        "test": [("CBC", "never")],
        "component": [("CBC/WBC", "never")],
        "unit": [("MMOL-L", "never")],
        "choice_value": [("POS-NEG/POS", "never")],
    }
    for kind, rows in expected.items():
        assert sorted(shown(ask(client, kind=kind))) == sorted(rows), kind
    # A map of one kind and system covers only that kind.
    services.create_map(
        actor=keeper,
        local_kind="component",
        local_code="CBC/WBC",
        system=SYSTEM,
        code="W-1",
        valid_from=day,
    )
    assert shown(ask(client, kind="component")) == []
    assert "Every record is mapped" in seen(ask(client, kind="component"))
    assert shown(ask(client, kind="test")) == [("CBC", "never")]


def test_a_breed_without_a_code_asks_for_one_and_has_no_map_link(client, sup, records):
    response = ask(client, kind="breed")
    assert ("", "no_code") in shown(response)
    body = seen(response)
    assert "Give the breed a code before it can be mapped" in body
    assert "Mixed (Dog)" in body
    queries = links(response)
    assert queries == [{"kind": "breed", "local_code": "DOG/BEAGLE", "system": SYSTEM}]


def test_the_map_link_carries_kind_local_code_and_system_and_fills_the_form(
    client, sup, records, day
):
    response = ask(client, kind="breed", system="Example  Terms")
    (link,) = links(response)
    assert link == {"kind": "breed", "local_code": "DOG/BEAGLE", "system": "Example Terms"}
    form = client.get(CREATE, link)
    assert field_value(form, "local_code") == "DOG/BEAGLE"
    assert field_value(form, "system") == "Example Terms"
    assert '<option value="breed" selected' in text(form)
    assert field_value(form, "valid_from") == day.isoformat()
    # Adding the map there takes the record off the list.
    posted = client.post(
        CREATE,
        {
            **link,
            "local_kind": link["kind"],
            "code": "B-1",
            "display": "",
            "system_release": "",
            "valid_from": day.isoformat(),
            "valid_to": "",
            "note": "",
        },
    )
    assert posted.status_code == 302
    assert links(ask(client, kind="breed", system="Example  Terms")) == []


def test_a_system_with_characters_that_need_encoding_travels_intact(client, sup, records):
    system = "Ex & ample=terms #1 ünï"
    (link, *_) = links(ask(client, system=system))
    assert link["system"] == system
    assert html.unescape(field_value(client.get(CREATE, link), "system")) == system


@pytest.mark.parametrize("role", READERS)
def test_every_reader_sees_the_list_and_only_keepers_see_the_map_link(
    client, make_user, records, role
):
    client.force_login(make_user(f"u-{role}", role))
    response = ask(client)
    assert shown(response) == [("CAT", "never"), ("DOG", "never")]
    keeps = role in ("admin", "supervisor")
    assert bool(links(response)) is keeps
    assert response.context["can_keep_maps"] is keeps
    assert (">Map<" in content(response)) is keeps
    assert ("Action</span>" in content(response)) is keeps


@pytest.mark.parametrize(
    "query",
    [
        {"kind": "organism", "system": SYSTEM},
        {"kind": "x", "system": SYSTEM},
        {"kind": "", "system": SYSTEM},
        {"kind": "SPECIES", "system": SYSTEM},
        {"kind": "species"},
        {"kind": "species", "system": "   "},
        {"kind": "species", "system": "S" * 121},
        {"kind": "\x00", "system": "\x00"},
        {"kind": "k" * 500, "system": SYSTEM},
        {"system": SYSTEM},
        {"kind": ["species", "x"], "system": [SYSTEM, "y"]},  # the last of each counts
    ],
)
def test_an_invalid_choice_is_a_form_error_not_a_500(client, sup, records, query):
    client.raise_request_exception = False
    response = client.get(UNMAPPED, query)
    assert response.status_code == 200
    assert response.context["rows"] is None and response.context["form"].errors
    assert "Every record is mapped" not in seen(response)
    assert not links(response)


def test_an_organism_kind_says_to_choose_from_the_list(client, sup, records):
    response = client.get(UNMAPPED, {"kind": "organism", "system": SYSTEM})
    assert "Select a valid choice" in seen(response)
    assert "organism is not one of the available choices" in seen(response)


def test_the_last_of_repeated_values_counts(client, sup, records):
    response = client.get(UNMAPPED, {"kind": ["x", "species"], "system": ["y", SYSTEM]})
    assert response.status_code == 200 and shown(response)[0][0] == "CAT"


def test_html_in_a_records_name_is_escaped(client, sup):
    species("DOG", "<img src=x onerror=alert(1)>")
    response = ask(client)
    raw = text(response)
    assert "<img src=x" not in raw and "&lt;img src=x onerror=alert(1)&gt;" in raw
    # And a system typed with markup comes back as text.
    response = ask(client, system="<script>alert(1)</script>")
    assert "<script>alert(1)</script>" not in content(response)


def test_the_page_links_each_record_to_its_own_page(client, sup, records):
    response = ask(client)
    dog = Species.objects.get(code="DOG")
    assert f'href="{reverse("animals:species-detail", args=[dog.pk])}"' in text(response)


def test_an_empty_laboratory_says_every_record_is_mapped(client, sup):
    response = ask(client)
    assert shown(response) == [] and "Every record is mapped" in seen(response)
