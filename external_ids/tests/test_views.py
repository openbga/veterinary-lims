"""The pages of identifiers of other systems: who reaches each address (every staff role, staff
with no role, portal accounts, anonymous), adding, correcting and ending through the pages, the
add form's signed claim, stale and refused saves that keep what was typed, the panel on the
record pages, Find by identifier, the systems' pages, and malformed addresses answered as not
found."""

import re

import pytest
from django.db import OperationalError
from django.urls import reverse

from accessions.services import cancel_accession
from animals.models import Animal
from clients.models import PortalAccess
from core.models import AuditEvent
from external_ids.models import ExternalIdentifier, ExternalSystem
from external_ids.services import (
    CANCELLED,
    CONFLICT,
    ENDED,
    IDENTIFIER_CHANGED,
    SYSTEM_CHANGED,
    SYSTEM_NOT_OFFERED,
    correct_identifier,
    end_identifier,
    update_system,
)

from .conftest import ANIMAL_KEEPERS, READERS, RECEIVERS, SYSTEM_KEEPERS

pytestmark = pytest.mark.django_db


def shown(client, url):
    page = client.get(url).content.decode()
    return re.search(r'name="shown" value="([^"]+)"', page).group(1)


def page_of(response):
    return response.content.decode()


@pytest.fixture
def on_accession(add, accession, visits):
    return add(accession, visits, "V-1023")


@pytest.fixture
def on_animal(add, rex, visits):
    return add(rex, visits, "P-77")


@pytest.fixture
def on_specimen(add, specimen, referral):
    return add(specimen, referral, "R 501")


@pytest.fixture
def urls(accession, rex, specimen, visits, on_accession, on_animal, on_specimen):
    return {
        "find": reverse("external_ids:find"),
        "find-q": reverse("external_ids:find", query={"q": "v-1023"}),
        "detail": reverse("external_ids:detail", args=[on_accession.pk]),
        "systems": reverse("external_ids:system-list"),
        "system": reverse("external_ids:system-detail", args=[visits.pk]),
        "add-accession": reverse("external_ids:add", args=["accession", accession.pk]),
        "add-animal": reverse("external_ids:add", args=["animal", rex.pk]),
        "add-specimen": reverse("external_ids:add", args=["specimen", specimen.pk]),
        "correct-accession": reverse("external_ids:correct", args=[on_accession.pk]),
        "end-accession": reverse("external_ids:end", args=[on_accession.pk]),
        "correct-animal": reverse("external_ids:correct", args=[on_animal.pk]),
        "end-animal": reverse("external_ids:end", args=[on_animal.pk]),
        "correct-specimen": reverse("external_ids:correct", args=[on_specimen.pk]),
        "system-new": reverse("external_ids:system-create"),
        "system-edit": reverse("external_ids:system-edit", args=[visits.pk]),
    }


READ = ("find", "find-q", "detail", "systems", "system")
ALLOWED = {
    "add-accession": RECEIVERS,
    "add-animal": ANIMAL_KEEPERS,
    "add-specimen": RECEIVERS,
    "correct-accession": RECEIVERS,
    "end-accession": RECEIVERS,
    "correct-animal": ANIMAL_KEEPERS,
    "end-animal": ANIMAL_KEEPERS,
    "correct-specimen": RECEIVERS,
    "system-new": SYSTEM_KEEPERS,
    "system-edit": SYSTEM_KEEPERS,
}


def _state():
    return (
        list(
            ExternalIdentifier.objects.order_by("pk").values_list("value", "revision", "ended_at")
        ),
        list(ExternalSystem.objects.order_by("pk").values_list("name", "revision", "is_active")),
    )


# --- Who reaches each address -------------------------------------------------------------------


@pytest.mark.parametrize("role", READERS)
def test_each_staff_role_reaches_what_its_role_allows(client, make_user, urls, role):
    client.force_login(make_user(f"u-{role}", role))
    for name in READ:
        assert client.get(urls[name]).status_code == 200, name
    before = _state()
    for name, roles in ALLOWED.items():
        expected = 200 if role in roles else 403
        assert client.get(urls[name]).status_code == expected, name
        if expected == 403:
            assert client.post(urls[name], {"value": "X", "reason": "r"}).status_code == 403, name
    assert _state() == before


def test_staff_without_a_role_and_portal_accounts_get_nothing(
    client, make_user, urls, clinic, farm
):
    own = make_user("portal-own", client=clinic)
    PortalAccess.objects.create(user=own, client=clinic, whole_organization=True)
    other = make_user("portal-other", client=farm)
    PortalAccess.objects.create(user=other, client=farm, whole_organization=True)
    before = _state()
    for user in (make_user("norole"), make_user("portal-bare", client=clinic), own, other):
        client.force_login(user)
        for name, url in urls.items():
            assert client.get(url).status_code in (403, 404), (user.username, name)
            data = {"value": "X", "reason": "r", "expected_revision": "1"}
            assert client.post(url, data).status_code in (403, 404), (user.username, name)
    client.logout()
    for url in urls.values():
        response = client.get(url)
        assert response.status_code == 302 and "login" in response["Location"]
        response = client.post(url, {"value": "X"})
        assert response.status_code == 302 and "login" in response["Location"]
    assert _state() == before


@pytest.mark.parametrize(
    "path",
    [
        "/external-identifiers/abc/",
        "/external-identifiers/99999999/",
        "/external-identifiers/99999999999999999999999/",
        "/external-identifiers/99999999999999999999999/correct/",
        "/external-identifiers/99999999999999999999999/end/",
        "/external-identifiers/99999999/correct/",
        "/external-identifiers/99999999/end/",
        "/external-identifiers/add/unknown/1/",
        "/external-identifiers/add/Accession/1/",
        "/external-identifiers/add/accession/99999999/",
        "/external-identifiers/add/animal/99999999999999999999999/",
        "/external-identifiers/add/specimen/x/",
        "/external-identifiers/systems/99999999/",
        "/external-identifiers/systems/99999999999999999999999/",
        "/external-identifiers/systems/99999999999999999999999/edit/",
        "/external-identifiers/systems/1x/",
    ],
)
def test_unknown_or_malformed_addresses_are_not_found(client, make_user, path):
    client.force_login(make_user("adm", "admin"))
    assert client.get(path).status_code == 404
    assert client.post(path, {}).status_code == 404


def test_malformed_revisions_and_filters_are_form_errors(client, cs, sup, on_accession, visits):
    client.force_login(cs)
    url = reverse("external_ids:correct", args=[on_accession.pk])
    for revision in ("x", "", "١", "9" * 5000, "-1"):
        data = {"value": "V-2", "reason": "Typo", "expected_revision": revision}
        response = client.post(url, data)
        assert response.status_code == 200, revision
    on_accession.refresh_from_db()
    assert on_accession.value == "V-1023" and on_accession.revision == 1
    find = reverse("external_ids:find")
    for query in ({"system": "x"}, {"system": "9" * 30}, {"kind": "planet"}, {"q": "x" * 300}):
        assert client.get(find, query).status_code == 200, query
    client.force_login(sup)
    response = client.post(
        reverse("external_ids:system-edit", args=[visits.pk]),
        {"name": "N", "scheme": "S", "is_active": "on", "reason": "r", "expected_revision": "z"},
    )
    assert response.status_code == 200
    visits.refresh_from_db()
    assert visits.name == "Riverside Veterinary Clinic"


# --- Adding through the page --------------------------------------------------------------------


@pytest.mark.parametrize("kind", ["accession", "animal", "specimen"])
def test_adding_through_the_page_returns_to_the_record(
    client, cs, accession, rex, specimen, referral, kind
):
    record = {"accession": accession, "animal": rex, "specimen": specimen}[kind]
    back = {
        "accession": reverse("accessions:detail", args=[accession.pk]),
        "animal": reverse("animal:detail", args=[rex.pk]),
        "specimen": reverse("accessions:specimen-detail", args=[specimen.pk]),
    }[kind]
    client.force_login(cs)
    url = reverse("external_ids:add", args=[kind, record.pk])
    data = {"system": referral.pk, "value": "  REF-9 ", "shown": shown(client, url)}
    response = client.post(url, data)
    assert response.status_code == 302 and response["Location"] == back
    added = ExternalIdentifier.objects.get(kind=kind)
    assert added.value == "REF-9" and added.record == record and added.created_by == cs
    event = AuditEvent.objects.get(action="external_identifier.added", object_id=str(added.pk))
    assert event.actor == cs
    page = page_of(client.get(back))
    assert 'id="external-identifiers-heading">External identifiers<' in page and "REF-9" in page
    assert reverse("external_ids:detail", args=[added.pk]) in page


def test_a_fresh_add_page_offers_only_active_systems(client, cs, sup, accession, visits, referral):
    update_system(
        actor=sup, system_id=referral.pk, expected_revision=1, reason="Gone", is_active=False
    )
    client.force_login(cs)
    page = page_of(client.get(reverse("external_ids:add", args=["accession", accession.pk])))
    assert str(visits) in page and "Example Referral Laboratory" not in page


@pytest.mark.parametrize("token", [None, "", "forged", "a:b:c"])
def test_a_missing_or_forged_claim_saves_nothing(client, cs, accession, visits, token):
    client.force_login(cs)
    url = reverse("external_ids:add", args=["accession", accession.pk])
    data = {"system": visits.pk, "value": "V-55"}
    if token is not None:
        data["shown"] = token
    response = client.post(url, data)
    assert response.status_code == 200
    page = page_of(response)
    assert "out of date" in page and 'value="V-55"' in page
    assert not ExternalIdentifier.objects.exists()


def test_a_claim_of_another_record_or_kind_saves_nothing(client, cs, accession, rex, cow, visits):
    client.force_login(cs)
    rex_token = shown(client, reverse("external_ids:add", args=["animal", rex.pk]))
    for kind, pk in (("animal", cow.pk), ("accession", accession.pk)):
        url = reverse("external_ids:add", args=[kind, pk])
        response = client.post(url, {"system": visits.pk, "value": "V-9", "shown": rex_token})
        assert response.status_code == 200 and "out of date" in page_of(response), kind
    assert not ExternalIdentifier.objects.exists()


def test_a_system_not_in_the_claim_is_refused(client, cs, accession, visits):
    client.force_login(cs)
    url = reverse("external_ids:add", args=["accession", accession.pk])
    token = shown(client, url)
    late = ExternalSystem.objects.create(code="LATE", name="Late Clinic", scheme="Visit number")
    response = client.post(url, {"system": late.pk, "value": "L-1", "shown": token})
    assert response.status_code == 200 and "Choose a system from the list" in page_of(response)
    assert not ExternalIdentifier.objects.exists()


def test_a_system_retired_while_the_form_is_open_is_refused_with_the_typing_kept(
    client, cs, sup, accession, visits
):
    client.force_login(cs)
    url = reverse("external_ids:add", args=["accession", accession.pk])
    token = shown(client, url)
    update_system(
        actor=sup, system_id=visits.pk, expected_revision=1, reason="Closed", is_active=False
    )
    response = client.post(url, {"system": visits.pk, "value": "V-kept-1", "shown": token})
    assert response.status_code == 200
    page = page_of(response)
    assert SYSTEM_NOT_OFFERED in page and 'value="V-kept-1"' in page
    assert not ExternalIdentifier.objects.exists()


def test_a_system_renamed_while_the_form_is_open_is_refused_with_the_typing_kept(
    client, cs, sup, accession, visits
):
    client.force_login(cs)
    url = reverse("external_ids:add", args=["accession", accession.pk])
    token = shown(client, url)
    update_system(
        actor=sup, system_id=visits.pk, expected_revision=1, reason="Renamed", name="Hillside"
    )
    response = client.post(url, {"system": visits.pk, "value": "V-kept-2", "shown": token})
    assert response.status_code == 200
    page = page_of(response)
    assert "now reads" in page and 'value="V-kept-2"' in page
    assert not ExternalIdentifier.objects.exists()


def test_a_value_another_record_holds_is_refused_naming_it(
    client, cs, receive, rex, accession, on_accession, visits
):
    other = receive(animals=[rex])
    client.force_login(cs)
    url = reverse("external_ids:add", args=["accession", other.pk])
    response = client.post(
        url, {"system": visits.pk, "value": "v - 1023", "shown": shown(client, url)}
    )
    assert response.status_code == 200
    page = page_of(response)
    assert accession.number in page and 'value="v - 1023"' in page
    assert ExternalIdentifier.objects.count() == 1


def test_invisible_characters_are_a_form_error(client, cs, accession, visits):
    client.force_login(cs)
    url = reverse("external_ids:add", args=["accession", accession.pk])
    response = client.post(url, {"system": visits.pk, "value": "V​1", "shown": shown(client, url)})
    assert response.status_code == 200 and "invisible" in page_of(response)
    assert not ExternalIdentifier.objects.exists()


def test_a_cancelled_accession_and_its_specimens_are_refused(
    client, cs, accession, specimen, visits
):
    client.force_login(cs)
    url = reverse("external_ids:add", args=["accession", accession.pk])
    token = shown(client, url)
    cancel_accession(actor=cs, accession_id=accession.pk, expected_revision=1, reason="Twice")
    response = client.get(url)
    assert response.status_code == 302
    assert response["Location"] == reverse("accessions:detail", args=[accession.pk])
    assert CANCELLED in page_of(client.get(response["Location"]))
    specimen_url = reverse("external_ids:add", args=["specimen", specimen.pk])
    response = client.get(specimen_url)
    assert response["Location"] == reverse("accessions:specimen-detail", args=[specimen.pk])
    # A form opened before the cancellation is refused with what was typed kept.
    response = client.post(url, {"system": visits.pk, "value": "V-late", "shown": token})
    assert response.status_code == 200
    page = page_of(response)
    assert "is cancelled" in page and 'value="V-late"' in page
    assert not ExternalIdentifier.objects.exists()
    # The panel offers no Add external identifier.
    page = page_of(client.get(reverse("accessions:detail", args=[accession.pk])))
    assert url not in page


def test_an_inactive_animal_is_refused(client, cs, rex, visits):
    client.force_login(cs)
    url = reverse("external_ids:add", args=["animal", rex.pk])
    token = shown(client, url)
    Animal.objects.filter(pk=rex.pk).update(is_active=False)
    response = client.get(url)
    assert response["Location"] == reverse("animal:detail", args=[rex.pk])
    response = client.post(url, {"system": visits.pk, "value": "P-late", "shown": token})
    assert response.status_code == 200
    page = page_of(response)
    assert "animal is inactive" in page and 'value="P-late"' in page
    assert not ExternalIdentifier.objects.exists()


def test_a_deadlock_is_a_stale_form_not_a_server_error(client, cs, accession, visits, monkeypatch):
    from external_ids import views

    class Deadlock(Exception):
        sqlstate = "40P01"

    def deadlocked(**kwargs):
        error = OperationalError("deadlock detected")
        error.__cause__ = Deadlock()
        raise error

    monkeypatch.setattr(views, "add_identifier", deadlocked)
    client.force_login(cs)
    url = reverse("external_ids:add", args=["accession", accession.pk])
    response = client.post(url, {"system": visits.pk, "value": "V-dl", "shown": shown(client, url)})
    assert response.status_code == 200
    page = page_of(response)
    assert CONFLICT.split(".")[0] in page and 'value="V-dl"' in page


# --- Correcting and ending ----------------------------------------------------------------------


def test_correcting_through_the_page_records_the_earlier_value(client, cs, accession, on_accession):
    client.force_login(cs)
    url = reverse("external_ids:correct", args=[on_accession.pk])
    page = page_of(client.get(url))
    assert 'value="V-1023"' in page
    response = client.post(
        url, {"value": "V-1032", "reason": "Digits swapped", "expected_revision": "1"}
    )
    assert response.status_code == 302
    assert response["Location"] == reverse("accessions:detail", args=[accession.pk])
    on_accession.refresh_from_db()
    assert on_accession.value == "V-1032" and on_accession.revision == 2
    page = page_of(client.get(reverse("external_ids:detail", args=[on_accession.pk])))
    assert "Identifier corrected" in page and "V-1023" in page and "V-1032" in page
    assert "Digits swapped" in page


def test_a_stale_correction_says_so_and_keeps_the_typing(client, cs, on_accession):
    correct_identifier(
        actor=cs, identifier_id=on_accession.pk, expected_revision=1, value="V-1", reason="r"
    )
    client.force_login(cs)
    url = reverse("external_ids:correct", args=[on_accession.pk])
    data = {"value": "V-typed", "reason": "Mine", "expected_revision": "1"}
    response = client.post(url, data)
    assert response.status_code == 200
    page = page_of(response)
    assert IDENTIFIER_CHANGED.split(".")[0] in page and 'value="V-typed"' in page
    # Refused by the form's own checks too, the stale page says so first.
    response = client.post(url, {"value": "", "reason": "Mine", "expected_revision": "1"})
    assert IDENTIFIER_CHANGED.split(".")[0] in page_of(response)
    on_accession.refresh_from_db()
    assert on_accession.value == "V-1"


def test_ending_through_the_page_keeps_it_shown_as_ended(client, cs, rex, on_animal):
    client.force_login(cs)
    url = reverse("external_ids:end", args=[on_animal.pk])
    response = client.post(url, {"reason": "Wrong animal", "expected_revision": "1"})
    assert response.status_code == 302
    assert response["Location"] == reverse("animal:detail", args=[rex.pk])
    on_animal.refresh_from_db()
    assert on_animal.is_ended and on_animal.end_reason == "Wrong animal"
    page = page_of(client.get(response["Location"]))
    assert "P-77" in page and "Ended" in page
    assert reverse("external_ids:correct", args=[on_animal.pk]) not in page
    detail = page_of(client.get(reverse("external_ids:detail", args=[on_animal.pk])))
    assert "Identifier ended" in detail and "Wrong animal" in detail
    assert reverse("external_ids:end", args=[on_animal.pk]) not in detail


def test_an_ended_identifier_is_not_corrected_or_ended_again(client, cs, on_accession):
    end_identifier(actor=cs, identifier_id=on_accession.pk, expected_revision=1, reason="r")
    client.force_login(cs)
    for name in ("correct", "end"):
        url = reverse(f"external_ids:{name}", args=[on_accession.pk])
        response = client.get(url)
        assert response.status_code == 302
        assert response["Location"] == reverse("external_ids:detail", args=[on_accession.pk])
        assert ENDED in page_of(client.get(response["Location"]))
        data = {"value": "V-x", "reason": "again", "expected_revision": "2"}
        response = client.post(url, data)
        assert response.status_code == 200 and ENDED in page_of(response), name
    on_accession.refresh_from_db()
    assert on_accession.value == "V-1023" and on_accession.revision == 2


def test_an_identifier_on_a_cancelled_accession_is_ended_not_corrected(
    client, cs, accession, on_accession
):
    cancel_accession(actor=cs, accession_id=accession.pk, expected_revision=1, reason="Twice")
    client.force_login(cs)
    response = client.get(reverse("external_ids:correct", args=[on_accession.pk]))
    assert response.status_code == 302
    data = {"value": "V-2", "reason": "r", "expected_revision": "1"}
    response = client.post(reverse("external_ids:correct", args=[on_accession.pk]), data)
    assert response.status_code == 200 and 'value="V-2"' in page_of(response)
    response = client.post(
        reverse("external_ids:end", args=[on_accession.pk]),
        {"reason": "Moved", "expected_revision": "1"},
    )
    assert response.status_code == 302
    on_accession.refresh_from_db()
    assert on_accession.is_ended and on_accession.value == "V-1023"


# --- The panel on the record pages --------------------------------------------------------------


def test_the_panel_offers_changes_only_to_those_who_may(
    client, make_user, accession, rex, specimen, on_accession, on_animal, on_specimen
):
    pages = {
        "accession": (reverse("accessions:detail", args=[accession.pk]), on_accession),
        "animal": (reverse("animal:detail", args=[rex.pk]), on_animal),
        "specimen": (reverse("accessions:specimen-detail", args=[specimen.pk]), on_specimen),
    }
    for role, may in (
        ("client_services", {"accession", "animal", "specimen"}),
        ("technologist", {"animal"}),
        ("pathologist", set()),
    ):
        client.force_login(make_user(f"panel-{role}", role))
        for kind, (url, identifier) in pages.items():
            page = page_of(client.get(url))
            assert (
                'id="external-identifiers-heading">External identifiers<' in page
                and identifier.value in page
            )
            add_url = reverse("external_ids:add", args=[kind, identifier.record_id])
            correct_url = reverse("external_ids:correct", args=[identifier.pk])
            assert page.count(f'href="{add_url}"') == (1 if kind in may else 0), (role, kind)
            assert (correct_url in page) == (kind in may), (role, kind)
    animal_page = page_of(client.get(pages["animal"][0]))
    assert "own ear tags, microchips and tattoos" in animal_page
    assert "own ear tags" not in page_of(client.get(pages["accession"][0]))


def test_the_panel_reads_a_fixed_number_of_queries(
    client, make_user, accession, visits, add, django_assert_max_num_queries
):
    client.force_login(make_user("reader", "billing"))
    url = reverse("accessions:detail", args=[accession.pk])
    add(accession, visits, "V-0")
    client.get(url)
    with django_assert_max_num_queries(60) as one:
        client.get(url)
    for number in range(1, 9):
        system = ExternalSystem.objects.create(
            code=f"S{number}", name=f"Clinic {number}", scheme="Visit number"
        )
        add(accession, system, f"V-{number}")
    with django_assert_max_num_queries(len(one.captured_queries)):
        client.get(url)


# --- Find by identifier -------------------------------------------------------------------------


def test_find_by_identifier_lists_every_kind_and_filters(
    client, make_user, accession, rex, specimen, visits, referral, add
):
    add(accession, visits, "AB-100")
    add(rex, visits, "ab - 100")
    on_specimen = add(specimen, referral, "AB-1009")
    end_identifier(
        actor=make_user("ender", "client_services"),
        identifier_id=on_specimen.pk,
        expected_revision=1,
        reason="Wrong specimen",
    )
    client.force_login(make_user("finder", "pathologist"))
    url = reverse("external_ids:find")
    empty = page_of(client.get(url))
    assert "Type an identifier to search" in empty
    page = page_of(client.get(url, {"q": "AB - 100"}))
    assert accession.number in page and rex.number in page and specimen.code in page
    assert "Ended" in page and "Current" in page
    assert reverse("accessions:specimen-detail", args=[specimen.pk]) in page
    page = page_of(client.get(url, {"q": "ab-100", "kind": "animal"}))
    assert rex.number in page and accession.number not in page
    page = page_of(client.get(url, {"q": "ab-100", "system": referral.pk}))
    assert specimen.code in page and rex.number not in page
    page = page_of(client.get(url, {"q": "ZZZ-404"}))
    assert "No identifiers match" in page


def test_find_reads_a_fixed_number_of_queries(
    client, make_user, accession, rex, specimen, visits, add, django_assert_max_num_queries
):
    client.force_login(make_user("finder2", "billing"))
    url = reverse("external_ids:find")
    add(accession, visits, "Q-1")
    client.get(url, {"q": "q-"})
    with django_assert_max_num_queries(60) as one:
        client.get(url, {"q": "q-"})
    add(rex, visits, "Q-2")
    add(specimen, visits, "Q-3")
    for number in range(4, 10):
        system = ExternalSystem.objects.create(
            code=f"F{number}", name=f"Farm vet {number}", scheme="Visit number"
        )
        add(accession, system, f"Q-{number}")
    with django_assert_max_num_queries(len(one.captured_queries)):
        client.get(url, {"q": "q-"})


# --- Systems ------------------------------------------------------------------------------------


def test_system_pages(client, sup, visits, accession, add):
    add(accession, visits, "V-1")
    client.force_login(sup)
    response = client.post(
        reverse("external_ids:system-create"),
        {"code": "state-rec", "name": "State animal health records", "scheme": "Record number"},
    )
    assert response.status_code == 302
    created = ExternalSystem.objects.get(code="STATE-REC")
    assert response["Location"] == reverse("external_ids:system-detail", args=[created.pk])
    detail = page_of(client.get(reverse("external_ids:system-detail", args=[visits.pk])))
    assert "Current identifiers it gives" in detail and "RVC-VISIT" in detail
    assert re.search(r"Current identifiers it gives</dt>\s*<dd[^>]*>\s*1\b", detail)
    edit = reverse("external_ids:system-edit", args=[visits.pk])
    response = client.post(
        edit,
        {
            "name": "Riverside Veterinary Clinic",
            "scheme": "Visit number",
            "reason": "Closed",
            "expected_revision": "1",
        },
    )
    assert response.status_code == 302
    visits.refresh_from_db()
    assert not visits.is_active and visits.revision == 2
    detail = page_of(client.get(reverse("external_ids:system-detail", args=[visits.pk])))
    assert "Retired" in detail and "System changed" in detail and "Closed" in detail
    listing = page_of(client.get(reverse("external_ids:system-list"), {"active": "no"}))
    assert "Riverside Veterinary Clinic" in listing and "State animal health" not in listing


def test_a_stale_system_edit_keeps_the_typing(client, sup, visits):
    update_system(actor=sup, system_id=visits.pk, expected_revision=1, reason="r", name="Other")
    client.force_login(sup)
    response = client.post(
        reverse("external_ids:system-edit", args=[visits.pk]),
        {
            "name": "Typed name",
            "scheme": "Visit number",
            "is_active": "on",
            "reason": "Mine",
            "expected_revision": "1",
        },
    )
    assert response.status_code == 200
    page = page_of(response)
    assert SYSTEM_CHANGED.split(".")[0] in page and 'value="Typed name"' in page
    visits.refresh_from_db()
    assert visits.name == "Other"


def test_an_edit_without_a_reason_or_change_saves_nothing(client, sup, visits):
    client.force_login(sup)
    url = reverse("external_ids:system-edit", args=[visits.pk])
    data = {
        "name": visits.name,
        "scheme": visits.scheme,
        "is_active": "on",
        "expected_revision": "1",
    }
    assert client.post(url, {**data, "reason": ""}).status_code == 200
    assert client.post(url, {**data, "reason": "Nothing"}).status_code == 200
    visits.refresh_from_db()
    assert visits.revision == 1
