"""Reports by animal in the client portal: one row per animal of the accessions the account may
see, its latest report in one tap and its earlier submissions under it; the same audiences as the
accession list; search over animal, owner and client reference; a shared report names the animal
only as its released copy does; the Reports tabs."""

from urllib.parse import urlsplit

from django.urls import reverse

from accessions.models import Accession
from reports.tests import test_portal
from reports.tests.delivery_examples import grant, publish
from reports.tests.test_portal import SEEN_VALUE, SEES, portal_account, released

# The accession list's fixtures: the same audiences and released work.
audience, east, work = test_portal.audience, test_portal.east, test_portal.work

ANIMALS = reverse("portal_reports:animals")


def rows(response):
    assert response.status_code == 200
    return response.context["animals"]


def names(response):
    return [animal.subject.public_name or animal.subject.public_number for animal in rows(response)]


def test_every_audience_sees_the_animals_of_what_it_may_open(client, work, audience):
    name, account = audience
    if account.is_authenticated:
        client.force_login(account)
    response = client.get(ANIMALS)
    if name == "anonymous":
        assert response.status_code == 302
        assert urlsplit(response["Location"]).path == reverse("account_login")
        return
    if name == "staff":
        assert response.status_code == 403
        return
    shown = {animal.accession.pk for animal in rows(response)} | {
        earlier.pk for animal in rows(response) for earlier in animal.earlier
    }
    expected = {work[key][0].pk for key in SEES[name]}
    if name == "whole":  # every accession of the clinic, the fixtures' own one included
        submitter = work["no_site"][0].submitter_id
        expected = set(
            Accession.objects.filter(submitter_id=submitter).values_list("pk", flat=True)
        )
    assert shown == expected
    assert SEEN_VALUE.encode() not in response.content


def test_one_row_per_animal_with_its_latest_report_and_earlier_submissions(
    client, make_user, clinic, receive, add, tech, panel, value, releaser, rex, rex2
):
    first, first_version = released(
        receive, add, tech, panel, value, releaser, rex, client_reference="EX-7102"
    )
    scout, _scout_version = released(receive, add, tech, panel, value, releaser, rex2)
    latest, latest_version = released(
        receive, add, tech, panel, value, releaser, rex, client_reference="EX-7703"
    )
    client.force_login(portal_account(make_user, "p-animals", clinic, whole=True))
    response = client.get(ANIMALS)
    animals = rows(response)
    assert [animal.subject.public_number for animal in animals] == ["AN-000901", "AN-000903"]
    rex_row = animals[0]
    assert rex_row.accession.pk == latest.pk
    assert rex_row.accession.report_pk == latest_version.pk
    # Rex's other submissions, newest first: the fixtures' own one comes before ours.
    earlier = {row.pk: row for row in rex_row.earlier}
    assert first.pk in earlier and latest.pk not in earlier
    assert earlier[first.pk].report_pk == first_version.pk
    assert rex_row.tests  # the panel the report names for Rex
    assert rex_row.signalment.breed_shown == "Beagle"
    assert rex_row.signalment.get_sex_display() == "Castrated male"
    assert animals[1].accession.pk == scout.pk and not animals[1].earlier
    content = response.content.decode()
    assert reverse("portal_reports:pdf", args=[latest_version.pk]) in content
    # An earlier submission links to its own page, where its reports are: one link per cell.
    assert reverse("portal_reports:accession", args=[first.pk]) in content
    assert first_version.code in content
    assert reverse("portal_reports:pdf", args=[first_version.pk]) not in content
    assert "Earlier submissions" in content and "EX-7703" in content
    assert SEEN_VALUE not in content
    # Sorted by name, then the other way round.
    assert names(client.get(ANIMALS, {"sort": "animal"})) == ["Rex", "Scout"]
    assert names(client.get(ANIMALS, {"sort": "-animal"})) == ["Scout", "Rex"]


def test_an_own_submission_before_its_release_shows_the_animal_as_received(
    client, make_user, clinic, accession
):
    client.force_login(portal_account(make_user, "p-early", clinic, whole=True))
    response = client.get(ANIMALS)
    (animal,) = rows(response)
    assert animal.accession.pk == accession.pk and not animal.accession.report_pk
    assert animal.signalment.breed_shown == "Beagle"
    assert b"Not released yet" in response.content


def test_the_search_finds_an_animal_by_name_owner_or_reference(
    client, make_user, clinic, receive, add, tech, panel, value, releaser, rex, rex2
):
    released(
        receive,
        add,
        tech,
        panel,
        value,
        releaser,
        rex,
        client_reference="EX-7650",
        owner_name="K. Example",
    )
    released(receive, add, tech, panel, value, releaser, rex2, client_reference="EX-7721")
    client.force_login(portal_account(make_user, "p-find", clinic, whole=True))
    assert names(client.get(ANIMALS, {"q": "scout"})) == ["Scout"]
    assert names(client.get(ANIMALS, {"q": "k. example"})) == ["Rex"]
    assert names(client.get(ANIMALS, {"q": "EX-7721"})) == ["Scout"]
    assert names(client.get(ANIMALS, {"q": "AN-000901"})) == ["Rex"]
    response = client.get(ANIMALS, {"q": "nobody here"})
    assert rows(response) == [] and b"No animals match this search" in response.content


def test_a_shared_report_names_the_animal_only_as_released(
    client, make_user, other, accession, reviewed_order, releaser, cs
):
    grant(cs, accession, other)  # shares the versions released after it
    publish(releaser, accession)
    reader = portal_account(make_user, "p-shared", other, whole=True)
    client.force_login(reader)
    response = client.get(ANIMALS)
    (animal,) = rows(response)
    assert animal.subject.public_name == "Rex" and not animal.accession.own_submission
    content = response.content.decode()
    assert "Shared with you" in content


def test_the_page_reads_a_bounded_number_of_queries(
    client, make_user, clinic, work, django_assert_max_num_queries
):
    client.force_login(portal_account(make_user, "p-queries", clinic, whole=True))
    with django_assert_max_num_queries(30):
        response = client.get(ANIMALS)
    # Three accessions, two animals: Rex twice (the fixtures' own one too) and Scout.
    assert response.context["page_obj"].paginator.count == 2


def test_reports_opens_by_animal_and_both_views_carry_the_tabs(client, make_user, clinic, work):
    client.force_login(portal_account(make_user, "p-tabs", clinic, whole=True))
    home = client.get(reverse("portal:home")).content.decode()
    assert f'href="{ANIMALS}"' in home
    for url, current in (
        (ANIMALS, "By animal"),
        (reverse("portal_reports:accessions"), "By submission"),
    ):
        content = client.get(url).content.decode()
        assert 'class="vr-section-tabs"' in content
        assert f'aria-current="page">{current}<' in content


def test_an_account_with_no_access_reads_that_it_has_none(client, make_user, clinic, work):
    client.force_login(portal_account(make_user, "p-nothing", clinic, grant=False))
    response = client.get(ANIMALS)
    assert b"The laboratory has not given this account access to any work" in response.content
    assert b"vr-section-tabs" not in response.content


def test_a_released_accession_the_account_cannot_see_is_never_counted(
    client, make_user, clinic, east, work
):
    narrowed = portal_account(make_user, "p-east", clinic, sites=[east])
    client.force_login(narrowed)
    assert rows(client.get(ANIMALS)) == []
    content = client.get(ANIMALS).content
    for accession, version in work.values():
        assert version.code.encode() not in content and accession.number.encode() not in content
