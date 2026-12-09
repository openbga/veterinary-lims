"""Who reaches each page of the code maps: every staff role, a staff account with no role, a
portal account and a visitor who is not signed in, by GET and by POST.

Synthetic data only. Rules 7 and 9 of the review notes (a refused post keeps nothing but the page;
no malformed address is a 500) are proved here for the addresses and in test_views for the forms.
"""

import pytest
from django.shortcuts import resolve_url
from django.urls import reverse

from clients.models import Client
from terminology.tests.conftest import KEEPERS, NOT_KEEPERS, READERS
from terminology.tests.pages import (
    CREATE,
    IMPORT,
    LIST,
    TEMPLATE,
    UNMAPPED,
    content,
    create_post,
    detail,
    edit,
    edit_post,
    state,
    text,
)

pytestmark = pytest.mark.django_db
BAD_IDS = ("abc", "१२", "-1", "1.5", "0x10", "٣", "1" * 30, "99999999999999999999999999")


@pytest.fixture
def code_map(add_map):
    return add_map()


def readable(code_map):
    return {"list": LIST, "detail": detail(code_map), "unmapped": UNMAPPED}


def keeping(code_map):
    return {
        "create": CREATE,
        "edit": edit(code_map),
        "import": IMPORT,
        "template": TEMPLATE,
    }


def every_route(code_map):
    return {**readable(code_map), **keeping(code_map)}


def post_data(name, code_map, day):
    return {
        "create": create_post(day, local_code="CAT", code="EX-0002"),
        "edit": edit_post(code_map),
        "import": {"step": "preview"},
        "template": {},
    }.get(name, {})


@pytest.mark.parametrize("role", READERS)
def test_every_staff_role_reads_and_only_keepers_change(client, make_user, code_map, day, role):
    """Readers get 200 on the list, a map and the not-yet-mapped page; supervisor and admin also
    open the forms, the import and the template. Everyone else is refused with 403, and a
    refused post changes nothing and records nothing."""
    client.force_login(make_user(f"r-{role}", role))
    keeps = role in KEEPERS
    for name, url in every_route(code_map).items():
        assert client.get(url).status_code == (
            200 if name in readable(code_map) or keeps else 403
        ), (
            name,
            "GET",
        )
    if keeps:
        return
    before = state()
    for name, url in keeping(code_map).items():
        posted = client.post(url, post_data(name, code_map, day))
        assert posted.status_code in (403, 405), (name, "POST", posted.status_code)
    assert state() == before


@pytest.mark.parametrize("role", NOT_KEEPERS)
def test_a_refused_import_post_names_no_preview(client, make_user, code_map, day, role):
    """A non-keeper's import POST (preview and commit) gets 403 and no page of rows."""
    client.force_login(make_user(f"i-{role}", role))
    before = state()
    for step in ("preview", "commit"):
        posted = client.post(IMPORT, {"step": step, "payload": "", "token": ""})
        assert posted.status_code == 403
        assert "Rows refused" not in text(posted)
    assert state() == before


def test_a_staff_account_with_no_role_is_refused_everywhere(client, make_user, code_map, day):
    client.force_login(make_user("norole"))
    before = state()
    for name, url in every_route(code_map).items():
        assert client.get(url).status_code == 403, (name, "GET")
        assert client.post(url, post_data(name, code_map, day)).status_code in (403, 405), name
    assert state() == before


def test_a_portal_account_is_refused_everywhere(client, make_user, code_map, day):
    organization = Client.objects.create(name="Example Clinic", account_number="EXCLIN")
    # Even a portal account that also holds a role group holds no role (accounts.roles).
    client.force_login(make_user("portal", "supervisor", client=organization))
    before = state()
    for name, url in every_route(code_map).items():
        assert client.get(url).status_code == 403, (name, "GET")
        assert client.post(url, post_data(name, code_map, day)).status_code in (403, 405), name
    assert state() == before


def test_a_portal_account_without_a_role_group_is_refused_too(client, make_user, code_map):
    organization = Client.objects.create(name="Example Clinic", account_number="EXCLIN")
    client.force_login(make_user("portal-plain", client=organization))
    assert all(client.get(url).status_code == 403 for url in every_route(code_map).values())


def test_a_visitor_who_is_not_signed_in_goes_to_the_sign_in_page(client, code_map, day):
    before = state()
    for name, url in every_route(code_map).items():
        for response in (client.get(url), client.post(url, post_data(name, code_map, day))):
            assert response.status_code == 302, name
            assert response["Location"].startswith(resolve_url("account_login")), (
                name,
                response["Location"],
            )
            assert "next=" in response["Location"]
    assert state() == before


def test_a_map_that_does_not_exist_is_404_for_those_who_may_ask(client, make_user, code_map):
    code_map_id = code_map.pk + 1000
    missing = {
        "detail": reverse("terminology:map-detail", args=[code_map_id]),
        "edit": reverse("terminology:map-edit", args=[code_map_id]),
    }
    reader = make_user("reader", "technologist")
    keeper = make_user("sup", "supervisor")
    client.force_login(keeper)
    assert client.get(missing["detail"]).status_code == 404
    assert client.get(missing["edit"]).status_code == 404
    assert client.post(missing["edit"], {"reason": "x"}).status_code == 404
    client.force_login(reader)
    assert client.get(missing["detail"]).status_code == 404
    # A reader is refused before the page says whether the map exists.
    assert client.get(missing["edit"]).status_code == 403


@pytest.mark.parametrize("bad", BAD_IDS)
@pytest.mark.parametrize("page", ["", "edit/"])
def test_a_malformed_or_huge_id_in_the_path_is_404_not_500(client, make_user, bad, page):
    client.force_login(make_user("sup", "supervisor"))
    client.raise_request_exception = False
    for method in (client.get, client.post):
        assert method(f"{LIST}{bad}/{page}").status_code == 404, (method.__name__, bad, page)


def test_the_buttons_that_change_maps_show_only_for_keepers(client, make_user, add_map, day):
    code_map = add_map()
    for role in READERS:
        client.force_login(make_user(f"b-{role}", role))
        keeps = role in KEEPERS
        listing, page = client.get(LIST), client.get(detail(code_map))
        assert (f'href="{CREATE}"' in content(listing)) is keeps, role
        assert (f'href="{IMPORT}"' in content(listing)) is keeps, role
        assert (f'href="{edit(code_map)}"' in content(page)) is keeps, role
        assert ("Correct or end" in content(page)) is keeps, role
        assert f'href="{UNMAPPED}"' in content(listing)  # every reader may open the other page
        client.logout()


def test_the_sidebar_lists_code_maps_for_every_staff_role(client, make_user, code_map):
    for role in READERS:
        client.force_login(make_user(f"s-{role}", role))
        for url in (LIST, detail(code_map), reverse("dashboard")):
            body = text(client.get(url))
            assert f'href="{LIST}"' in body and "Code maps" in body, (role, url)
        client.logout()
