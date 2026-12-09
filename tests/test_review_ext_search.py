"""Independent checks of external identifier matching, list integration and calendar days."""

import re
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest
from django.core.exceptions import ValidationError
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone
from django.utils.html import escape

from accessions import selectors as accession_read
from accessions.models import Accession
from accessions.specimen_models import Specimen
from animals import selectors as animal_read
from animals.models import Animal
from animals.services import add_identifier as add_animal_identifier
from clients.models import PortalAccess
from core.page_docs import document_for_route
from external_ids.models import ExternalIdentifier, RecordKind
from external_ids.selectors import identifier_carriers, record_identifiers, search_specimens
from external_ids.services import correct_identifier, end_identifier
from external_ids.tests import conftest as fixtures
from external_ids.tests.helpers import new_specimen

pytestmark = pytest.mark.django_db
accession = fixtures.accession
add = fixtures.add
cattle = fixtures.cattle
clinic = fixtures.clinic
cow = fixtures.cow
cs = fixtures.cs
dog = fixtures.dog
farm = fixtures.farm
make_user = fixtures.make_user
receive = fixtures.receive
referral = fixtures.referral
rex = fixtures.rex
serum = fixtures.serum
specimen = fixtures.specimen
today = fixtures.today
visits = fixtures.visits


def _end(actor, identifier):
    return end_identifier(
        actor=actor,
        identifier_id=identifier.pk,
        expected_revision=identifier.revision,
        reason="Example source no longer uses this number",
    )


def _correct(actor, identifier, value):
    return correct_identifier(
        actor=actor,
        identifier_id=identifier.pk,
        expected_revision=identifier.revision,
        value=value,
        reason="Example transcription corrected",
    )


def _page_rows(response):
    assert response.status_code == 200
    return list(response.context["page_obj"])


def test_unicode_key_is_shared_by_holder_checks_correction_and_search(
    cs, add, receive, rex, visits, specimen, referral
):
    original, other = specimen.accession, receive(animals=[rex])
    entered = "  Ａﬃ - e\u0301\u00a0ß ９  "
    equivalent = "AFFI-ÉSS9"
    first = add(original, visits, entered)
    first.refresh_from_db()
    assert first.value == "Ａﬃ - e\u0301\u00a0ß ９"
    assert first.key == "affi-éss9"
    with pytest.raises(ValidationError) as error:
        add(other, visits, equivalent)
    assert original.number in error.value.message_dict["value"][0]
    assert list(identifier_carriers(visits.pk, equivalent, kind=RecordKind.ACCESSION)) == [first]
    assert list(accession_read.search_accessions(Accession.objects.all(), "ＦＦＩ - É")) == [
        original
    ]

    on_specimen = add(specimen, visits, equivalent)
    in_other_system = add(other, referral, equivalent)
    assert set(identifier_carriers(visits, equivalent)) == {first, on_specimen}
    assert list(identifier_carriers(referral, equivalent)) == [in_other_system]
    assert not identifier_carriers(visits, "\u00a0\u3000").exists()

    corrected = _correct(cs, first, "Ｒｅｖ - ０４")
    corrected.refresh_from_db()
    assert (corrected.value, corrected.key) == ("Ｒｅｖ - ０４", "rev-04")
    assert list(identifier_carriers(visits, "Rev-04")) == [corrected]
    assert list(identifier_carriers(visits, equivalent)) == [on_specimen]
    assert list(accession_read.search_accessions(Accession.objects.all(), "rev-04")) == [original]

    _end(cs, corrected)
    reused = add(other, visits, " R E V - 04 ")
    assert list(identifier_carriers(visits, "rev-04")) == [reused]
    assert list(record_identifiers(original)) == []
    ended = record_identifiers(original, include_ended=True).get()
    assert (ended, ended.value, bool(ended.ended_at)) == (corrected, "Ｒｅｖ - ０４", True)
    assert set(accession_read.search_accessions(Accession.objects.all(), "rev-04")) == {
        original,
        other,
    }
    assert list(record_identifiers(specimen)) == [on_specimen]


@pytest.mark.parametrize("value", ["\u3000\u00a0", "X\u200bY", "X\tY", "X\u2028Y", "X" * 201])
def test_service_refuses_blank_invisible_or_overlong_values(add, accession, visits, value):
    with pytest.raises(ValidationError) as error:
        add(accession, visits, value)
    assert "value" in error.value.message_dict
    assert not record_identifiers(accession, include_ended=True).exists()


@pytest.mark.parametrize("value", ["\tEX-101", "EX-101\u2028"])
def test_service_refuses_control_and_line_separator_at_edges(add, accession, visits, value):
    with pytest.raises(ValidationError, match="control or invisible"):
        add(accession, visits, value)


def test_add_page_refuses_outer_line_separator(client, cs, accession, visits):
    client.force_login(cs)
    url = reverse("external_ids:add", args=["accession", accession.pk])
    form = client.get(url).context["form"]
    response = client.post(
        url, {"system": visits.pk, "value": "EX-101\u2028", "shown": form.shown_token()}
    )
    assert response.status_code == 200
    assert "control or invisible" in response.context["form"].errors["value"][0]
    assert not record_identifiers(accession, include_ended=True).exists()


def test_two_hundred_written_characters_allowed_even_if_case_folding_expands_key(
    add, accession, visits
):
    entered = "N" * 199 + "ß"
    identifier = add(accession, visits, entered)
    identifier.refresh_from_db()
    assert identifier.value == entered
    assert identifier.key == "n" * 199 + "ss"
    assert list(identifier_carriers(visits, identifier.key)) == [identifier]


def test_search_hooks_preserve_legacy_matches_and_queryset_scope(
    add, cs, clinic, farm, receive, rex, cow, visits, referral, monkeypatch
):
    extra = Animal.objects.create(number="AN-000915", client=clinic, species=rex.species)
    kept = receive(animals=[rex, extra], client_reference="Example legacy reference")
    excluded = receive(animals=[cow], submitter=farm)
    add_animal_identifier(actor=cs, animal_id=rex.pk, scheme="ear_tag", value="Old/Tag-42")
    add(kept, visits, "ＬＡＮＥ-７７")
    add(rex, visits, "Lane-77")
    ended = add(extra, referral, "Lane-77")
    _end(cs, ended)
    add(excluded, referral, "Lane-77")
    add(cow, referral, "Lake-77")

    accession_query = Accession.objects.filter(submitter=clinic)
    animal_query = Animal.objects.filter(client=clinic)
    with monkeypatch.context() as no_hooks:
        no_hooks.setattr(accession_read, "ACCESSION_SEARCHES", [])
        no_hooks.setattr(animal_read, "ANIMAL_SEARCHES", [])
        assert list(accession_read.search_accessions(accession_query, kept.number)) == [kept]
        assert list(accession_read.search_accessions(accession_query, "legacy reference")) == [kept]
        assert list(animal_read.search_animals(animal_query, "oldtag 42")) == [rex]
        assert list(accession_read.search_accessions(accession_query, "oldtag 42")) == [kept]
        assert not accession_read.search_accessions(accession_query, "Lane-77").exists()
        assert not animal_read.search_animals(animal_query, "Lane-77").exists()

    assert list(accession_read.search_accessions(accession_query, "legacy reference")) == [kept]
    assert list(animal_read.search_animals(animal_query, "oldtag 42")) == [rex]
    assert list(accession_read.search_accessions(accession_query, "oldtag 42")) == [kept]
    assert list(accession_read.search_accessions(accession_query, "lane - 77")) == [kept]
    assert set(animal_read.search_animals(animal_query, "Lane-77")) == {rex, extra}
    assert not animal_read.search_animals(animal_query, "Lake-77").exists()
    assert not accession_read.search_accessions(accession_query, "Lake-77").exists()


def test_search_query_count_does_not_grow_with_rows(
    add, receive, rex, visits, django_assert_num_queries
):
    animal_ids = [rex.pk]
    accession_ids = [receive(animals=[rex]).pk]
    add(rex, visits, "EXAMPLE-ROW-00")
    for i in range(1, 7):
        animal = Animal.objects.create(
            number=f"AN-00100{i}", client=rex.client, species=rex.species
        )
        animal_ids.append(animal.pk)
        accession_ids.append(receive(animals=[animal, rex]).pk)
        add(animal, visits, f"EXAMPLE-ROW-{i:02}")

    for search, model, ids in (
        (accession_read.search_accessions, Accession, accession_ids),
        (animal_read.search_animals, Animal, animal_ids),
    ):
        for count in (1, len(ids)):
            subset = model.objects.filter(pk__in=ids[:count])
            with django_assert_num_queries(1):
                found = list(search(subset, "EXAMPLE-ROW-"))
            assert sorted(record.pk for record in found) == sorted(ids[:count])


def test_specimen_lookup_combines_code_and_current_or_ended_key_with_existing_scope(
    add, cs, receive, rex, serum, specimen, referral, visits
):
    sibling = new_specimen(specimen.accession, serum, cs)
    elsewhere = new_specimen(receive(animals=[rex]), serum, cs)
    _end(cs, add(specimen, visits, "EXS-77"))
    add(sibling, visits, "EXS-770")
    add(specimen, referral, "EXS-779")
    add(elsewhere, referral, "EXS-770")
    scoped = Specimen.objects.filter(accession=specimen.accession)
    assert list(search_specimens(scoped, sibling.code.lower())) == [sibling]
    found = list(search_specimens(scoped, "exs - 77"))
    assert len(found) == 2 and set(found) == {specimen, sibling}
    assert not search_specimens(scoped, "exs77").exists()


def test_find_treats_markup_and_wildcard_characters_literally(
    client, cs, add, accession, rex, specimen, visits, referral
):
    literal = "<b>EX%_\\77</b>"
    same_text = [add(record, visits, literal) for record in (accession, rex, specimen)]
    add(rex, referral, "<b>EXab77</b>")
    url = reverse("external_ids:find")
    client.force_login(cs)
    response = client.get(url, {"q": "<b>EX%_\\77</b>"})
    assert set(_page_rows(response)) == set(same_text)
    assert escape(literal) in response.content.decode()
    assert literal not in response.content.decode()
    assert _page_rows(client.get(url, {"q": "%_\\", "kind": "specimen"})) == [same_text[-1]]
    long = "X" * 200
    longest = add(accession, visits, long)
    assert _page_rows(client.get(url, {"q": long})) == [longest]
    too_long = client.get(url, {"q": long + "X"})
    assert _page_rows(too_long) == [] and "q" in too_long.context["filter_form"].errors


def test_find_lists_the_current_holder_before_the_older_ended_holder_of_a_reused_key(
    client, cs, add, accession, receive, rex, visits
):
    ended = _end(cs, add(accession, visits, "EX-198"))
    current = add(receive(animals=[rex]), visits, "ｅｘ - １９８")
    client.force_login(cs)
    response = client.get(reverse("external_ids:find"), {"q": "ex-198"})
    assert [(row.pk, row.is_ended) for row in _page_rows(response)] == [
        (current.pk, False),
        (ended.pk, True),
    ]


@pytest.mark.parametrize("route", ["accessions:list", "animal:list"])
def test_list_search_help_explains_punctuation_in_external_identifiers(
    client, cs, add, accession, rex, visits, route
):
    add(accession, visits, "EX-922")
    add(rex, visits, "EX-922")
    client.force_login(cs)
    url = reverse(route)
    assert _page_rows(client.get(url, {"q": "EX-922"})) == [
        accession if route == "accessions:list" else rex
    ]
    assert _page_rows(client.get(url, {"q": "EX922"})) == []
    documentation = document_for_route(route)
    search = next(
        item["description"]
        for section in documentation["sections"]
        for item in section["items"]
        if item["label"] == "Search"
    )
    assert "other system" in search.lower() and "punctuation" in search.lower(), search


def test_portal_users_cannot_search_staff_lists_or_receive_animal_lookup(
    client, make_user, add, clinic, farm, accession, rex, visits
):
    add(accession, visits, "EX-PRIVATE-43")
    add(rex, visits, "EX-PRIVATE-43")
    for owner in (clinic, farm):
        portal = make_user(f"example-portal-{owner.pk}", client=owner)
        PortalAccess.objects.create(user=portal, client=owner, whole_organization=True)
        client.force_login(portal)
        for url in (
            reverse("accessions:list"),
            reverse("animal:list"),
            reverse("external_ids:find"),
            reverse("lookup", args=["accession-animals"]),
        ):
            response = client.get(url, {"q": "EX-PRIVATE-43", "client": clinic.pk})
            assert response.status_code in {403, 404}
            assert b"EX-PRIVATE-43" not in response.content


@pytest.fixture(params=[1, 23], ids=["0130-utc", "2330-utc"])
def utc_clock(request, monkeypatch):
    instant = datetime(2025, 1, 8, request.param, 30, 40, 123456, tzinfo=UTC)
    monkeypatch.setattr(timezone, "now", lambda: instant)
    # Django holds the original reference to timezone.now in the created_at field's default.
    field = ExternalIdentifier._meta.get_field("created_at")
    monkeypatch.setattr(field, "_get_default", lambda: instant)
    return instant


@override_settings(TIME_ZONE="America/New_York")
def test_external_identifier_search_preserves_laboratory_day_filter(
    client, cs, add, receive, rex, visits, utc_clock
):
    local = utc_clock.astimezone(ZoneInfo("America/New_York"))
    record = receive(animals=[rex], collected_on=local.date(), received_at=utc_clock)
    add(record, visits, "EX-TIME-67")
    client.force_login(cs)
    with timezone.override("Asia/Tokyo"):
        url = reverse("accessions:list")
        for day, expected in ((local.date(), [record]), (timezone.localdate(utc_clock), [])):
            response = client.get(
                url, {"q": "EX-TIME-67", "received_from": day, "received_to": day}
            )
            assert _page_rows(response) == expected


@override_settings(TIME_ZONE="America/New_York")
@pytest.mark.parametrize("active_zone", ["America/New_York", "Asia/Tokyo"])
def test_external_identifier_pages_show_the_added_and_ended_instant_in_the_laboratory_zone(
    client, cs, add, rex, visits, utc_clock, active_zone
):
    identifier = _end(cs, add(rex, visits, "EX-TIME-67"))
    stored = ExternalIdentifier.objects.get(pk=identifier.pk)
    assert stored.created_at == stored.ended_at == utc_clock
    local = utc_clock.astimezone(ZoneInfo("America/New_York"))
    client.force_login(cs)
    with timezone.override(active_zone):
        detail = client.get(reverse("external_ids:detail", args=[identifier.pk]))
        record = client.get(reverse("animal:detail", args=[rex.pk]))
    iso = local.isoformat()
    assert detail.status_code == record.status_code == 200
    pattern = r'<time datetime="([^"]+)">([^<]+)</time>'
    record_times = re.findall(pattern, record.content.decode())
    detail_times = re.findall(pattern, detail.content.decode())
    assert (iso, f"{local:%Y-%m-%d}") in record_times
    assert detail_times.count((iso, f"{local:%Y-%m-%d %H:%M}")) >= 2
