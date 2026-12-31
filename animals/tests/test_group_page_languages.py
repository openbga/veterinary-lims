"""An animal group's own page in the person's language (core.language): its heading, facts, status,
notices and History are translated, while names, codes, numbers, species, production classes and
reasons stay as entered (the form: test_group_form_languages.py)."""

import html
import re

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
from animals.group_selectors import client_option, site_option, worded_client, worded_site
from animals.groups import DuplicateGroup, create_group, update_group
from animals.models import AnimalGroup, GroupKind, Species
from animals.wording import GROUP_KIND_NAMES, group_history
from clients.models import Client, ClientSite
from core.models import AuditEvent

pytest_plugins = ["accessions.tests.language_fixtures"]
pytestmark = pytest.mark.django_db

EVERY = ["en", *CHOSEN]
STATUS = "animal group status"
REASON = "Moved (unit 2)."
INACTIVE = "This group stays on past accessions. Reactivate it to use it on new ones."
UNAVAILABLE = "New accessions require an active organization, premises and species."
BASIS = "Changes the interval basis"
CONFIRMED = (
    "Confirmed as a different group from {groups}, which had the same name at the same premises."
)
# Written the same in these languages.
SAME = {
    ("Lot", "fr"),
    ("Lot", "id"),
    ("No", "es"),
    ("(inactive)", "fr"),
    ("Corrections", "fr"),
}


def own_words(code, text, context=None):
    """`text` in the language `code`, which must have words of its own for it."""
    own = in_words(code, text, context)
    assert (own == text) is (code == "en" or (text, code) in SAME), f"{code}: {text!r}"
    return shown(own)


def read(markup):
    """What a reader gets of `markup`: the tags add no space of their own."""
    return html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", markup))).strip()


def url_of(group):
    return reverse("animal:group-detail", args=[group.pk])


def facts_of(body):
    """The group's facts, by label."""
    listed = body.split('class="vr-facts"')[1].split("</dl>")[0]
    rows = re.findall(r"<dt>(.*?)</dt><dd[^>]*>(.*?)</dd>", listed, re.S)
    return {read(label): read(value) for label, value in rows}


def entries_of(body):
    """Each entry of the History panel, newest first: its title and its rows of field, was, now."""
    history = body[body.index('id="history-heading"') :].split("</ol>")[0]
    found = []
    for entry in history.split('<li class="vr-history-item"')[1:]:
        title = read(re.search(r'<span class="vr-timeline-title">.*?</span>', entry, re.S)[0])
        rows = entry.split("<tbody>")[1].split("</tbody>")[0] if "<tbody>" in entry else ""
        cells = [
            [read(cell) for cell in re.findall(r"<t[hd][ >].*?</t[hd]>", row, re.S)]
            for row in rows.split("</tr>")[:-1]
        ]
        found.append((title, cells, entry))
    return found


@pytest.fixture
def farm(clinic):
    return ClientSite.objects.create(
        client=clinic,
        kind="premises",
        name="Cedar Field",
        code="CF",
        location_identifier="XY1234",
        premises_demo=True,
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


@pytest.fixture
def change(keeper):
    def save(group, **given):
        group.refresh_from_db()
        details = {
            "premises_id": group.premises_id,
            "species_id": group.species_id,
            "name": group.name,
            "kind": group.kind,
            "production_class": group.production_class,
            "is_active": group.is_active,
            "reason": REASON,
        }
        return update_group(
            actor=keeper,
            group_id=group.pk,
            expected_revision=group.revision,
            **{**details, **given},
        )

    return save


@pytest.fixture
def moved(group, change, clinic):
    """Moved to a site without a code, with every other detail changed and then deactivated."""
    away = ClientSite.objects.create(client=clinic, kind="premises", name="West barn")
    duck = Species.objects.create(code="DUCK", common_name="Duck", group="avian")
    change(
        group,
        name="Oak flock",
        kind="flock",
        premises_id=away.pk,
        species_id=duck.pk,
        production_class="Layers (dry)",
    )
    return change(group, is_active=False)


@pytest.mark.parametrize("code", EVERY)
def test_the_page_names_its_facts(group, keeper, read_in, code):
    AnimalGroup.objects.filter(pk=group.pk).update(name="<b>Barn</b> {2} (3)")
    safe = "&lt;b&gt;Barn&lt;/b&gt; {2} (3)"
    page = read_in(code, keeper).get(url_of(group))
    tag, body = main_part(page)
    assert (f'lang="{code}"' in tag) is (code != "en") and 'lang="en"' not in tag + body
    groups = own_words(code, "Groups")
    assert f"<title>{safe} · {groups} · OpenBGA" in page.content.decode()
    # The name stays as entered and is set apart, so that it keeps its order right to left.
    apart = f'<span class="vr-id-text">{safe}</span>'
    assert f'<h1 class="vr-page-title">{apart}</h1>' in body and "<b>Barn" not in body
    assert f'<a href="{reverse("animal:group-list")}">{groups}</a>' in body
    invented = own_words(code, "(demonstration values)")
    assert facts_of(body) == {
        own_words(code, "Number"): group.number,
        own_words(code, "Group name"): "<b>Barn</b> {2} (3)",
        own_words(code, "Group kind"): own_words(code, "Pen", "animal group"),
        own_words(code, "Species", "one animal"): "Chicken",
        own_words(code, "Production class"): own_words(code, "Not recorded"),
        own_words(code, "Client organization"): "Example Clinic (EXCLIN)",
        own_words(code, "Premises"): f"Cedar Field · LID XY1234 {invented} (CF)",
    }
    words = {
        own_words(code, "Group", "animal group"),
        own_words(code, "Active", STATUS),
        own_words(code, "Edit group"),
        own_words(code, "History"),
    }
    assert words <= texts(body), words - texts(body)


@pytest.mark.parametrize("kind", GroupKind.values)
def test_each_kind_of_group_is_named(group, keeper, read_in, kind):
    AnimalGroup.objects.filter(pk=group.pk).update(kind=kind)
    for code in EVERY:
        body = main_part(read_in(code, keeper).get(url_of(group)))[1]
        with translation.override(code):
            name = str(GROUP_KIND_NAMES[kind])
        assert facts_of(body)[own_words(code, "Group kind")] == name
        assert code != "en" or name == GroupKind(kind).label


@pytest.mark.parametrize("code", EVERY)
def test_what_is_inactive_is_said_in_words(group, farm, chicken, keeper, read_in, code):
    client = read_in(code, keeper)
    label, notice = own_words(code, "Unavailable at receipt"), own_words(code, UNAVAILABLE)
    stays = own_words(code, INACTIVE)

    def page():
        body = main_part(client.get(url_of(group)))[1]
        return texts(body), facts_of(body)

    assert not {label, notice, stays} & page()[0]
    for model, pk, name, wanted in (
        (
            Client,
            farm.client_id,
            ("Client organization", None),
            f"Example Clinic (EXCLIN) {own_words(code, '(inactive)', 'organization status')}",
        ),
        (
            Species,
            chicken.pk,
            ("Species", "one animal"),
            f"Chicken {own_words(code, '(retired)', 'animal species')}",
        ),
    ):
        model.objects.filter(pk=pk).update(is_active=False)
        words, facts = page()
        assert {label, notice} <= words and stays not in words
        assert facts[own_words(code, *name)] == wanted
        model.objects.filter(pk=pk).update(is_active=True)
    ClientSite.objects.filter(pk=farm.pk).update(is_active=False, code="")
    words, facts = page()
    assert {label, notice} <= words
    invented = own_words(code, "(demonstration values)")
    place = own_words(code, "site #{number}").replace("{number}", str(farm.pk))
    named = own_words(code, "{name}, inactive", "client site").replace(
        "{name}", f"Cedar Field · LID XY1234 {invented}"
    )
    assert facts[own_words(code, "Premises")] == f"{named} ({place})"
    # The group's own status is said first, whatever else is inactive.
    AnimalGroup.objects.filter(pk=group.pk).update(is_active=False)
    words, _facts = page()
    assert {stays, own_words(code, "Inactive", STATUS)} <= words
    assert not {label, notice, own_words(code, "Active", STATUS)} & words


@pytest.mark.parametrize("code", EVERY)
def test_the_history_says_what_changed(moved, keeper, read_in, code):
    body = main_part(read_in(code, keeper).get(url_of(moved)))[1]
    closed, changed, created = entries_of(body)
    place = own_words(code, "site #{number}").replace("{number}", str(moved.premises_id))
    invented = own_words(code, "(demonstration values)")
    assert closed[:2] == (
        own_words(code, "Group changed"),
        [[own_words(code, "Active", STATUS), own_words(code, "Yes"), own_words(code, "No")]],
    )
    pen, flock = (own_words(code, kind, "animal group") for kind in ("Pen", "Flock"))
    assert changed[:2] == (
        own_words(code, "Group changed"),
        [
            [own_words(code, "Group name"), "Elm pen", "Oak flock"],
            [own_words(code, "Group kind"), pen, flock],
            [
                own_words(code, "Premises"),
                f"Cedar Field · LID XY1234 {invented} (CF)",
                f"West barn ({place})",
            ],
            [own_words(code, "Species", "one animal"), "Chicken", "Duck"],
            [own_words(code, "Production class"), "—", "Layers (dry)"],
        ],
    )
    assert created[:2] == (own_words(code, "Group created"), [])
    # Only the change of species can change which reference interval applies.
    basis = own_words(code, BASIS)
    assert [basis in texts(entry) for _title, _rows, entry in (closed, changed, created)] == [
        False,
        True,
        False,
    ]
    assert f"<bdi>{REASON}</bdi>" in closed[2] and f"<bdi>{REASON}</bdi>" in changed[2]
    assert own_words(code, "Reason") in texts(changed[2])


@pytest.mark.parametrize("code", EVERY)
def test_a_confirmed_name_lists_the_groups_that_had_it(group, change, farm, keeper, read_in, code):
    given = {
        "actor": keeper,
        "client_id": group.client_id,
        "premises_id": group.premises_id,
        "species_id": group.species_id,
        "kind": "pen",
        "name": "Elm pen",
    }
    for _each in range(2):
        with pytest.raises(DuplicateGroup) as asked:
            create_group(**given)
        last = create_group(**given, confirm_duplicates=True, confirmation=asked.value.confirmation)
    others = AnimalGroup.objects.exclude(pk=last.pk).order_by("number")
    with translation.override(code):
        comma = translation.gettext(", ")
    named = comma.join(f'<span class="vr-id-text">{each.number}</span>' for each in others)
    assert len(others) == 2
    body = main_part(read_in(code, keeper).get(url_of(last)))[1]
    line = own_words(code, CONFIRMED).replace("{groups}", named)
    assert f'<p class="vr-timeline-meta">{line}</p>' in body


@pytest.mark.parametrize(
    ("name", "numbers", "active", "was"),
    [
        ("Hill", {}, True, "Hill (H)"),
        ("Hill", {}, False, "Hill{inactive} (H)"),
        ("Hill", {"location_identifier": "AB1234"}, False, "Hill · LID AB1234{inactive} (H)"),
        (
            "Hill",
            {"location_identifier": "AB1234", "premises_demo": True},
            False,
            "Hill · LID AB1234 {demo}{inactive} (H)",
        ),
        # A name that ends like the application's own words stays as entered.
        ("Hill (demonstration values)", {}, True, "Hill (demonstration values) (H)"),
        ("Hill (demonstration values)", {}, False, "Hill (demonstration values){inactive} (H)"),
        ("Hill, inactive (demonstration values)", {}, True, None),
        ("Hill, inactive", {}, True, "Hill, inactive (H)"),
        ("Hill, inactive", {}, False, "Hill, inactive{inactive} (H)"),
    ],
)
def test_a_premises_in_the_history_reads_as_it_was(
    group, change, clinic, name, numbers, active, was
):
    """The audit trail keeps the premises in English; the page words only what the application
    added to the name and the numbers."""
    site = ClientSite.objects.create(client=clinic, kind="premises", name=name, code="H", **numbers)
    group.refresh_from_db()
    change(group, premises_id=site.pk)
    ClientSite.objects.filter(pk=site.pk).update(is_active=active)
    ending = ClientSite.objects.create(client=clinic, kind="premises", name="Low, inactive")
    change(group, premises_id=ending.pk)
    # What the site is called now changes nothing of what is recorded.
    ClientSite.objects.filter(pk=site.pk).update(name="Renamed", code="NEW")
    stored = AuditEvent.objects.filter(action="animal_group.updated").latest("occurred_at").before
    for code in EVERY:
        with translation.override(code):
            [(_label, before, after)] = group_history(group)[-1]["changes"]
            words = {
                "demo": translation.gettext("(demonstration values)"),
                "inactive": translation.pgettext("client site", "{name}, inactive").replace(
                    "{name}", ""
                ),
            }
            site_number = translation.gettext("site #{number}").format(number=ending.pk)
        assert before == (was or f"{name} (H)").format(**words), code
        assert after == f"Low, inactive ({site_number})", code
        if code == "en":
            assert before == f"{stored['premises_label']} (H)"


@pytest.mark.parametrize("code", CHOSEN)
def test_no_english_is_left_on_the_page(group, moved, keeper, read_in, code):
    records = {"Example Clinic (EXCLIN)", "Oak flock", "Elm pen", "West barn", "Chicken", "Duck"}
    records |= {"Layers (dry)", REASON, moved.number, keeper.get_full_name(), keeper.username}
    pages = [read_in(each, keeper).get(url_of(moved)) for each in ("en", code)]
    english, own = (main_part(page)[1] for page in pages)
    assert {INACTIVE, "Group changed", BASIS} <= texts(english)
    left = left_in_english(english, own, records)
    assert left <= {text for text, same in SAME if same == code}


def test_the_words_of_a_client_and_a_site_are_the_receipts_in_english(farm):
    bare = Client.objects.create(name="Marsh Example")
    west = ClientSite.objects.create(client=bare, kind="premises", name="West", is_active=False)
    for site in (farm, west):
        assert worded_client(site.client) == client_option(site.client)
        assert worded_site(site) == site_option(site)


def test_the_language_changes_no_permission_and_adds_no_queries(
    group, clinic, keeper, make_user, read_in
):
    link = f'href="{reverse("animal:group-edit", args=[group.pk])}"'
    for user, status, offered in (
        (keeper, 200, True),
        (make_user("reader", "billing"), 200, False),
        (make_user("clinic-portal", client=clinic), 403, False),
        (make_user("nobody"), 403, False),
    ):
        counts = []
        for code in ("en", "ar"):
            client = read_in(code, user)
            client.get(url_of(group))
            with CaptureQueriesContext(connection) as queries:
                page = client.get(url_of(group))
            counts.append(len(queries))
            assert page.status_code == status
            assert (link in page.content.decode()) is offered
            assert (group.name in page.content.decode()) is (status == 200)
        assert counts[0] == counts[1]
