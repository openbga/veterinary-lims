"""Independent review of panels (2026-12-11): who may open and post every panel page and the
order-a-panel action, on direct addresses.

Expected table, written out from catalog/permissions.py (KEEPER_ROLES = supervisor; the admin
role does a supervisor's work), accessions/order_permissions.py (ORDER_ROLES = client services,
technologist, supervisor; admin too) and accounts/roles.py (every staff role reads the catalog; a
portal account and a staff account without a role hold no role):

    page                          readers (6 staff roles)  keepers      orderers
    panel-list/detail/revision    open                     -            -
    panel-create/edit (GET, POST) -                        sup, admin   -
    order-panel (GET, POST)       -                        -            cs, tech, sup, admin

Everyone else: 403 (no role, portal of the clinic, portal of another client), anonymous: sent to
sign in. A refused POST changes nothing.
"""

import pytest
from django.urls import reverse

from accessions.order_models import OrderedTest
from accessions.specimen_models import Specimen
from catalog.models import Panel
from catalog.panel_models import PanelRevision
from catalog.panels import create_panel
from core.models import AuditEvent

from .conftest import PASSWORD

pytest_plugins = ["accessions.tests.order_fixtures"]
pytestmark = pytest.mark.django_db

STAFF = ("admin", "supervisor", "client_services", "technologist", "pathologist", "billing")
KEEPERS = {"admin", "supervisor"}
ORDERERS = {"admin", "supervisor", "client_services", "technologist"}
OUTSIDERS = ("norole", "portal-own", "portal-other")


@pytest.fixture
def accounts(make_user, clinic, other):
    made = {role: make_user(f"r-{role}", role) for role in STAFF}
    made["norole"] = make_user("r-norole", is_staff=True)
    made["portal-own"] = make_user("r-portal-own", client=clinic)
    made["portal-other"] = make_user("r-portal-other", client=other)
    return made


@pytest.fixture
def panel(sup, chem, titre):
    return create_panel(actor=sup, code="RVW", name="Review panel", tests=[chem, titre])


def client_for(client, accounts, who):
    if who != "anonymous":
        assert client.login(username=accounts[who].username, password=PASSWORD)
    return client


def state():
    return (
        Panel.objects.count(),
        PanelRevision.objects.count(),
        OrderedTest.objects.count(),
        AuditEvent.objects.count(),
        list(Panel.objects.order_by("pk").values_list("pk", "name", "revision", "is_active")),
    )


EVERYONE = (*STAFF, *OUTSIDERS, "anonymous")


@pytest.mark.parametrize("who", EVERYONE)
def test_reading_pages(client, accounts, panel, who):
    client = client_for(client, accounts, who)
    for url in (
        reverse("catalog:panel-list"),
        reverse("catalog:panel-detail", kwargs={"pk": panel.pk}),
        reverse("catalog:panel-revision", kwargs={"pk": panel.pk, "number": 1}),
    ):
        response = client.get(url)
        if who == "anonymous":
            assert response.status_code == 302 and "login" in response["Location"], url
        elif who in STAFF:
            assert response.status_code == 200, url
        else:
            assert response.status_code == 403, url


@pytest.mark.parametrize("who", EVERYONE)
def test_keeping_pages(client, accounts, panel, chem, who):
    client = client_for(client, accounts, who)
    create = reverse("catalog:panel-create")
    edit = reverse("catalog:panel-edit", kwargs={"pk": panel.pk})
    before = state()
    for url, data in (
        (create, {"name": "Posted panel", "code": "POSTED", "tests": [chem.pk]}),
        (
            edit,
            {
                "name": "Renamed by a post",
                "tests": [chem.pk],
                "is_active": "on",
                "expected_revision": panel.revision,
                "reason": "Direct post",
            },
        ),
    ):
        got = client.get(url)
        posted = client.post(url, data)
        if who == "anonymous":
            assert got.status_code == 302 and "login" in got["Location"], url
            assert posted.status_code == 302 and "login" in posted["Location"], url
        elif who in KEEPERS:
            assert got.status_code == 200, url
            assert posted.status_code == 302, (url, posted.content[:2000])
        else:
            assert got.status_code == 403, url
            assert posted.status_code == 403, url
    if who not in KEEPERS:
        assert state() == before


@pytest.mark.parametrize("who", EVERYONE)
def test_order_a_panel(client, accounts, panel, specimen, who):
    client = client_for(client, accounts, who)
    url = reverse("accessions:order-panel", kwargs={"pk": specimen.pk})
    before = state()
    got = client.get(url)
    posted = client.post(
        url,
        {
            "panel": panel.pk,
            "priority": "routine",
            "requested_by": "submitter",
            "expected_revision": Specimen.objects.get(pk=specimen.pk).revision,
        },
    )
    if who == "anonymous":
        assert got.status_code == 302 and "login" in got["Location"]
        assert posted.status_code == 302 and "login" in posted["Location"]
    elif who in ORDERERS:
        assert got.status_code == 200
    else:
        assert got.status_code == 403
        assert posted.status_code == 403
    if who not in ORDERERS:
        assert state() == before


@pytest.mark.parametrize("who", sorted(ORDERERS))
def test_an_orderer_orders_the_panel_through_the_page(client, accounts, panel, specimen, who):
    """The page drawn, then posted as drawn: every test ordered."""
    client = client_for(client, accounts, who)
    url = reverse("accessions:order-panel", kwargs={"pk": specimen.pk})
    form = client.get(url).context["form"]
    data = {
        "panel": panel.pk,
        "priority": "routine",
        "requested_by": "submitter",
        "outside_reason": "",
        "expected_revision": form.initial["expected_revision"],
        "shown": form.claim_token,
    }
    response = client.post(url, data)
    assert response.status_code == 302, response.content[:3000]
    assert OrderedTest.objects.filter(specimen=specimen, panel_revision__panel=panel).count() == 2
