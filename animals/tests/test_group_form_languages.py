"""The form that adds or changes an animal group in the person's language (core.language): its
titles, sections, fields, help, choices, buttons, notices, the premises it offers and every refusal
a person can meet are translated, while names, codes, numbers and reasons stay as entered."""

import re
from html import escape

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
from animals import groups
from animals.group_selectors import client_option, site_option
from animals.groups import create_group, update_group
from animals.models import AnimalGroup, Species
from animals.services import NO_CHANGE
from animals.wording import GROUP_KIND_NAMES
from clients.models import Client, ClientSite
from core.models import AuditEvent

pytest_plugins = ["accessions.tests.language_fixtures"]
pytestmark = pytest.mark.django_db

EVERY = ["en", *CHOSEN]
DIALOG = {"X-VR-Form": "1", "HX-Request": "true"}
NEW = "/animals/groups/new/"
REASON = "Moved (unit 2)."
REQUIRED = "This field is required."
NOT_OFFERED = "Select a valid choice. That choice is not one of the available choices."
INACTIVE = "This group stays on past accessions. Reactivate it to use it on new ones."
CONFIRM = "This is a different group: save anyway"
FOUND = (
    "This organization already has an active group with this name at this premises: {groups}.",
    "This organization already has active groups with this name at this premises: {groups}.",
)
ADVICE = (
    "Use that group on submissions. If this is a different group, tick the box at the end of the "
    "form and save again.",
    "Use one of those groups on submissions. If this is a different group, tick the box at the "
    "end of the form and save again.",
)
# Written the same in these languages.
SAME = {("Lot", "fr"), ("Lot", "id")}
FIELDS = (
    ("Group", "animal group"),
    ("Group name", None),
    ("Group kind", None),
    ("Species", "one animal"),
    ("Production class", None),
    ("Choose a premises", None),
    ("Choose a species", None),
    ("Use the client's name or identifier for this group. Leave out personal details.", None),
    ("As the client describes it, if known.", None),
    *((str(name), "animal group") for name in GROUP_KIND_NAMES.values()),
)
ANY_CLIENT = (
    ("Client organization and premises", None),
    ("Search by client, site, code, PIN or LID. The client stays with the group.", None),
)
ONE_CLIENT = (("Premises", None), ("Choose a premises of this organization.", None))
CHANGING = (
    ("Active", "animal group status"),
    ("Clear to stop offering this group. Earlier records stay.", None),
    ("Change record", None),
    ("Reason for change", None),
    ("Kept with the change in the record's history. Leave out personal details.", None),
    ("Save changes", None),
)


def own_words(code, text, context=None):
    """`text` in the language `code`, which must have words of its own for it."""
    own = in_words(code, text, context)
    assert (own == text) is (code == "en" or (text, code) in SAME), f"{code}: {text!r}"
    return shown(own)


def link_to(group):
    url = reverse("animal:group-detail", args=[group.pk])
    return (
        f'<span class="vr-id-text"><a href="{url}">{group.number} {escape(group.name)}</a></span>'
    )


def said(code, *taken):
    """The notice's two paragraphs in the language `code`, which name the groups `taken`."""
    with translation.override(code):
        comma = translation.gettext(", ")
        forms = [translation.ngettext(*each, len(taken)) for each in (FOUND, ADVICE)]
    assert (forms == [each[len(taken) > 1] for each in (FOUND, ADVICE)]) is (code == "en")
    found, advice = forms
    found = found.replace("{groups}", comma.join(map(link_to, taken)))
    return f'<p class="mb-1">{found}</p>', f'<p class="mb-0">{advice}</p>'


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


def edit(group):
    return reverse("animal:group-edit", args=[group.pk])


@pytest.fixture
def farm(clinic):
    return ClientSite.objects.create(
        client=clinic, kind="premises", name="Cedar Field", code="CF", location_identifier="XY1234"
    )


@pytest.fixture
def typed(farm, chicken):
    return {
        "premises": farm.pk,
        "species": chicken.pk,
        "name": "Hill flock (2)",
        "kind": "flock",
        "production_class": "Layers",
    }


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


def changes(group, **given):
    return {
        "premises": group.premises_id,
        "species": group.species_id,
        "name": group.name,
        "kind": group.kind,
        "production_class": group.production_class,
        "expected_revision": group.revision,
        "is_active": "on",
        "reason": REASON,
        **given,
    }


def in_the_language(page, code, title):
    """The page's body: the page says that it is in the language `code` and has `title`."""
    tag, body = main_part(page)
    assert (f'lang="{code}"' in tag) is (code != "en") and 'lang="en"' not in tag
    assert f"<title>{title} · " in page.content.decode()
    return body


@pytest.mark.parametrize("code", EVERY)
def test_the_form_that_adds_a_group(farm, chicken, keeper, read_in, code):
    Client.objects.filter(pk=farm.client_id).update(name="Clinic {group} <2>")
    client = read_in(code, keeper)
    title, create = own_words(code, "New group"), own_words(code, "Create group")
    organization = '<span class="vr-id-text">Clinic {group} &lt;2&gt;</span>'
    for url, wanted, other in (
        (NEW, ANY_CLIENT, ONE_CLIENT),
        (f"{NEW}?client={farm.client_id}", ONE_CLIENT, ANY_CLIENT),
    ):
        body = in_the_language(client.get(url), code, title)
        assert re.search(rf"<h1[^>]*>\s*{re.escape(title)}\s*</h1>", body)
        assert re.search(rf"<button[^>]*>\s*{re.escape(create)}\s*</button>", body)
        words = {own_words(code, *each) for each in (*FIELDS, *wanted)}
        assert words <= texts(body), words - texts(body)
        assert not {own_words(code, *each) for each in other} & texts(body)
        assert not {own_words(code, *each) for each in CHANGING} & texts(body)
        assert (organization in body) is (wanted is ONE_CLIENT)


@pytest.mark.parametrize("code", EVERY)
def test_the_form_that_changes_a_group(group, keeper, read_in, code):
    AnimalGroup.objects.filter(pk=group.pk).update(name="<b>Barn</b> {2} (3)")
    safe = "&lt;b&gt;Barn&lt;/b&gt; {2} (3)"
    text = own_words(code, "Edit {group}")
    client = read_in(code, keeper)
    body = in_the_language(client.get(edit(group)), code, text.replace("{group}", safe))
    # The name stays as entered and is set apart, so that it keeps its order right to left.
    apart = f'<span class="vr-id-text">{safe}</span>'
    assert f'<h1 class="vr-page-title">{text.replace("{group}", apart)}</h1>' in body
    record = reverse("animal:group-detail", args=[group.pk])
    assert f'<a href="{record}">{apart}</a>' in body and "<b>Barn" not in body
    assert f'<span class="vr-id">{group.number}</span>' in body
    wanted = (*FIELDS, *ONE_CLIENT, *CHANGING, ("Groups", None), ("Edit", "breadcrumb"))
    # The premises and species the group has are chosen, so nothing asks to choose a premises.
    words = {own_words(code, *each) for each in wanted}
    assert words <= texts(body), words - texts(body)
    notice = own_words(code, INACTIVE)
    assert notice not in texts(body)
    AnimalGroup.objects.filter(pk=group.pk).update(is_active=False)
    for page in (client.get(edit(group)), client.post(edit(group), changes(group, reason=" "))):
        body = main_part(page)[1]
        assert {notice, own_words(code, "Inactive", "animal group status")} <= texts(body)


@pytest.mark.parametrize("code", EVERY)
def test_a_name_already_taken_names_the_groups_and_asks(group, typed, keeper, read_in, code):
    client = read_in(code, keeper)
    label, box = own_words(code, "Check group"), own_words(code, CONFIRM)
    help_text = "Another active group of this organization has this name at this premises."
    AnimalGroup.objects.filter(pk=group.pk).update(name="<b>Elm</b> {groups} %s")
    group.refresh_from_db()
    given = {**typed, "name": "<B>elm</B>  {groups} %s"}
    page = client.post(NEW, given)
    body = main_part(page)[1]
    assert all(paragraph in body for paragraph in said(code, group))
    assert {label, box, own_words(code, help_text)} <= texts(body)
    assert own_words(code, "Confirm", "form section") in texts(body)
    # What was typed is still there, and no name is read as markup or as a placeholder.
    assert f'value="{escape(given["name"])}"' in body and 'value="Layers"' in body
    assert "<b>Elm" not in body

    def confirm(page):
        token = page.context["form"]["confirm_duplicates_offered"].value()
        return {**given, "confirm_duplicates_offered": token, "confirm_duplicates": "on"}

    assert client.post(NEW, confirm(page)).status_code == 302
    twin = AnimalGroup.objects.exclude(pk=group.pk).get()
    # The notice names both groups with the name, in the language's plural.
    body = main_part(client.post(NEW, given))[1]
    assert all(paragraph in body for paragraph in said(code, group, twin))
    event = AuditEvent.objects.get(action="animal_group.created", object_id=str(twin.pk))
    assert event.after["confirmed_duplicate_of"] == [group.number]


def test_no_english_is_left_on_any_of_the_forms(group, typed, keeper, read_in):
    AnimalGroup.objects.filter(pk=group.pk).update(is_active=False)
    twin = create_group(
        actor=keeper,
        client_id=group.client_id,
        premises_id=group.premises_id,
        species_id=group.species_id,
        kind="lot",
        name="Hill flock (2)",
    )
    records = {"Example Clinic", "Chicken", "Elm pen", group.number, REASON, "*", "---------"}
    records |= {"Example Clinic (EXCLIN) · Cedar Field · LID XY1234 (CF)", "PIN", "LID"}
    records |= {f"{twin.number} {twin.name}"}

    def pages(code):
        client = read_in(code, keeper)
        yield client.get(NEW)
        yield client.get(f"{NEW}?client={group.client_id}")
        yield client.get(edit(group))
        yield client.post(NEW, typed)
        yield client.post(edit(group), changes(group, name="hill FLOCK (2)"))

    english = [main_part(page)[1] for page in pages("en")]
    assert "Check group" in texts(english[3]) and "Check group" in texts(english[4])
    assert INACTIVE in texts(english[2]) and INACTIVE in texts(english[4])
    for code in CHOSEN:
        for number, page in enumerate(pages(code)):
            left = left_in_english(english[number], main_part(page)[1], records)
            assert left <= {text for text, same in SAME if same == code}, (code, number)


@pytest.mark.parametrize("code", EVERY)
def test_what_a_new_group_is_refused_for(farm, typed, chicken, keeper, read_in, code):
    client = read_in(code, keeper)
    office = ClientSite.objects.create(client=farm.client, kind="office", name="Store")
    retired = Species.objects.create(
        code="DUCK", common_name="Duck", group="avian", is_active=False
    )
    for given, field, message in (
        ({"name": " "}, "name", REQUIRED),
        ({"kind": ""}, "kind", REQUIRED),
        ({"premises": ""}, "premises", REQUIRED),
        ({"species": ""}, "species", REQUIRED),
        ({"premises": office.pk}, "premises", NOT_OFFERED),
        ({"species": retired.pk}, "species", NOT_OFFERED),
    ):
        page = client.post(NEW, {**typed, **given})
        assert errors_of(page, field, code) == [own_words(code, message)]
        assert 'value="Layers"' in main_part(page)[1]  # what was typed is still there
    # A token this application did not sign, or cannot read, shows no broken message.
    page = client.post(NEW, {**typed, "confirm_duplicates_offered": "a\0b"})
    assert page.status_code == 200 and "None" not in texts(main_part(page)[1])
    assert not AnimalGroup.objects.exists()


@pytest.mark.parametrize("code", EVERY)
def test_what_changed_while_the_form_was_checked_is_refused(
    farm, typed, chicken, keeper, read_in, monkeypatch, code
):
    """What the form offered is gone when the service reads it again under its locks."""
    client, held = read_in(code, keeper), groups._held_choices

    def after(change):
        def choices(*args):
            change()
            return held(*args)

        monkeypatch.setattr(groups, "_held_choices", choices)

    def retire(model, pk, active=False):
        return lambda: model.objects.filter(pk=pk).update(is_active=active)

    for model, pk, field, message in (
        (Species, chicken.pk, "species", groups.SPECIES_INACTIVE),
        (ClientSite, farm.pk, "premises", groups.CHOOSE_PREMISES),
        (Client, farm.client_id, None, groups.CLIENT_INACTIVE),
    ):
        after(retire(model, pk))
        page = client.post(NEW, typed)
        retire(model, pk, True)()
        assert errors_of(page, field, code) == [own_words(code, message)]
    monkeypatch.setattr(groups, "_held_choices", held)
    monkeypatch.setattr(groups, "share_lock", lambda model, ids: set())
    page = client.post(NEW, typed)  # the client is not a field: said above the form
    assert errors_of(page, None, code) == [own_words(code, groups.CHOICE_GONE)]
    assert not AnimalGroup.objects.exists()


@pytest.mark.parametrize("code", EVERY)
def test_what_a_change_of_a_group_is_refused_for(group, keeper, read_in, code):
    client, url = read_in(code, keeper), edit(group)
    page = client.post(url, changes(group))
    assert errors_of(page, None, code) == [own_words(code, NO_CHANGE)]
    page = client.post(url, changes(group, name="Oak pen", reason=" "))
    assert errors_of(page, "reason", code) == [own_words(code, REQUIRED)]
    AnimalGroup.objects.filter(pk=group.pk).update(revision=5)
    changed = [own_words(code, groups.GROUP_CHANGED)]
    page = client.post(url, changes(group, name="Oak pen"))
    assert errors_of(page, None, code) == changed and REASON in main_part(page)[1]
    # The form's own check fails too: still said once, above the form.
    page = client.post(url, changes(group, name=" "))
    assert errors_of(page, None, code) == changed
    # The hidden revision, gone or unreadable: nothing shows that the form is current.
    for revision in ("", "five"):
        page = client.post(url, changes(group, name="Oak pen", expected_revision=revision))
        assert errors_of(page, None, code) == changed
        assert list(page.context["form"].errors) == ["__all__"]
    # A confirmation that cannot be read says nothing of the record: it did not change.
    group.refresh_from_db()
    token = {"confirm_duplicates_offered": "a\0b"}
    page = client.post(url, changes(group, name="Oak pen", **token))
    assert page.status_code == 200 and changed[0] not in shown(main_part(page)[1])
    group.refresh_from_db()
    assert (group.name, group.revision) == ("Elm pen", 5)
    assert not AuditEvent.objects.filter(action="animal_group.updated").exists()


@pytest.mark.parametrize("code", EVERY)
def test_the_premises_offered_say_in_words_what_is_missing(group, farm, keeper, read_in, code):
    """An organization and a site without a code are told apart by their numbers, in words; an
    invented premises number and an inactive site say so."""
    bare = Client.objects.create(name="Marsh Example")
    site = ClientSite.objects.create(client=bare, kind="premises", name="West")
    client = read_in(code, keeper)
    lookup = reverse("lookup", args=["group-premises"])
    offered = client.get(lookup).json()["results"]
    organization = own_words(code, "organization #{number}").replace("{number}", str(bare.pk))
    place = own_words(code, "site #{number}").replace("{number}", str(site.pk))
    assert [shown(each["text"]) for each in offered] == [
        "Example Clinic (EXCLIN) · Cedar Field · LID XY1234 (CF)",
        f"Marsh Example ({organization}) · West ({place})",
    ]
    ClientSite.objects.filter(pk=farm.pk).update(is_active=False, premises_demo=True)
    invented = own_words(code, "(demonstration values)")
    label = own_words(code, "{name}, inactive", "client site").replace(
        "{name}", f"Cedar Field · LID XY1234 {invented}"
    )
    chosen = f"Example Clinic (EXCLIN) · {label} (CF)"
    assert chosen in texts(main_part(client.get(edit(group)))[1])
    if code == "en":  # as the group's own page and a receipt put it
        farm.refresh_from_db()
        assert chosen == f"{client_option(farm.client)} · {site_option(farm)}"


@pytest.mark.parametrize("code", EVERY)
def test_what_is_kept_is_the_same_in_every_language(farm, typed, keeper, read_in, code):
    ClientSite.objects.filter(pk=farm.pk).update(premises_demo=True)
    client = read_in(code, keeper)
    page = client.post(NEW, typed, follow=True)
    group = AnimalGroup.objects.get()
    # The group's own page is still in English, and so is what it confirms.
    tag, body = main_part(page)
    assert ('lang="en"' in tag) is (code != "en")
    premises = "Cedar Field · LID XY1234 (demonstration values)"
    assert f"Group created as {group.number}." in shown(body) and premises in shown(body)
    page = client.post(edit(group), changes(group, kind="lot"), follow=True)
    assert "Changes recorded with their reason." in shown(main_part(page)[1])
    created, updated = AuditEvent.objects.order_by("occurred_at", "pk")
    assert (created.after["name"], created.after["kind"]) == ("Hill flock (2)", "flock")
    assert (updated.after["kind"], updated.reason) == ("lot", REASON)
    assert created.after["premises_label"] == updated.after["premises_label"] == premises


def test_the_groups_own_page_and_the_list_stay_in_english(group, keeper, read_in):
    update_group(
        actor=keeper,
        group_id=group.pk,
        expected_revision=1,
        reason=REASON,
        premises_id=group.premises_id,
        species_id=group.species_id,
        name=group.name,
        kind=group.kind,
        production_class="",
        is_active=False,
    )
    client = read_in("ar", keeper)
    for url in (reverse("animal:group-detail", args=[group.pk]), reverse("animal:group-list")):
        assert 'lang="en"' in main_part(client.get(url))[0]
    body = main_part(client.get(reverse("animal:group-detail", args=[group.pk])))[1]
    assert INACTIVE in texts(body) and "Pen" in texts(body)


def test_the_dialog_says_the_forms_language(group, keeper, read_in):
    client = read_in("ar", keeper)
    for url in (NEW, edit(group)):
        body = client.get(url, headers=DIALOG).content.decode()
        assert "<html" not in body and re.search(r'<section lang="ar"[^>]* data-vr-form-page', body)


def test_the_words_add_no_queries(group, keeper, read_in):
    def asked(code, url):
        client = read_in(code, keeper)
        client.get(url)
        with CaptureQueriesContext(connection) as queries:
            assert client.get(url).status_code == 200
        return len(queries)

    for url in (NEW, edit(group)):
        assert asked("ar", url) == asked("en", url)


def test_a_label_reads_in_the_language_active_when_the_form_is_drawn(group, keeper, read_in):
    """The labels are declared once for the process: one person's language never stays in them."""
    for code in ("ar", "en", "fr"):
        body = main_part(read_in(code, keeper).get(edit(group)))[1]
        wanted = (("Group name", None), ("Premises", None), ("Herd", "animal group"))
        assert {own_words(code, *each) for each in wanted} <= texts(body)


def test_the_language_changes_no_permission(group, typed, clinic, make_user, read_in):
    lookup = reverse("lookup", args=["group-premises"])
    for user in (make_user("reader", "billing"), make_user("clinic-portal", client=clinic)):
        client = read_in("fr", user)
        for url in (NEW, edit(group)):
            assert client.get(url).status_code == client.post(url, typed).status_code == 403
        assert client.get(lookup).status_code == 403
    assert AnimalGroup.objects.count() == 1
