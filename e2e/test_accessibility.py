"""Run the accessibility checks on every page and variant that has its own Help."""

import re
import secrets

import pytest
from accessibility import Review, page_inventory
from django.urls import include, path, reverse
from django.views import defaults
from helpers import field, sign_in
from playwright.sync_api import Page, expect
from test_form_dialog import assert_direct_form_dialog, form_surface_paths, surface_account

from accessions.models import Accession
from accessions.order_models import OrderedTest
from accessions.specimen_models import RejectionReason, Specimen
from animals.models import Animal, Species
from catalog.interval_models import ReferenceInterval
from catalog.models import ChoiceList, Panel, Section, SpecimenType, Unit
from catalog.models import Test as CatalogTest
from clients.models import Client
from core.models import LabCertificate, LabContact, SessionLimit
from external_ids.models import ExternalIdentifier, ExternalSystem
from reports.models import ReportVersion
from submissions.models import Submission
from terminology.models import CodeMap

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.confirmation]


def workspace(review, demo):
    """The staff workspace, each role's dashboard, reviewer-only pages and the portal."""
    page = review.page
    sign_in(page, "demo_admin", demo.password)
    forms = form_surface_paths(demo)
    for name, address in forms.items():
        if surface_account(name) == "admin":
            review.visit(name, path=address)

    for kind in LabContact.Kind:
        if kind != LabContact.Kind.PRIVACY:
            review.visit("lab-contact-edit", kind)
    review.visit("session-limits-edit", SessionLimit.Audience.STAFF)
    for name in (
        "dashboard",
        "whats-new",
        "record-retention",
        "announcement-list",
        "jobs:overview",
        "lab-profile",
        "security-settings",
        "clients:client-list",
        "animals:species-list",
        "animal:list",
        "accessions:list",
        "accessions:specimen-list",
        "accessions:rejection-reason-list",
        "accessions:worklists",
        "terminology:map-list",
        "terminology:map-import",
        "terminology:unmapped",
        "external_ids:find",
        "external_ids:system-list",
        "turnaround:worklist",
        "turnaround:monthly",
        "turnaround:settings",
        "results:worklists",
        "results:returned",
        "labels:scan",
        "submissions:list",
        "catalog:interval-preview",
    ):
        review.visit(name)
        if name == "clients:client-list":
            expect(page.get_by_role("table", name="Client organizations")).to_be_visible()
    test = CatalogTest.objects.get(code="CBC")
    panel = Panel.objects.get(code="LIVER")
    for kind, record in (
        ("section", Section.objects.first()),
        ("specimen-type", SpecimenType.objects.first()),
        ("unit", Unit.objects.first()),
        ("test", test),
        ("method", test.current_revision.method),
        ("panel", panel),
        ("choice-list", ChoiceList.objects.get(code="POS-NEG")),
        ("interval", ReferenceInterval.objects.first()),
    ):
        review.visit(f"catalog:{kind}-list")
        review.visit(f"catalog:{kind}-detail", record.pk)
    review.visit("catalog:test-revision", test.pk, 1)
    review.visit("catalog:panel-revision", panel.pk, 1)
    clinic = Client.objects.get(account_number="EXCAH")
    animal = Animal.objects.filter(client=clinic, identifiers__isnull=False).first()
    order = OrderedTest.objects.filter(status="ordered").order_by("pk").first()
    specimen = order.specimen
    section = Section.objects.get(code="CLINPATH")
    request = Submission.objects.get()
    for name, pk in (
        ("clients:client-detail", clinic.pk),
        ("clients:client-timeline", clinic.pk),
        ("animals:species-detail", Species.objects.get(code="DOG").pk),
        ("animal:detail", animal.pk),
        ("accessions:detail", specimen.accession_id),
        ("accessions:specimen-detail", specimen.pk),
        ("accessions:specimen-detail", Specimen.objects.filter(parent__isnull=False).first().pk),
        ("accessions:rejection-reason-detail", RejectionReason.objects.first().pk),
        ("accessions:order-detail", order.pk),
        ("accessions:worklist", section.pk),
        ("terminology:map-detail", CodeMap.objects.first().pk),
        ("external_ids:system-detail", ExternalSystem.objects.first().pk),
        ("external_ids:detail", ExternalIdentifier.objects.first().pk),
        ("results:worklist", section.pk),
        ("results:order", order.pk),
        ("labels:accession", specimen.accession_id),
        ("reports:version", ReportVersion.objects.first().pk),
        ("submissions:detail", request.pk),
    ):
        review.visit(name, pk)
    review.visit("external_ids:add", "animal", animal.pk)
    review.visit("external_ids:add", "specimen", specimen.pk)
    for role in ("supervisor", "client_services", "billing", "technologist", "pathologist"):
        page.context.clear_cookies()
        sign_in(page, f"demo_{role}", demo.password)
        review.visit("dashboard")
        for name, address in forms.items():
            if surface_account(name) == role:
                review.visit(name, path=address)
    review.visit("results:review-queue")
    review.visit(
        "results:review", OrderedTest.objects.get(status="complete", test__code="HW-AG").pk
    )
    review.visit("reports:release", Accession.objects.get(client_reference="CAH-8821").pk)

    page.context.clear_cookies()
    sign_in(page, "demo_client", demo.password)
    for name in (
        "portal:home",
        "portal_reports:animals",
        "portal_reports:accessions",
        "portal_submissions:list",
    ):
        review.visit(name)
    review.visit("portal_reports:accession", Accession.objects.get(client_reference="CAH-8904").pk)
    review.visit("portal_submissions:new", path=forms["portal_submissions:new"])
    review.visit("portal_submissions:detail", request.pk)


def administration(review, demo, settings):
    """The administration console has its own layout, including model histories."""
    from allauth.account.models import EmailAddress
    from allauth.mfa.models import Authenticator
    from allauth.mfa.totp.internal.auth import TOTP, generate_totp_secret
    from django.contrib.auth.models import Group
    from helpers import make_user

    from accounts.models import SingleSignOnLink
    from core.models import Lab

    page = review.page
    page.context.clear_cookies()
    owner = make_user("accessibility_owner", demo.password, "admin")
    owner.is_staff = owner.is_superuser = True
    owner.save(update_fields=["is_staff", "is_superuser"])
    person = make_user("accessibility_staff", demo.password, "technologist")
    TOTP.activate(person, generate_totp_secret())
    address = EmailAddress.objects.create(user=person, email=person.email, primary=True)
    SingleSignOnLink.objects.create(user=person, issuer=settings.OIDC_ISSUER, subject="sample")
    sign_in(page, owner.username, demo.password)
    for name in (
        "index",
        "password_change",
        "password_change_done",
        "accounts_user_add",
        "auth_group_add",
    ):
        review.visit(f"admin:{name}")
    for model, record in (
        ("accounts_user", person),
        ("auth_group", Group.objects.get(name="technologist")),
        ("account_emailaddress", address),
        ("mfa_authenticator", Authenticator.objects.get(user=person)),
        ("core_lab", Lab.objects.get()),
    ):
        review.visit("admin:app_list", record._meta.app_label)
        review.visit(f"admin:{model}_changelist")
        review.visit(f"admin:{model}_change", record.pk)
        if model == "accounts_user":
            summary = page.get_by_role("group", name="Password", exact=True)
            expect(summary).to_have_accessible_description(
                re.compile("^Raw passwords are not stored")
            )
        review.visit(f"admin:{model}_history", record.pk)
    review.visit("admin:mfa_authenticator_delete", Authenticator.objects.get(user=person).pk)
    for name in ("sessions", "compromised", "deactivate", "single_sign_on"):
        review.visit(f"admin:accounts_user_{name}", person.pk)
    review.visit("admin:auth_user_password_change", person.pk)
    page.get_by_role("button", name="Log out", exact=True).press("Enter")
    review.current("admin:logout")
    return owner


def accounts(review, demo, owner):
    """Use actual forms for pages conditional on a stage of sign-in or setup."""
    from allauth.account.forms import default_token_generator
    from allauth.account.models import EmailAddress, EmailConfirmationHMAC
    from allauth.account.utils import user_pk_to_url_str
    from allauth.mfa.totp.internal.auth import TOTP, generate_totp_secret
    from helpers import make_user

    from accounts.compromised import drawn_password, mark_compromised
    from accounts.tests.test_confirm_identity import code_for
    from accounts.tests.test_login import mailed_code
    from core.models import SecondFactorRule

    page = review.page
    page.context.clear_cookies()
    person = make_user("accessibility_invited", demo.password, "technologist")
    for name in (
        "account_login",
        "account_inactive",
        "account_signup",
        "account_email_verification_sent",
        "account_reset_password",
        "account_reset_password_done",
        "account_reset_password_from_key_done",
    ):
        review.visit(name)
    address = EmailAddress.objects.create(user=person, email=person.email, primary=True)
    review.visit("account_confirm_email", EmailConfirmationHMAC(address).key)
    uid = user_pk_to_url_str(person)
    page.goto(
        reverse(
            "account_reset_password_from_key",
            args=(uid, default_token_generator.make_token(person)),
        )
    )
    expect(field(page, "New Password")).to_be_visible()
    review.current("account_reset_password_from_key")
    sign_in(page, person.username, demo.password)
    for name in (
        "account_logout",
        "account_email",
        "account_change_password",
        "account-sessions",
        "account-sign-ins",
        "account-language",
        "account-single-sign-on",
        "mfa_index",
    ):
        review.visit(name)

    # A person who has no local password can set one after signing in by emailed code.
    page.context.clear_cookies()
    passwordless = make_user("accessibility_invitee", None, "billing")
    review.visit("account_request_login_code")
    page.get_by_role("textbox").fill(passwordless.email)
    page.get_by_role("button", name="Send code").press("Enter")
    review.current("account_confirm_login_code")
    page.get_by_role("textbox").fill(mailed_code())
    page.get_by_role("button", name="Confirm", exact=True).press("Enter")
    review.visit("account_set_password")

    # Make the rule apply to one of the seeded roles, then complete setup as that person.
    page.context.clear_cookies()
    SecondFactorRule.objects.create(pk=1, roles=["client_services"], revision=1)
    sign_in(page, "demo_client_services", demo.password)
    review.current("account-second-factor")
    page.get_by_role("link", name="Set up authenticator app").press("Enter")
    review.current("account_reauthenticate")
    page.get_by_label("Password").fill(demo.password)
    page.get_by_role("button", name="Confirm").press("Enter")
    review.current("mfa_activate_totp")
    code = code_for(page.get_by_label("Authenticator secret").input_value())
    page.get_by_label("Authenticator code").fill(code)
    page.get_by_role("button", name="Activate").press("Enter")
    review.current("mfa_view_recovery_codes")
    review.visit("mfa_deactivate_totp")
    review.visit("mfa_generate_recovery_codes")
    review.visit("mfa_reauthenticate")

    page.context.clear_cookies()
    secret = generate_totp_secret()
    TOTP.activate(person, secret)
    mark_compromised(
        actor=owner,
        account_id=person.pk,
        reason="Synthetic account exercise",
        drawn=drawn_password(person),
    )
    sign_in(page, person.username, demo.password)
    review.current("mfa_authenticate")
    page.get_by_label("Authenticator or recovery code").fill(code_for(secret))
    page.get_by_role("button", name=re.compile("^Sign in$", re.IGNORECASE)).press("Enter")
    review.current("account-new-password")


def identity_settings(settings):
    # Only the local configuration screens. No provider traffic or outgoing email.
    settings.SINGLE_SIGN_ON = True
    settings.OIDC_ISSUER = "https://identity.example.invalid"
    settings.OIDC_CLIENT_ID = "sample"
    settings.OIDC_CLIENT_SECRET = secrets.token_urlsafe()
    settings.OIDC_PROVIDER_NAME = "Example Identity"
    settings.EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
    settings.ACCOUNT_LOGIN_BY_CODE_ENABLED = True


def test_all_documented_pages(page: Page, demo, view, settings):
    review = Review(page, view)
    workspace(review, demo)
    identity_settings(settings)
    owner = administration(review, demo, settings)
    accounts(review, demo, owner)
    review.finish()
    assert review.visited == page_inventory()


def test_method_register_pages(page: Page, demo, view):
    """Check every register guide, including each evidence and approval dialog."""
    review = Review(page, view)
    sign_in(page, "demo_admin", demo.password)
    routes = ("catalog:method-", "catalog:evidence-")
    for name, address in form_surface_paths(demo).items():
        if name.startswith(routes):
            review.visit(name, path=address)
            assert_direct_form_dialog(page, name, address)
    review.visit("catalog:method-list")
    test = CatalogTest.objects.get(code="CBC")
    review.visit("catalog:method-detail", test.current_revision.method_id)
    review.finish()
    assert review.visited == {pair for pair in page_inventory() if pair[0].startswith(routes)}


def invalid(control, message):
    expect(control).to_have_attribute("aria-invalid", "true")
    expect(control).to_be_focused()
    expect(control).to_have_accessible_description(re.compile(message, re.I))
    expect(control).to_be_in_viewport()


def test_validation_and_empty_lists(page: Page, view, demo):
    review = Review(page, view)
    page.goto(reverse("account_login"))
    page.keyboard.press("Tab")
    expect(page.get_by_role("link", name="Skip to main content")).to_be_focused()
    page.keyboard.press("Enter")
    expect(page.get_by_role("main")).to_be_focused()
    page.get_by_role("button", name=re.compile("^sign in$", re.I)).press("Enter")
    invalid(page.get_by_role("textbox", name="Login"), "required")
    review.inspect("Sign-in errors")

    sign_in(page, "demo_admin", demo.password)
    page.goto(reverse("announcement-list"))
    expect(page.get_by_text("No announcements yet")).to_be_visible()
    review.inspect("Empty announcements")
    clients = reverse("clients:client-list")
    page.goto(clients + "?q=no-such-organization")
    expect(page.get_by_text("No organizations match these filters")).to_be_visible()
    review.inspect("No matching organizations")
    page.goto(clients + "?state=ZZ")
    invalid(page.get_by_role("combobox", name="State"), "valid choice")
    review.inspect("Invalid filter", overlay=view.phone)

    page.goto(clients)
    trigger = page.get_by_role("link", name="New organization", exact=True).first
    trigger.press("Enter")
    dialog = page.get_by_role("dialog", name="New client organization")
    name = field(dialog, "Organization name")
    expect(name).to_be_focused()
    name.fill("Synthetic organization")
    field(dialog, "Account code").fill("SYNTH-1")
    field(dialog, "General email").fill("invalid-email")
    dialog.get_by_role("button", name="Create organization", exact=True).press("Enter")
    invalid(field(dialog, "General email"), "valid email")
    expect(name).to_have_value("Synthetic organization")
    review.inspect("New organization errors", overlay=True)
    page.keyboard.press("Escape")
    confirm = page.get_by_role("dialog", name="Discard unsaved changes?")
    expect(confirm.get_by_role("button", name="Keep editing")).to_be_focused()
    review.inspect("Discard unsaved changes", overlay=True)
    confirm.get_by_role("button", name="Discard changes").press("Enter")
    expect(dialog).to_be_hidden()
    expect(trigger).to_be_focused()
    review.finish()


# The 400 and 500 templates need a live browser response without a broken request or server.
urlpatterns = [
    path("example-400/", defaults.bad_request, {"exception": ValueError()}),
    path("example-500/", defaults.server_error),
    path("", include("config.urls")),
]


def test_error_pages(page: Page, view, settings, demo):
    settings.ROOT_URLCONF = __name__
    review = Review(page, view)

    def check_error(url, status, heading):
        response = page.goto(url)
        assert response.status == status and response.request.redirected_from is None
        expect(page.get_by_role("heading", level=1, name=heading)).to_be_visible()
        review.inspect(f"Error {status}")
        review.help("core-unavailable")

    check_error("/example-400/", 400, "The request could not be accepted")
    check_error("/example-500/", 500, "Something went wrong")
    check_error("/missing-page/", 404, "Page not found")
    sign_in(page, "demo_admin", demo.password)
    check_error(reverse("portal:home"), 403, "You do not have access to this page")
    page.context.clear_cookies()
    sign_in(page, "demo_client", demo.password)
    check_error("/missing-page/", 404, "Page not found")
    review.finish()


def test_shared_dialogs(page: Page, demo, view, settings):
    """Reach local forms, confirmations and sheets from the controls that open them."""
    from datetime import timedelta

    from test_session_limits import idle, signed_in_at, warning

    from accounts.models import SingleSignOnLink, User

    review = Review(page, view)

    def open_and_close(button, title, *, returns_to=None):
        opener = page.get_by_role("button", name=button, exact=True).first
        opener.press("Enter")
        dialog = page.get_by_role("dialog", name=title, exact=True)
        expect(dialog.and_(page.locator(":focus-within"))).to_be_visible()
        page.keyboard.press("Tab")
        review.inspect(str(title), overlay=True)
        page.keyboard.press("Escape")
        expect(dialog).to_be_hidden()
        expect(returns_to or opener).to_be_focused()

    sign_in(page, "demo_admin", demo.password)
    form_surface_paths(demo)
    page.goto(reverse("lab-profile"))
    open_and_close("Remove logo", "Remove logo?")
    open_and_close(
        f"Remove {LabCertificate.objects.first()}",
        re.compile("^Remove certificate "),
    )
    page.goto(reverse("announcement-list"))
    open_and_close(re.compile("^Withdraw "), re.compile("^Withdraw announcement "))
    page.goto(reverse("clients:client-list"))
    filters = page.get_by_role("button", name=re.compile("^Filter and sort"))
    if view.phone:
        open_and_close("Menu", "Primary")
        open_and_close(re.compile("^Filter and sort"), "Filter and sort")
        filters.press("Enter")
    open_and_close("Columns", "Columns", returns_to=filters if view.phone else None)

    # Start a second session. Inspect both confirmation dialogs without signing it out.
    page.context.clear_cookies()
    sign_in(page, "demo_admin", demo.password)
    page.goto(reverse("account-sessions"))
    open_and_close("Sign out of all other sessions", "Sign out of all other sessions?")
    open_and_close(re.compile("^Sign out .*, signed in "), "Sign out this session?")

    identity_settings(settings)
    page.goto(reverse("account-single-sign-on"))
    open_and_close("Link your account", "Link your account")
    SingleSignOnLink.objects.create(
        user=User.objects.get(username="demo_admin"), issuer=settings.OIDC_ISSUER, subject="sample"
    )
    page.reload()
    open_and_close("Unlink", "Unlink")

    page.context.clear_cookies()
    signed_in_at(page, demo, "demo_client_services", reverse("dashboard"))
    open_and_close("Queue definitions", "Queue definitions")
    idle(page, "demo_client_services", timedelta(seconds=90))
    expect(warning(page).get_by_role("button", name="Stay signed in")).to_be_focused()
    review.inspect("Inactivity warning", overlay=True)
    review.finish()


@pytest.mark.usefixtures("seed_before_results")
def test_ordering_with_available_choices(page: Page, demo, view):
    """Check populated order forms as well as species with no panels to choose from."""
    from test_order_tests import BILE_ACIDS
    from test_panels import LIVER, aliquot_of_the_dog

    specimen = aliquot_of_the_dog()
    review = Review(page, view)
    sign_in(page, "demo_client_services", demo.password)
    review.visit("accessions:order-add", specimen.pk)
    expect(page.get_by_role("checkbox", name=BILE_ACIDS, exact=True)).to_be_visible()
    review.visit("accessions:order-panel", specimen.pk)
    expect(page.get_by_role("radio", name=LIVER, exact=True)).to_be_visible()
    review.finish()
