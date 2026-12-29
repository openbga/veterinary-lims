"""An organization's own page in the person's language (core.language): its facts, animals, groups,
sites, contacts, portal accounts, history and what is confirmed after a save are translated, while
names, codes, numbers, addresses, notes, species and breeds stay as entered. Its timeline and the
forms of its sites, contacts and portal access are in English."""

import html
import re
from datetime import timedelta

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone, translation

from accessions.tests.language_fixtures import (
    CHOSEN,
    in_words,
    left_in_english,
    main_part,
    shown,
    texts,
)
from accounts.grant_ends import last_day_of
from animals.models import Animal, AnimalGroup, AnimalIdentifier, GroupKind, IdentifierScheme, Sex
from animals.models import Species as AnimalSpecies
from animals.wording import GROUP_KIND_NAMES, SCHEME_NAMES, SEX_COLUMN_NAMES
from clients.models import Client, ClientContact, ClientSite, PortalAccess, Responsibility
from clients.services import create_client, update_client
from clients.views import ANIMALS_SHOWN
from clients.wording import RESPONSIBILITY_NAMES, SITE_KINDS
from core.models import AuditEvent

pytest_plugins = ["accessions.tests.language_fixtures"]

STATUS = "organization status"
ACCOUNT = "portal account"
ITSELF = "Only what it sent itself"
UNSET = "Only what it sent itself (access not set)"
ENDED = 'Only what it sent itself (access ended after <time datetime="%(day)s">%(day)s</time>)'
LAST_DAY = 'Last day <time datetime="%(day)s">%(day)s</time>'
COLUMNS = {
    "animals": (
        ("Number", None),
        ("Name", "animal"),
        ("Species", "one animal"),
        ("Breed", None),
        ("Sex", None),
        ("Identifiers", None),
    ),
    "groups": (
        ("Number", None),
        ("Name", "animal group"),
        ("Kind", None),
        ("Species", "one animal"),
        ("Premises", None),
    ),
    "sites": (
        ("Site", None),
        ("Code", "client site"),
        ("Kind", None),
        ("Premises numbers", None),
        ("Phone", None),
        ("Address", None),
    ),
    "contacts": (
        ("Name", None),
        ("Responsibilities", None),
        ("Sites served", None),
        ("Email", None),
        ("Phone", None),
    ),
    "portal": (
        ("Name", None),
        ("Sees", ACCOUNT),
        ("Linked contact", None),
        ("Status", None),
        ("Last sign-in", None),
        ("Access", ACCOUNT),
    ),
}
# Written the same in these languages.
SAME = {
    "Status": {"id"},
    "Contacts": {"fr"},
    "Email": {"id"},
    "Site": {"fr"},
    "Sites": {"fr"},
    "Code": {"fr"},
    "Active": {"fr"},
    "Inactive": {"fr"},
    "(inactive)": {"fr"},
    "General": {"es"},
}


def own_words(code, text, context=None):
    """`text` in the language `code`, which must have words of its own for it."""
    own = in_words(code, text, context)
    assert (own == text) is (code == "en" or code in SAME.get(text, ())), f"{code}: {text!r}"
    return own


def read(markup):
    """What a reader gets of `markup`: the tags add no space of their own."""
    return html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", markup))).strip()


def page_of(organization):
    return reverse("clients:client-detail", args=[organization.pk])


def facts_of(body):
    listed = body.split('<dl class="vr-facts"')[1].split("</dl>")[0]
    return {
        read(label): read(value)
        for label, value in re.findall(r"<dt>(.*?)</dt><dd[^>]*>(.*?)</dd>", listed, re.S)
    }


def panel_of(body, name):
    return body.split(f'aria-labelledby="{name}-heading"', 1)[1].split("</section>")[0]


def table_of(body, name):
    """A panel's columns and rows."""
    panel = panel_of(body, name)
    columns = [read(cell) for cell in re.findall(r'<th scope="col">(.*?)</th>', panel, re.S)]
    rows = [
        [read(cell) for cell in re.findall(r"<t[hd][ >].*?</t[hd]>", row, re.S)]
        for row in panel.split("<tbody>")[1].split("</tbody>")[0].split("</tr>")[:-1]
    ]
    return columns, rows


@pytest.fixture
def manager(make_user):
    return make_user("page-words", "supervisor", first_name="Synthetic", last_name="Manager")


@pytest.fixture
def full(clinic, dairy, manager, make_user):
    """The clinic with something in every panel."""
    dog = AnimalSpecies.objects.create(code="DOG", common_name="Dog", group="canine")
    Client.objects.filter(pk=clinic.pk).update(
        organization_type="mixed_practice",
        parent=dairy,
        account_owner=manager,
        address_line1="1 Example Road",
        phone="(555) 010-0100",
    )
    Client.objects.create(name="Example Closed Barn", parent=clinic, is_active=False)
    rex = Animal.objects.create(
        number="AN-000001", client=clinic, species=dog, name="Rex", breed_text="Beagle cross"
    )
    for scheme, value in (("ain", "840 003 456 789 012"), ("microchip", "985 112 000 777 001")):
        AnimalIdentifier.objects.create(animal=rex, scheme=scheme, value=value)
    Animal.objects.create(
        number="AN-000002", client=clinic, species=dog, sex="female_spayed", is_active=False
    )
    farm = ClientSite.objects.create(
        client=clinic,
        name="North barn",
        code="NORTH",
        kind="premises",
        premises_number="ZZ00016",
        premises_demo=True,
        phone="555-0103",
        address_line1="2 Example Road",
        city="Exampleville",
    )
    office = ClientSite.objects.create(
        client=clinic, name="Old office", kind="office", is_active=False
    )
    AnimalGroup.objects.create(
        number="GR-000001",
        client=clinic,
        premises=farm,
        species=dog,
        name="Pack",
        kind="herd",
        created_by=manager,
    )
    AnimalGroup.objects.create(
        number="GR-000002",
        client=clinic,
        premises=farm,
        species=dog,
        name="Closed pack",
        kind="pen",
        is_active=False,
        created_by=manager,
    )
    pat = ClientContact.objects.create(
        client=clinic,
        name="Pat Example",
        role="Front desk",
        email="pat@clinic.example.invalid",
        responsibilities=["ordering", "results"],
    )
    lee = ClientContact.objects.create(
        client=clinic, name="Lee Example", phone="555-0104", is_active=False
    )
    lee.sites.add(farm, office)
    account = make_user("clinic-whole", client=clinic)
    PortalAccess.objects.create(user=account, client=clinic, contact=pat, whole_organization=True)
    return clinic


@pytest.mark.parametrize("code", CHOSEN)
def test_each_kind_sex_scheme_and_responsibility_is_worded_in_every_language(code):
    for names, choices in (
        (SITE_KINDS, ClientSite.Kind),
        (RESPONSIBILITY_NAMES, Responsibility),
        (SEX_COLUMN_NAMES, Sex),
        (GROUP_KIND_NAMES, GroupKind),
        (SCHEME_NAMES, IdentifierScheme),
    ):
        assert set(names) == set(choices)
        for choice in choices:
            with translation.override("en"):
                assert str(names[choice]) == choice.label
            with translation.override(code):
                own = str(names[choice])
            assert own != choice.label or code in {
                "General": {"es"},
                "Microchip": {"es", "pt"},
                "Lot": {"fr", "id"},
            }.get(choice.label, ()), f"{code}: {choice.label}"


@pytest.mark.django_db
def test_the_page_is_in_the_persons_language_with_records_as_entered(full, manager, read_in):
    """Every text of the English page either changes or is a record."""
    english = read_in("en", manager).get(page_of(full))
    tag, body = main_part(english)
    assert "lang=" not in tag and 'lang="' not in body
    spanish = read_in("es", manager).get(page_of(full))
    tag, own = main_part(spanish)
    assert 'lang="es"' in tag and 'lang="en"' not in own
    assert "<title>Example Clinic · Organizaciones cliente · " in spanish.content.decode()
    records = {"PIN", "AIN", "Microchip", "Dog", "Synthetic Manager", full.name, "Exampleville, NY"}
    full.refresh_from_db()
    for rows, fields in (
        (Client.objects.all(), ("name", "account_number", "email", "phone", "notes")),
        (full.sites.all(), ("name", "code", "phone", "premises_number")),
        (full.contacts.all(), ("name", "role", "email", "phone")),
        (Animal.objects.all(), ("number", "name", "breed_text")),
        (AnimalGroup.objects.all(), ("number", "name")),
        (AnimalIdentifier.objects.all(), ("value",)),
    ):
        records = records.union(*rows.values_list(*fields))
    records |= {"1 Example Road", "2 Example Road, Exampleville"}
    records |= {"clinic-whole", "clinic-whole@example.invalid"}
    left = left_in_english(body, own, records)
    assert not left, f"still in English {sorted(left)}"
    assert f'<a href="{reverse("clients:client-list")}">Organizaciones cliente</a>' in own


@pytest.mark.django_db
@pytest.mark.parametrize("code", ["en", *CHOSEN])
def test_the_header_contents_and_facts(full, manager, read_in, code):
    body = main_part(read_in(code, manager).get(page_of(full)))[1]
    meta = body.split('class="vr-page-meta"')[1].split("</ul>")[0]
    assert own_words(code, "Active", STATUS) in texts(meta)
    account = own_words(code, 'Account <span class="vr-id">%(number)s</span>')
    assert account % {"number": "EXCLIN"} in meta
    kind = own_words(code, "Mixed or large-animal practice", "organization type")
    assert kind in texts(meta)
    with translation.override(code):
        count = translation.ngettext("%(count)s contact", "%(count)s contacts", 2) % {"count": 2}
    assert f"<li>{count}</li>" in meta and (count == "2 contacts") is (code in ("en", "fr"))
    contents = body.split('class="vr-page-toc"')[1].split("</nav>")[0]
    assert own_words(code, "On this page") in texts(contents)
    links = [read(link) for link in re.findall(r"<li>(.*?)</li>", contents)]
    assert links == [
        own_words(code, "Organization") if code != "fr" else "Organisation",
        f"{own_words(code, 'Animals')} (2)",
        f"{own_words(code, 'Groups')} (2)",
        f"{own_words(code, 'Sites')} (2)",
        f"{own_words(code, 'Contacts')} (2)",
        f"{own_words(code, 'Portal accounts')} (1)",
        own_words(code, "History"),
    ]
    for text in ("Timeline", "Edit organization", "Add animal", "Add group", "Add site"):
        assert own_words(code, text) in texts(body)
    assert own_words(code, "Add contact") in texts(body)
    assert facts_of(body) == {
        own_words(code, "Organization type"): kind,
        own_words(code, "Parent organization"): "Example Dairy Cooperative",
        own_words(code, "Member organizations"): (
            f"Example Closed Barn {own_words(code, '(inactive)', STATUS)}"
        ),
        own_words(code, "Account owner"): "Synthetic Manager",
        own_words(code, "General email"): "frontdesk@clinic.example.invalid",
        own_words(code, "Main phone"): "(555) 010-0100",
        own_words(code, "Mailing address"): "1 Example RoadExampleville, NY",
        own_words(code, "Internal notes"): "Internal: pays late.",
    }


@pytest.mark.django_db
@pytest.mark.parametrize("code", ["en", *CHOSEN])
def test_each_panel_names_its_columns_and_what_each_row_is(full, manager, read_in, code):
    body = main_part(read_in(code, manager).get(page_of(full)))[1]
    rows = {}
    for name, columns in COLUMNS.items():
        shown_columns, rows[name] = table_of(body, name)
        assert shown_columns == [own_words(code, *column) for column in columns], name

    chip = in_words(code, "Microchip", "identifier scheme")
    rex, closed = rows["animals"]
    assert rex == [
        "AN-000001",
        "Rex",
        "Dog",
        "Beagle cross",
        own_words(code, "Unknown", "animal sex"),
        f"AIN 840 003 456 789 012{chip} 985 112 000 777 001",
    ]
    inactive = own_words(code, "Inactive", "animal status") if code != "fr" else "Inactif"
    spayed = own_words(code, "Spayed female", "animal sex")
    assert closed == [f"AN-000002 {inactive}", "—", "Dog", "—", spayed, "—"]

    inactive = in_words(code, "Inactive", "animal group status")
    assert rows["groups"] == [
        ["GR-000001", "Pack", own_words(code, "Herd", "animal group"), "Dog", "North barn"],
        [
            f"GR-000002 {inactive}",
            "Closed pack",
            own_words(code, "Pen", "animal group"),
            "Dog",
            "North barn",
        ],
    ]

    barn, office = rows["sites"]
    assert barn == [
        "North barn",
        "NORTH",
        own_words(code, "Farm, ranch or premises", "site kind"),
        f"PIN ZZ00016 {own_words(code, 'Demonstration values')}",
        "555-0103",
        "2 Example Road, Exampleville",
    ]
    inactive = in_words(code, "Inactive", "client site status")
    kind = own_words(code, "Office", "site kind")
    assert office == [f"Old office {inactive}", "—", kind, "—", "—", "—"]

    pat, lee = rows["contacts"]
    deals = [
        own_words(code, text, "contact responsibility")
        for text in ("Ordering and submissions", "Results and reports")
    ]
    whole = own_words(code, "Whole organization")
    email = "pat@clinic.example.invalid"
    assert pat == ["Pat ExampleFront desk", ", ".join(deals), whole, email, "—"]
    inactive = in_words(code, "Inactive", "contact status")
    assert lee == [f"Lee Example {inactive}", "—", "North barn, Old office", "—", "555-0104"]

    [account] = rows["portal"]
    allow = own_words(
        code, 'Set access<span class="visually-hidden"> for <bdi>%(name)s</bdi></span>'
    )
    assert account == [
        "clinic-wholeclinic-whole@example.invalid",
        own_words(code, "The whole organization"),
        "Pat Example",
        in_words(code, "Active", "portal account status"),
        own_words(code, "Never signed in"),
        read(allow % {"name": "clinic-whole"}),
    ]


@pytest.mark.django_db
def test_what_each_portal_account_sees(clinic, dairy, manager, make_user, read_in):
    """Every scope the page words, with its days as recorded."""
    barn = ClientSite.objects.create(client=clinic, name="Barn <2>")
    now = timezone.now()
    until, past = now + timedelta(days=9), now - timedelta(days=9)

    def grant(name, organization=clinic, sites=(), **details):
        account = make_user(name, client=clinic)
        access = PortalAccess.objects.create(user=account, client=organization, **details)
        access.sites.set(sites)

    make_user("a-unset", client=clinic)
    grant("b-elsewhere", dairy, whole_organization=True)
    grant("c-ended", whole_organization=True, ends_at=past)
    grant("d-until", whole_organization=True, ends_at=until)
    grant("e-listed", sites=[barn])
    grant("f-nothing")
    make_user("g-closed", client=clinic, is_active=False)
    ended, last = (last_day_of(moment).isoformat() for moment in (past, until))
    for code in ("en", *CHOSEN):
        body = main_part(read_in(code, manager).get(page_of(clinic)))[1]
        rows = table_of(body, "portal")[1]
        whole = own_words(code, "The whole organization")
        assert [row[1] for row in rows] == [
            own_words(code, UNSET),
            own_words(code, UNSET),
            read(own_words(code, ENDED) % {"day": ended}),
            whole + read(own_words(code, LAST_DAY) % {"day": last}),
            "Barn <2>",
            own_words(code, ITSELF),
            own_words(code, UNSET),
        ], code
        assert f'<time datetime="{ended}">{ended}</time>' in body
        assert f'<time datetime="{last}">{last}</time>' in body
        states = [in_words(code, text, "portal account status") for text in ("Active", "Inactive")]
        assert [row[3] for row in rows] == [states[0]] * 6 + [states[1]]


@pytest.mark.django_db
def test_an_empty_and_inactive_organization_says_so(manager, read_in):
    empty = Client.objects.create(name="Example Empty Barn", is_active=False)
    for code in ("en", *CHOSEN):
        body = main_part(read_in(code, manager).get(page_of(empty)))[1]
        for text in (
            "This organization is inactive. Its records and history stay readable.",
            "No animals",
            "Animals recorded under this organization, its patients or its stock, are listed here.",
            "No groups",
            "Groups at this organization’s premises appear here.",
            "No sites",
            "Add the clinics, farms or premises, offices and collection sites of this organization "
            "when portal access needs narrowing to them.",
            "No contacts yet",
            "Add the people at this organization the laboratory deals with.",
            "No portal accounts",
            "Nobody at this organization can sign in yet.",
            "An administrator opens portal accounts. Current access covers this organization’s "
            "submissions or those from listed sites. For reports shared by the laboratory, check "
            "the recipient site and linked contact.",
            "No recorded changes",
            "Changes to this organization are listed here with their reasons.",
        ):
            assert own_words(code, text) in shown(body), (code, text)
        inactive = own_words(code, "Inactive", STATUS)
        assert inactive in texts(body.split('class="vr-page-meta"')[1].split("</ul>")[0])
        none = own_words(code, "None", "client organization")
        unknown = own_words(code, "Not recorded")
        assert list(facts_of(body).values()) == [
            unknown,
            none,
            none,
            own_words(code, "Not assigned", "account owner"),
            "—",
            "—",
            unknown,
            own_words(code, "None recorded", "internal notes"),
        ]


@pytest.mark.django_db
def test_a_group_needs_a_premises_and_an_account_a_superuser(clinic, make_user, read_in):
    owner = make_user("page-owner", "admin", is_superuser=True)
    for code in ("en", *CHOSEN):
        body = main_part(read_in(code, owner).get(page_of(clinic)))[1]
        needed = own_words(code, "An active premises is required to add a group.")
        assert f'id="group-needs-premises">{needed}</p>' in body
        add = own_words(code, "Add group")
        assert f'disabled aria-describedby="group-needs-premises">{add}</button>' in body
        assert own_words(code, "Add portal account") in texts(body)


@pytest.mark.django_db
def test_more_animals_and_groups_than_the_page_shows(full, manager, read_in):
    dog, farm = AnimalSpecies.objects.get(code="DOG"), full.sites.get(code="NORTH")
    for number in range(3, ANIMALS_SHOWN + 3):
        Animal.objects.create(number=f"AN-{number:06d}", client=full, species=dog, name="More")
        AnimalGroup.objects.create(
            number=f"GR-{number:06d}",
            client=full,
            premises=farm,
            species=dog,
            name=f"More {number}",
            kind="lot",
            created_by=manager,
        )
    count = ANIMALS_SHOWN + 2
    for code in ("en", *CHOSEN):
        body = main_part(read_in(code, manager).get(page_of(full)))[1]
        for name, address, one, many in (
            (
                "animals",
                reverse("animal:list"),
                "%(count)s animal of <bdi>%(name)s</bdi>",
                "All %(count)s animals of <bdi>%(name)s</bdi>",
            ),
            (
                "groups",
                reverse("animal:group-list"),
                "%(count)s group of <bdi>%(name)s</bdi>",
                "All %(count)s groups of <bdi>%(name)s</bdi>",
            ),
        ):
            with translation.override(code):
                own = translation.ngettext(one, many, count)
            assert (own == many) is (code == "en"), (code, name)
            link = f'href="{address}?client={full.pk}">{own % {"count": count, "name": full.name}}'
            assert link in panel_of(body, name)
            assert len(table_of(body, name)[1]) == ANIMALS_SHOWN


@pytest.mark.django_db
def test_the_history_says_what_happened_and_an_unnamed_action_stays_english(manager, read_in):
    client = create_client(actor=manager, name="Example Kennel")
    update_client(
        actor=manager,
        client_id=client.pk,
        expected_revision=client.revision,
        reason="Moved (unit 2).",
        name="Example Kennels",
    )
    AuditEvent.objects.create(
        actor=manager, action="client.examined", object_type="clients.client", object_id=client.pk
    )
    for code in ("en", *CHOSEN):
        body = main_part(read_in(code, manager).get(page_of(client)))[1]
        history = body[body.index('id="history-heading"') :]
        titles = re.findall(r'<span class="vr-timeline-title">(.*?)</span>(?!</span>)', history)
        named = [own_words(code, text) for text in ("Client updated", "Client created")]
        assert titles[1:] == named  # newest first
        unnamed = "Client examined"
        assert (f'<span lang="en">{unnamed}</span>' in history) is (code != "en")
        assert unnamed in shown(history)
        who = own_words(code, "by <bdi>%(name)s</bdi>", "history")
        assert history.count(who % {"name": "Synthetic Manager"}) == 3
        assert "<bdi>Moved (unit 2).</bdi>" in history


@pytest.mark.django_db
def test_each_save_is_confirmed_in_the_persons_language(clinic, manager, make_user, read_in):
    account = make_user("clinic-portal", client=clinic)

    def said(page):
        assert page.redirect_chain, page.context["form"].errors
        return main_part(page)[1].split('class="vr-messages"')[1].split("vr-page-toc")[0]

    for number, code in enumerate(("en", *CHOSEN)):
        client = read_in(code, manager)
        name = f"<b>Barn</b> {number}"
        page = client.post(reverse("clients:client-create"), {"name": name}, follow=True)
        added = own_words(code, "{organization} added.")
        assert added.format(organization=f"<bdi>&lt;b&gt;Barn&lt;/b&gt; {number}</bdi>") in said(
            page
        )
        made = Client.objects.get(name=name)
        given = {"name": f"Barn {number}", "is_active": "on", "expected_revision": 1}
        url = reverse("clients:client-edit", args=[made.pk])
        page = client.post(url, {**given, "reason": "Tidied."}, follow=True)
        assert own_words(code, "Changes recorded with their reason.") in shown(said(page))
        page = client.post(
            reverse("clients:site-create", args=[made.pk]),
            {"name": "Office", "kind": "office"},
            follow=True,
        )
        assert own_words(code, "Site saved.") in shown(said(page))
        page = client.post(
            reverse("clients:contact-create", args=[made.pk]),
            {"name": "Kim Example", "phone": "555-0105"},
            follow=True,
        )
        assert own_words(code, "Contact saved.") in shown(said(page))
        PortalAccess.objects.filter(user=account).delete()
        page = client.post(
            reverse("clients:portal-access-edit", args=[clinic.pk, account.pk]),
            {"scope": "organization", "expected_revision": 0},
            follow=True,
        )
        assert own_words(code, "Portal access saved.") in shown(said(page))


@pytest.mark.django_db
def test_right_to_left_sets_each_record_apart_and_shows_markup_as_typed(full, manager, read_in):
    Client.objects.filter(pk=full.pk).update(name="Clinic <2> (East)", notes="<i>Call</i>\n(2)")
    tag, body = main_part(read_in("ar", manager).get(page_of(full)))
    assert 'lang="ar"' in tag
    assert "<bdi>Clinic &lt;2&gt; (East)</bdi></h1>" in body
    assert '<span class="vr-id-text">Clinic &lt;2&gt; (East)</span></li>' in body
    assert "<dd><bdi>&lt;i&gt;Call&lt;/i&gt;<br>(2)</bdi></dd>" in body
    assert '<a href="tel:(555)010-0100"><span class="vr-id-text">(555) 010-0100</span></a>' in body
    assert '<span class="vr-id-text">1 Example Road</span><br>' in body
    assert '<span class="vr-id vr-id-whole">985 112 000 777 001</span>' in body
    assert "<td><bdi>2 Example Road, Exampleville</bdi></td>" in body
    assert '<small"><bdi>Front desk</bdi></span>'.replace("<small", "small") in body
    # In one element, so that a phone's card keeps the names and the comma in one line of text.
    sites = "<bdi>North barn</bdi>, <bdi>Old office</bdi>"
    assert f"<td><div>{sites}</div></td>" in body
    assert "<td><bdi>Beagle cross</bdi></td>" in body and "<td><bdi>Dog</bdi></td>" in body


@pytest.mark.django_db
def test_the_words_add_no_queries(full, manager, read_in):
    """Neither in another language nor for each animal, group, site and contact."""

    def asked(code):
        client = read_in(code, manager)
        client.get(page_of(full))
        with CaptureQueriesContext(connection) as queries:
            assert client.get(page_of(full)).status_code == 200
        return len(queries)

    few = asked("en")
    assert asked("ar") == few
    dog, farm = AnimalSpecies.objects.get(code="DOG"), full.sites.get(code="NORTH")
    for number in range(3, 7):
        animal = Animal.objects.create(
            number=f"AN-{number:06d}", client=full, species=dog, name="More"
        )
        AnimalIdentifier.objects.create(animal=animal, scheme="tattoo", value=f"T{number}")
        AnimalGroup.objects.create(
            number=f"GR-{number:06d}",
            client=full,
            premises=farm,
            species=dog,
            name=f"More {number}",
            kind="lot",
            created_by=manager,
        )
        ClientSite.objects.create(client=full, name=f"Barn {number}", kind="premises")
        contact = ClientContact.objects.create(
            client=full, name=f"Kim {number}", phone="555-0105", responsibilities=["billing"]
        )
        contact.sites.add(farm)
    assert asked("ar") == few


@pytest.mark.django_db
def test_readers_who_may_not_change_it_are_offered_nothing_to_change(full, make_user, read_in):
    """The language changes no permission."""
    body = main_part(read_in("fr", make_user("page-reader", "billing")).get(page_of(full)))[1]
    for name in ("client-edit", "site-create", "contact-create"):
        assert reverse(f"clients:{name}", args=[full.pk]) not in body
    assert "Définir l’accès" not in body and "Ajouter un animal" not in body
    assert "Chronologie" in texts(body)
    portal = make_user("page-portal", client=full)
    assert read_in("fr", portal).get(page_of(full)).status_code == 403


@pytest.mark.django_db
def test_the_timeline_and_the_forms_stay_in_english_and_say_so(full, manager, read_in):
    client = read_in("fr", manager)
    Client.objects.filter(pk=full.pk).update(is_active=False)
    contact, site = full.contacts.first(), full.sites.first()
    account = PortalAccess.objects.get(client=full).user
    for name, args, words in (
        ("client-timeline", [], {"Client organizations", "Timeline"}),
        (
            "client-edit",
            [],
            {"This organization is inactive. Its records and history stay readable."},
        ),
        ("site-edit", [site.pk], {"Client organizations", "Save changes"}),
        ("contact-edit", [contact.pk], {"Client organizations", "Save changes"}),
        ("portal-access-edit", [account.pk], {"Client organizations", "Linked contact"}),
    ):
        tag, body = main_part(client.get(reverse(f"clients:{name}", args=[full.pk, *args])))
        assert 'lang="en"' in tag, name
        assert words <= texts(body), (name, words - texts(body))
