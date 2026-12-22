"""The Report deliveries list names each version's submitter, owner and subjects: the accession's
first subject with its signalment and how many more, read along with the rows, and its search
finds a version by them."""

import pytest
from django.urls import reverse

from accessions.models import Accession
from reports.tests.conftest import finish
from reports.tests.delivery_examples import grant, publish
from reports.tests.test_amendments import amend

pytestmark = pytest.mark.django_db

MAIL = "17 Synthetic Street\nExample City, IL 62701"
FAX = "555-0195"


@pytest.fixture
def accession(receive, rex, rex2):
    """The clinic's accession of two dogs: Rex first, then Scout."""
    return receive(animals=[rex, rex2])


@pytest.fixture
def subject(accession):
    return accession.subjects.get(animal__name="Rex")


@pytest.fixture
def copies(cs, accession, other):
    """Two copies to send by hand for each version released from here on."""
    grant(cs, accession, other, "mail", destination=MAIL)
    grant(cs, accession, other, "fax", destination=FAX)


def listed(client, **params):
    response = client.get(reverse("reports:deliveries"), params)
    assert response.status_code == 200
    return response


def first_cell(response):
    """The first row's row header (the Report column) as rendered."""
    body = response.content.decode().split("<tbody>", 1)[1]
    return body.split('<th scope="row">', 1)[1].split("</th>", 1)[0]


def tags(html):
    found = html.split('<ul class="vr-signalment"', 1)[1].split("</ul>", 1)[0]
    return [part.split("</li>", 1)[0].rsplit(">", 1)[-1] for part in found.split("<li")[1:]]


def test_a_version_names_the_submitter_and_the_first_animal_and_counts_the_others(
    client, cs, accession, subject, reviewed_order, releaser, copies, farm
):
    version = publish(releaser, accession)
    client.force_login(cs)
    cell = first_cell(listed(client))
    assert version.code in cell
    assert f'<div class="vr-muted small">{accession.submitter.name}</div>' in cell
    assert "Rex" in cell and '<span class="vr-id vr-muted">AN-000901</span>' in cell
    assert tags(cell) == ["Dog", "Beagle", subject.get_sex_display(), subject.age_text]
    assert "Scout" not in cell and '<div class="vr-muted small">and 1 more</div>' in cell
    Accession.objects.filter(pk=accession.pk).update(owner=farm)
    assert f" · Owner {farm.name}</div>" in first_cell(listed(client))


def test_search_finds_a_version_by_the_submitter_or_any_of_its_animals(
    client, cs, accession, reviewed_order, releaser, copies, clinic, rex2
):
    version = publish(releaser, accession)
    client.force_login(cs)
    for search in (clinic.name.lower(), "SCOUT", rex2.number, version.code):
        page = listed(client, q=search).context["page_obj"]
        assert [row.pk for row in page] == [version.pk], search
    # "AN-00090" is in both animals' numbers: the version is listed once, its copies counted once.
    (row,) = listed(client, q="AN-00090", show="pending").context["page_obj"]
    assert (row.copies, row.pending, row.subjects) == (2, 2, 2)
    assert not listed(client, q="Nobody here").context["page_obj"]


def test_an_animals_name_reads_and_is_found_as_the_accession_corrected_it(
    client, cs, sup, accession, subject, reviewed_order, releaser, copies
):
    """The row is the accession as it reads now: a name an amendment corrects shows on the
    earlier version's row too, and search finds it by either name."""
    version = publish(releaser, accession)
    amend(sup, accession, animals={subject.pk: {"amended_name": "Rexford"}})
    client.force_login(cs)
    assert "Rexford" in first_cell(listed(client))
    for search in ("rexford", "Rex"):
        assert [row.pk for row in listed(client, q=search).context["page_obj"]] == [version.pk]


def test_the_list_reads_the_names_without_a_query_per_row(
    client,
    cs,
    accession,
    reviewed_order,
    second,
    tech,
    releaser,
    copies,
    django_assert_max_num_queries,
):
    publish(releaser, accession)
    client.force_login(cs)
    listed(client)  # warm the per-request reads (preferences, menu)
    with django_assert_max_num_queries(80) as one:
        assert len(listed(client).context["page_obj"]) == 1
    finish(second, tech, releaser)
    publish(releaser, accession)
    with django_assert_max_num_queries(len(one.captured_queries)):
        page = listed(client).context["page_obj"]
        assert len(page) == 2
        assert all({"pdf", "content", "release"} <= row.get_deferred_fields() for row in page)
