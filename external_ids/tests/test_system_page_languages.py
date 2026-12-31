"""Find by identifier and the External systems list, a system's own page and the forms that add and
change one, in the person's language (core.language): titles, facts, statuses, filters, help,
notices, history and every refusal a person can meet are translated, while identifiers, numbers,
the names of systems, their schemes and codes, and reasons stay as entered."""

import html
import re

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import translation

from accessions.specimens import add_specimen
from accessions.tests.language_fixtures import (
    CHOSEN,
    in_words,
    left_in_english,
    main_part,
    shown,
    texts,
)
from core.models import AuditEvent
from external_ids import services, views
from external_ids.forms import IdentifierFilter, SystemEditForm, SystemFilter, SystemForm
from external_ids.models import ExternalSystem, RecordKind
from external_ids.services import end_identifier, update_system
from external_ids.wording import RECORD_KINDS

pytest_plugins = ["accessions.tests.language_fixtures"]
pytestmark = pytest.mark.django_db

EVERY = ["en", *CHOSEN]
FIND = reverse("external_ids:find")
LIST = reverse("external_ids:system-list")
NEW = reverse("external_ids:system-create")
OF, NUMBER = "external system", "external identifier"
REASON = "Agreed (note 2)."
REQUIRED = "This field is required."
NAMED = "<b>Hill</b> {2} (3)"
SAFE = "&lt;b&gt;Hill&lt;/b&gt; {2} (3)"
# Written the same in these languages.
SAME = {("Code", "fr"), ("Status", "id"), ("No", "es"), ("Animal", "es"), ("Animal", "fr")}
SAME |= {("Animal", "pt")}


def own_words(code, text, context=None):
    """`text` in the language `code`, which must have words of its own for it."""
    own = in_words(code, text, context)
    assert (own == text) is (code == "en" or (text, code) in SAME), f"{code}: {text!r}"
    return shown(own)


def read(markup):
    """What a reader gets of `markup`: the tags add no space of their own."""
    return html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", markup))).strip()


def page_of(system):
    return reverse("external_ids:system-detail", args=[system.pk])


def edit(system):
    return reverse("external_ids:system-edit", args=[system.pk])


def changes(system, **given):
    """What the form that changes `system` posts."""
    return {
        "name": system.name,
        "scheme": system.scheme,
        "is_active": "on",
        "expected_revision": system.revision,
        "reason": REASON,
        **given,
    }


def in_the_language(page, code):
    tag, body = main_part(page)
    assert page.status_code == 200
    assert (f'lang="{code}"' in tag) is (code != "en") and 'lang="en"' not in tag + body
    return body


def rows_of(body):
    """Each row of the list, cell by cell, as a reader gets it."""
    rows = re.findall(r"<tr>.*?</tr>", body[body.index("<tbody>") :], re.S)
    return [[read(cell) for cell in re.findall(r"<t[hd][ >].*?</t[hd]>", r, re.S)] for r in rows]


def entries_of(body):
    """Each entry of the History panel, newest first: its title, and its rows of field, was, now."""
    history = body[body.index('id="history-heading"') :].split("</ol>")[0]
    found = []
    for entry in history.split('<li class="vr-history-item"')[1:]:
        title = re.search(r'<span class="vr-timeline-title">(.*?)</span>', entry, re.S)[1]
        table = entry.split("<tbody>")[1].split("</tbody>")[0] if "<tbody>" in entry else ""
        cells = [
            [read(cell) for cell in re.findall(r"<t[hd][ >].*?</t[hd]>", row, re.S)]
            for row in table.split("</tr>")[:-1]
        ]
        found.append((read(title), cells, entry))
    return found


@pytest.fixture
def held(accession, rex, serum, visits, referral, add, cs):
    """A number on a record of each kind, the specimen a demonstration one, and one that ended."""
    specimen = add_specimen(
        actor=cs,
        accession_id=accession.pk,
        subject=accession.subjects.get().pk,
        specimen_type=serum.pk,
        type_shown=serum.name,
        coolant_state="cold",
        decision="accepted",
        is_demonstration=True,
    )
    ended = add(accession, visits, "V (0) {1}")
    end_identifier(actor=cs, identifier_id=ended.pk, expected_revision=1, reason=REASON)
    add(rex, visits, "V (1)")
    add(specimen, referral, "V (2)")
    return specimen


@pytest.fixture
def renamed(sup, visits):
    """The practice's system with another name and scheme, and retired."""
    return update_system(
        actor=sup,
        system_id=visits.pk,
        expected_revision=1,
        reason=REASON,
        name=NAMED,
        scheme="Visit (old)",
        is_active=False,
    )


def test_every_kind_of_record_has_the_models_own_name_in_english():
    assert list(RECORD_KINDS) == list(RecordKind)
    assert all(str(RECORD_KINDS[kind]) == kind.label for kind in RecordKind)


def test_the_forms_keep_the_models_own_help_in_english():
    for field in ("name", "code", "scheme"):
        assert SystemForm().fields[field].help_text == (
            ExternalSystem._meta.get_field(field).help_text
        )


@pytest.mark.parametrize("code", CHOSEN)
def test_every_word_of_the_forms_and_filters_has_a_translation(code):
    marked = []
    for form in (SystemForm, SystemEditForm):
        marked += [legend for legend, _fields in form.groups]
        for field in form().fields.values():
            marked += [field.label, field.help_text] if not field.widget.is_hidden else []
    for form in (IdentifierFilter, SystemFilter):
        for name, field in form().fields.items():
            choices = [] if name in ("q", "system") else field.choices
            marked += [field.label, *(label for _value, label in choices)]
    marked.append(IdentifierFilter().fields["system"].empty_label)
    for word in filter(None, marked):
        with translation.override("en"):
            english = str(word)
        with translation.override(code):
            assert str(word) != english or (english, code) in SAME, f"{code}: {english!r}"
    assert len(marked) > 30


@pytest.mark.parametrize("code", EVERY)
def test_find_names_each_record_and_status(held, accession, rex, cs, read_in, code):
    ExternalSystem.objects.filter(code="RVC-VISIT").update(name=NAMED)
    body = in_the_language(read_in(code, cs).get(FIND, {"q": "v ("}), code)
    current, ended = (own_words(code, text, NUMBER) for text in ("Current", "Ended"))
    kinds = {
        kind: own_words(code, text)
        for kind, text in (("a", "Accession"), ("n", "Animal"), ("s", "Specimen"))
    }
    demonstration = own_words(code, "(demonstration)")
    clinic, laboratory = f"{NAMED} · Visit number", "Example Referral Laboratory · Accession number"
    assert rows_of(body) == [
        ["V (1)", clinic, kinds["n"], rex.number, current],
        ["V (2)", laboratory, kinds["s"], f"{held.code} {demonstration}", current],
        ["V (0) {1}", clinic, kinds["a"], accession.number, ended],
    ]
    assert f"<bdi>{SAFE}</bdi>" in body and "<b>Hill" not in body
    for name, record in (
        ("accessions:detail", accession),
        ("animal:detail", rex),
        ("accessions:specimen-detail", held),
    ):
        assert f'<a href="{reverse(name, args=[record.pk])}">' in body
    for text, context in (("Identifier", None), ("System", NUMBER), ("Record", NUMBER)):
        assert f'data-vr-col-label="{own_words(code, text, context)}"' in body
    assert {
        own_words(code, "Number"),
        own_words(code, "Status"),
        own_words(code, "Identifiers found"),
        own_words(code, "Identifier as another system writes it"),
    } <= texts(body)
    assert own_words(code, "Find by identifier") in read(body.split("<h1")[1].split("</h1>")[0])
    assert own_words(code, "identifiers", "list noun") in shown(body.split("vr-pagination")[1])


@pytest.mark.parametrize("code", EVERY)
def test_finds_filters_and_their_chips(held, renamed, cs, read_in, code):
    given = {"q": "v", "system": renamed.pk, "kind": "animal"}
    page = read_in(code, cs).get(FIND, given)
    body = in_the_language(page, code)
    assert [row[0] for row in rows_of(body)] == ["V (1)"]
    retired = own_words(code, "(retired)", OF)
    option = f"{NAMED} · Visit (old)"
    if code in ("ar", "ur"):  # an option takes no markup: isolates keep its order
        option = f"\u2066{option}\u2069"
    assert {
        f"{option} {retired}",
        own_words(code, "Any system", NUMBER),
        own_words(code, "Any record", NUMBER),
        own_words(code, "Specimen"),
    } <= texts(body)
    chips = shown(body.split('class="vr-chips"')[1].split("</ul>")[0])
    for text, context in (("Record", NUMBER), ("Animal", None), ("System", NUMBER)):
        assert own_words(code, text, context) in chips


@pytest.mark.parametrize("code", EVERY)
def test_finds_empty_refused_and_unmatched_states(cs, visits, read_in, code):
    client = read_in(code, cs)
    for query, wanted in (
        (
            {},
            (
                "Type an identifier to search",
                "Type all or part of a number, or choose a system and leave Search empty to list "
                "its numbers.",
            ),
        ),
        (
            {"q": "nothing"},
            (
                "No identifiers match",
                "Check the identifier as the other system writes it, or clear the system and "
                "record filters.",
            ),
        ),
        (
            {"q": "v", "kind": "unicorn"},
            (
                "Correct the highlighted filter above. No identifiers are hidden by an invalid "
                "filter.",
            ),
        ),
    ):
        body = in_the_language(client.get(FIND, query), code)
        assert {own_words(code, text) for text in wanted} <= texts(body), query


@pytest.mark.parametrize("code", EVERY)
def test_the_list_names_statuses_and_columns(renamed, referral, sup, read_in, code):
    client = read_in(code, sup)
    body = in_the_language(client.get(LIST), code)
    active, retired = own_words(code, "Active", OF), own_words(code, "Retired", OF)
    assert rows_of(body) == [
        [NAMED, "Visit (old)", "RVC-VISIT", retired],
        ["Example Referral Laboratory", "Accession number", "REF-ACC", active],
    ]
    assert f"<bdi>{SAFE}</bdi></a>" in body and "<bdi>Visit (old)</bdi>" in body
    for text, context in (("Name", OF), ("Scheme", NUMBER), ("Code", OF), ("Status", None)):
        assert f'data-vr-col-label="{own_words(code, text, context)}"' in body
    assert {
        own_words(code, "New system"),
        own_words(code, "Name, scheme or code"),
        own_words(code, "Filter external systems"),
        own_words(code, "All statuses", OF),
        own_words(code, "All", OF),
    } <= texts(body)
    assert own_words(code, "External systems") in read(body.split("<h1")[1].split("</h1>")[0])
    assert own_words(code, "systems", "list noun") in shown(body.split("vr-pagination")[1])
    page = client.get(LIST, {"active": "no"})
    assert retired in shown(main_part(page)[1].split('class="vr-chips"')[1].split("</ul>")[0])
    assert [row.pk for row in page.context["page_obj"]] == [renamed.pk]


@pytest.mark.parametrize("code", EVERY)
def test_the_lists_empty_refused_and_unmatched_states(sup, cs, read_in, code):
    client = read_in(code, sup)
    empty = (
        "Add each system whose numbers the laboratory records beside its own, such as a "
        "practice's visit numbers or a referral laboratory's accession numbers, one entry per "
        "kind of number."
    )
    refused = "Correct the highlighted filter above. No systems are hidden by an invalid filter."
    for query, wanted in (
        ({}, ("No external systems yet", empty, "New system")),
        ({"q": "nothing"}, ("No systems match these filters",)),
        ({"active": "unicorn"}, (refused,)),
    ):
        body = in_the_language(client.get(LIST, query), code)
        assert {own_words(code, text) for text in wanted} <= texts(body), query
    assert NEW not in main_part(read_in(code, cs).get(LIST))[1]


@pytest.mark.parametrize("code", EVERY)
def test_a_systems_page_names_its_facts_and_history(
    held, renamed, rex, referral, add, sup, read_in, code
):
    page = read_in(code, sup).get(page_of(renamed))
    body = in_the_language(page, code)
    title = own_words(code, "External systems")
    assert f"<title>{SAFE} · Visit (old) · {title} · OpenBGA" in page.content.decode()
    # The name and scheme stay as entered and are set apart, so that they keep their order.
    label = f'<span class="vr-id-text">{SAFE} · Visit (old)</span>'
    assert f'<h1 class="vr-page-title">{label}</h1>' in body and "<b>Hill" not in body
    assert f'<a href="{LIST}">{title}</a>' in body
    facts = body.split('class="vr-facts"')[1].split("</dl>")[0]
    found = [
        (read(name), read(value))
        for name, value in re.findall(r"<dt>(.*?)</dt><dd[^>]*>(.*?)</dd>", facts, re.S)
    ]
    assert found == [
        (own_words(code, "Name", OF), NAMED),
        (own_words(code, "Scheme", NUMBER), "Visit (old)"),
        (own_words(code, "Code", OF), "RVC-VISIT"),
        (own_words(code, "Current identifiers it gives"), "1"),  # the ended one is not counted
    ]
    assert {
        own_words(code, "System", NUMBER),
        own_words(code, "Retired", OF),
        own_words(code, views.RETIRED_SYSTEM),
        own_words(code, "Edit system"),
        own_words(code, "History"),
    } <= texts(body)
    pointer = in_words(
        code,
        'Find a record by one of its identifiers on <a href="%(find_url)s">Find by identifier</a>.',
    )
    assert pointer % {"find_url": f"{FIND}?system={renamed.pk}"} in body
    in_meta = in_words(code, 'Code <span class="vr-id">%(code)s</span>', OF)
    assert in_meta % {"code": "RVC-VISIT"} in body
    (changed,) = entries_of(body)
    assert changed[0] == own_words(code, "System changed")
    assert changed[1] == [
        [own_words(code, "Name", OF), "Riverside Veterinary Clinic", NAMED],
        [own_words(code, "Scheme", NUMBER), "Visit number", "Visit (old)"],
        [own_words(code, "Active", OF), own_words(code, "Yes"), own_words(code, "No")],
    ]
    assert f"<bdi>{REASON}</bdi>" in changed[2]
    # What is stored stays in English and as values.
    stored = AuditEvent.objects.get(action="externalsystem.updated")
    assert (stored.before["is_active"], stored.after["is_active"]) == (True, False)
    # A system nobody changed: nothing recorded yet, and in use.
    body = in_the_language(read_in(code, sup).get(page_of(referral)), code)
    assert {
        own_words(code, "Active", OF),
        own_words(code, "No recorded changes"),
        own_words(code, "Changes to this system are listed here with their reasons."),
    } <= texts(body)


@pytest.mark.parametrize("code", EVERY)
def test_the_forms_name_their_fields(renamed, referral, sup, read_in, code):
    client = read_in(code, sup)
    kinds = (
        "One entry per kind of number: a practice that gives visit numbers and requisition "
        "numbers is two systems, one per scheme."
    )
    named = [("Name", OF), ("Scheme", NUMBER), ("System", NUMBER)]
    helped = [(SystemForm.Meta.help_texts[name], None) for name in ("name", "scheme")]
    editing = in_words(code, "Edit {system}")
    for url, title, wanted in (
        (
            NEW,
            own_words(code, "New system"),
            (
                (kinds, None),
                ("Code", OF),
                (SystemForm.Meta.help_texts["code"], None),
                ("Create system", None),
            ),
        ),
        (
            edit(renamed),
            editing.format(system=f"{NAMED} · Visit (old)"),
            (
                ("Active", OF),
                ("Retired", OF),
                (views.RETIRED_SYSTEM, None),
                (SystemEditForm.Meta.help_texts["is_active"], None),
                *((t, None) for t in ("Status", "Change record", "Reason for change")),
                ("Kept with the change in the record's history.", None),
                ("Save changes", None),
            ),
        ),
    ):
        page = client.get(url)
        body = in_the_language(page, code)
        tab = re.search(r"<title>(.*?) · OpenBGA", page.content.decode(), re.S)[1]
        assert re.sub("[\u2066-\u2069]", "", read(tab)) == title
        assert read(re.search(r"<h1.*?</h1>", body, re.S)[0]) == title
        for text, context in (*named, *helped, *wanted):
            with translation.override("en"):
                text = str(text)
            assert own_words(code, text, context) in texts(body), (url, text)
    about = in_words(
        code,
        'Code <span class="vr-id">%(code)s</span>. A system\'s code never changes. Identifiers it '
        "gave keep it; a new name or scheme applies to what is shown from now on, and the history "
        "keeps the earlier one.",
    )
    assert about % {"code": "RVC-VISIT"} in body
    # In use: no notice.
    body = main_part(client.get(edit(referral)))[1]
    assert own_words(code, views.RETIRED_SYSTEM) not in texts(body)


@pytest.mark.parametrize("code", EVERY)
def test_every_refusal_is_in_words(visits, referral, sup, read_in, code):
    client = read_in(code, sup)
    new = {"name": "Hill Clinic", "code": "hill", "scheme": "Visit number"}
    form_of = (
        "Use capital letters, digits, hyphens and underscores, starting with a letter or digit."
    )
    taken = "Another active system has this name and scheme."
    same = {"name": visits.name.upper(), "scheme": visits.scheme}
    for url, given, field, wanted in (
        (NEW, {}, "name", REQUIRED),
        (NEW, {**new, "scheme": " "}, "scheme", REQUIRED),
        (NEW, {**new, "code": "a b/"}, "code", form_of),
        (NEW, {**new, "code": "rvc-visit"}, "code", "Another system already uses this code."),
        (NEW, {**new, **same}, None, taken),
        (edit(visits), changes(visits), None, services.NO_CHANGE),
        (edit(visits), changes(visits, reason=" "), "reason", REQUIRED),
        (edit(visits), changes(visits, expected_revision=7, name="X"), None, "changed"),
        (edit(visits), changes(visits, expected_revision="x"), None, "changed"),
        (edit(visits), changes(visits, expected_revision=""), None, "changed"),
        (edit(referral), changes(referral, **same), None, taken),
    ):
        wanted = services.SYSTEM_CHANGED if wanted == "changed" else wanted
        page = client.post(url, given)
        body = shown(in_the_language(page, code))
        own = own_words(code, wanted)
        form = page.context["form"]
        with translation.override(code):  # the form is read again here, after the answer
            errors = [str(e) for e in (form.errors[field] if field else form.non_field_errors())]
        assert [shown(error) for error in errors] == [own], (url, given)
        assert own in body
    # Nothing was saved by any of them.
    assert ExternalSystem.objects.count() == 2
    assert not AuditEvent.objects.filter(object_type="external_ids.externalsystem").exists()


@pytest.mark.parametrize("code", EVERY)
def test_a_save_is_confirmed_in_words(sup, read_in, code):
    client = read_in(code, sup)
    given = {"name": NAMED, "code": "hill", "scheme": "Visit (new)"}
    page = client.post(NEW, given, follow=True)
    system = ExternalSystem.objects.get()
    label = f'<span class="vr-id-text">{SAFE} · Visit (new)</span>'
    body = in_the_language(page, code)
    assert in_words(code, "{system} added.").replace("{system}", label) in body
    assert system.code == "HILL" and system.name == NAMED
    assert entries_of(body)[0][:2] == (own_words(code, "System added"), [])
    page = client.post(edit(system), changes(system, scheme="Visit"), follow=True)
    assert own_words(code, "Changes recorded with their reason.") in texts(main_part(page)[1])
    system.refresh_from_db()
    assert system.scheme == "Visit" and system.is_active


@pytest.mark.parametrize("code", CHOSEN)
def test_no_english_is_left_on_the_pages(
    held, renamed, accession, rex, referral, sup, read_in, code
):
    records = {NAMED, "Visit (old)", "RVC-VISIT", "REF-ACC", "Riverside Veterinary Clinic"}
    records |= {f"{NAMED} · Visit (old)", "Example Referral Laboratory", "Accession number"}
    records |= {"Example Referral Laboratory · Accession number", "Visit number", REASON}
    records |= {"V (0) {1}", "V (1)", "V (2)", accession.number, rex.number, held.code}
    records |= {sup.get_full_name(), sup.username}
    urls = (f"{FIND}?q=v&kind=animal", f"{FIND}?q=v", LIST, page_of(renamed), NEW, edit(renamed))
    for url in urls:
        english, own = (main_part(read_in(each, sup).get(url))[1] for each in ("en", code))
        left = left_in_english(english, own, records)
        same = {text for text, language in SAME if language == code} | {"*", "v"}
        assert left <= same, f"{url}: {left - same}"


def test_the_language_changes_no_permission_and_adds_no_queries(
    held, visits, clinic, sup, cs, make_user, read_in
):
    portal = make_user("clinic-portal", client=clinic)
    for user, pages, changing in ((sup, 200, 200), (cs, 200, 403), (portal, 403, 403)):
        for url, status in (
            *((url, pages) for url in (f"{FIND}?q=v", LIST, page_of(visits))),
            *((url, changing) for url in (NEW, edit(visits))),
        ):
            counts = []
            for code in ("en", "ar"):
                client = read_in(code, user)
                client.get(url)
                with CaptureQueriesContext(connection) as queries:
                    page = client.get(url)
                counts.append(len(queries))
                assert page.status_code == status, (user, url)
                if url == page_of(visits):
                    assert (edit(visits) in page.content.decode()) is (user == sup)
            assert counts[0] == counts[1], url


def test_more_rows_add_no_queries_to_find_by_identifier(held, accession, rex, visits, cs, read_in):
    """Rows of every kind: each names its system and links its record."""
    client = read_in("ar", cs)

    def queries(expected):
        client.get(f"{FIND}?q=v")
        with CaptureQueriesContext(connection) as made:
            page = client.get(f"{FIND}?q=v")
        assert len(page.context["page_obj"]) == expected
        return len(made)

    before = queries(3)
    for kind, record in (("accession", accession), ("animal", rex), ("specimen", held)):
        for number in range(2):
            services.add_identifier(
                actor=cs,
                kind=kind,
                record_id=record.pk,
                system=visits,
                system_shown=str(visits),
                value=f"V-{kind}-{number}",
            )
    assert queries(9) == before
