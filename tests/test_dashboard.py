"""The dashboard frame: one page per role, figures declared by the apps that own their lists."""

import pytest
from django.contrib.auth.models import Permission
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import PermissionDenied
from django.db.models.expressions import RawSQL
from django.urls import reverse
from django.utils import timezone

from accounts import roles as role_rules
from accounts.models import User
from accounts.roles import ROLES
from clients.models import Client, ClientContact
from clients.views import CLIENT_LIST
from core import dashboards, preferences
from core.dashboards import Figure, Part
from core.lists import ListQuery
from core.models import UserPreference

pytestmark = pytest.mark.django_db

NO_CONTACT = "Active organizations without an active contact"
DEFAULT_ORDER = ("admin", "supervisor", "pathologist", "technologist", "client_services", "billing")


@pytest.fixture(autouse=True)
def plain_static_storage(settings):
    """Render real templates without a collectstatic manifest."""
    settings.STORAGES = {
        **settings.STORAGES,
        "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
    }


@pytest.fixture
def declare():
    """Register figures for one test and remove them afterwards."""
    dashboards.figures()  # discover the apps' own first
    added = []

    def add(figure):
        added.append(dashboards.register(figure).key)
        return figure

    yield add
    for key in added:
        dashboards._FIGURES.pop(key, None)


def labels(response):
    return [figure["label"] for figure in response.context["figures"]]


def figure(response, label=NO_CONTACT):
    return next(item for item in response.context["figures"] if item["label"] == label)


@pytest.fixture
def organizations(db):
    """Two organizations waiting for a contact, one complete, one inactive, one only-inactive."""
    bare = Client.objects.create(name="Example Bare Clinic", account_number="BARE")
    Client.objects.create(name="Example Second Clinic")
    done = Client.objects.create(name="Example Complete Clinic")
    ClientContact.objects.create(client=done, name="Pat Example", email="pat@example.invalid")
    Client.objects.create(name="Example Closed Clinic", is_active=False)
    former = Client.objects.create(name="Example Former Contact Clinic")
    ClientContact.objects.create(
        client=former, name="Former Contact", email="former@example.invalid", is_active=False
    )
    return bare


def test_dashboard_roles_are_scoped_to_the_reader_even_when_a_nested_read_fails(
    staff, django_assert_num_queries
):
    reader = staff("dash-reader", "client_services")
    other = staff("dash-other", "technologist")
    fresh = User.objects.get(pk=reader.pk)
    with role_rules.dashboard_roles(reader):
        with django_assert_num_queries(0):
            role_rules.require_staff(reader)
            role_rules.require_role(reader, "client_services")
        with pytest.raises(PermissionDenied), role_rules.dashboard_roles(other):
            role_rules.require_role(other, "client_services")
        with django_assert_num_queries(0):
            role_rules.require_role(reader, "client_services")
        reader.groups.clear()
        assert not role_rules.effective_roles(fresh)
        assert not role_rules.held_roles(reader)
    assert not role_rules.effective_roles(reader)


def test_dashboard_membership_is_fresh_before_saving_a_choice_and_on_the_next_page(
    client, staff, monkeypatch
):
    reader = staff("dash-changing", "client_services")
    client.force_login(reader)
    save = preferences.save

    def change_before_save(request, key, value):
        reader.groups.clear()
        assert not role_rules.effective_roles(request.user)
        return save(request, key, value)

    monkeypatch.setattr(preferences, "save", change_before_save)
    response = client.get(reverse("dashboard"), {"view": "client_services"})
    assert response.context["dashboard"].key == "client_services"
    assert client.get(reverse("dashboard")).status_code == 403


def test_each_role_lands_on_its_own_dashboard_first_in_the_written_order(client, staff, db):
    for role in ROLES:
        client.force_login(staff(f"land-{role}", role))
        response = client.get(reverse("dashboard"))
        assert response.status_code == 200
        assert response.context["dashboard"].key == role, role
    # Several roles: the first of Administrator, supervisor, pathologist, technologist,
    # client services and billing.
    person = staff("land-two", "client_services")
    person.groups.add(*staff("land-other", "technologist").groups.all())
    client.force_login(person)
    response = client.get(reverse("dashboard"))
    assert response.context["dashboard"].key == "technologist"
    tabs = response.context["dashboard_choices"]
    assert [tab["label"] for tab in tabs] == ["Technologist", "Client services"]
    assert tabs[1]["url"] == f"{reverse('dashboard')}?view=client_services"
    assert b'aria-label="Dashboards"' in response.content


def test_an_administrator_has_every_role_dashboard_in_order(client, staff, db):
    client.force_login(staff("dash-admin", "admin"))
    response = client.get(reverse("dashboard"))
    keys = [tab["url"].rsplit("=", 1)[1] for tab in response.context["dashboard_choices"]]
    assert tuple(keys) == DEFAULT_ORDER


def test_one_dashboard_shows_no_choice(client, staff, db):
    client.force_login(staff("dash-one", "billing"))
    response = client.get(reverse("dashboard"))
    assert response.context["dashboard_choices"] == []
    assert b'aria-label="Dashboards"' not in response.content


def test_the_choice_has_its_own_address_and_is_kept(client, staff, db):
    person = staff("dash-choose", "client_services")
    person.groups.add(*staff("dash-choose-tech", "technologist").groups.all())
    client.force_login(person)
    response = client.get(reverse("dashboard"), {"view": "client_services"})
    assert response.context["dashboard"].key == "client_services"
    assert UserPreference.objects.get(user=person, key="dashboard.view").value == (
        "client_services"
    )
    current = [tab for tab in response.context["dashboard_choices"] if tab["current"]]
    assert [tab["label"] for tab in current] == ["Client services"]
    assert b'aria-current="page"' in response.content
    # Without an address, the kept choice.
    assert client.get(reverse("dashboard")).context["dashboard"].key == "client_services"
    # The other address shows the other and keeps it.
    assert client.get(reverse("dashboard"), {"view": "technologist"}).context["dashboard"].key == (
        "technologist"
    )
    assert client.get(reverse("dashboard")).context["dashboard"].key == "technologist"


def test_a_dashboard_the_person_does_not_have_is_never_shown_or_kept(client, staff, db):
    person = staff("dash-tech", "technologist")
    client.force_login(person)
    for view in ("admin", "client_services", "nonsense", ""):
        response = client.get(reverse("dashboard"), {"view": view})
        assert response.status_code == 200
        assert response.context["dashboard"].key == "technologist"
    assert not UserPreference.objects.filter(user=person, key="dashboard.view").exists()
    # A saved choice of a role since taken away is ignored too.
    UserPreference.objects.create(user=person, key="dashboard.view", value="admin")
    assert client.get(reverse("dashboard")).context["dashboard"].key == "technologist"


def test_the_contact_figure_is_on_the_client_services_dashboard_only(client, staff, organizations):
    for role in ROLES:
        client.force_login(staff(f"scope-{role}", role))
        response = client.get(reverse("dashboard"), {"view": role})
        expected = [NO_CONTACT] if role == "client_services" else []
        assert [label for label in labels(response) if label == NO_CONTACT] == expected, role
        # Every role until its own dashboard item is built; the built ones moved it.
        built = role in ("technologist", "pathologist", "admin", "supervisor", "billing")
        assert (response.context["recent_clients"] is None) == built, role


def test_count_matches_the_list_it_links_to(client, staff, organizations):
    client.force_login(staff("dash-manager", "client_services"))
    response = client.get(reverse("dashboard"))
    item = figure(response)
    # Two without any contact, one whose only contact is inactive; inactive organizations out.
    assert item["count"] == 3
    assert item["url"] == f"{reverse('clients:client-list')}?active=yes&contacts=none"
    assert f'href="{item["url"].replace("&", "&amp;")}"'.encode() in response.content
    target = client.get(item["url"])
    assert target.status_code == 200
    assert target.context["page_obj"].paginator.count == item["count"]
    assert {c.name for c in target.context["page_obj"]} == {
        "Example Bare Clinic",
        "Example Second Clinic",
        "Example Former Contact Clinic",
    }
    assert item["oldest_at"] is None and item["status"] == "Incomplete"


def test_a_group_of_zeros_says_nothing_waiting_and_still_lists_its_figures(client, staff, db):
    done = Client.objects.create(name="Example Complete Clinic")
    ClientContact.objects.create(client=done, name="Pat Example", email="pat@example.invalid")
    client.force_login(staff("dash-empty", "client_services"))
    response = client.get(reverse("dashboard"))
    now = next(group for group in response.context["figure_groups"] if group["key"] == "now")
    if all(item["count"] == 0 for item in now["figures"]):
        assert now["clear"] is True
        assert b"Nothing waiting" in response.content
    assert figure(response)["count"] == 0
    for item in response.context["figures"]:
        assert f'href="{item["url"].replace("&", "&amp;")}"'.encode() in response.content


def test_parts_come_with_the_count_and_open_their_own_rows(client, staff, organizations, declare):
    declare(
        Figure(
            key="clients.test_parts",
            label="Example organizations by contact",
            definition="Test figure.",
            group="risk",
            roles=("client_services",),
            url="clients:client-list",
            query=CLIENT_LIST,
            params={"active": "yes"},
            parts=(Part("no_contact", "Without a contact", {"contacts": "none"}),),
        )
    )
    client.force_login(staff("dash-parts", "client_services"))
    response = client.get(reverse("dashboard"))
    item = figure(response, "Example organizations by contact")
    assert item["count"] == Client.objects.filter(is_active=True).count()
    (part,) = item["parts"]
    assert part["count"] == 3
    assert part["url"] == f"{reverse('clients:client-list')}?active=yes&contacts=none"
    assert client.get(part["url"]).context["page_obj"].paginator.count == part["count"]
    assert b'aria-label="Example organizations by contact, Without a contact: 3"' in (
        response.content
    )


def test_a_figure_that_fails_reads_could_not_be_counted_and_the_rest_shows(
    client, staff, organizations, declare, caplog
):
    broken = ListQuery(
        rows=lambda user: Client.objects.annotate(boom=RawSQL("1 / 0", ())).filter(boom=1),
        form_class=CLIENT_LIST.form_class,
    )
    declare(
        Figure(
            key="clients.test_broken",
            label="Example broken figure",
            definition="Test figure.",
            group="now",
            order=1,
            roles=("client_services",),
            url="clients:client-list",
            query=broken,
        )
    )
    client.force_login(staff("dash-broken", "client_services"))
    response = client.get(reverse("dashboard"))
    assert response.status_code == 200
    assert figure(response, "Example broken figure")["failed"] is True
    assert b"Could not be counted" in response.content
    assert figure(response)["count"] == 3  # counted after the failed one, in its own savepoint
    logged = [r.getMessage() for r in caplog.records if "clients.test_broken" in r.getMessage()]
    assert logged and all("division" not in line.lower() for line in logged)  # the type only


def test_a_figure_whose_list_address_cannot_be_built_is_shown_without_a_link(
    client, staff, organizations, declare
):
    """Ruled (F1): everything of one figure fails alone, its link included."""
    declare(
        Figure(
            key="clients.test_no_address",
            label="Example figure with no address",
            definition="Test figure.",
            group="now",
            roles=("client_services",),
            url="clients:no-such-list",
            query=CLIENT_LIST,
        )
    )
    client.force_login(staff("dash-no-address", "client_services"))
    response = client.get(reverse("dashboard"))
    assert response.status_code == 200
    item = figure(response, "Example figure with no address")
    assert item["failed"] is True and item["url"] is None
    assert figure(response)["count"] == 3
    html = response.content.decode()
    assert "Example figure with no address" in html and "Could not be counted" in html


def test_a_figure_of_an_app_that_is_not_installed_is_absent(client, staff, db, declare):
    declare(
        Figure(
            key="notinstalled.figure",
            label="Example absent figure",
            definition="Test figure.",
            group="now",
            roles=("client_services",),
            url="clients:client-list",
            query=CLIENT_LIST,
        )
    )
    client.force_login(staff("dash-absent", "client_services"))
    assert "Example absent figure" not in labels(client.get(reverse("dashboard")))


def test_a_figure_is_counted_only_for_people_who_may_open_its_list(client, staff, db, declare):
    supervisors_only = ListQuery(
        rows=CLIENT_LIST.rows, form_class=CLIENT_LIST.form_class, roles=("supervisor",)
    )
    declare(
        Figure(
            key="clients.test_scoped",
            label="Example scoped figure",
            definition="Test figure.",
            group="now",
            roles=("client_services", "supervisor"),
            url="clients:client-list",
            query=supervisors_only,
        )
    )
    client.force_login(staff("dash-scoped", "client_services"))
    assert "Example scoped figure" not in labels(client.get(reverse("dashboard")))
    client.force_login(staff("dash-scoped-sup", "supervisor"))
    assert "Example scoped figure" in labels(client.get(reverse("dashboard")))


@pytest.fixture
def capability(monkeypatch):
    monkeypatch.setitem(role_rules.CAPABILITIES, "test_dash_capability", "Example capability")
    return Permission.objects.create(
        codename="test_dash_capability",
        name="Example capability",
        content_type=ContentType.objects.get_for_model(User),
    )


def test_a_capability_figure_is_on_every_dashboard_of_its_holders(
    client, staff, declare, capability
):
    needs = ListQuery(
        rows=CLIENT_LIST.rows, form_class=CLIENT_LIST.form_class, capability=capability.codename
    )
    declare(
        Figure(
            key="clients.test_capability",
            label="Example capability figure",
            definition="Test figure.",
            group="now",
            capability=capability.codename,
            url="clients:client-list",
            query=needs,
        )
    )
    holder = staff("dash-holder", "admin")
    holder.user_permissions.add(capability)
    client.force_login(holder)
    for key in DEFAULT_ORDER:
        response = client.get(reverse("dashboard"), {"view": key})
        assert "Example capability figure" in labels(response), key
    client.force_login(staff("dash-not-holder", "admin"))
    for key in DEFAULT_ORDER:
        response = client.get(reverse("dashboard"), {"view": key})
        assert "Example capability figure" not in labels(response), key


def test_declarations_are_checked():
    base = dict(
        key="clients.test_checked",
        label="x",
        definition="x",
        group="now",
        roles=("client_services",),
        url="clients:client-list",
        query=CLIENT_LIST,
    )
    with pytest.raises(ValueError):
        dashboards.register(Figure(**{**base, "group": "elsewhere"}))
    with pytest.raises(ValueError):
        dashboards.register(Figure(**{**base, "roles": ("nobody",)}))
    with pytest.raises(ValueError):
        dashboards.register(Figure(**{**base, "roles": ()}))
    dashboards.register(Figure(**base))
    try:
        dashboards.register(Figure(**base))  # the same declaration again (a module re-read)
        with pytest.raises(ValueError):
            dashboards.register(Figure(**{**base, "label": "another"}))
    finally:
        dashboards._FIGURES.pop("clients.test_checked")


def test_recent_organizations_panel_shows_the_newest_first_and_links_to_each(client, staff, db):
    for number in range(10):
        Client.objects.create(name=f"Example Clinic {number:02}", account_number=f"EX{number:02}")
    newest = Client.objects.get(name="Example Clinic 09")
    client.force_login(staff("dash-recent", "client_services"))
    response = client.get(reverse("dashboard"))
    recent = list(response.context["recent_clients"])
    assert len(recent) == 8 and recent[0] == newest
    assert [c.name for c in recent] == [f"Example Clinic {n:02}" for n in range(9, 1, -1)]
    html = response.content.decode()
    assert "Recently added organizations" in html
    assert f'href="{reverse("clients:client-detail", args=[newest.pk])}"' in html
    assert "Example Clinic 01" not in html and "Example Clinic 00" not in html
    assert f'href="{reverse("clients:client-list")}"' in html  # All client organizations
    create = f'href="{reverse("clients:client-create")}"'.encode()
    assert create in response.content


def test_billing_keeps_announcements_and_hides_the_fallback_panels(client, staff, db):
    from core.announcements import save_announcement
    from core.models import Announcement

    admin = staff("dash-announcement-admin", "admin")
    save_announcement(
        actor=admin,
        instance=Announcement(
            title="Synthetic service notice",
            body="Sample body",
            starts_at=timezone.now(),
            show_to_staff=True,
        ),
    )
    client.force_login(staff("dash-billing", "billing"))
    response = client.get(reverse("dashboard"))
    assert response.status_code == 200
    assert response.context["figures"]
    assert response.context["recent_clients"] is None
    assert response.context["turnaround"] is None
    assert b"Synthetic service notice" in response.content  # staff notices reach Billing too
    assert f'href="{reverse("clients:client-create")}"'.encode() not in response.content


def test_billing_uses_the_fallback_when_the_app_is_absent(client, staff, db):
    from django.test import modify_settings

    client.force_login(staff("dash-billing-fallback", "billing"))
    with modify_settings(INSTALLED_APPS={"remove": "billing"}):
        response = client.get(reverse("dashboard"))
    assert response.status_code == 200
    assert response.context["dashboard"].key == "billing"
    assert response.context["figures"] == []
    assert response.context["recent_clients"] is not None
    assert b"Recently added organizations" in response.content
    assert f'href="{reverse("clients:client-create")}"'.encode() not in response.content


def test_recent_panel_offers_creation_to_managers_and_an_empty_state(client, staff, db):
    client.force_login(staff("dash-new", "client_services"))
    response = client.get(reverse("dashboard"))
    assert not response.context["recent_clients"]
    assert b"No client organizations yet" in response.content
    assert f'href="{reverse("clients:client-create")}"'.encode() in response.content


def test_the_page_is_counted_on_each_request(client, staff, organizations):
    client.force_login(staff("dash-fresh", "client_services"))
    response = client.get(reverse("dashboard"))
    assert "no-cache" in response["Cache-Control"] or "no-store" in response["Cache-Control"]
    assert response.context["counted_at"] is not None
    assert b"Counted at" in response.content
    Client.objects.create(name="Example Later Clinic")
    assert figure(client.get(reverse("dashboard")))["count"] == 4


def test_portal_accounts_are_redirected_to_their_home(client, client_org, portal_user):
    client.force_login(portal_user(client_org))
    response = client.get(reverse("dashboard"))
    assert response.status_code == 302 and response.url == reverse("portal:home")


def test_anonymous_visitors_are_sent_to_sign_in(client, db):
    response = client.get(reverse("dashboard"))
    assert response.status_code == 302 and reverse("account_login") in response.url


def test_staff_with_no_role_are_refused(client, db):
    nobody = User.objects.create_user("dash-nobody", password=None)
    client.force_login(nobody)
    assert client.get(reverse("dashboard")).status_code == 403
