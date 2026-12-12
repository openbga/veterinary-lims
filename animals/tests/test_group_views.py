"""Group pages, the client panel and the premises selector."""

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from animals.groups import create_group
from animals.models import AnimalGroup
from clients.models import Client, ClientSite
from core.models import AuditEvent


@pytest.fixture
def farm(clinic):
    return ClientSite.objects.create(
        client=clinic, kind="premises", name="Cedar Field", code="CF", location_identifier="XY1234"
    )


@pytest.fixture
def form(farm, chicken):
    return dict(
        premises=farm.pk,
        species=chicken.pk,
        name="Hill flock",
        kind="flock",
        production_class="Layers",
    )


@pytest.fixture
def group(keeper, farm, chicken):
    return create_group(
        actor=keeper,
        client_id=farm.client_id,
        premises_id=farm.pk,
        species_id=chicken.pk,
        kind="pen",
        name="Elm pen",
    )


def lookup():
    return reverse("lookup", args=["group-premises"])


@pytest.mark.parametrize("role", ["admin", "client_services", "technologist", "supervisor"])
def test_create_edit_with_history_and_stale_save_keeps_text(role, make_user, client, form, clinic):
    actor = make_user(role, role)
    client.force_login(actor)
    create = reverse("animal:group-create")
    page = client.get(create)
    assert page.status_code == 200 and lookup() in page.content.decode()
    assert client.post(create, form).status_code == 302
    group = AnimalGroup.objects.get()
    url = reverse("animal:group-detail", args=[group.pk])
    page = client.get(url)
    assert page.status_code == 200
    assert form["name"] in page.content.decode()
    assert "XY1234" in page.content.decode()
    assert group.created_by == actor
    assert url in client.get(reverse("clients:client-detail", args=[clinic.pk])).content.decode()
    edit = reverse("animal:group-edit", args=[group.pk])
    assert edit in page.content.decode()
    data = form | {
        "expected_revision": 1,
        "reason": "Corrected head office record",
        "name": "Light flock",
    }
    assert client.post(edit, data).status_code == 302
    page = client.get(url)
    assert data["reason"] in page.content.decode()
    assert all(
        value in page.content.decode() for value in ("Hill flock", "Light flock", "Inactive")
    )
    stale = client.post(edit, data | {"name": "Must stay on page"})
    assert (
        "This group changed" in stale.content.decode()
        and "Must stay on page" in stale.content.decode()
    )
    assert AnimalGroup.objects.get().name == "Light flock"
    assert AuditEvent.objects.count() == 2


@pytest.mark.parametrize("role", ["billing", "pathologist", "portal", "none"])
def test_hidden_actions_and_refused_routes(role, group, make_user, client, form, clinic):
    user = (
        make_user("guest", client=clinic)
        if role == "portal"
        else make_user(role, role)
        if role != "none"
        else make_user(role)
    )
    client.force_login(user)
    allowed = role in ("billing", "pathologist")
    create = reverse("animal:group-create")
    edit = reverse("animal:group-edit", args=[group.pk])
    for url in (
        reverse("animal:group-list"),
        reverse("animal:group-detail", args=[group.pk]),
        reverse("clients:client-detail", args=[clinic.pk]),
    ):
        page = client.get(url)
        assert page.status_code == (200 if allowed else 403)
        # The dialog route matcher carries every pattern, even on refused pages.
        # Neither an action nor a form to submit may be offered to these accounts.
        for path in (create, edit):
            for attribute in ("href", "action", "formaction"):
                assert f'{attribute}="{path}' not in page.content.decode()
        assert (group.name in page.content.decode()) is allowed
    assert client.get(lookup()).status_code == 403
    for url in (create, edit):
        assert client.get(url).status_code == 403
        assert client.post(url, form).status_code == 403
    assert AuditEvent.objects.count() == 1


def test_filtered_premises_and_post_scope(client, keeper, clinic, farm, form, group):
    client.force_login(keeper)
    other = Client.objects.create(name="Marsh Example")
    away = ClientSite.objects.create(client=other, kind="premises", name="West")
    for n in range(21):
        ClientSite.objects.create(client=clinic, kind="premises", name=f"Test {n}")
    ClientSite.objects.create(client=clinic, kind="premises", name="Gone", is_active=False)
    ClientSite.objects.create(client=clinic, kind="office", name="Store")
    data = client.get(lookup(), {"client": clinic.pk}).json()
    assert data["more"] and len(data["results"]) == 20
    assert not client.get(lookup(), {"client": "invalid"}).json()["results"]
    page = client.get(lookup(), {"client": clinic.pk, "page": 2}).json()
    assert not page["more"] and len(page["results"]) == 2
    result = client.get(lookup(), {"q": "exclin XY1234"}).json()["results"]
    assert len(result) == 1 and result[0]["value"] == str(farm.pk)
    assert not client.get(lookup(), {"client": clinic.pk, "q": "West"}).json()["results"]
    assert client.get(lookup(), {"q": "West"}).json()["results"]
    for url in (
        reverse("animal:group-create", query={"client": clinic.pk}),
        reverse("animal:group-edit", args=[group.pk]),
    ):
        assert f"?client={clinic.pk}" in client.get(url).content.decode()
        response = client.post(
            url, form | {"premises": away.pk, "reason": "Move", "expected_revision": 1}
        )
        assert response.status_code == 200 and response.context["form"].errors["premises"]
    other.is_active = False
    other.save()
    assert not client.get(lookup(), {"q": "West"}).json()["results"]
    assert AuditEvent.objects.count() == 1


def test_same_named_clients_and_sites_have_distinct_choices_and_move_history(
    client, clinic, farm, form, group, keeper
):
    client.force_login(keeper)
    other = Client.objects.create(name=clinic.name)
    first = ClientSite.objects.create(client=clinic, kind="premises", name="Ridge", code="NORTH")
    second = ClientSite.objects.create(client=clinic, kind="premises", name="Ridge")
    elsewhere = ClientSite.objects.create(client=other, kind="premises", name="Ridge")
    items = client.get(lookup(), {"q": "Ridge"}).json()["results"]
    labels = {int(item["value"]): item["text"] for item in items}
    assert labels[first.pk] == f"{clinic.name} (EXCLIN) · Ridge (NORTH)"
    assert labels[second.pk] == f"{clinic.name} (EXCLIN) · Ridge (site #{second.pk})"
    assert (
        labels[elsewhere.pk]
        == f"{other.name} (organization #{other.pk}) · Ridge (site #{elsewhere.pk})"
    )
    for revision, site in enumerate([first, second], start=1):
        data = form | {"expected_revision": revision, "premises": site.pk, "reason": "Move"}
        assert client.post(reverse("animal:group-edit", args=[group.pk]), data).status_code == 302
    ClientSite.objects.filter(pk=first.pk).update(code="OLD")
    detail = client.get(reverse("animal:group-detail", args=[group.pk]))
    assert detail.context["history"][-1]["changes"] == [
        ("Premises", "Ridge (NORTH)", f"Ridge (site #{second.pk})")
    ]


def test_group_list_filters_and_paging_have_bounded_queries(client, keeper, group):
    client.force_login(keeper)
    url = reverse("animal:group-list")
    assert client.get(url, {"kind": "missing"}).context["page_obj"].paginator.count == 0
    assert client.get(url, {"q": "ELM", "active": "yes"}).context["page_obj"].paginator.count == 1
    assert client.get(url, {"q": "cedar", "active": "no"}).context["page_obj"].paginator.count == 0
    with CaptureQueriesContext(connection) as few:
        client.get(url)
    limit = len(few)
    AnimalGroup.objects.bulk_create(
        AnimalGroup(
            number=f"GR-{i:06}",
            name=f"New {i}",
            client=group.client,
            premises=group.premises,
            species=group.species,
            kind="pen",
            created_by=keeper,
        )
        for i in range(2, 32)
    )
    with CaptureQueriesContext(connection) as many:
        response = client.get(url)
    assert len(many) <= limit + 1
    assert (
        response.context["page_obj"].paginator.count == 31
        and len(response.context["page_obj"]) == 25
    )
    assert "GR-000031" in response.content.decode()
