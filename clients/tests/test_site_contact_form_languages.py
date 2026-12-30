"""The forms that add or change an organization's site and contact in the person's language
(core.language): their titles, sections, fields, help, choices, buttons, notices, history and every
refusal a person can meet are translated, while names, codes, numbers, addresses, instructions and
reasons stay as entered. A listed role is stored as its English text and shown in each language."""

import re
from unittest.mock import patch

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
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
from animals.models import AnimalGroup, Species
from clients import premises, services
from clients.forms import ContactForm, SiteForm
from clients.models import REACHABLE, ClientContact, ClientSite, PortalAccess
from clients.services import create_site, update_contact, update_site
from clients.wording import DEMO_NOTICES, NUMBER_NAMES, RESPONSIBILITY_NAMES, ROLE_NAMES, SITE_KINDS
from core.forms import NULL_CHARACTERS, REASON_HELP
from core.models import AuditEvent
from core.vocabulary import US_STATES
from core.widgets import OTHER, UNDESCRIBED

pytest_plugins = ["accessions.tests.language_fixtures"]
pytestmark = pytest.mark.django_db

EVERY = ["en", *CHOSEN]
DIALOG = {"X-VR-Form": "1", "HX-Request": "true"}
REASON = "Moved (unit 2)."
PIN = premises.demonstration_number("ZZ1268")
OTHER_PIN = premises.demonstration_number("ZZ2648")
LID = "ZZ1009"
NOT_LISTED = "Select a valid choice. %(value)s is not one of the available choices."
SITE_CODE_TAKEN = "Another site of this organization already uses this code."
PIN_TAKEN = (
    "Another active site of this organization already has this premises identification number."
)
LID_TAKEN = "Another active site of this organization already has this location identifier."
DEACTIVATE = "Deactivate a contact who has left; the record and its history are kept."
SITE_GONE = "This site is inactive. Its records and history are kept."
# Written the same in these languages.
SAME = {
    ("Site", "fr"),
    ("Corrections", "fr"),
    ("General", "es"),
    ("Status", "id"),
    ("Email", "id"),
}
SITE = (
    ("Client organizations", None),
    ("Site", None),
    ("Site name", None),
    ("Site code", None),
    (
        "The laboratory's short code for this site. Unique within the organization when given.",
        None,
    ),
    ("Kind", None),
    *((str(name), "site kind") for name in SITE_KINDS.values()),
    ("Address and phone", None),
    ("Street address", None),
    ("Suite, building or PO box", None),
    ("City", "address"),
    ("State", "address"),
    ("ZIP code", None),
    ("Phone", None),
    ("Premises numbers", None),
    ("Premises identification number (PIN)", None),
    ("Location identifier (LID)", None),
    *((str(SiteForm.base_fields[name].help_text), None) for name in NUMBER_NAMES),
    ("Instructions", "client site"),
    ("Internal instructions", None),
    (str(SiteForm.base_fields["instructions"].help_text), None),
)
CONTACT = (
    ("Client organizations", None),
    (REACHABLE, None),
    ("Name", None),
    ("Role", None),
    ("What the laboratory contacts this person about.", None),
    ("Not recorded", None),
    *((str(name), "contact role") for name in ROLE_NAMES.values()),
    ("Other…", None),
    ("Other value", None),
    ("Describe", None),
    ("Email", None),
    ("Phone", None),
    ("Responsibilities", None),
    (str(ContactForm.base_fields["responsibilities"].help_text), None),
    *((str(name), "contact responsibility") for name in RESPONSIBILITY_NAMES.values()),
    ("Sites served", None),
    ("Leave all clear when the contact serves the whole organization.", None),
)
CHANGING = (("Reason for change", None), (REASON_HELP, None), ("Save changes", None))


def own_words(code, text, context=None):
    """`text` in the language `code`, which must have words of its own for it."""
    own = in_words(code, text, context)
    assert (own == text) is (code == "en" or (text, code) in SAME), f"{code}: {text!r}"
    return shown(own)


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


def new_site(organization):
    return reverse("clients:site-create", args=[organization.pk])


def new_contact(organization):
    return reverse("clients:contact-create", args=[organization.pk])


def edit_site(site):
    return reverse("clients:site-edit", args=[site.client_id, site.pk])


def edit_contact(contact):
    return reverse("clients:contact-edit", args=[contact.client_id, contact.pk])


def site_changes(site, **given):
    return {
        "expected_revision": site.revision,
        "name": site.name,
        "code": site.code,
        "kind": site.kind,
        "premises_number": site.premises_number,
        "location_identifier": site.location_identifier,
        "is_active": "on",
        "reason": REASON,
        **given,
    }


def contact_changes(contact, **given):
    return {
        "expected_revision": contact.revision,
        "name": contact.name,
        "role": contact.role,
        "email": contact.email,
        "is_active": "on",
        "reason": REASON,
        **given,
    }


@pytest.fixture
def manager(make_user):
    return make_user("manager", "client_services", first_name="Dana", last_name="Example")


@pytest.fixture
def farm(clinic, manager):
    """A premises whose two numbers are the demonstration's."""
    return create_site(
        actor=manager,
        client_id=clinic.pk,
        name="North barn",
        code="NORTH",
        kind="premises",
        premises_number=PIN,
        location_identifier=LID,
        premises_demo=True,
    )


def in_the_language(page, code, title):
    """The page's body: the page says that it is in the language `code` and has `title`."""
    tag, body = main_part(page)
    assert (f'lang="{code}"' in tag) is (code != "en") and 'lang="en"' not in tag
    assert f"<title>{title} · " in page.content.decode()
    return body


@pytest.mark.parametrize("code", EVERY)
def test_the_forms_that_add_a_site_and_a_contact(clinic, farm, manager, read_in, code):
    client = read_in(code, manager)
    for url, title, wanted in (
        (new_site(clinic), "Add site", SITE),
        (new_contact(clinic), "Add contact", CONTACT),
    ):
        title = own_words(code, title)
        body = in_the_language(client.get(url), code, title)
        assert re.search(rf"<h1[^>]*>\s*{re.escape(title)}\s*</h1>", body)
        assert re.search(rf"<button[^>]*>\s*{re.escape(title)}\s*</button>", body)
        words = {own_words(code, *each) for each in wanted}
        assert words <= texts(body), words - texts(body)
        assert own_words(code, "Reason for change") not in texts(body)


@pytest.mark.parametrize("code", EVERY)
def test_the_forms_that_change_a_site_and_a_contact(clinic, farm, pat, manager, read_in, code):
    type(clinic).objects.filter(pk=clinic.pk).update(name="Clinic {site} <2>")
    ClientSite.objects.filter(pk=farm.pk).update(name="<b>Barn</b> {2} (3)")
    ClientContact.objects.filter(pk=pat.pk).update(name="<b>Barn</b> {2} (3)")
    client, safe = read_in(code, manager), "&lt;b&gt;Barn&lt;/b&gt; {2} (3)"
    record = reverse("clients:client-detail", args=[clinic.pk])
    for url, name, wanted in (
        (
            edit_site(farm),
            "{site}",
            (
                *SITE,
                *CHANGING,
                ("Status", None),
                ("Active", "client site status"),
                ("Change record", None),
                (
                    "Clear when the organization no longer works from this site. Its records and "
                    "history are kept; it is no longer offered for portal access.",
                    None,
                ),
            ),
        ),
        (
            edit_contact(pat),
            "{contact}",
            (*CONTACT[2:], *CHANGING, ("Active", "contact status")),
        ),
    ):
        text = own_words(code, f"Edit {name}")
        body = in_the_language(client.get(url), code, text.replace(name, safe))
        # The name stays as entered and is set apart, so that it keeps its order right to left.
        apart = f'<span class="vr-id-text">{safe}</span>'
        assert f'<h1 class="vr-page-title">{text.replace(name, apart)}</h1>' in body
        organization = '<span class="vr-id-text">Clinic {site} &lt;2&gt;</span>'
        assert f'<a href="{record}">{organization}</a>' in body and "<b>Barn" not in body
        words = {own_words(code, *each) for each in wanted}
        assert words <= texts(body), words - texts(body)
    assert f"{own_words(code, REACHABLE)} {own_words(code, DEACTIVATE)}" in shown(body)


def test_no_english_is_left_on_any_of_the_forms(clinic, farm, pat, manager, read_in):
    gone = ClientSite.objects.create(client=clinic, name="Old office", code="OLD", is_active=False)
    pat.sites.set([farm, gone])
    update_contact(
        actor=manager,
        contact_id=pat.pk,
        expected_revision=1,
        reason=REASON,
        phone="555-0144",
    )
    update_site(
        actor=manager,
        site_id=farm.pk,
        expected_revision=1,
        reason=REASON,
        premises_number=OTHER_PIN,
        is_active=False,
    )
    records = {clinic.name, farm.name, pat.name, REASON, "Dana Example", "*", "---------"}
    records |= {"North barn (NORTH)", "Old office (OLD)", OTHER_PIN}
    records |= {name for _code, name in US_STATES}
    urls = (new_site(clinic), new_contact(clinic), edit_site(farm), edit_contact(pat))
    client = read_in("en", manager)
    english = {url: main_part(client.get(url))[1] for url in urls}
    assert "Client contact updated" in texts(english[urls[3]])
    assert {"Site created", "Site updated", SITE_GONE} <= texts(english[urls[2]])
    for code in CHOSEN:
        client = read_in(code, manager)
        for url in urls:
            left = left_in_english(english[url], main_part(client.get(url))[1], records)
            assert left <= {text for text, same in SAME if same == code}, (code, url)


@pytest.mark.parametrize("code", EVERY)
def test_the_notices_of_a_site(clinic, farm, manager, read_in, code):
    """Which numbers are the demonstration's, as shown, and that the site is inactive."""
    client, url = read_in(code, manager), edit_site(farm)
    label = own_words(code, "Demonstration values")
    both, pin_only, lid_only = (
        own_words(code, str(DEMO_NOTICES[names]))
        for names in (
            ("premises_number", "location_identifier"),
            ("premises_number",),
            ("location_identifier",),
        )
    )
    for typed, wanted in (
        ({}, both),
        ({"location_identifier": "ZZ1010"}, pin_only),
        ({"premises_number": OTHER_PIN}, lid_only),
    ):
        page = client.post(url, site_changes(farm, **typed, reason=" "))
        assert {label, wanted} <= texts(main_part(page)[1])
        assert len({both, pin_only, lid_only} & texts(main_part(page)[1])) == 1
    page = client.post(
        url, site_changes(farm, premises_number="", location_identifier="", reason=" ")
    )
    assert label not in texts(main_part(page)[1])
    ClientSite.objects.filter(pk=farm.pk).update(is_active=False)
    for page in (client.get(url), client.post(url, site_changes(farm, reason=" "))):
        wanted = {own_words(code, "Inactive", "client site status"), own_words(code, SITE_GONE)}
        assert wanted <= texts(main_part(page)[1])


@pytest.mark.parametrize("code", EVERY)
def test_the_history_of_a_site_and_of_a_contact(clinic, farm, pat, manager, read_in, code):
    update_site(
        actor=manager,
        site_id=farm.pk,
        expected_revision=1,
        reason=REASON,
        premises_number=OTHER_PIN,
    )
    given = {"actor": manager, "contact_id": pat.pk, "expected_revision": 1, "reason": REASON}
    update_contact(**given, phone="555-0144")
    client = read_in(code, manager)
    body = main_part(client.get(edit_site(farm)))[1].split('id="site-history-heading"', 1)[1]
    label = own_words(code, "Premises identification number (PIN)")
    invented = f"{PIN} {own_words(code, '(demonstration value)')}"
    assert f'<th scope="row">{label}</th><td><del class="vr-prior">{invented}</del></td>' in body
    assert f"<td>{OTHER_PIN}</td>" in body and f"<bdi>{REASON}</bdi>" in body
    wanted = {own_words(code, text) for text in ("Site created", "Site updated")}
    assert wanted <= texts(body)
    body = main_part(client.get(edit_contact(pat)))[1].split('id="contact-history-heading"', 1)[1]
    assert own_words(code, "Client contact updated") in texts(body)
    assert f"<bdi>{REASON}</bdi>" in body


@pytest.mark.parametrize("code", EVERY)
def test_what_a_site_is_refused_for(clinic, farm, manager, read_in, code):
    client = read_in(code, manager)
    typed = {"name": "South barn", "kind": "premises", "city": "Sampletown"}
    wrong = PIN[:-1] + ("A" if PIN[-1] != "A" else "B")
    pin, lid = "premises_number", "location_identifier"
    for given, field, message in (
        ({"name": " "}, "name", "This field is required."),
        ({"name": "South\0barn"}, "name", NULL_CHARACTERS),
        ({"code": "north"}, None, SITE_CODE_TAKEN),
        ({pin: PIN}, None, PIN_TAKEN),
        ({lid: LID}, None, LID_TAKEN),
        ({pin: "ZZ12"}, pin, premises.PIN_LENGTH_MESSAGE),
        ({pin: "ZZ-1268"}, pin, premises.PIN_CHARACTERS),
        ({pin: "ZZ12O84"}, pin, premises.PIN_O_OR_I),
        ({pin: wrong}, pin, premises.PIN_CHECK),
        ({lid: "ZZ100"}, lid, premises.LID_LENGTH_MESSAGE),
        ({lid: "Z01009"}, lid, premises.LID_CODE),
        ({lid: "ZZ1O09"}, lid, premises.LID_O_OR_I),
        ({pin: OTHER_PIN, "kind": "office"}, pin, services.NUMBERS_NEED_PREMISES),
    ):
        page = client.post(new_site(clinic), {**typed, **given})
        assert errors_of(page, field, code) == [own_words(code, message)]
        assert 'value="Sampletown"' in main_part(page)[1]  # what was typed is still there
    page = client.post(new_site(clinic), {**typed, "kind": "barn"})
    assert errors_of(page, "kind", code) == [own_words(code, NOT_LISTED) % {"value": "barn"}]
    assert ClientSite.objects.get() == farm


@pytest.mark.parametrize("code", EVERY)
def test_what_a_change_of_a_site_is_refused_for(clinic, farm, manager, read_in, code):
    client, url = read_in(code, manager), edit_site(farm)
    page = client.post(url, site_changes(farm))
    assert errors_of(page, None, code) == [own_words(code, services.UNCHANGED)]
    page = client.post(url, site_changes(farm, city="Sampletown", reason=" "))
    assert errors_of(page, "reason", code) == [own_words(code, "This field is required.")]
    # A form drawn by an earlier release does not send the numbers, which the site still holds.
    older = site_changes(farm, kind="office")
    del older["premises_number"], older["location_identifier"]
    page = client.post(url, older)
    wanted = "Premises numbers belong to a site of kind Farm, ranch or premises."
    assert errors_of(page, None, code) == [own_words(code, wanted)]

    species = Species.objects.create(code="CATTLE", common_name="Cattle", group="bovine")
    AnimalGroup.objects.create(
        number="GR-000001",
        client=clinic,
        premises=farm,
        species=species,
        name="Heifers",
        kind="lot",
        created_by=manager,
    )
    given = {"kind": "office", "premises_number": "", "location_identifier": ""}
    page = client.post(url, site_changes(farm, **given))
    assert errors_of(page, "kind", code) == [own_words(code, services.SITE_HAS_GROUP)]

    ClientSite.objects.filter(pk=farm.pk).update(revision=5)
    changed = [own_words(code, services.SITE_CHANGED)]
    page = client.post(url, site_changes(farm, city="Sampletown"))
    assert errors_of(page, None, code) == changed and REASON in main_part(page)[1]
    # The hidden revision, gone or unreadable: nothing shows that the form is current.
    for revision in ("", "five"):
        page = client.post(url, site_changes(farm, city="Sampletown", expected_revision=revision))
        assert errors_of(page, None, code) == changed
        assert list(page.context["form"].errors) == ["__all__"]
    farm.refresh_from_db()
    assert (farm.kind, farm.city, farm.revision) == ("premises", "", 5)
    assert not AuditEvent.objects.filter(action="site.updated").exists()


@pytest.mark.parametrize("code", EVERY)
def test_what_a_contact_is_refused_for(clinic, dairy, farm, pat, manager, read_in, code):
    client = read_in(code, manager)
    elsewhere = ClientSite.objects.create(client=dairy, name="Their barn")
    typed = {"name": "Lee Example", "phone": "555-0144"}
    not_offered = in_words(code, NOT_LISTED) % {"value": elsewhere.pk}
    for given, field, message in (
        ({"name": ""}, "name", own_words(code, "This field is required.")),
        ({"phone": ""}, None, own_words(code, REACHABLE)),
        ({"email": "front desk"}, "email", own_words(code, "Enter a valid email address.")),
        ({"role": OTHER}, "role", own_words(code, UNDESCRIBED)),
        ({"sites": [elsewhere.pk]}, "sites", shown(not_offered)),
        (
            {"responsibilities": ["sales"]},
            "responsibilities",
            own_words(code, NOT_LISTED) % {"value": "sales"},
        ),
    ):
        page = client.post(new_contact(clinic), {**typed, **given})
        assert errors_of(page, field, code) == [message]
    assert ClientContact.objects.get() == pat

    url = edit_contact(pat)
    page = client.post(url, contact_changes(pat))
    assert errors_of(page, None, code) == [own_words(code, services.UNCHANGED)]
    # A site is closed between the form's checks and the service's.
    held = services._served_sites

    def closes(contact, sites):
        ClientSite.objects.filter(pk=farm.pk).update(is_active=False, name="Barn <2> 100%")
        return held(contact, sites)

    with patch.object(services, "_served_sites", closes):
        page = client.post(url, contact_changes(pat, sites=[farm.pk]))
    with translation.override(code):
        [error] = page.context["form"].errors["sites"]
    wanted = in_words(code, services.SITE_INACTIVE) % {"site": "Barn <2> 100%"}
    assert str(error) == wanted and (wanted == "Barn <2> 100% is inactive.") is (code == "en")
    ClientContact.objects.filter(pk=pat.pk).update(revision=5)
    changed = [own_words(code, services.CONTACT_CHANGED)]
    for revision in (1, "", "five"):
        page = client.post(url, contact_changes(pat, name="Typed", expected_revision=revision))
        assert errors_of(page, None, code) == changed
        # The title keeps the name on record.
        assert pat.name in shown(re.search(r"<h1.*?</h1>", main_part(page)[1], re.S).group())
    assert not AuditEvent.objects.filter(object_type="clients.clientcontact").exists()


@pytest.mark.parametrize("code", EVERY)
def test_a_role_is_stored_as_listed_and_shown_in_the_language(
    clinic, pat, manager, make_user, read_in, code
):
    client = read_in(code, manager)
    given = {"name": "Lee Example", "phone": "555-0144"}
    for name, role in (("Lee Example", "Primary contact"), ("Kim Example", "Kennel <lead>")):
        chosen = {"role": role} if role in ROLE_NAMES else {"role": OTHER, "role_other": role}
        assert (
            client.post(new_contact(clinic), {**given, "name": name, **chosen}).status_code == 302
        )
        assert ClientContact.objects.get(name=name).role == role
    primary = own_words(code, "Primary contact", "contact role")
    kennel = ClientContact.objects.get(name="Kim Example")
    body = main_part(client.get(edit_contact(ClientContact.objects.get(name="Lee Example"))))[1]
    chosen = re.search(r"<option value=\"Primary contact\"[^>]*selected[^>]*>([^<]+)", body)
    assert shown(chosen[1]).strip() == primary
    body = main_part(client.get(edit_contact(kennel)))[1]
    assert 'value="Kennel &lt;lead&gt;"' in body and f'<option value="{OTHER}" selected' in body

    account = make_user("clinic-portal", client=clinic)
    PortalAccess.objects.create(user=account, client=clinic, whole_organization=True)
    record = main_part(client.get(reverse("clients:client-detail", args=[clinic.pk])))[1]
    home = main_part(read_in(code, account).get(reverse("portal:home")))[1]
    for body in (record, home):
        wanted = {primary, "Kennel <lead>", own_words(code, "Billing", "contact role")}
        assert wanted <= texts(body), wanted - texts(body)


def test_what_is_typed_is_stored_the_same_in_every_language(clinic, dairy, manager, read_in):
    typed = {"name": "Barn (2)", "kind": "premises", "state": "NY", "instructions": "Gate <2>"}
    person = {"name": "Lee Example", "phone": "(555) 010-0109", "role": "Billing"}
    person["responsibilities"] = ["results", "ordering"]
    sites, contacts = [], []
    for code in EVERY:
        client = read_in(code, manager)
        given = {**typed, "code": f"B-{code}"}
        assert client.post(new_site(clinic), given).status_code == 302
        site = ClientSite.objects.get(code=given["code"])
        change = {**site_changes(site), **given, "city": "Sampletown"}
        assert client.post(edit_site(site), change).status_code == 302
        assert client.post(new_contact(dairy), person).status_code == 302
        contact = ClientContact.objects.latest("pk")
        change = {**contact_changes(contact), **person, "email": "lee@example.invalid"}
        assert client.post(edit_contact(contact), change).status_code == 302
        for made, kept in ((site, sites), (contact, contacts)):
            label = made._meta.label_lower
            events = AuditEvent.objects.filter(object_type=label, object_id=str(made.pk))
            created, updated = events.order_by("occurred_at")
            assert created.after == updated.before and updated.reason == REASON
            apart = {"id": None, "code": None}
            kept.append([{**state, **apart} for state in (updated.before, updated.after)])
    for kept in (sites, contacts):
        assert all(each == kept[0] for each in kept)
    assert contacts[0][0]["role"] == "Billing"
    assert contacts[0][0]["responsibilities"] == ["ordering", "results"]


def test_the_dialog_says_the_forms_language(clinic, farm, pat, manager, read_in):
    client = read_in("ar", manager)
    for url in (new_site(clinic), edit_site(farm), new_contact(clinic), edit_contact(pat)):
        body = client.get(url, headers=DIALOG).content.decode()
        assert "<html" not in body and re.search(r'<section lang="ar"[^>]* data-vr-form-page', body)


def test_a_site_to_choose_keeps_its_order_and_says_that_it_is_inactive(
    clinic, farm, pat, manager, read_in
):
    gone = ClientSite.objects.create(
        client=clinic, name="{name} office <2>", code="OLD", is_active=False
    )
    pat.sites.add(gone)
    body = main_part(read_in("ar", manager).get(edit_contact(pat)))[1]
    assert '<span class="vr-id-text">North barn (NORTH)</span>' in body
    apart = '<span class="vr-id-text">{name} office &lt;2&gt; (OLD)</span>'
    wanted = own_words("ar", "{name}, inactive", "client site").replace("{name}", apart, 1)
    assert f"<span>{wanted}</span>" in body


def test_the_words_add_no_queries(clinic, farm, pat, manager, read_in):
    def asked(code, url):
        client = read_in(code, manager)
        client.get(url)
        with CaptureQueriesContext(connection) as queries:
            assert client.get(url).status_code == 200
        return len(queries)

    for url in (edit_site(farm), edit_contact(pat)):
        assert asked("ar", url) == asked("en", url)


def test_a_label_reads_in_the_language_active_when_the_form_is_drawn(
    clinic, farm, pat, manager, read_in
):
    """The labels are declared once for the process: one person's language never stays in them."""
    for code in ("ar", "en", "fr"):
        client = read_in(code, manager)
        assert own_words(code, "Site name") in texts(main_part(client.get(edit_site(farm)))[1])
        body = main_part(client.get(edit_contact(pat)))[1]
        wanted = {("Other…", None), ("Describe", None), ("Primary contact", "contact role")}
        assert {own_words(code, *each) for each in wanted} <= texts(body)


def test_the_language_changes_no_permission(clinic, farm, pat, make_user, read_in):
    urls = (new_site(clinic), edit_site(farm), new_contact(clinic), edit_contact(pat))
    for user in (make_user("reader", "billing"), make_user("clinic-portal", client=clinic)):
        client = read_in("fr", user)
        for url in urls:
            assert client.get(url).status_code == client.post(url, {}).status_code == 403


def test_the_form_of_portal_access_stays_in_english_and_says_so(
    clinic, farm, manager, make_user, read_in
):
    """It shares the sites to choose with the form of a contact."""
    ClientSite.objects.filter(pk=farm.pk).update(is_active=False)
    account = make_user("clinic-portal", client=clinic)
    access = PortalAccess.objects.create(user=account, client=clinic)
    access.sites.add(farm)
    url = reverse("clients:portal-access-edit", args=[clinic.pk, account.pk])
    page = read_in("fr", manager).get(url)
    tag, body = main_part(page)
    wanted = {"Listed sites", "North barn (NORTH), inactive", "Save access", REASON_HELP}
    assert 'lang="en"' in tag and wanted <= texts(body), wanted - texts(body)
    given = {"scope": "sites", "sites": [farm.pk], "expected_revision": 7, "reason": REASON}
    page = read_in("fr", manager).post(url, given)
    wanted = "This account's portal access changed. Reload and review the current access."
    assert errors_of(page, None, "fr") == [wanted]
