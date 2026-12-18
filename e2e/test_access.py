"""Sign-in, role landing and server-side denial, exercised through the real browser."""

import re
from pathlib import Path

import pytest
from conftest import DESKTOP, NARROW, Lab, View
from helpers import make_user, sign_in, sign_out
from playwright.sync_api import Page, expect

pytestmark = pytest.mark.django_db(transaction=True)


def test_sign_in_opens_the_dashboard_in_every_view(page: Page, demo: Lab, view: View):
    """Sign in with the form, at a desktop and a phone width in both themes: the dashboard opens
    with the lab's name, and a wrong password is refused inline."""
    sign_in(page, "demo_supervisor", "not-the-password")
    expect(page.get_by_role("alert")).to_contain_text("not correct")
    sign_in(page, "demo_supervisor", demo.password, visit=False)
    expect(page).to_have_url(re.compile(r"/$"))
    expect(page.get_by_role("heading", level=1, name="Dashboard")).to_be_visible()
    expect(page.locator(".vr-topbar")).to_contain_text("Example Veterinary Diagnostic Laboratory")
    expect(page.locator("html")).to_have_attribute("data-bs-theme", view.theme)
    assert page.evaluate("document.documentElement.scrollWidth") <= view.viewport["width"]
    assert page.console_errors == []


def test_staff_roles_land_on_workspace_and_denied_actions_are_refused(
    page: Page, sign_in_as, demo: Lab
):
    # Anonymous access to a staff page goes to sign-in and returns after authentication.
    page.goto("/clients/")
    expect(page).to_have_url(re.compile(r"/accounts/login/\?next=/clients/$"))

    # A wrong password is rejected inline and keeps the typed login.
    sign_in(page, "demo_client_services", "not-the-password", visit=False)
    expect(page.get_by_role("alert")).to_contain_text("not correct")
    expect(page.get_by_label(re.compile("^(Username or email|Login)"))).to_have_value(
        "demo_client_services"
    )

    # Client services signs in, returns to the requested page and may add organizations.
    sign_in(page, "demo_client_services", demo.password, visit=False)
    expect(page).to_have_url(re.compile(r"/clients/$"))
    expect(page.get_by_role("heading", level=1, name="Client organizations")).to_be_visible()
    page.goto("/")
    expect(page.get_by_role("heading", level=1, name="Dashboard")).to_be_visible()
    expect(page.get_by_role("link", name="New organization")).to_be_visible()
    assert page.console_errors == []
    sign_out(page)

    # The technologist role reads but has no button to add one, and the server refuses the URL.
    sign_in(page, "demo_technologist", demo.password)
    expect(page.get_by_role("heading", level=1, name="Dashboard")).to_be_visible()
    expect(page.get_by_role("link", name="New organization")).to_have_count(0)
    response = page.goto("/clients/new/")
    assert response.status == 403
    expect(page.get_by_role("heading", level=1)).to_have_text("You do not have access to this page")
    page.go_back()
    sign_out(page)


STAFF_ITEMS = [
    "Dashboard",
    "Client organizations",
    "Animals",
    "Accessions",
    "Specimens",
    "Turnaround",
    "Result entry",
    "Species",
    "Sections",
    "Specimen types",
    "Units",
    "Tests",
    "Panels",
    "Choice lists",
    "Code maps",
    "Reference intervals",
    "Method register",
    "Laboratory profile",
]
ADMIN_ONLY = ["Record retention", "Export outbox", "Scheduled jobs", "Announcements"]


def test_client_lands_in_portal_and_cannot_use_staff_routes(page: Page, sign_in_as):
    sign_in_as("client")
    expect(page).to_have_url(re.compile(r"/portal/$"))
    expect(
        page.get_by_role("heading", level=1, name="Example Companion Animal Hospital")
    ).to_be_visible()
    # The portal lists Requests between Home and Reports. Ruled (26): Reports remains
    # available alongside the report email preferences.
    expect(page.get_by_role("navigation", name="Portal").get_by_role("link")).to_have_text(
        ["Home", "Requests", "Reports", "Preferences"]
    )
    # Staff navigation is absent, and staff URLs are refused by the server.
    expect(page.get_by_role("link", name="Client organizations")).to_have_count(0)
    for path in (
        "/clients/",
        "/clients/new/",
        "/lab/profile/",
        "/lab/announcements/",
        "/submissions/",
        "/lab/export-outbox/",
    ):
        assert page.goto(path).status == 403, path
    assert page.goto("/").url.endswith("/portal/")


def test_portal_account_sees_only_its_own_organization_and_staff_have_no_portal(
    page: Page, sign_in_as, demo: Lab
):
    from clients.models import Client

    sign_in_as("client_farm")
    heading = page.get_by_role("heading", level=1, name="Example Dairy Farm")
    expect(heading).to_be_visible()
    expect(page.get_by_role("main")).not_to_contain_text("Example Companion Animal Hospital")
    expect(page.get_by_role("main")).not_to_contain_text("Example Valley Veterinary Group")
    # Another organization's record is a staff page: the portal account is refused it.
    clinic = Client.objects.get(name="Example Companion Animal Hospital")
    assert page.goto(f"/clients/{clinic.pk}/").status == 403
    page.goto("/portal/")
    sign_out(page)

    # A staff account has no portal.
    sign_in(page, "demo_admin", demo.password)
    assert page.goto("/portal/").status == 403


@pytest.mark.parametrize("viewport", [DESKTOP, NARROW], ids=["desktop", "mobile"])
@pytest.mark.parametrize(
    ("role", "absent"),
    [
        ("admin", ["Accounts & roles"]),  # a deployment-owner (superuser) destination
        ("supervisor", [*ADMIN_ONLY, "Accounts & roles"]),
        ("client_services", [*ADMIN_ONLY, "Accounts & roles"]),
        ("client_services", [*ADMIN_ONLY, "Accounts & roles"]),
        ("technologist", [*ADMIN_ONLY, "Accounts & roles"]),
    ],
)
def test_role_menu_on_desktop_and_mobile(page: Page, sign_in_as, request, viewport, role, absent):
    page.set_viewport_size(viewport)
    sign_in_as(role)
    nav = page.locator("#vr-nav")  # Bootstrap exposes the open mobile rail as a dialog.
    mobile = viewport == NARROW
    if mobile:
        page.get_by_role("button", name="Menu", exact=True).click()
    expect(nav).to_be_visible()
    expect(nav.get_by_role("link", name="Staff authorizations", exact=True)).to_have_count(
        1 if role in ("admin", "supervisor") else 0
    )
    for label in absent:
        expect(nav.get_by_role("link", name=label, exact=True)).to_have_count(0)
    expect(nav.locator(".vr-nav-heading")).to_have_text(
        ["Clients", "Accessioning", "Reference data", "Setup"]
    )
    for label in STAFF_ITEMS + (ADMIN_ONLY if role == "admin" else []):
        expect(nav.get_by_role("link", name=label, exact=True)).to_be_visible()
    destination = "Client organizations"
    link = nav.get_by_role("link", name=destination, exact=True)
    # Keyboard activation works in the responsive menu as well as the desktop rail.
    link.focus()
    expect(link).to_be_focused()
    if output := request.config.getoption("--screenshots-dir"):
        directory = Path(output)
        directory.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=directory / f"menu-{role}-{viewport['width']}.png")
    link.press("Enter")
    expect(page.get_by_role("heading", level=1, name=destination, exact=True)).to_be_visible()
    if mobile:
        page.get_by_role("button", name="Menu", exact=True).click()
    expect(nav.get_by_role("link", name=destination, exact=True)).to_have_attribute(
        "aria-current", "page"
    )
    if mobile:
        expect(nav).to_have_class(re.compile(r"\bshow\b"))
        nav.press("Escape")
        expect(nav).to_be_hidden()
    page.locator(".vr-topbar [data-vr-documentation-toggle]").click()
    panel = page.locator("#vr-documentation")
    expect(panel).to_be_visible()
    # The reference sits under the page's tasks, collapsed; its filter opens the matching section.
    panel.get_by_role("searchbox", name="Find a field or action").fill("Account code")
    expect(panel.get_by_role("term").filter(has_text="Account code").first).to_be_visible()
    assert page.console_errors == []


@pytest.mark.parametrize(
    ("role", "writes"),
    [
        ("admin", True),
        ("supervisor", True),
        ("client_services", True),
        ("technologist", True),
        ("pathologist", False),
        ("billing", False),
    ],
)
def test_animal_pages_are_read_by_every_staff_role_and_changed_by_the_keepers(
    page: Page, sign_in_as, role, writes
):
    from animals.models import Animal

    animal = Animal.objects.filter(identifiers__isnull=False).first()
    identifier = animal.identifiers.first()
    sign_in_as(role)
    for path in ("/animals/", f"/animals/{animal.pk}/"):
        assert page.goto(path).status == 200, f"{role} {path}"
    for path in (
        "/animals/new/",
        f"/animals/{animal.pk}/edit/",
        f"/animals/{animal.pk}/identifiers/new/",
        f"/animals/{animal.pk}/identifiers/{identifier.pk}/",
    ):
        assert page.goto(path).status == (200 if writes else 403), f"{role} {path}"


def test_a_portal_account_is_refused_the_animal_pages(page: Page, sign_in_as):
    from animals.models import Animal

    animal = Animal.objects.first()
    sign_in_as("client")
    for path in ("/animals/", "/animals/new/", f"/animals/{animal.pk}/"):
        assert page.goto(path).status == 403, path


@pytest.mark.parametrize(
    ("role", "writes"),
    [
        ("admin", True),
        ("supervisor", True),
        ("client_services", True),
        ("technologist", False),
        ("pathologist", False),
        ("billing", False),
    ],
)
def test_accession_pages_are_read_by_every_staff_role_and_changed_by_the_receivers(
    page: Page, sign_in_as, role, writes
):
    from accessions.models import Accession

    accession = Accession.objects.filter(status="received").first()
    sign_in_as(role)
    for path in ("/accessions/", "/accessions/specimens/", f"/accessions/{accession.pk}/"):
        assert page.goto(path).status == 200, f"{role} {path}"
    for path in (
        "/accessions/new/",
        f"/accessions/{accession.pk}/correct/",
        f"/accessions/{accession.pk}/cancel/",
    ):
        assert page.goto(path).status == (200 if writes else 403), f"{role} {path}"
    numbering = page.goto("/accessions/numbering/").status
    assert numbering == (200 if role == "admin" else 403), f"{role} numbering"


def test_a_portal_account_is_refused_the_accession_pages(page: Page, sign_in_as):
    from accessions.models import Accession

    accession = Accession.objects.filter(status="received").first()
    sign_in_as("client")
    for path in (
        "/accessions/",
        "/accessions/specimens/",
        "/accessions/new/",
        "/accessions/numbering/",
        f"/accessions/{accession.pk}/",
        f"/accessions/{accession.pk}/correct/",
        f"/accessions/{accession.pk}/cancel/",
    ):
        assert page.goto(path).status == 403, path


@pytest.mark.parametrize(
    ("role", "records", "corrects", "keeps"),
    [
        ("admin", True, True, True),
        ("supervisor", True, True, True),
        ("client_services", True, True, False),
        ("technologist", True, False, False),
        ("pathologist", False, False, False),
        ("billing", False, False, False),
    ],
)
def test_specimen_pages_are_read_by_every_staff_role_and_changed_by_the_roles_that_may(
    page: Page, sign_in_as, role, records, corrects, keeps
):
    from accessions.models import Accession
    from accessions.specimen_models import Decision, RejectionReason, Specimen

    accession = Accession.objects.filter(status="received", specimens__isnull=False).first()
    specimen = Specimen.objects.filter(accession=accession, parent__isnull=True).first()
    derived = Specimen.objects.filter(parent__isnull=False).first()
    pending = Specimen.objects.get(decision=Decision.PENDING)
    reason = RejectionReason.objects.first()
    sign_in_as(role)
    for path in (
        f"/accessions/specimens/{specimen.pk}/",
        f"/accessions/specimens/{derived.pk}/",
        "/accessions/rejection-reasons/",
        f"/accessions/rejection-reasons/{reason.pk}/",
    ):
        assert page.goto(path).status == 200, f"{role} {path}"
    for path, allowed in (
        (f"/accessions/{accession.pk}/specimens/new/", records),
        (f"/accessions/specimens/{pending.pk}/decide/", records),
        (f"/accessions/specimens/{specimen.pk}/correct/", corrects),
        (f"/accessions/specimens/{derived.parent_id}/derive/", records),
        (f"/accessions/specimens/{derived.pk}/correct-derived/", corrects),
        ("/accessions/rejection-reasons/new/", keeps),
        (f"/accessions/rejection-reasons/{reason.pk}/edit/", keeps),
    ):
        status = page.goto(path).status
        assert status == (200 if allowed else 403), f"{role} {path}"


@pytest.mark.parametrize(
    ("role", "prints", "sets_size"),
    [
        ("admin", True, True),
        ("supervisor", True, True),
        ("client_services", True, False),
        ("technologist", True, False),
        ("pathologist", False, False),
        ("billing", False, False),
    ],
)
def test_label_pages_are_reached_by_the_roles_that_may_print_scan_and_set_the_size(
    page: Page, sign_in_as, role, prints, sets_size
):
    from accessions.models import Accession

    accession = Accession.objects.filter(status="received", specimens__isnull=False).first()
    sign_in_as(role)
    for path, allowed in (
        (f"/labels/accessions/{accession.pk}/", prints),
        ("/labels/scan/", True),  # every staff role scans
        ("/labels/size/", sets_size),
    ):
        status = page.goto(path).status
        assert status == (200 if allowed else 403), f"{role} {path}"


def test_a_portal_account_is_refused_the_label_pages(page: Page, sign_in_as):
    from accessions.models import Accession

    accession = Accession.objects.filter(status="received", specimens__isnull=False).first()
    sign_in_as("client")
    for path in (
        f"/labels/accessions/{accession.pk}/",
        "/labels/scan/",
        "/labels/scan/?code=anything",
        "/labels/size/",
    ):
        assert page.goto(path).status == 403, path


def test_a_cancelled_accession_takes_no_specimen_and_its_specimens_do_not_change(
    page: Page, sign_in_as
):
    from accessions.services import cancel_accession
    from accessions.specimen_models import Specimen
    from accounts.models import User

    derived = (
        Specimen.objects.select_related("accession", "parent").filter(parent__isnull=False).first()
    )
    accession = derived.accession
    cancel_accession(
        actor=User.objects.get(username="demo_admin"),
        accession_id=accession.pk,
        expected_revision=accession.revision,
        reason="Synthetic cancellation for the specimen sweep",
    )
    specimen = derived.parent
    sign_in_as("supervisor")
    record = re.compile(rf"/accessions/{accession.pk}/#specimens-heading$")
    page.goto(f"/accessions/{accession.pk}/specimens/new/")
    expect(page).to_have_url(record)
    expect(
        page.get_by_role("alert").get_by_text(
            "This accession is cancelled. It takes no new specimen"
        )
    ).to_be_visible()
    expect(page.get_by_role("link", name="Add specimen")).to_have_count(0)
    page.goto(f"/accessions/specimens/{specimen.pk}/")
    for action in ("Correct specimen", "Record decision", "Add derived specimen"):
        expect(page.get_by_role("link", name=action, exact=True)).to_have_count(0)
    for path in ("correct", "decide", "derive"):
        page.goto(f"/accessions/specimens/{specimen.pk}/{path}/")
        expect(page).to_have_url(re.compile(rf"/accessions/specimens/{specimen.pk}/$"))
        expect(
            page.get_by_role("alert").get_by_text(
                "This accession is cancelled. It takes no new specimen"
            )
        ).to_be_visible()

    page.goto(f"/accessions/specimens/{derived.pk}/correct-derived/")
    expect(page).to_have_url(re.compile(rf"/accessions/specimens/{derived.pk}/$"))
    for action in ("Correct derived specimen", "Add derived specimen", "Order tests"):
        expect(page.get_by_role("link", name=action, exact=True)).to_have_count(0)


def test_a_portal_account_is_refused_the_specimen_pages(page: Page, sign_in_as):
    from accessions.models import Accession
    from accessions.specimen_models import RejectionReason, Specimen

    accession = Accession.objects.filter(status="received", specimens__isnull=False).first()
    specimen = Specimen.objects.filter(accession=accession, parent__isnull=True).first()
    derived = Specimen.objects.filter(parent__isnull=False).first()
    reason = RejectionReason.objects.first()
    sign_in_as("client")
    for path in (
        f"/accessions/{accession.pk}/specimens/new/",
        f"/accessions/specimens/{specimen.pk}/",
        f"/accessions/specimens/{specimen.pk}/decide/",
        f"/accessions/specimens/{specimen.pk}/correct/",
        f"/accessions/specimens/{derived.pk}/",
        f"/accessions/specimens/{derived.parent_id}/derive/",
        f"/accessions/specimens/{derived.pk}/correct-derived/",
        "/accessions/rejection-reasons/",
        "/accessions/rejection-reasons/new/",
        f"/accessions/rejection-reasons/{reason.pk}/",
        f"/accessions/rejection-reasons/{reason.pk}/edit/",
    ):
        assert page.goto(path).status == 403, path


@pytest.mark.parametrize(
    ("role", "orders", "cancels"),
    [
        ("admin", True, True),
        ("supervisor", True, True),
        ("client_services", True, True),
        ("technologist", True, False),
        ("pathologist", False, False),
        ("billing", False, False),
    ],
)
def test_order_pages_are_read_by_every_staff_role_and_changed_by_the_roles_that_may(
    page: Page, sign_in_as, role, orders, cancels
):
    from accessions.order_models import OrderedTest
    from catalog.models import Section

    order = OrderedTest.objects.filter(status="ordered").order_by("pk").first()
    section = Section.objects.get(code="CLINPATH")
    sign_in_as(role)
    for path in (
        f"/accessions/orders/{order.pk}/",
        "/accessions/worklists/",
        f"/accessions/worklists/{section.pk}/",
    ):
        assert page.goto(path).status == 200, f"{role} {path}"
    for path, allowed in (
        (f"/accessions/specimens/{order.specimen_id}/orders/new/", orders),
        (f"/accessions/specimens/{order.specimen_id}/orders/panel/", orders),
        (f"/accessions/orders/{order.pk}/cancel/", cancels),
    ):
        status = page.goto(path).status
        assert status == (200 if allowed else 403), f"{role} {path}"


def test_a_cancelled_accession_takes_no_order_and_its_orders_do_not_change(page: Page, sign_in_as):
    from accessions.order_models import OrderedTest
    from accessions.services import cancel_accession
    from accounts.models import User

    order = OrderedTest.objects.filter(status="ordered").order_by("pk").first()
    accession = order.accession
    cancel_accession(
        actor=User.objects.get(username="demo_admin"),
        accession_id=accession.pk,
        expected_revision=accession.revision,
        reason="Synthetic cancellation for the order sweep",
    )
    sign_in_as("supervisor")
    notice = "This accession is cancelled. It takes no new order"
    page.goto(f"/accessions/specimens/{order.specimen_id}/orders/new/")
    expect(page).to_have_url(re.compile(rf"/accessions/specimens/{order.specimen_id}/$"))
    expect(page.get_by_role("alert").get_by_text(notice)).to_be_visible()
    expect(page.get_by_role("link", name="Order tests", exact=True)).to_have_count(0)
    page.goto(f"/accessions/specimens/{order.specimen_id}/orders/panel/")
    expect(page).to_have_url(re.compile(rf"/accessions/specimens/{order.specimen_id}/$"))
    expect(page.get_by_role("alert").get_by_text(notice)).to_be_visible()
    expect(page.get_by_role("link", name="Order a panel", exact=True)).to_have_count(0)
    page.goto(f"/accessions/orders/{order.pk}/cancel/")
    expect(page).to_have_url(re.compile(rf"/accessions/orders/{order.pk}/$"))
    expect(page.get_by_role("alert").get_by_text(notice)).to_be_visible()
    expect(page.get_by_role("link", name="Cancel order", exact=True)).to_have_count(0)
    assert OrderedTest.objects.get(pk=order.pk).status == "ordered"


def test_a_portal_account_is_refused_the_order_pages(page: Page, sign_in_as):
    from accessions.order_models import OrderedTest
    from catalog.models import Section

    order = OrderedTest.objects.order_by("pk").first()
    section = Section.objects.get(code="CLINPATH")
    sign_in_as("client")
    for path in (
        f"/accessions/specimens/{order.specimen_id}/orders/new/",
        f"/accessions/specimens/{order.specimen_id}/orders/panel/",
        f"/accessions/orders/{order.pk}/",
        f"/accessions/orders/{order.pk}/cancel/",
        "/accessions/worklists/",
        f"/accessions/worklists/{section.pk}/",
    ):
        assert page.goto(path).status == 403, path


@pytest.mark.parametrize(
    ("role", "keeps"),
    [
        ("admin", True),
        ("supervisor", True),
        ("client_services", False),
        ("technologist", False),
        ("pathologist", False),
        ("billing", False),
    ],
)
def test_panel_pages_are_read_by_every_staff_role_and_changed_by_the_keepers(
    page: Page, sign_in_as, role, keeps
):
    from catalog.models import Panel

    panel = Panel.objects.get(code="LIVER")
    sign_in_as(role)
    for path in ("/panels/", f"/panels/{panel.pk}/", f"/panels/{panel.pk}/revisions/1/"):
        assert page.goto(path).status == 200, f"{role} {path}"
    assert page.goto(f"/panels/{panel.pk}/revisions/99/").status == 404
    for path in ("/panels/new/", f"/panels/{panel.pk}/edit/"):
        assert page.goto(path).status == (200 if keeps else 403), f"{role} {path}"
    page.goto(f"/panels/{panel.pk}/")
    expect(page.get_by_role("link", name="Edit panel")).to_have_count(1 if keeps else 0)


def test_a_portal_account_is_refused_the_panel_pages(page: Page, sign_in_as):
    from catalog.models import Panel

    panel = Panel.objects.get(code="LIVER")
    sign_in_as("client")
    for path in (
        "/panels/",
        "/panels/new/",
        f"/panels/{panel.pk}/",
        f"/panels/{panel.pk}/edit/",
        f"/panels/{panel.pk}/revisions/1/",
    ):
        assert page.goto(path).status == 403, path


def test_anonymous_visitors_are_sent_to_sign_in_from_the_panel_pages(page: Page, demo: Lab):
    from catalog.models import Panel

    panel = Panel.objects.get(code="LIVER")
    for path in ("/panels/", "/panels/new/", f"/panels/{panel.pk}/"):
        page.goto(path)
        expect(page).to_have_url(re.compile(rf"/accounts/login/\?next={re.escape(path)}$"))


def external_pages():
    """The pages of identifiers of other systems, by what each needs: (path, who changes it) with
    who one of "accession", "animal" or "systems", or None for a page every staff role reads."""
    from accessions.models import Accession
    from accessions.specimen_models import Specimen
    from animals.models import Animal
    from external_ids.models import ExternalIdentifier, ExternalSystem

    accession = Accession.objects.get(client_reference="CAH-8830")
    animal = Animal.objects.get(client__account_number="EXCAH", name="Biscuit")
    specimen = Specimen.objects.get(external_identifiers__value="RL-778120")
    on_accession = ExternalIdentifier.objects.get(value="V-20944")
    on_animal = ExternalIdentifier.objects.get(value="P-4471")
    on_specimen = ExternalIdentifier.objects.get(value="RL-778120", ended_at__isnull=True)
    system = ExternalSystem.objects.get(code="CAH-VISIT")
    reads = [
        "/external-identifiers/",
        "/external-identifiers/?q=v-20944",
        "/external-identifiers/systems/",
        f"/external-identifiers/systems/{system.pk}/",
        *(f"/external-identifiers/{row.pk}/" for row in (on_accession, on_animal, on_specimen)),
    ]
    changes = [
        (f"/external-identifiers/add/accession/{accession.pk}/", "accession"),
        (f"/external-identifiers/add/specimen/{specimen.pk}/", "accession"),
        (f"/external-identifiers/add/animal/{animal.pk}/", "animal"),
        (f"/external-identifiers/{on_accession.pk}/correct/", "accession"),
        (f"/external-identifiers/{on_accession.pk}/end/", "accession"),
        (f"/external-identifiers/{on_specimen.pk}/correct/", "accession"),
        (f"/external-identifiers/{on_specimen.pk}/end/", "accession"),
        (f"/external-identifiers/{on_animal.pk}/correct/", "animal"),
        (f"/external-identifiers/{on_animal.pk}/end/", "animal"),
        ("/external-identifiers/systems/new/", "systems"),
        (f"/external-identifiers/systems/{system.pk}/edit/", "systems"),
    ]
    return reads, changes


@pytest.mark.parametrize(
    ("role", "keeps"),
    [
        ("admin", {"accession", "animal", "systems"}),
        ("supervisor", {"accession", "animal", "systems"}),
        ("client_services", {"accession", "animal"}),
        ("technologist", {"animal"}),
        ("pathologist", set()),
        ("billing", set()),
    ],
)
def test_external_identifier_pages_are_read_by_every_staff_role_and_changed_by_the_keepers(
    page: Page, sign_in_as, role, keeps
):
    reads, changes = external_pages()
    sign_in_as(role)
    for path in reads:
        assert page.goto(path).status == 200, f"{role} {path}"
    for path, who in changes:
        status = page.goto(path).status
        assert status == (200 if who in keeps else 403), f"{role} {path}"


def test_staff_with_no_role_and_a_portal_account_are_refused_every_external_identifier_page(
    page: Page, sign_in_as, demo: Lab
):
    reads, changes = external_pages()
    paths = [*reads, *(path for path, _who in changes)]
    make_user("e2e_no_role", demo.password)  # signs in, holds no laboratory role
    sign_in(page, "e2e_no_role", demo.password)
    for path in paths:
        assert page.goto(path).status == 403, f"no role {path}"
    page.context.clear_cookies()
    sign_in_as("client")
    for path in paths:
        assert page.goto(path).status == 403, f"portal {path}"
    page.context.clear_cookies()
    sign_in_as("client_farm")
    for path in paths[:3]:
        assert page.goto(path).status == 403, f"portal farm {path}"


def test_anonymous_visitors_are_sent_to_sign_in_from_every_external_identifier_page(
    page: Page, demo
):
    reads, changes = external_pages()
    for path in [*reads, *(path for path, _who in changes)]:
        page.goto(path)
        expect(page).to_have_url(re.compile(r"/accounts/login/\?next=/external-identifiers/"))
        expect(page.get_by_role("heading", level=1, name="Sign in")).to_be_visible()


def test_a_cancelled_accession_takes_no_new_or_corrected_identifier_but_one_can_end(
    page: Page, sign_in_as
):
    from accessions.models import Accession
    from accessions.services import cancel_accession
    from accessions.specimen_models import Specimen
    from accounts.models import User
    from external_ids.models import ExternalIdentifier

    accession = Accession.objects.get(client_reference="SURV-26-031")
    specimen = Specimen.objects.get(accession=accession, external_identifiers__isnull=False)
    held = ExternalIdentifier.objects.get(accession=accession, value="AH-26-0317")
    on_specimen = ExternalIdentifier.objects.get(specimen=specimen, ended_at__isnull=True)
    cancel_accession(
        actor=User.objects.get(username="demo_admin"),
        accession_id=accession.pk,
        expected_revision=accession.revision,
        reason="Synthetic cancellation for the identifier sweep",
    )
    refusal = "This accession is cancelled. It and its specimens take no new or corrected"
    sign_in_as("client_services")
    # Adding, on the accession or one of its specimens, goes back to the record with the reason.
    for add, record in (
        (f"/external-identifiers/add/accession/{accession.pk}/", f"/accessions/{accession.pk}/"),
        (
            f"/external-identifiers/add/specimen/{specimen.pk}/",
            f"/accessions/specimens/{specimen.pk}/",
        ),
    ):
        page.goto(add)
        expect(page).to_have_url(re.compile(rf"{re.escape(record)}$"))
        expect(page.get_by_role("alert").get_by_text(refusal)).to_be_visible()
        panel = page.get_by_role("region", name="External identifiers", exact=True)
        expect(panel.get_by_role("link", name="Add external identifier", exact=True)).to_have_count(
            0
        )
        expect(panel).to_contain_text("identifiers of other systems can be ended")
    # Correcting goes back to the identifier; its page offers End and no Correct.
    for identifier in (held, on_specimen):
        page.goto(f"/external-identifiers/{identifier.pk}/correct/")
        expect(page).to_have_url(re.compile(rf"/external-identifiers/{identifier.pk}/$"))
        expect(page.get_by_role("alert").get_by_text(refusal)).to_be_visible()
        expect(
            page.get_by_role("link", name="Correct external identifier", exact=True)
        ).to_have_count(0)
        expect(page.get_by_role("link", name="End external identifier", exact=True)).to_have_count(
            1
        )
        assert page.goto(f"/external-identifiers/{identifier.pk}/end/").status == 200


@pytest.mark.parametrize(
    ("role", "can_edit"),
    [
        ("admin", True),
        ("supervisor", True),
        ("technologist", False),
        ("pathologist", False),
        ("client_services", False),
        ("billing", False),
        ("client", False),
        ("client_farm", False),
    ],
)
def test_turnaround_routes_enforce_the_read_and_write_roles(page: Page, sign_in_as, role, can_edit):
    from catalog.models import Test
    from turnaround.models import Holiday

    test = Test.objects.get(code="CBC")
    holiday = Holiday.objects.first()
    sign_in_as(role)
    staff = role not in {"client", "client_farm"}
    for path in ("/turnaround/", "/turnaround/monthly/"):
        assert page.goto(path).status == (200 if staff else 403), (role, path)
    for path in (
        "/turnaround/settings/",
        "/turnaround/settings/weekdays/",
        "/turnaround/settings/holidays/new/",
        f"/turnaround/settings/holidays/{holiday.pk}/",
        f"/turnaround/settings/targets/{test.pk}/",
    ):
        assert page.goto(path).status == (200 if can_edit else 403), (role, path)


@pytest.mark.parametrize(
    ("role", "enters"),
    [
        ("admin", True),
        ("supervisor", True),
        ("technologist", True),
        ("pathologist", True),
        ("client_services", False),
        ("billing", False),
    ],
)
def test_results_pages_are_read_by_every_staff_role_and_entered_by_the_roles_that_may(
    page: Page, sign_in_as, role, enters
):
    from accessions.order_models import OrderedTest
    from catalog.models import Section

    # The survey has one open local order. Both earlier herd orders await referral reports.
    order = OrderedTest.objects.get(
        accession__client_reference="SURV-26-031", status="ordered", referral_history__isnull=True
    )
    section = Section.objects.get(code="CLINPATH")
    sign_in_as(role)
    for path in (
        "/results/worklists/",
        f"/results/worklists/{section.pk}/",
        f"/results/orders/{order.pk}/",
    ):
        assert page.goto(path).status == 200, f"{role} {path}"
    for path in (
        f"/results/orders/{order.pk}/enter/",
        f"/results/orders/{order.pk}/comment/",
        f"/results/orders/{order.pk}/complete/",
    ):
        status = page.goto(path).status
        assert status == (200 if enters else 403), f"{role} {path}"
        if enters:
            expect(page).to_have_url(re.compile(rf"{re.escape(path)}$"))
    page.goto(f"/results/orders/{order.pk}/")
    button = page.get_by_role("link", name="Enter results", exact=True)
    expect(button).to_have_count(1 if enters else 0)
    # The comment's own page: one link, named as nothing else on the order's page.
    comment = page.get_by_role("link", name=re.compile(r"^(Write a comment|Change the comment)$"))
    expect(comment).to_have_count(1 if enters else 0)


def test_an_entrant_waits_for_the_referral_report_before_entry(page: Page, sign_in_as):
    from accessions.order_models import OrderedTest
    from referrals.selectors import current
    from referrals.services import WAITING

    # The two referrals include one shipped order and one still awaiting shipment.
    orders = OrderedTest.objects.filter(
        accession__client_reference="AMB-2207", status="ordered", referral_history__isnull=False
    ).distinct()
    assert len(orders) == 2
    pending = current().filter(order__in=orders, received_on__isnull=True)
    assert {row.shipped_on is not None for row in pending} == {False, True}
    sign_in_as("technologist")
    for order in orders:
        detail = f"/results/orders/{order.pk}/"
        assert page.goto(detail).status == 200
        expect(page.get_by_role("main")).to_contain_text(WAITING)
        for label in ("Enter results", "Write a comment", "Change the comment", "Mark complete"):
            expect(page.get_by_role("link", name=label, exact=True)).to_have_count(0)
        for action in ("enter", "comment", "complete"):
            page.goto(f"{detail}{action}/")
            expect(page).to_have_url(re.compile(rf"{detail}$"))
            expect(page.get_by_role("main")).to_contain_text(WAITING)


@pytest.mark.parametrize(
    ("role", "reviews"),
    [
        ("admin", False),
        ("supervisor", True),
        ("technologist", False),
        ("pathologist", True),
        ("client_services", False),
        ("billing", False),
    ],
)
def test_the_review_pages_open_for_the_holders_of_the_review_capability_only(
    page: Page, sign_in_as, role, reviews
):
    from accessions.order_models import OrderedTest

    order = OrderedTest.objects.filter(status="complete", test__code="HW-AG").get()
    sign_in_as(role)
    for path in ("/results/review/", f"/results/orders/{order.pk}/review/"):
        assert page.goto(path).status == (200 if reviews else 403), f"{role} {path}"
    assert page.goto("/results/returned/").status == 200, role
    nav = page.locator("#vr-nav").get_by_role("link", name="Review results", exact=True)
    expect(nav).to_have_count(1 if reviews else 0)


def test_a_staff_account_without_a_role_is_refused_the_results_pages(page: Page, demo: Lab):
    from accessions.order_models import OrderedTest
    from catalog.models import Section

    order = OrderedTest.objects.order_by("pk").first()
    section = Section.objects.get(code="CLINPATH")
    make_user("e2e_no_role", demo.password)
    sign_in(page, "e2e_no_role", demo.password)
    for path in (
        "/results/worklists/",
        f"/results/worklists/{section.pk}/",
        f"/results/orders/{order.pk}/",
        f"/results/orders/{order.pk}/enter/",
        f"/results/orders/{order.pk}/comment/",
        f"/results/orders/{order.pk}/complete/",
        f"/results/orders/{order.pk}/review/",
        "/results/review/",
    ):
        assert page.goto(path).status in (403, 404), path
    assert page.goto("/results/returned/").status in (403, 404)


def test_a_portal_account_is_refused_the_results_pages(page: Page, sign_in_as):
    from accessions.order_models import OrderedTest
    from catalog.models import Section

    order = OrderedTest.objects.order_by("pk").first()
    section = Section.objects.get(code="CLINPATH")
    sign_in_as("client")
    for path in (
        "/results/worklists/",
        f"/results/worklists/{section.pk}/",
        f"/results/orders/{order.pk}/",
        f"/results/orders/{order.pk}/enter/",
        f"/results/orders/{order.pk}/comment/",
        f"/results/orders/{order.pk}/complete/",
        f"/results/orders/{order.pk}/review/",
        "/results/review/",
        "/results/returned/",
    ):
        assert page.goto(path).status == 403, path


def test_anonymous_visitors_are_sent_to_sign_in_from_the_results_pages(page: Page, demo: Lab):
    from accessions.order_models import OrderedTest
    from catalog.models import Section

    order = OrderedTest.objects.order_by("pk").first()
    section = Section.objects.get(code="CLINPATH")
    for path in (
        "/results/worklists/",
        f"/results/worklists/{section.pk}/",
        f"/results/orders/{order.pk}/",
        f"/results/orders/{order.pk}/enter/",
        f"/results/orders/{order.pk}/comment/",
        f"/results/orders/{order.pk}/complete/",
        f"/results/orders/{order.pk}/review/",
        "/results/review/",
        "/results/returned/",
    ):
        page.goto(path)
        expect(page).to_have_url(
            re.compile(rf"/accounts/login/\?next={re.escape(path)}$"), timeout=10_000
        )


def report_addresses():
    """The reports pages: the release page of the accession the demonstration leaves reviewed and
    unreleased, and the version page and PDF of the recheck's current version."""
    from accessions.models import Accession
    from reports.models import ReportVersion

    unreleased = Accession.objects.get(client_reference="CAH-8821")
    version = ReportVersion.objects.filter(accession__client_reference="CAH-8904").latest("number")
    release = f"/reports/accessions/{unreleased.pk}/release/"
    read = (f"/reports/versions/{version.pk}/", f"/reports/versions/{version.pk}/pdf/")
    return unreleased, release, read


@pytest.mark.parametrize(
    ("role", "reads", "releases"),
    [
        ("admin", True, False),
        ("supervisor", True, True),
        ("technologist", True, False),
        ("pathologist", True, True),
        ("client_services", True, False),
        ("billing", True, False),
        ("client", False, False),
        ("client_farm", False, False),
    ],
)
def test_report_pages_are_read_by_every_staff_role_and_released_by_the_capability_holders(
    page: Page, sign_in_as, role, reads, releases
):
    unreleased, release, read = report_addresses()
    sign_in_as(role)
    for path in read:
        # The PDF is fetched with the page's cookies: a browser would turn it into a download.
        status = page.request.get(path).status
        assert status == (200 if reads else 403), f"{role} {path}"
    assert page.goto(read[0]).status == (200 if reads else 403), f"{role} {read[0]}"
    assert page.goto(release).status == (200 if releases else 403), f"{role} {release}"
    if not reads:
        return
    # The release link of the accession's Reports panel follows the same rule as the page.
    page.goto(f"/accessions/{unreleased.pk}/")
    panel = page.get_by_role("region", name=re.compile("^Reports"))
    expect(panel).to_be_visible()
    link = panel.get_by_role("link", name=f"Release report for {unreleased.number}")
    expect(link).to_have_count(1 if releases else 0)


def test_a_staff_account_without_a_role_is_refused_the_reports_pages(page: Page, demo: Lab):
    unreleased, release, read = report_addresses()
    make_user("e2e_no_role", demo.password)
    sign_in(page, "e2e_no_role", demo.password)
    for path in (release, *read):
        assert page.goto(path).status in (403, 404), path
    assert page.request.get(read[1]).status in (403, 404)


def test_anonymous_visitors_are_sent_to_sign_in_from_the_reports_pages(page: Page, demo: Lab):
    _unreleased, release, read = report_addresses()
    for path in (release, *read):
        page.goto(path)
        expect(page).to_have_url(
            re.compile(rf"/accounts/login/\?next={re.escape(path)}$"), timeout=10_000
        )


def portal_report_addresses():
    """The client portal's reports pages: the list, and the recheck's accession page and current
    version's PDF (an accession and a version of the hospital's organization)."""
    from accessions.models import Accession
    from reports.models import ReportVersion

    recheck = Accession.objects.get(client_reference="CAH-8904")
    version = ReportVersion.objects.filter(accession=recheck).latest("number")
    return (
        "/portal/accessions/",
        f"/portal/accessions/{recheck.pk}/",
        f"/portal/reports/{version.pk}/pdf/",
    )


@pytest.mark.parametrize(
    "role", ["admin", "supervisor", "technologist", "pathologist", "client_services", "billing"]
)
def test_the_portal_reports_pages_are_refused_to_every_staff_role(page: Page, sign_in_as, role):
    listing, accession, pdf = portal_report_addresses()
    sign_in_as(role)
    assert page.goto(listing).status == 403, f"{role} {listing}"
    assert page.goto(accession).status == 403, f"{role} {accession}"
    assert page.request.get(pdf).status == 403, f"{role} {pdf}"


def test_a_staff_account_without_a_role_is_refused_the_portal_reports_pages(page: Page, demo: Lab):
    listing, accession, pdf = portal_report_addresses()
    make_user("e2e_no_role", demo.password)
    sign_in(page, "e2e_no_role", demo.password)
    assert page.goto(listing).status == 403
    assert page.goto(accession).status == 403
    assert page.request.get(pdf).status == 403


def test_a_portal_account_reads_its_own_reports_and_finds_another_organization_s_missing(
    page: Page, sign_in_as
):
    listing, accession, pdf = portal_report_addresses()
    sign_in_as("client")
    assert page.goto(listing).status == 200
    assert page.goto(accession).status == 200
    response = page.request.get(pdf)
    assert response.status == 200
    assert response.headers["content-type"] == "application/pdf"
    assert response.headers["content-disposition"].startswith("attachment;")
    assert response.body().startswith(b"%PDF-")
    assert page.request.head(pdf).status == 405
    page.context.clear_cookies()

    # The farm's account has its own list; the hospital's accession and report are missing for it.
    sign_in_as("client_farm")
    assert page.goto(listing).status == 200
    assert page.goto(accession).status == 404
    assert page.request.get(pdf).status == 404


def test_anonymous_visitors_are_sent_to_sign_in_from_the_portal_reports_pages(
    page: Page, demo: Lab
):
    for path in portal_report_addresses():
        page.goto(path)
        expect(page).to_have_url(
            re.compile(rf"/accounts/login/\?next={re.escape(path)}$"), timeout=10_000
        )
