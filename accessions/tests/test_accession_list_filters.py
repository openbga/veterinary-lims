"""The Accessions list's filters for accessions with no specimen and for cancelled ones, which
the client services dashboard links to."""

import pytest
from django.urls import reverse

from accessions.services import cancel_accession
from accessions.specimens import add_specimen
from catalog.models import SpecimenType

pytestmark = pytest.mark.django_db

URL = reverse("accessions:list")


def numbers(response):
    assert response.status_code == 200
    return sorted(accession.number for accession in response.context["page_obj"])


@pytest.fixture
def accessions(cs, receive, rex):
    serum = SpecimenType.objects.create(
        code="SERUM", name="Serum", container="Red-top tube", coolant="cold_packs"
    )
    bare = receive(animals=[rex])
    with_specimen = receive(animals=[rex])
    add_specimen(
        actor=cs,
        accession_id=with_specimen.pk,
        subject=with_specimen.subjects.get().pk,
        specimen_type=serum.pk,
        type_shown=serum.name,
        coolant_state="cold",
    )
    cancelled = receive(animals=[rex])
    cancelled.refresh_from_db()
    cancel_accession(
        actor=cs,
        accession_id=cancelled.pk,
        expected_revision=cancelled.revision,
        reason="Received twice",
    )
    return {"bare": bare, "with_specimen": with_specimen, "cancelled": cancelled}


@pytest.fixture
def reader(client, make_user):
    client.force_login(make_user("filters-reader", "billing"))
    return client


@pytest.mark.parametrize(
    "params, expected",
    [
        ({"specimens": "none"}, ("bare", "cancelled")),
        ({"specimens": "none", "status": "received"}, ("bare",)),
        ({"cancelled": "no"}, ("bare", "with_specimen")),
        ({"cancelled": "yes"}, ("cancelled",)),
        ({}, ("bare", "with_specimen", "cancelled")),
    ],
)
def test_the_filters(reader, accessions, params, expected):
    assert numbers(reader.get(URL, params)) == sorted(accessions[k].number for k in expected)


@pytest.mark.parametrize("params", [{"specimens": "some"}, {"cancelled": "maybe"}])
def test_an_unknown_choice_shows_no_rows(reader, accessions, params):
    assert numbers(reader.get(URL, params)) == []
