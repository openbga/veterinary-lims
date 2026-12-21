"""Shared form dialogs keep page context, input, keyboard access and real POST semantics."""

import io
import re
from datetime import timedelta

import pytest
from conftest import NARROW
from django.urls import reverse
from helpers import field, sign_out
from PIL import Image
from playwright.sync_api import Locator, Page, expect

from core.form_surfaces import FORM_SURFACES

pytestmark = pytest.mark.django_db(transaction=True)


def open_client_form(page: Page, sign_in_as) -> tuple[Locator, Locator, str]:
    sign_in_as("client_services")
    page.goto(reverse("clients:client-list"))
    origin = page.url
    trigger = page.get_by_role("link", name="New organization", exact=True).first
    trigger.click()
    dialog = page.locator("#vr-form-dialog")
    expect(dialog).to_be_visible()
    expect(dialog.locator("#vr-form-title")).to_have_text("New client organization")
    expect(field(dialog, "Organization name")).to_be_focused()
    return dialog, trigger, origin


def no_document_overflow(page: Page):
    assert page.evaluate(
        "document.documentElement.scrollWidth <= document.documentElement.clientWidth + 1"
    ), "The dialog must not introduce horizontal document scrolling."


def test_first_edit_waits_for_slow_form_initialization_without_losing_input(page: Page, sign_in_as):
    """A delayed fragment must finish initializing before its first field accepts typing."""
    from clients.models import Client

    sign_in_as("client_services")
    page.goto(reverse("clients:client-list"))
    page.evaluate("htmx.config.defaultSettleDelay = 1000")
    page.get_by_role("link", name="New organization", exact=True).first.click()
    dialog = page.locator("#vr-form-dialog")
    code = field(dialog, "Account code")
    expect(code).to_be_disabled()
    # Start with a field other than the autofocus target. Late focus must not steal typing.
    code.fill("SLOW-1")
    expect(code).to_have_value("SLOW-1")
    expect(code).to_be_focused()
    field(dialog, "Organization name").fill("E2E slow dialog initialization")
    dialog.get_by_role("button", name="Create organization", exact=True).click()
    expect(dialog).to_be_hidden()
    assert Client.objects.get(name="E2E slow dialog initialization").account_number == "SLOW-1"


def test_link_preserves_context_and_desktop_dialog_maximizes_restores_and_returns_focus(
    page: Page, sign_in_as
):
    dialog, trigger, origin = open_client_form(page, sign_in_as)
    expect(page).to_have_url(origin)
    frame = dialog.locator(".modal-content")
    normal = frame.bounding_box()
    viewport = page.viewport_size
    assert normal and viewport
    assert normal["x"] >= 23 and normal["y"] >= 23, normal
    assert normal["width"] <= viewport["width"] - 47, normal
    assert normal["height"] <= viewport["height"] - 47, normal
    no_document_overflow(page)

    maximize = dialog.locator("[data-vr-form-maximize]")
    maximize.click()
    expect(dialog.locator(".modal-dialog")).to_have_class(
        re.compile(r"(?:^|\s)modal-fullscreen(?:\s|$)")
    )
    full = frame.bounding_box()
    assert full
    assert full["x"] == pytest.approx(0, abs=1)
    assert full["y"] == pytest.approx(0, abs=1)
    assert full["width"] == pytest.approx(viewport["width"], abs=1)
    assert full["height"] == pytest.approx(viewport["height"], abs=1)
    maximize.click()
    expect(dialog.locator(".modal-dialog")).not_to_have_class(
        re.compile(r"(?:^|\s)modal-fullscreen(?:\s|$)")
    )
    restored = frame.bounding_box()
    assert restored
    assert restored["width"] == pytest.approx(normal["width"], abs=1)
    assert restored["x"] == pytest.approx(normal["x"], abs=1)

    page.keyboard.press("Escape")
    expect(dialog).to_be_hidden()
    expect(page).to_have_url(origin)
    expect(trigger).to_be_focused()
    assert page.console_errors == []


def test_narrow_form_is_fullscreen_and_keeps_fields_and_actions_inside_viewport(
    page: Page, sign_in_as
):
    page.set_viewport_size(NARROW)
    dialog, _trigger, origin = open_client_form(page, sign_in_as)
    frame = dialog.locator(".modal-content").bounding_box()
    assert frame
    assert frame["x"] == pytest.approx(0, abs=1)
    assert frame["y"] == pytest.approx(0, abs=1)
    assert frame["width"] == pytest.approx(NARROW["width"], abs=1)
    assert frame["height"] == pytest.approx(NARROW["height"], abs=1)
    no_document_overflow(page)
    field(dialog, "Internal notes").fill("Synthetic narrow-screen notes")
    save = dialog.get_by_role("button", name="Create organization", exact=True)
    save.scroll_into_view_if_needed()
    bounds = save.bounding_box()
    assert bounds and bounds["x"] >= 0
    assert bounds["x"] + bounds["width"] <= NARROW["width"] + 1
    assert bounds["y"] + bounds["height"] <= NARROW["height"] + 1
    expect(page).to_have_url(origin)
    assert page.console_errors == []


def test_dirty_dialog_keeps_edits_until_discard_is_explicit(page: Page, sign_in_as):
    from clients.models import Client

    dialog, trigger, origin = open_client_form(page, sign_in_as)
    name = "E2E unsaved modal organization"
    field(dialog, "Organization name").fill(name)
    dialog.locator("[data-vr-form-close]").click()
    confirm = page.get_by_role("dialog", name="Discard unsaved changes?")
    keep = confirm.get_by_role("button", name="Keep editing", exact=True)
    expect(keep).to_be_focused()  # the safe choice takes the focus
    keep.click()
    expect(confirm).to_be_hidden()
    expect(field(dialog, "Organization name")).to_have_value(name)
    expect(dialog).to_be_visible()

    page.keyboard.press("Escape")
    discard = confirm.get_by_role("button", name="Discard changes", exact=True)
    expect(discard).to_be_visible()
    discard.click()
    expect(dialog).to_be_hidden()
    expect(trigger).to_be_focused()
    expect(page).to_have_url(origin)
    assert not Client.objects.filter(name=name).exists()

    trigger.click()
    expect(dialog).to_be_visible()
    expect(field(dialog, "Organization name")).to_have_value("")
    assert page.console_errors == []


def test_invalid_post_preserves_input_then_save_follows_server_redirect(page: Page, sign_in_as):
    from clients.models import Client

    dialog, _trigger, origin = open_client_form(page, sign_in_as)
    name = "E2E validated modal organization"
    field(dialog, "Organization name").fill(name)
    field(dialog, "Account code").fill("MODAL-1")
    field(dialog, "General email").fill("invalid-email")
    dialog.get_by_role("button", name="Create organization", exact=True).click()
    email = field(dialog, "General email")
    expect(email).to_have_attribute("aria-invalid", "true")
    expect(email).to_be_focused()
    expect(field(dialog, "Organization name")).to_have_value(name)
    expect(field(dialog, "Account code")).to_have_value("MODAL-1")
    expect(email).to_have_value("invalid-email")
    expect(page).to_have_url(origin)
    assert not Client.objects.filter(name=name).exists()

    email.fill("modal-organization@example.invalid")
    dialog.get_by_role("button", name="Create organization", exact=True).click()
    expect(dialog).to_be_hidden()
    expect(page.get_by_text(f"{name} added.", exact=True)).to_be_visible()
    client = Client.objects.get(name=name)
    expect(page).to_have_url(
        re.compile(re.escape(reverse("clients:client-detail", args=[client.pk])) + r"$")
    )
    assert client.email == "modal-organization@example.invalid"
    assert page.console_errors == []


def test_direct_form_url_opens_dialog_and_cancel_returns_to_its_list(page: Page, sign_in_as):
    sign_in_as("client_services")
    path = reverse("clients:client-create")
    page.goto(path)
    dialog = page.locator("#vr-form-dialog")
    expect(dialog).to_be_visible()
    expect(dialog.locator("#vr-form-title")).to_have_text("New client organization")
    expect(field(dialog, "Organization name")).to_be_visible()
    expect(page).to_have_url(re.compile(re.escape(path) + r"$"))
    dialog.get_by_role("link", name="Cancel", exact=True).click()
    expect(page).to_have_url(re.compile(re.escape(reverse("clients:client-list")) + r"$"))
    expect(
        page.get_by_role("heading", name="Client organizations", exact=True, level=1)
    ).to_be_visible()
    expect(dialog).to_be_hidden()
    assert page.console_errors == []


def test_dialog_blocks_background_focus_and_traps_keyboard_in_both_directions(
    page: Page, sign_in_as
):
    dialog, trigger, _origin = open_client_form(page, sign_in_as)
    # Check inertness and actual focus without coupling to the shell wrapper IDs.
    assert trigger.evaluate("el => Boolean(el.closest('[inert]'))")
    trigger.evaluate("el => el.focus()")
    expect(trigger).not_to_be_focused()
    assert dialog.evaluate("el => el.contains(document.activeElement)"), page.evaluate(
        "({tag: document.activeElement.tagName, id: document.activeElement.id})"
    )

    controls = dialog.locator(
        'a[href], button:not([disabled]), input:not([type="hidden"]):not([disabled]), '
        'select:not([disabled]), textarea:not([disabled]), [tabindex="0"]'
    ).filter(visible=True)
    last = controls.last
    last.focus()
    page.keyboard.press("Tab")
    assert dialog.evaluate("el => el.contains(document.activeElement)"), page.evaluate(
        "({tag: document.activeElement.tagName, id: document.activeElement.id})"
    )
    expect(last).not_to_be_focused()
    first = controls.first
    first.focus()
    page.keyboard.press("Shift+Tab")
    assert dialog.evaluate("el => el.contains(document.activeElement)"), page.evaluate(
        "({tag: document.activeElement.tagName, id: document.activeElement.id})"
    )
    expect(first).not_to_be_focused()
    assert page.console_errors == []


def test_logo_upload_in_dialog_refuses_a_bad_file_and_keeps_the_dialog_open(page: Page, sign_in_as):
    from core.models import Lab

    sign_in_as("admin")
    page.goto(reverse("lab-profile"))
    origin = page.url
    seeded = Lab.objects.get().logo_id
    page.get_by_role("link", name="Replace logo", exact=True).click()
    dialog = page.locator("#vr-form-dialog")
    expect(dialog).to_be_visible()
    upload = dialog.locator("input[type=file]")
    upload.set_input_files({"name": "logo.png", "mimeType": "image/png", "buffer": b"not an image"})
    dialog.get_by_role("button", name="Replace logo", exact=True).click()
    expect(dialog).to_contain_text("This file could not be read.")
    expect(dialog).to_be_visible()
    assert Lab.objects.get().logo_id == seeded

    buffer = io.BytesIO()
    Image.new("RGB", (300, 100), (20, 90, 140)).save(buffer, format="PNG")
    upload.set_input_files(
        {"name": "wide.png", "mimeType": "image/png", "buffer": buffer.getvalue()}
    )
    dialog.get_by_role("button", name="Replace logo", exact=True).click()
    expect(dialog).to_be_hidden()
    expect(page.get_by_text("Logo saved.")).to_be_visible()
    expect(page).to_have_url(origin)
    assert Lab.objects.get().logo_id != seeded
    assert page.console_errors == []


def test_edit_dialog_from_the_record_page_reopens_on_error_and_saves_with_a_reason(
    page: Page, sign_in_as
):
    from clients.models import Client

    sign_in_as("client_services")
    client = Client.objects.get(name="Example Companion Animal Hospital")
    path = reverse("clients:client-detail", args=[client.pk])
    page.goto(path)
    trigger = page.get_by_role("link", name="Edit organization", exact=True)
    trigger.click()
    dialog = page.locator("#vr-form-dialog")
    expect(dialog).to_be_visible()
    expect(dialog.locator("#vr-form-title")).to_have_text("Edit Example Companion Animal Hospital")
    field(dialog, "Main phone").fill("555-0199")
    # A change needs its reason; the refused save reopens the dialog with the same input.
    dialog.get_by_role("button", name="Save changes", exact=True).click()
    reason = field(dialog, "Reason for change")
    expect(reason).to_have_attribute("aria-invalid", "true")
    expect(reason).to_be_focused()
    expect(field(dialog, "Main phone")).to_have_value("555-0199")
    client.refresh_from_db()
    assert client.phone != "555-0199"

    reason.fill("Synthetic phone change confirmed with the clinic.")
    dialog.get_by_role("button", name="Save changes", exact=True).click()
    expect(page.get_by_text("Changes recorded with their reason.", exact=True)).to_be_visible()
    expect(dialog).to_be_hidden()
    expect(page).to_have_url(re.compile(re.escape(path) + r"$"))
    expect(page.get_by_role("main")).to_contain_text("555-0199")
    client.refresh_from_db()
    assert client.phone == "555-0199"
    assert page.console_errors == []


# A sealed demonstration cannot have a handoff. test_export_outbox exercises this
# route with an ordinary synthetic release and the same assertions as every other form.
EXPORT_RESEND = "exports:resend"


def assert_direct_form_dialog(page, name, path):
    dialog = page.locator("#vr-form-dialog")
    page.goto(path)
    expect(dialog, name).to_be_visible()
    expect(dialog.get_by_role("heading", level=1), name).to_have_count(1)
    dialog.get_by_role("link", name="Cancel", exact=True).click()
    expect(dialog, name).to_be_hidden()
    expect(page, name).not_to_have_url(re.compile(re.escape(path) + r"$"))


# The client portal's form routes; a client account opens them, staff open the others.
PORTAL_SURFACES = ("portal_reports:preferences", "portal_submissions:new")
# The demonstration account that opens each form route other than as the administrator. Run and
# import routes open as the technologist: it holds the personal entry authorization for the seeded
# plate test's section, which runs:enter checks and the administrator lacks, and it did not
# operate the seeded chemistry run, so it may decide it. Taking a case needs a Pathologist member
# (results.signout.is_pathologist). Staff open the other routes as the administrator.
SURFACE_ACCOUNTS = {
    **dict.fromkeys(
        (
            "runs:create",
            "runs:add-orders",
            "runs:add-control",
            "runs:remove",
            "runs:enter",
            "runs:record-controls",
            "runs:decide",
            "imports:import",
        ),
        "technologist",
    ),
    "results:case-take": "pathologist",
    **dict.fromkeys(PORTAL_SURFACES, "client"),
}


def surface_account(name):
    return SURFACE_ACCOUNTS.get(name, "admin")


def form_surface_paths(demo):
    """Each editing route with a real, editable example in the demonstration laboratory."""
    from django.utils import timezone
    from test_bulk_animals import example_column
    from test_necropsy_cases import GROSS, case_orders
    from test_pools import example_pool

    from accessions.models import Accession
    from accounts.models import User
    from animals.models import Animal, AnimalGroup, Species
    from authorizations.models import Authorization
    from catalog.interval_models import ReferenceInterval
    from catalog.models import ChoiceList, Panel, Section, SpecimenType, Test, Unit
    from clients.models import Client, ClientContact
    from core.announcements import save_announcement
    from core.models import Announcement, LabCertificate
    from custody.tests.examples import demo_transfer
    from exports.models import Target
    from indicators.models import MonthlyRevision
    from results.calls import record_call
    from results.case_selectors import opening_claim
    from results.cases import open_case
    from results.models import ResultRevision
    from results.narrative_snippets import save_snippet
    from results.order_images import add_file, claim
    from results.tests.test_order_images_rendering import inspected
    from runs.entry import enterable
    from runs.models import ControlMaterial, Position, Run
    from runs.seed import CHEMISTRY_INSTRUMENT, INSTRUMENT
    from submissions.models import Submission
    from terminology.models import CodeMap
    from turnaround.models import Holiday

    client = Client.objects.get(name="Example Companion Animal Hospital")
    contact = ClientContact.objects.filter(client=client).first()
    announcement, _changed = save_announcement(
        actor=User.objects.get(username="demo_admin"),
        instance=Announcement(title="E2E surface notice", body="Synthetic.", show_to_staff=True),
    )
    certificate = LabCertificate.objects.first()
    site = client.sites.first()
    portal_account = User.objects.get(username="demo_client")
    species = Species.objects.get(code="DOG")
    breed = species.breeds.first()
    animal = Animal.objects.filter(client=client, identifiers__isnull=False).first()
    group = AnimalGroup.objects.get(name="Willow herd")
    identifier = animal.identifiers.first()
    cbc = Test.objects.get(code="CBC")
    choices = ChoiceList.objects.get(code="POS-NEG")
    accession = Accession.objects.filter(status="received").first()
    from accessions.specimen_models import RejectionReason, Specimen

    specimen = Specimen.objects.filter(parent__isnull=True).exclude(decision="pending").first()
    derived = Specimen.objects.filter(parent__isnull=False).first()
    pending = Specimen.objects.filter(decision="pending").first()
    reason = RejectionReason.objects.first()
    from billing_examples import billing_examples
    from invoice_examples import invoice_examples
    from referral_examples import referral_examples

    from accessions.order_models import OrderedTest

    _, bill, line = billing_examples()
    example = invoice_examples()
    laboratory, unshipped, received = referral_examples()
    order = (
        OrderedTest.objects.filter(status="ordered", referral_history__isnull=True)
        .order_by("pk")
        .first()
    )
    actor = User.objects.get(username="demo_admin")
    image = add_file(
        actor=actor,
        order_id=order.pk,
        shown=claim(actor, order, "add"),
        upload=inspected(),
        caption="A square and circle",
    )
    from external_ids.models import ExternalIdentifier, ExternalSystem

    ext_identifier = ExternalIdentifier.objects.filter(ended_at=None, kind="accession").first()
    from holds.tests.examples import example_hold
    from reports.tests.delivery_examples import pending_delivery

    ext_system = ExternalSystem.objects.first()
    delivery = pending_delivery()
    recipient_args = [delivery.version.accession_id, delivery.recipient_id]
    from conditions.models import Condition, Match

    condition = Condition.objects.get(code="DEMO-A")
    waiting = Match.objects.filter(code="DEMO-A", entries__isnull=True).first()
    recorded = Match.objects.get(code="DEMO-B", entries__isnull=False)
    transfer = demo_transfer(demo.password)
    custody_args = [transfer.case_id, transfer.specimen_id]
    revision = ResultRevision.objects.filter(
        result__order__test__code="CBC", result__component__code="WBC", critical_flag="high"
    ).earliest("pk")
    call = record_call(
        actor=User.objects.get(username="demo_admin"),
        accession_id=revision.result.order.accession_id,
        revision_ids=[revision.pk],
        recipient="Example recipient",
        called_at=timezone.now(),
        method="phone",
        read_back=True,
    )
    snippet = save_snippet(
        actor=User.objects.get(username="demo_admin"),
        title="Dialog example",
        text="Reusable example wording.",
    )
    available, pending_case = case_orders(2)
    case = open_case(
        actor=actor, order_id=pending_case.pk, shown=opening_claim(actor, pending_case), gross=GROSS
    )
    column = example_column(client, species)
    target = example_pool()
    export_target = Target.objects.get(code="DEMO-LOCAL", enabled=False)
    from method_fixtures import seeded_method_pages

    methods = seeded_method_pages()
    from assistants.models import Client as AssistantClient
    from assistants.models import Connection
    from catalog.breakpoint_models import Breakpoint, OrganismGroup
    from catalog.revisions import revision_components
    from imports.models import Mapping

    registration = AssistantClient.objects.create(
        client_id="https://reader.example/client.json",
        name="Example reader",
        redirect_uris=["https://reader.example/return"],
        changed_by=actor,
    )
    connection = Connection.objects.create(
        user=User.objects.get(username="demo_technologist"),
        client_id=registration.client_id,
        client_name=registration.name,
        registration=registration,
        redirect_uri="https://reader.example/return",
        resource="https://lab.example/mcp",
        tools=["whoami"],
        expires_at=timezone.now() + timedelta(days=30),
    )
    plate = Run.objects.get(instrument=INSTRUMENT)
    chemistry = Run.objects.get(instrument=CHEMISTRY_INSTRUMENT, decision="")
    placed = Position.objects.filter(run=plate, order__isnull=False, removed_at=None).first()
    entered = placed.order.test_revision
    column_line = next(c for c in revision_components(entered) if enterable(c))
    paths = {
        "assistants:edit": reverse("assistants:edit"),
        "assistants:client-add": reverse("assistants:client-add"),
        "assistants:client-edit": reverse("assistants:client-edit", args=[registration.pk]),
        "assistants:end": reverse("assistants:end", args=[connection.pk]),
        "catalog:breakpoint-create": reverse("catalog:breakpoint-create"),
        "catalog:breakpoint-end": reverse(
            "catalog:breakpoint-end", args=[Breakpoint.objects.filter(ended_at=None).first().pk]
        ),
        "catalog:organism-group-create": reverse("catalog:organism-group-create"),
        "catalog:organism-group-edit": reverse(
            "catalog:organism-group-edit", args=[OrganismGroup.objects.first().pk]
        ),
        "holds:place-run": reverse("holds:place-run"),
        "imports:mapping-new": reverse("imports:mapping-new"),
        "imports:mapping-edit": reverse(
            "imports:mapping-edit", args=[Mapping.objects.first().test_id]
        ),
        "imports:import": reverse("imports:import", args=[plate.pk]),
        "runs:create": reverse("runs:create"),
        "runs:add-orders": reverse("runs:add-orders", args=[plate.pk]),
        "runs:add-control": reverse("runs:add-control", args=[plate.pk]),
        "runs:remove": reverse("runs:remove", args=[plate.pk, placed.pk]),
        "runs:enter": reverse("runs:enter", args=[plate.pk, entered.pk, column_line.component_id]),
        "runs:record-controls": reverse("runs:record-controls", args=[chemistry.pk]),
        "runs:decide": reverse("runs:decide", args=[chemistry.pk]),
        "runs:material-edit": reverse(
            "runs:material-edit", args=[ControlMaterial.objects.first().pk]
        ),
        "accessions:pool-add": reverse("accessions:pool-add", args=[target.accession_id]),
        "accessions:pool-correct": reverse("accessions:pool-correct", args=[target.pk]),
        "billing:publish": reverse("billing:publish"),
        "billing:add": reverse("billing:add", args=[bill]),
        "billing:resolve": reverse("billing:resolve", args=[bill, line]),
        "billing:new-invoice": reverse("billing:new-invoice"),
        "billing:invoice-export": reverse("billing:invoice-export"),
        "billing:credit": reverse("billing:credit", args=[example.invoice.pk]),
        "reports:recipient-add": reverse("reports:recipient-add", args=recipient_args[:1]),
        "reports:recipient-replace": reverse("reports:recipient-replace", args=recipient_args),
        "reports:recipient-revoke": reverse("reports:recipient-revoke", args=recipient_args),
        "reports:delivery-record": reverse("reports:delivery-record", args=[delivery.pk]),
        "holds:place": reverse("holds:place"),
        "holds:place-orders": reverse("holds:place-orders"),
        "holds:lift": reverse("holds:lift", args=[example_hold().pk]),
        "referrals:laboratory-create": reverse("referrals:laboratory-create"),
        "referrals:laboratory-edit": reverse("referrals:laboratory-edit", args=[laboratory]),
        "referrals:refer": reverse("referrals:refer", args=[order.pk]),
        "referrals:ship": reverse("referrals:ship", args=[unshipped]),
        "referrals:receive": reverse("referrals:receive", args=[received]),
        "referrals:withdraw": reverse("referrals:withdraw", args=[received]),
        "clients:client-create": reverse("clients:client-create"),
        "clients:client-edit": reverse("clients:client-edit", args=[client.pk]),
        "clients:contact-create": reverse("clients:contact-create", args=[client.pk]),
        "clients:contact-edit": reverse("clients:contact-edit", args=[client.pk, contact.pk]),
        "clients:site-create": reverse("clients:site-create", args=[client.pk]),
        "clients:site-edit": reverse("clients:site-edit", args=[client.pk, site.pk]),
        "clients:portal-access-edit": reverse(
            "clients:portal-access-edit", args=[client.pk, portal_account.pk]
        ),
        "animals:species-create": reverse("animals:species-create"),
        "animals:species-edit": reverse("animals:species-edit", args=[species.pk]),
        "animals:breed-create": reverse("animals:breed-create", args=[species.pk]),
        "animals:breed-edit": reverse("animals:breed-edit", args=[species.pk, breed.pk]),
        "catalog:csv-import": reverse("catalog:csv-import", args=["species"]),
        "catalog:section-create": reverse("catalog:section-create"),
        "catalog:section-edit": reverse("catalog:section-edit", args=[Section.objects.first().pk]),
        "catalog:specimen-type-create": reverse("catalog:specimen-type-create"),
        "catalog:specimen-type-edit": reverse(
            "catalog:specimen-type-edit", args=[SpecimenType.objects.first().pk]
        ),
        "catalog:unit-create": reverse("catalog:unit-create"),
        "catalog:unit-edit": reverse("catalog:unit-edit", args=[Unit.objects.first().pk]),
        "animal:create": reverse("animal:create"),
        "animal:edit": reverse("animal:edit", args=[animal.pk]),
        "animal:group-create": reverse("animal:group-create"),
        "animal:group-edit": reverse("animal:group-edit", args=[group.pk]),
        "animal:identifier-add": reverse("animal:identifier-add", args=[animal.pk]),
        "animal:identifier-edit": reverse(
            "animal:identifier-edit", args=[animal.pk, identifier.pk]
        ),
        "catalog:test-create": reverse("catalog:test-create"),
        "catalog:test-edit": reverse("catalog:test-edit", args=[cbc.pk]),
        "catalog:method-create": reverse("catalog:method-create", args=[cbc.pk]),
        "catalog:method-edit": reverse("catalog:method-edit", args=[methods.development]),
        "catalog:method-correct": reverse("catalog:method-correct", args=[methods.approved]),
        "catalog:evidence-create": reverse("catalog:evidence-create", args=[methods.development]),
        "catalog:evidence-withdraw": reverse(
            "catalog:evidence-withdraw", args=[methods.development, methods.evidence]
        ),
        "catalog:method-approve": reverse("catalog:method-approve", args=[methods.development]),
        "catalog:method-retire": reverse("catalog:method-retire", args=[methods.approved]),
        "catalog:method-file-withdraw": reverse(
            "catalog:method-file-withdraw", args=[methods.file]
        ),
        "catalog:component-create": reverse("catalog:component-create", args=[cbc.pk]),
        "catalog:component-edit": reverse(
            "catalog:component-edit", args=[cbc.pk, cbc.components.first().pk]
        ),
        "catalog:panel-create": reverse("catalog:panel-create"),
        "catalog:panel-edit": reverse(
            "catalog:panel-edit", args=[Panel.objects.get(code="LIVER").pk]
        ),
        "catalog:choice-list-create": reverse("catalog:choice-list-create"),
        "catalog:choice-list-edit": reverse("catalog:choice-list-edit", args=[choices.pk]),
        "catalog:choice-value-create": reverse("catalog:choice-value-create", args=[choices.pk]),
        "catalog:choice-value-edit": reverse(
            "catalog:choice-value-edit", args=[choices.pk, choices.values.first().pk]
        ),
        "accessions:receive": reverse("accessions:receive"),
        "accessions:bulk-receive": reverse(
            "accessions:bulk-receive", query={"submitter": client.pk}
        ),
        "submissions:receive": reverse("submissions:receive", args=[Submission.objects.get().pk]),
        "accessions:correct": reverse("accessions:correct", args=[accession.pk]),
        "accessions:official-form": reverse("accessions:official-form", args=[accession.pk]),
        "accessions:cancel": reverse("accessions:cancel", args=[accession.pk]),
        "custody:mark": reverse("custody:mark", args=[accession.pk]),
        "custody:record": reverse("custody:record", args=custody_args),
        "custody:correct": reverse("custody:correct", args=[*custody_args, transfer.pk]),
        "custody:handover": reverse("custody:handover", args=[*custody_args, transfer.pk]),
        "accessions:numbering": reverse("accessions:numbering"),
        "turnaround:weekdays": reverse("turnaround:weekdays"),
        "turnaround:holiday-create": reverse("turnaround:holiday-create"),
        "turnaround:holiday-edit": reverse(
            "turnaround:holiday-edit", args=[Holiday.objects.first().pk]
        ),
        "turnaround:target-edit": reverse("turnaround:target-edit", args=[cbc.pk]),
        "retention:set-class": reverse("retention:set-class", args=[cbc.pk]),
        "retention:location": reverse("retention:location", args=[specimen.pk]),
        "retention:correct-location": reverse("retention:correct-location", args=[specimen.pk]),
        "retention:review": reverse("retention:review", args=[specimen.pk]),
        "retention:disposal": reverse("retention:disposal", args=[specimen.pk]),
        "retention:withdraw": reverse("retention:withdraw", args=[specimen.pk]),
        "terminology:map-create": reverse("terminology:map-create"),
        "terminology:map-edit": reverse("terminology:map-edit", args=[CodeMap.objects.first().pk]),
        "catalog:interval-create": reverse("catalog:interval-create"),
        "catalog:interval-edit": reverse(
            "catalog:interval-edit", args=[ReferenceInterval.objects.first().pk]
        ),
        "accessions:specimen-add": reverse("accessions:specimen-add", args=[accession.pk]),
        "accessions:specimen-decide": reverse("accessions:specimen-decide", args=[pending.pk]),
        "accessions:specimen-correct": reverse("accessions:specimen-correct", args=[specimen.pk]),
        "accessions:derived-add": reverse("accessions:derived-add", args=[derived.parent_id]),
        "accessions:derived-correct": reverse("accessions:derived-correct", args=[derived.pk]),
        "accessions:order-add": reverse("accessions:order-add", args=[order.specimen_id]),
        "accessions:order-panel": reverse("accessions:order-panel", args=[order.specimen_id]),
        "accessions:order-cancel": reverse("accessions:order-cancel", args=[order.pk]),
        "authorizations:grant": reverse("authorizations:grant"),
        "authorizations:withdraw": reverse(
            "authorizations:withdraw", args=[Authorization.objects.order_by("pk").first().pk]
        ),
        "authorizations:notice": reverse("authorizations:notice"),
        "reports:amend": reverse(
            "reports:amend", args=[Accession.objects.get(client_reference="CAH-8904").pk]
        ),
        "results:case-assign": reverse("results:case-assign", args=[case.order_id]),
        "results:case-take": reverse("results:case-take", args=[case.order_id]),
        "results:preliminary-deadline": reverse("results:preliminary-deadline"),
        "results:case-open": reverse("results:case-open", args=[available.pk]),
        "results:case-summary": reverse("results:case-summary", args=[case.order_id]),
        "results:case-disposition": reverse("results:case-disposition", args=[case.order_id]),
        "indicators:recount": reverse(
            "indicators:recount", args=[MonthlyRevision.objects.first().pk]
        ),
        "results:snippet-create": reverse("results:snippet-create"),
        "results:snippet-edit": reverse("results:snippet-edit", args=[snippet.pk]),
        "results:snippet-retire": reverse("results:snippet-retire", args=[snippet.pk]),
        "results:enter": reverse("results:enter", args=[order.pk]),
        "results:bulk-entry": column,
        "results:comment": reverse("results:comment", args=[order.pk]),
        "results:file-add": reverse("results:file-add", args=[order.pk]),
        "results:image-edit": reverse("results:image-edit", args=[order.pk, image.file_id]),
        "results:file-withdraw": reverse("results:file-withdraw", args=[order.pk, image.file_id]),
        "results:complete": reverse("results:complete", args=[order.pk]),
        "conditions:condition-create": reverse(
            "conditions:condition-create", args=[condition.component_id]
        ),
        "conditions:condition-revise": reverse("conditions:condition-revise", args=[condition.pk]),
        "conditions:condition-retire": reverse("conditions:condition-retire", args=[condition.pk]),
        "conditions:notification-record": reverse(
            "conditions:notification-record", args=[waiting.pk]
        ),
        "conditions:notification-correct": reverse(
            "conditions:notification-correct", args=[recorded.pk]
        ),
        "conditions:notification-withdraw": reverse(
            "conditions:notification-withdraw", args=[recorded.pk]
        ),
        "results:record-call": reverse("results:record-call", args=[call.accession_id]),
        "results:correct-call": reverse("results:correct-call", args=[call.accession_id, call.pk]),
        "accessions:rejection-reason-create": reverse("accessions:rejection-reason-create"),
        "accessions:rejection-reason-edit": reverse(
            "accessions:rejection-reason-edit", args=[reason.pk]
        ),
        "external_ids:add": reverse("external_ids:add", args=["accession", accession.pk]),
        "external_ids:correct": reverse("external_ids:correct", args=[ext_identifier.pk]),
        "external_ids:end": reverse("external_ids:end", args=[ext_identifier.pk]),
        "external_ids:system-create": reverse("external_ids:system-create"),
        "external_ids:system-edit": reverse("external_ids:system-edit", args=[ext_system.pk]),
        "labels:size": reverse("labels:size"),
        "exports:target-create": reverse("exports:target-create"),
        "exports:target-edit": reverse("exports:target-edit", args=[export_target.pk]),
        "announcement-create": reverse("announcement-create"),
        "announcement-edit": reverse("announcement-edit", args=[announcement.pk]),
        "lab-profile-edit": reverse("lab-profile-edit"),
        "lab-logo-edit": reverse("lab-logo-edit"),
        "lab-certificate-create": reverse("lab-certificate-create"),
        "lab-certificate-edit": reverse("lab-certificate-edit", args=[certificate.pk]),
        "lab-contact-edit": reverse("lab-contact-edit", args=["privacy"]),
        "session-limits-edit": reverse("session-limits-edit", args=["portal"]),
        "second-factor-edit": reverse("second-factor-edit"),
    }
    paths.update({name: reverse(name) for name in PORTAL_SURFACES})
    return paths


def test_every_form_surface_opens_as_a_dialog_and_cancel_leaves_it(page: Page, sign_in_as, demo):
    sign_in_as("admin")
    paths = form_surface_paths(demo)
    assert set(paths) | {EXPORT_RESEND} == set(FORM_SURFACES), (
        "A form route was added or removed. Update this test."
    )
    for account in ("admin", *dict.fromkeys(SURFACE_ACCOUNTS.values())):
        if account != "admin":
            sign_out(page)
            sign_in_as(account)
        for name, path in paths.items():
            if surface_account(name) == account:
                assert_direct_form_dialog(page, name, path)
    assert page.console_errors == []
