"""The form that adds or changes a client organization in the person's language (core.language): its
title, sections, fields, help, choices, buttons and every refusal a person can meet are translated,
while names, codes, addresses, notes, states and the reason stay as entered. The forms of its sites,
contacts and portal access share some of its words and stay in English."""

import re
from unittest.mock import patch

import pytest
from django.contrib.auth.models import Group
from django.urls import reverse
from django.utils import translation

from accessions.tests.language_fixtures import (
    CHOSEN,
    in_words,
    left_in_english,
    main_part,
    shown,
    texts,
)
from clients import services
from clients.forms import ClientEditForm, ClientForm
from clients.models import Client
from clients.wording import TYPE_NAMES
from core.forms import NULL_CHARACTERS, REASON_HELP, TOO_LONG
from core.models import AuditEvent
from core.vocabulary import US_STATES

pytest_plugins = ["accessions.tests.language_fixtures"]
pytestmark = pytest.mark.django_db

EVERY = ["en", *CHOSEN]
NEW = reverse("clients:client-create")
DIALOG = {"X-VR-Form": "1", "HX-Request": "true"}
STATUS = "organization status"
REASON = "Moved (unit 2)."
CODE_TAKEN = "Another client organization already uses this account code."
INACTIVE = "This organization is inactive. Its records and history stay readable."
NOT_OFFERED = "Select a valid choice. That choice is not one of the available choices."
# Written the same in these languages.
SAME = {
    ("Notes", "fr"),
    ("Status", "id"),
    ("Active", "fr"),
    ("Inactive", "fr"),
}
BOTH = (
    ("Client organizations", None),
    ("Organization", None),
    ("Organization name", None),
    ("Account code", None),
    ("The laboratory's short code for this client. Unique when given.", None),
    ("Organization type", None),
    ("Parent organization", None),
    ("No parent organization", None),
    (
        "The practice group, owner, cooperative or agency this organization belongs to, if any.",
        None,
    ),
    ("Account owner", None),
    ("No account owner", None),
    ("The laboratory staff member who looks after the relationship.", None),
    ("Reaching the organization", None),
    ("General email", None),
    ("The organization's shared address, if any.", None),
    ("Main phone", None),
    ("Mailing address", None),
    ("Street address", None),
    ("Suite, building or PO box", None),
    ("City", "address"),
    ("State", "address"),
    ("ZIP code", None),
    ("Notes", "organization"),
    ("Internal notes", None),
    ("Internal notes. Not shown to the client.", None),
    *((str(name), "organization type") for name in TYPE_NAMES.values()),
)
ADDING = (("New organization", None), ("Create organization", None))
CHANGING = (
    ("Status", None),
    ("Active", STATUS),
    (
        "Clear to stop working with this organization. Its records and history stay readable, and "
        "its portal accounts keep their own Active setting.",
        None,
    ),
    ("Change record", None),
    ("Reason for change", None),
    (REASON_HELP, None),
    ("Edit", "breadcrumb"),
    ("Save changes", None),
)


def own_words(code, text, context=None):
    """`text` in the language `code`, which must have words of its own for it."""
    own = in_words(code, text, context)
    assert (own == text) is (code == "en" or (text, code) in SAME), f"{code}: {text!r}"
    return shown(own)


def edit_url(organization):
    return reverse("clients:client-edit", args=[organization.pk])


def changes(organization, **given):
    return {
        "expected_revision": organization.revision,
        "name": organization.name,
        "account_number": organization.account_number,
        "email": organization.email,
        "phone": organization.phone,
        "city": organization.city,
        "state": organization.state,
        "notes": organization.notes,
        "is_active": "on",
        "reason": REASON,
        **given,
    }


def errors_of(page, field, code):
    """The messages for `field`, or those above the form for None, which the page shows."""
    form = page.context["form"]
    with translation.override(code):  # the form is read again here, after the answer
        errors = [
            shown(str(error))
            for error in (form.errors[field] if field else form.non_field_errors())
        ]
    body = shown(main_part(page)[1])
    assert page.status_code == 200 and errors and all(error in body for error in errors), errors
    return errors


@pytest.fixture
def manager(make_user):
    return make_user("manager", "client_services", first_name="Dana", last_name="Example")


@pytest.mark.parametrize("code", EVERY)
def test_the_form_that_adds_an_organization(manager, read_in, code):
    page = read_in(code, manager).get(NEW)
    tag, body = main_part(page)
    assert (f'lang="{code}"' in tag) is (code != "en") and 'lang="en"' not in tag
    title = own_words(code, "New client organization")
    assert f"<title>{title} · " in page.content.decode()
    assert re.search(rf"<h1[^>]*>\s*{re.escape(title)}\s*</h1>", body)
    wanted = {own_words(code, *each) for each in (*BOTH, *ADDING)}
    assert wanted <= texts(body), wanted - texts(body)


@pytest.mark.parametrize("code", EVERY)
def test_the_form_that_changes_an_organization(clinic, manager, read_in, code):
    Client.objects.filter(pk=clinic.pk).update(name="<b>Example</b> North {2} (3)")
    page = read_in(code, manager).get(edit_url(clinic))
    tag, body = main_part(page)
    assert (f'lang="{code}"' in tag) is (code != "en") and 'lang="en"' not in tag
    safe = "&lt;b&gt;Example&lt;/b&gt; North {2} (3)"
    text = own_words(code, "Edit {organization}")
    assert f"<title>{text.replace('{organization}', safe)} · " in page.content.decode()
    # The name stays as entered and is set apart, so that it keeps its order right to left.
    apart = f'<span class="vr-id-text">{safe}</span>'
    assert f'<h1 class="vr-page-title">{text.replace("{organization}", apart)}</h1>' in body
    record = reverse("clients:client-detail", args=[clinic.pk])
    assert f'<a href="{record}">{apart}</a>' in body and "<b>Example" not in body
    wanted = {own_words(code, *each) for each in (*BOTH, *CHANGING)}
    assert wanted <= texts(body), wanted - texts(body)


def test_no_english_is_left_on_either_form(clinic, dairy, manager, make_user, read_in):
    gone = make_user("gone", "client_services", first_name="Lee", last_name="Example")
    Client.objects.filter(pk=clinic.pk).update(parent=dairy, account_owner=gone, is_active=False)
    type(gone).objects.filter(pk=gone.pk).update(is_active=False)
    records = {clinic.name, dairy.name, clinic.notes, "*", "---------"}
    records |= {name for _code, name in US_STATES}
    urls = (NEW, edit_url(clinic))
    english = {url: main_part(read_in("en", manager).get(url))[1] for url in urls}
    assert "Lee Example, inactive" in texts(english[urls[1]])
    for code in CHOSEN:
        client = read_in(code, manager)
        for url in urls:
            left = left_in_english(english[url], main_part(client.get(url))[1], records)
            assert left <= {text for text, same in SAME if same == code}, (code, url)


@pytest.mark.parametrize("code", EVERY)
def test_an_inactive_organization_and_an_owner_who_left(clinic, manager, make_user, read_in, code):
    gone = make_user("gone", "client_services", first_name="Lee", last_name="{name} Example")
    Client.objects.filter(pk=clinic.pk).update(account_owner=gone, is_active=False)
    type(gone).objects.filter(pk=gone.pk).update(is_active=False)
    client = read_in(code, manager)
    # The notice describes the organization as stored, also after a refused save.
    for page in (client.get(edit_url(clinic)), client.post(edit_url(clinic), {"is_active": "on"})):
        body = main_part(page)[1]
        assert {own_words(code, "Inactive", STATUS), own_words(code, INACTIVE)} <= texts(body)
    owner = own_words(code, "{name}, inactive", "account owner")
    body = main_part(client.get(edit_url(clinic)))[1]
    assert owner.replace("{name}", "Lee {name} Example") in texts(body)


@pytest.mark.parametrize("code", EVERY)
def test_what_a_new_organization_is_refused_for(clinic, dairy, manager, make_user, read_in, code):
    client = read_in(code, manager)
    typed = {"name": "Example North", "account_number": "EXN", "city": "Sampletown"}
    former = make_user("former", "client_services")
    type(former).objects.filter(pk=former.pk).update(is_active=False)
    for given, field, message in (
        ({"name": " "}, "name", "This field is required."),
        ({"name": "Example\0North"}, "name", NULL_CHARACTERS),
        ({"email": "front desk"}, "email", "Enter a valid email address."),
        ({"parent": 999999}, "parent", NOT_OFFERED),
        ({"account_owner": former.pk}, "account_owner", NOT_OFFERED),
        # The model's own refusal, found while the form is checked.
        ({"account_number": clinic.account_number}, None, CODE_TAKEN),
    ):
        page = client.post(NEW, {**typed, **given})
        assert errors_of(page, field, code) == [own_words(code, message)]
        assert 'value="Sampletown"' in main_part(page)[1]  # what was typed is still there
    page = client.post(NEW, {**typed, "organization_type": "circus"})
    wanted = "Select a valid choice. %(value)s is not one of the available choices."
    assert errors_of(page, "organization_type", code) == [
        own_words(code, wanted) % {"value": "circus"}
    ]
    page = client.post(NEW, {**typed, "name": "x" * 161})
    with translation.override(code):
        wanted = shown(str(TOO_LONG % {"limit_value": 160, "show_value": 161}))
    assert ("Ensure" in wanted) is (code == "en")
    assert errors_of(page, "name", code) == [wanted]
    assert Client.objects.count() == 2


@pytest.mark.parametrize("code", EVERY)
def test_what_a_change_is_refused_for(clinic, dairy, manager, read_in, code):
    client, url = read_in(code, manager), edit_url(clinic)
    page = client.post(url, changes(clinic))
    assert errors_of(page, None, code) == [own_words(code, services.UNCHANGED)]
    page = client.post(url, changes(clinic, city="Sampletown", reason=" "))
    assert errors_of(page, "reason", code) == [own_words(code, "This field is required.")]
    page = client.post(url, changes(clinic, account_number=dairy.account_number))
    assert errors_of(page, None, code) == [own_words(code, CODE_TAKEN)]

    Client.objects.filter(pk=dairy.pk).update(parent=clinic)
    page = client.post(url, changes(clinic, parent=dairy.pk))
    assert errors_of(page, "parent", code) == [own_words(code, services.OWN_GROUP)]
    # Two others in a loop, which only a write that bypassed the services leaves.
    other = Client.objects.create(name="Example Group", parent=dairy)
    Client.objects.filter(pk=dairy.pk).update(parent=other)
    page = client.post(url, changes(clinic, parent=dairy.pk))
    assert errors_of(page, "parent", code) == [own_words(code, services.LOOPED_GROUP)]

    # Changed meanwhile: said once, whether the service or the form's own check finds it.
    Client.objects.filter(pk=clinic.pk).update(revision=5)
    for given in ({"city": "Sampletown"}, {"parent": 999999}):
        page = client.post(url, changes(clinic, **given))
        assert errors_of(page, None, code) == [own_words(code, services.CHANGED)]
        assert REASON in main_part(page)[1]
    # The hidden revision, gone or unreadable: nothing shows that the form is current.
    for revision in ("", "five"):
        page = client.post(url, changes(clinic, city="Sampletown", expected_revision=revision))
        assert errors_of(page, None, code) == [own_words(code, services.CHANGED)]
        assert list(page.context["form"].errors) == ["__all__"]
    clinic.refresh_from_db()
    assert (clinic.city, clinic.parent, clinic.revision) == ("Exampleville", None, 5)
    assert not AuditEvent.objects.exists()


@pytest.mark.parametrize("code", EVERY)
def test_a_save_at_the_same_moment_is_refused_in_the_persons_language(
    clinic, manager, make_user, read_in, code
):
    """Another person's save comes between the form's checks and the service's."""
    client = read_in(code, manager)
    given = {"name": "Example North", "account_number": clinic.account_number}
    with (
        patch.object(ClientForm, "_post_clean"),
        patch.object(Client, "full_clean"),
    ):
        page = client.post(NEW, given)
    assert errors_of(page, None, code) == [own_words(code, CODE_TAKEN)]

    owner = make_user("owner", "client_services")
    role = Group.objects.get(name="client_services")
    held = services.hold_owners

    def leaves(owners):
        owner.groups.remove(role)
        return held(owners)

    with patch.object(services, "hold_owners", leaves):
        page = client.post(NEW, {"name": "Example North", "account_owner": owner.pk})
    assert services.OWNER_REFUSED not in main_part(page)[1] or code == "en"
    wanted = own_words(code, services.OWNER_REFUSED)
    with translation.override(code):
        assert [shown(str(each)) for each in page.context["form"].errors["account_owner"]] == [
            wanted
        ]
    assert wanted in shown(main_part(page)[1])
    assert Client.objects.get() == clinic


def test_what_is_typed_is_stored_the_same_in_every_language(manager, read_in):
    typed = {
        "name": "Example Farm (2)",
        "organization_type": "producer",
        "phone": "(555) 010-0109",
        "state": "NY",
        "notes": "Gate <2>",
    }
    stored = []
    for code in EVERY:
        client, own = read_in(code, manager), {"account_number": f"EXF-{code}"}
        assert client.post(NEW, {**typed, **own}).status_code == 302
        made = Client.objects.get(**own)
        change = changes(made, organization_type="producer", city="Sampletown")
        assert client.post(edit_url(made), change).status_code == 302
        created, updated = AuditEvent.objects.filter(object_id=str(made.pk)).order_by("occurred_at")
        assert (created.action, updated.action, updated.reason) == (
            "client.created",
            "client.updated",
            REASON,
        )
        assert created.after == updated.before
        apart = {"id": None, "account_number": None}
        stored.append([{**state, **apart} for state in (updated.before, updated.after)])
    assert all(each == stored[0] for each in stored)
    before, after = stored[0]
    assert {**before, **typed} == before
    assert after == {**before, "city": "Sampletown", "revision": 2}


def test_the_dialog_says_the_forms_language(clinic, manager, read_in):
    client = read_in("ar", manager)
    for url in (NEW, edit_url(clinic)):
        body = client.get(url, headers=DIALOG).content.decode()
        assert "<html" not in body and re.search(r'<section lang="ar"[^>]* data-vr-form-page', body)


def test_a_label_reads_in_the_language_active_when_the_form_is_drawn(clinic, manager, read_in):
    """The labels are declared once for the process: one person's language never stays in them."""
    for code in ("ar", "en", "fr"):
        body = main_part(read_in(code, manager).get(edit_url(clinic)))[1]
        wanted = {"Reason for change", "Street address", "Account owner"}
        assert {own_words(code, text) for text in wanted} <= texts(body)
        assert own_words(code, "Animal owner", "organization type") in texts(body)
    assert ClientEditForm.base_fields["reason"].label == "Reason for change"
    assert Client._meta.get_field("address_line1").verbose_name == "Street address"


def test_the_other_forms_of_an_organization_stay_in_english_and_say_so(
    clinic, pat, manager, make_user, read_in
):
    """They share the help under a reason, the address and a refusal with this form."""
    account = make_user("clinic-portal", client=clinic)
    site = clinic.sites.create(name="Office", kind="office")
    client = read_in("fr", manager)
    contact = reverse("clients:contact-edit", args=[clinic.pk, pat.pk])
    for url, words in (
        (contact, {"Reason for change", REASON_HELP, "Save changes"}),
        (
            reverse("clients:site-edit", args=[clinic.pk, site.pk]),
            {"Street address", "City", "State", "ZIP code", REASON_HELP},
        ),
        (
            reverse("clients:portal-access-edit", args=[clinic.pk, account.pk]),
            {"Linked contact", "Save access"},
        ),
    ):
        tag, body = main_part(client.get(url))
        assert 'lang="en"' in tag and words <= texts(body), words - texts(body)
    given = {"name": pat.name, "role": pat.role, "email": pat.email, "is_active": "on"}
    page = client.post(contact, {**given, "expected_revision": 1, "reason": REASON})
    assert 'lang="en"' in main_part(page)[0]
    assert errors_of(page, None, "en") == [services.UNCHANGED]
    with translation.override("fr"):
        assert page.context["form"].non_field_errors() == [services.UNCHANGED]
