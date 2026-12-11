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


@pytest.mark.parametrize("zone", ["Pacific/Kiritimati", "Pacific/Pago_Pago", "America/New_York"])
@pytest.mark.parametrize(
    "url, prefixes",
    [
        (reverse("accessions:list"), ("received",)),
        (reverse("accessions:specimen-list"), ("received", "decided")),
    ],
)
def test_the_first_and_last_representable_dates_on_every_date_filter(
    reader, accessions, settings, zone, url, prefixes
):
    """Ruled (F2): 0001-01-01 and 9999-12-31 on each from and to filter, alone and together, in
    zones either side of UTC: never a server error; the widest range keeps every row."""
    settings.TIME_ZONE = zone
    everything = reader.get(url).context["page_obj"].paginator.count
    for prefix in prefixes:
        for params in (
            {f"{prefix}_from": "0001-01-01"},
            {f"{prefix}_to": "0001-01-01"},
            {f"{prefix}_from": "9999-12-31"},
            {f"{prefix}_to": "9999-12-31"},
            {f"{prefix}_from": "0001-01-01", f"{prefix}_to": "9999-12-31"},
            {f"{prefix}_from": "9999-12-31", f"{prefix}_to": "9999-12-31"},
        ):
            response = reader.get(url, params)
            assert response.status_code == 200, params
            count = response.context["page_obj"].paginator.count
            if params == {f"{prefix}_from": "0001-01-01", f"{prefix}_to": "9999-12-31"}:
                decided = (
                    everything
                    - reader.get(url, {"decision": "pending"}).context["page_obj"].paginator.count
                )
                assert count == (everything if prefix == "received" else decided), params
            if f"{prefix}_from" in params and params[f"{prefix}_from"] == "9999-12-31":
                assert count == 0, params
