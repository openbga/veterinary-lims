"""Independent review of staff and portal access to synthetic premises records."""

from urllib.parse import parse_qs, urlsplit

import pytest
from django.contrib.auth.models import AnonymousUser
from django.core.exceptions import PermissionDenied
from django.shortcuts import resolve_url
from django.test import Client as Browser
from django.urls import reverse
from django.utils import timezone

from accessions.models import Accession
from accessions.services import correct_accession, receive_accession
from clients.models import ClientContact, ClientSite, PortalAccess
from clients.premises import demonstration_number
from clients.services import create_site, update_site
from core.models import AuditEvent

from .test_premises import claim_of, shown
from .test_views import correct_data, receive_data, receive_url

pytestmark = pytest.mark.django_db

MANAGERS = ("admin", "supervisor", "client_services")
READ_ONLY = ("technologist", "pathologist", "billing")
STAFF = MANAGERS + READ_ONLY
ACTORS = STAFF + (
    "roleless",
    "roleless-superuser",
    "own-portal",
    "other-portal",
    "inactive",
    "anonymous",
)
ACTIONS = ("site.created", "site.updated", "accession.received", "accession.corrected")
CREATED_PIN = demonstration_number("ZZ1003")
EDITED_LID = "ZZ2003"
REASON = "Synthetic premises correction"


@pytest.fixture
def north(clinic):
    return ClientSite.objects.create(
        client=clinic,
        name="Synthetic North Acres",
        code="NORTH",
        kind=ClientSite.Kind.PREMISES,
        premises_number=demonstration_number("ZZ1001"),
        location_identifier="ZZ2001",
        premises_demo=True,
    )


@pytest.fixture
def south(farm):
    return ClientSite.objects.create(
        client=farm,
        name="Synthetic South Pasture",
        code="SOUTH",
        kind=ClientSite.Kind.PREMISES,
        premises_number=demonstration_number("ZZ1002"),
        location_identifier="ZZ2002",
    )


@pytest.fixture
def record(receive, rex, north, farm):
    now = timezone.now().replace(second=0, microsecond=0)
    return receive(
        animals=[rex.pk],
        owner=farm.pk,
        received_at=now,
        collected_on=timezone.localdate(now),
        collection_premises=north.pk,
        premises_shown=shown(north),
    )


@pytest.fixture
def actor(request, make_user, clinic, other):
    name = request.param
    if name in STAFF:
        return make_user(name, name)
    if name == "anonymous":
        return AnonymousUser()
    if name == "inactive":
        return make_user(name, "client_services", is_active=False)
    if name == "roleless-superuser":
        return make_user(name, is_staff=True, is_superuser=True)
    if name == "roleless":
        return make_user(name, is_staff=True)
    organization = clinic if name == "own-portal" else other
    account = make_user(name, client=organization)
    PortalAccess.objects.create(user=account, client=organization, whole_organization=True)
    return account


def feature_state():
    return (
        list(ClientSite.objects.order_by("pk").values()),
        list(Accession.objects.order_by("pk").values()),
        list(AuditEvent.objects.filter(action__in=ACTIONS).order_by("pk").values()),
    )


def assert_response(response, expected, settings):
    assert response.status_code == expected, response.request["PATH_INFO"]
    if expected == 302:
        location = urlsplit(response.url)
        assert location.path == resolve_url(settings.LOGIN_URL)
        assert parse_qs(location.query)["next"] == [response.wsgi_request.get_full_path()]


def site_urls(north):
    return (
        reverse("clients:site-create", args=[north.client_id]),
        reverse("clients:site-edit", args=[north.client_id, north.pk]),
    )


@pytest.mark.parametrize("actor", ACTORS, indirect=True)
def test_changed_pages_keep_their_read_and_write_permissions(
    client, settings, actor, cs, record, rex, clinic, farm, north, south
):
    name = actor.username if actor.is_authenticated else "anonymous"
    if actor.is_authenticated:
        client.force_login(actor)
    denied = 302 if name in {"inactive", "anonymous"} else 403
    read = 200 if name in STAFF else denied
    edit = 200 if name in MANAGERS else denied

    client_url = reverse("clients:client-detail", args=[clinic.pk])
    accession_url = reverse("accessions:detail", args=[record.pk])
    read_pages = (
        client_url,
        reverse("clients:client-timeline", args=[clinic.pk]),
        accession_url,
        reverse("accessions:list"),
    )
    create_url, edit_url = site_urls(north)
    receipt_url = receive_url(clinic, owner=farm.pk)
    correct_url = reverse("accessions:correct", args=[record.pk])

    before = feature_state()
    for url in read_pages:
        response = client.get(url)
        assert_response(response, read, settings)
        if read == 200 and url in (client_url, accession_url):
            for value in (north.name, north.premises_number, north.location_identifier):
                assert value.encode() in response.content
        assert_response(client.post(url), read, settings)
    for url in (create_url, edit_url, reverse("accessions:receive"), receipt_url, correct_url):
        assert_response(client.get(url), edit, settings)
    assert feature_state() == before

    # Draw an ordinary browser payload using an authorized session, so the rejected requests
    # have the same valid form data as requests that save. Draw both claims before updating a site.
    receiver = Browser()
    receiver.force_login(cs)
    posts = (
        (
            receipt_url,
            receive_data(
                cs,
                clinic,
                record.received_at,
                animals=[rex.pk],
                collection_premises=south.pk,
                premises_claim=claim_of(receiver.get(receipt_url)),
            ),
            None,
        ),
        (
            correct_url,
            correct_data(
                record,
                collection_premises=south.pk,
                premises_claim=claim_of(receiver.get(correct_url)),
                reason=REASON,
            ),
            accession_url,
        ),
        (
            create_url,
            {"name": "Synthetic West Lot", "kind": "premises", "premises_number": CREATED_PIN},
            client_url,
        ),
        (
            edit_url,
            {
                "name": north.name,
                "code": north.code,
                "kind": north.kind,
                "premises_number": north.premises_number,
                "location_identifier": EDITED_LID,
                "is_active": "on",
                "expected_revision": north.revision,
                "reason": REASON,
            },
            client_url,
        ),
    )
    for url, data, destination in posts:
        response = client.post(url, data)
        if name in MANAGERS:
            assert response.status_code == 302, (
                url,
                response.context and response.context["form"].errors,
            )
            if destination is None:
                received = Accession.objects.exclude(pk=record.pk).get()
                destination = reverse("accessions:detail", args=[received.pk])
                assert received.collection_premises_id == south.pk
            assert response.url == destination
        else:
            assert_response(response, denied, settings)
    if name in MANAGERS:
        record.refresh_from_db()
        north.refresh_from_db()
        assert record.collection_premises_id == south.pk
        assert north.location_identifier == EDITED_LID
        # Ruled (P06): the PIN the demonstration wrote is still stored, so the site keeps its
        # mark; the LID the manager wrote is no longer the demonstration's.
        assert north.premises_demo and north.premises_number_demo
        assert not north.location_identifier_demo
        assert ClientSite.objects.get(premises_number=CREATED_PIN).client_id == clinic.pk
        assert set(AuditEvent.objects.filter(actor=actor).values_list("action", flat=True)) >= set(
            ACTIONS
        )
    else:
        assert feature_state() == before


@pytest.mark.parametrize("actor", ACTORS, indirect=True)
def test_write_services_enforce_the_same_roles(actor, record, rex, clinic, north, south):
    name = actor.username if actor.is_authenticated else "anonymous"
    before = feature_state()
    calls = (
        (
            create_site,
            "site.created",
            {
                "client_id": clinic.pk,
                "name": "Synthetic West Lot",
                "kind": "premises",
                "premises_number": CREATED_PIN,
            },
        ),
        (
            update_site,
            "site.updated",
            {
                "site_id": north.pk,
                "expected_revision": north.revision,
                "reason": REASON,
                "location_identifier": EDITED_LID,
            },
        ),
        (
            receive_accession,
            "accession.received",
            {
                "submitter_id": clinic.pk,
                "animals": [rex.pk],
                "owner": south.client_id,
                "route": "courier",
                "collected_on": record.collected_on,
                "collection_premises": south.pk,
                "premises_shown": shown(south),
            },
        ),
        (
            correct_accession,
            "accession.corrected",
            {
                "accession_id": record.pk,
                "expected_revision": record.revision,
                "reason": REASON,
                "collection_premises": south.pk,
                "premises_shown": shown(south),
            },
        ),
    )
    results = []
    for call, action, details in calls:
        if name in MANAGERS:
            result = call(actor=actor, **details)
            event = AuditEvent.objects.filter(actor=actor, action=action, object_id=result.pk)
            assert event.exists()
            results.append(result)
        else:
            with pytest.raises(PermissionDenied):
                call(actor=actor, **details)
    if name in MANAGERS:
        created, edited, received, corrected = results
        assert created.premises_number == CREATED_PIN
        assert edited.location_identifier == EDITED_LID
        assert received.collection_premises_id == corrected.collection_premises_id == south.pk
    else:
        assert feature_state() == before


@pytest.mark.parametrize("actor", ("own-portal", "other-portal"), indirect=True)
def test_portal_keeps_the_existing_site_view_without_premises_numbers(
    client, actor, record, north, other
):
    outside = ClientSite.objects.create(
        client=other,
        name="Synthetic Outside Farm",
        kind="premises",
        premises_number=demonstration_number("ZZ1004"),
        location_identifier="ZZ2004",
    )
    client.force_login(actor)
    response = client.get(reverse("portal:home"))
    assert response.status_code == 200
    own_site, outside_site = (
        (north, outside) if actor.client_id == north.client_id else (outside, north)
    )
    assert own_site.name.encode() in response.content
    for value in (
        outside_site.name,
        north.premises_number,
        north.location_identifier,
        outside.premises_number,
        outside.location_identifier,
        record.number,
        "Demonstration values",
    ):
        assert value.encode() not in response.content


def test_forms_keep_normal_field_and_organization_scope(
    client, cs, record, clinic, farm, other, north, south, site, vet
):
    client.force_login(cs)
    ClientContact.objects.create(
        client=farm, name="Synthetic Owner Contact", email="owner@farm.example.invalid"
    )
    ClientSite.objects.create(client=other, name="Synthetic Unrelated Site", kind="premises")
    ClientSite.objects.create(
        client=clinic, name="Synthetic Closed Site", kind="premises", is_active=False
    )
    for url in (
        receive_url(clinic, owner=farm.pk),
        reverse("accessions:correct", args=[record.pk]),
    ):
        form = client.get(url).context["form"]
        assert set(form.fields["collection_premises"].queryset) == {north, south}
        assert set(form.fields["submitter_site"].queryset) == {north, site}
        assert set(form.fields["veterinarian"].queryset) == {vet}
    for url in site_urls(north):
        form = client.get(url).context["form"]
        assert {"premises_number", "location_identifier"} <= form.fields.keys()
        assert not {"client", "premises_demo", "revision"} & form.fields.keys()

    wrong_organization = reverse("clients:site-edit", args=[farm.pk, north.pk])
    assert client.get(wrong_organization).status_code == 404
    assert client.post(wrong_organization).status_code == 404
