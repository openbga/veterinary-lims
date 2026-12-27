"""The Report deliveries list names whom each version is about as it was released, from its
frozen copy: the submitter, the owner, the first subject with its signalment and how many more,
read for the page in one query. Its search finds a version by the submitter or any subject as the
accession reads now."""

import pytest
from django.urls import reverse

from accessions.models import Accession
from accessions.tests.order_fixtures import place
from accessions.tests.pool_fixtures import sources  # noqa: F401
from reports.tests.conftest import finish
from reports.tests.delivery_examples import grant, publish
from reports.tests.subject_examples import GROUP_NAME, POOL, group_specimen, pooled_order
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


def found(client, search):
    return [row.pk for row in listed(client, q=search).context["page_obj"]]


def first_cell(response):
    """The first row's row header (the Report column) as rendered."""
    body = response.content.decode().split("<tbody>", 1)[1]
    return body.split('<th scope="row">', 1)[1].split("</th>", 1)[0]


def tags(html):
    found = html.split('<ul class="vr-signalment"', 1)[1].split("</ul>", 1)[0]
    return [part.split("</li>", 1)[0].rsplit(">", 1)[-1] for part in found.split("<li")[1:]]


def released_with_a_copy(cs, other, releaser, accession):
    grant(cs, accession, other, "mail", destination=MAIL)
    return publish(releaser, accession)


def test_a_version_names_the_submitter_and_the_first_animal_and_counts_the_others(
    client, cs, accession, subject, reviewed_order, releaser, copies, farm, clinic
):
    version = publish(releaser, accession)
    client.force_login(cs)
    cell = first_cell(listed(client))
    assert version.code in cell
    # One line: the submitter, the first animal and how many more; then its signalment tags.
    assert (
        f'<div class="small"><span class="vr-muted"><bdi>{clinic.name}</bdi> · </span>'
        "<bdi>Rex</bdi> "
        '<span class="vr-id vr-muted">AN-000901</span> <span class="vr-muted">and 1 more</span>'
        "</div>"
    ) in cell
    assert tags(cell) == ["Dog", "Beagle", subject.get_sex_display(), subject.age_text]
    assert "Scout" not in cell
    # The row is the version as released: a later change to the accession does not show.
    Accession.objects.filter(pk=accession.pk).update(owner=farm)
    assert farm.name not in first_cell(listed(client))


def test_a_released_name_stays_while_search_finds_the_corrected_one(
    client, cs, sup, accession, subject, reviewed_order, releaser, copies
):
    """An amendment writes the corrected name to the accession when it is opened; the released
    version's row keeps the name its PDF carries, and search finds it by the animal's own name and
    by the corrected one."""
    version = publish(releaser, accession)
    amend(sup, accession, animals={subject.pk: {"amended_name": "Bruno"}})
    client.force_login(cs)
    cell = first_cell(listed(client))
    assert "<bdi>Rex</bdi> <span" in cell and "Bruno" not in cell
    assert found(client, "bruno") == found(client, "Rex") == [version.pk]


def test_search_finds_a_version_by_the_submitter_or_any_of_its_animals(
    client, cs, accession, reviewed_order, releaser, copies, clinic, rex2
):
    version = publish(releaser, accession)
    client.force_login(cs)
    for search in (clinic.name.lower(), "SCOUT", rex2.number, version.code):
        assert found(client, search) == [version.pk], search
    # "AN-00090" is in both animals' numbers: the version is listed once, its copies counted once.
    (row,) = listed(client, q="AN-00090", show="pending").context["page_obj"]
    assert (row.copies, row.pending) == (2, 2)
    assert not listed(client, q="Nobody here").context["page_obj"]


def test_a_group_shows_its_number_name_species_and_kind_and_its_owner(
    client, cs, tech, releaser, other, receive, add, farm, site, dog, titre, clinic
):
    specimen = group_specimen(cs, receive, add, farm, site, dog)
    finish(place(tech, specimen, titre)[0], tech, releaser)
    version = released_with_a_copy(cs, other, releaser, specimen.accession)
    number = specimen.subject.number
    client.force_login(cs)
    cell = first_cell(listed(client))
    assert (
        f'<span class="vr-muted"><bdi>{clinic.name}</bdi> · Owner <bdi>{farm.name}</bdi> · </span>'
        f'<span class="vr-id">{number}</span> <bdi>{GROUP_NAME}</bdi></div>'
    ) in cell
    assert tags(cell) == ["Dog", "Pen"] and "more" not in cell
    assert found(client, "meadow") == found(client, number) == [version.pk]


def test_a_pool_is_the_subject_its_members_are_not_counted(
    client,
    cs,
    sup,
    tech,
    releaser,
    other,
    sources,  # noqa: F811
    titre,
):
    order = pooled_order(cs, sup, sources, titre)
    finish(order, tech, releaser)
    version = released_with_a_copy(cs, other, releaser, order.accession)
    client.force_login(cs)
    cell = first_cell(listed(client))
    assert f'</span>Pool <span class="vr-id vr-id-wrap">{POOL}</span></div>' in cell
    assert tags(cell) == ["Dog"] and "more" not in cell
    assert found(client, POOL.lower()) == [version.pk]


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
        # The rows leave the copies unread; the page reads them in one query of its own.
        assert all({"pdf", "content", "release"} <= row.get_deferred_fields() for row in page)
        assert all(row.released["subject"]["name"] == "Rex" for row in page)
