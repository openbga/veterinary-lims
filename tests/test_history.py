"""The History panel (core.history, core.history_views, includes/history_panel.html and
includes/history_item.html): kinds, the interval-basis marker, the correction table, the order
each person chooses and the view that saves it."""

import ast
import importlib
import re
from pathlib import Path

import pytest
from django.conf import settings
from django.contrib.auth.models import Group
from django.template import Context, RequestContext, Template
from django.test import RequestFactory
from django.urls import reverse
from django.utils import translation

from accessions.models import COLLECTION_BASIS_FIELDS
from accounts.models import User
from animals.vocabulary import INTERVAL_BASIS_FIELDS
from core import history
from core.models import UserPreference

ROOT = Path(settings.BASE_DIR)
ACTION = re.compile(r"^[a-z][a-z_]*\.[a-z][a-z_]*$")
SKIPPED = {".venv", ".local", "e2e", "tests", "migrations", "tools", "website", "staticfiles"}

# The f-string families the source builds from a value it checked against a fixed list: the
# list, as the code reads it. A new family fails the test below until it is listed here.
FAMILIES = {
    ("runs/acceptance.py", "run."): {"run.accepted", "run.rejected"},
}
# The actions a model's audit_action property names (record_event(action=row.audit_action)).
PROPERTIES = {
    "billing.invoice_issued",
    "billing.credit_issued",
    *(f"notification.{verb}" for verb in ("recorded", "corrected", "withdrawn")),
    *(f"retention.{kind}" for kind in ("location", "correction", "disposal", "withdrawal")),
}


def sources():
    for path in sorted(ROOT.rglob("*.py")):
        relative = path.relative_to(ROOT)
        if SKIPPED.intersection(relative.parts) or relative.parts[0].startswith("test"):
            continue
        yield relative.as_posix(), ast.parse(path.read_text())


def literals(node):
    """The strings a constant or a conditional of constants can be."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return {node.value}
    if isinstance(node, ast.IfExp):
        return literals(node.body) | literals(node.orelse)
    return set()


def audit_calls(tree):
    """(call, enclosing function) for each record_event(...), AuditEvent.objects.create(...) and
    AuditEvent(...) kept by core.access."""
    functions = [
        n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
    ]
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        callee = ast.unparse(node.func)
        if callee.endswith("record_event") or callee in ("AuditEvent.objects.create", "AuditEvent"):
            enclosing = [f for f in functions if f.lineno <= node.lineno <= f.end_lineno]
            yield node, (enclosing[-1] if enclosing else None)


def module_of(path):
    return importlib.import_module(path.removesuffix(".py").replace("/", "."))


def assigned(function, name):
    """The strings the function assigns to `name`, or loops over it from (a tuple's first item)."""
    found = set()
    for node in ast.walk(function):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == name:
                    found |= literals(node.value)
                elif isinstance(target, ast.Tuple) and isinstance(node.value, ast.Tuple):
                    for element, value in zip(target.elts, node.value.elts, strict=False):
                        if isinstance(element, ast.Name) and element.id == name:
                            found |= literals(value)
        if isinstance(node, ast.For) and isinstance(node.target, ast.Tuple):
            if any(isinstance(e, ast.Name) and e.id == name for e in node.target.elts):
                found |= {
                    constant.value
                    for constant in ast.walk(function)
                    if isinstance(constant, ast.Constant)
                    and isinstance(constant.value, str)
                    and ACTION.match(constant.value)
                }
    return found


def resolved(node, path):
    """The strings an argument can be: constants, or a constant of its module (LINKED)."""
    if isinstance(node, ast.IfExp):
        return resolved(node.body, path) | resolved(node.orelse, path)
    found = literals(node)
    if not found and isinstance(node, (ast.Name, ast.Attribute)):
        try:
            value = eval(ast.unparse(node), vars(module_of(path)))  # noqa: S307 - a constant
        except NameError, AttributeError:
            return set()
        found = {value} if isinstance(value, str) else set()
    return found


def imports(tree, name):
    """Whether the module imports `name` from another (from x import name)."""
    return any(
        isinstance(node, ast.ImportFrom) and any(alias.name == name for alias in node.names)
        for node in ast.walk(tree)
    )


def passed(trees, home, function, name):
    """The strings every call of `function` (defined in the tree `home`) passes as its parameter
    `name`, across the source."""
    positional = [arg.arg for arg in function.args.args]
    position = positional.index(name) if name in positional else None
    found = set()
    for path, tree in trees:
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            # A bare name calls the function of its own module or one it imports by name;
            # module.name may call another module's.
            if isinstance(func, ast.Name):
                if func.id != function.name or not (tree is home or imports(tree, func.id)):
                    continue
            elif not (isinstance(func, ast.Attribute) and func.attr == function.name):
                continue
            for keyword in node.keywords:
                if keyword.arg == name:
                    found |= resolved(keyword.value, path)
            if position is not None and position < len(node.args):
                found |= resolved(node.args[position], path)
    return found


def recorded_actions():
    """Every audit action the source records: (actions, sites it could not read)."""
    trees = list(sources())
    actions, unread = set(), []
    for path, tree in trees:
        if path == "core/audit.py":  # record_event itself
            continue
        for call, function in audit_calls(tree):
            value = next((k.value for k in call.keywords if k.arg == "action"), None)
            if value is None:
                continue
            found = resolved(value, path)
            if isinstance(value, ast.Name) and not found:
                found = assigned(function, value.id) or passed(trees, tree, function, value.id)
            elif isinstance(value, ast.JoinedStr):
                prefix = value.values[0].value
                formatted = value.values[1].value
                if (path, prefix) in FAMILIES:
                    found = FAMILIES[(path, prefix)]
                elif isinstance(formatted, ast.Name):
                    suffixes = assigned(function, formatted.id) or passed(
                        trees, tree, function, formatted.id
                    )
                    found = {prefix + suffix for suffix in suffixes}
                elif isinstance(formatted, ast.Attribute):  # entry.audit_action and the like
                    found = set()
            if not found and not (
                isinstance(value, ast.Attribute) and value.attr == "audit_action"
            ):
                unread.append(f"{path}:{call.lineno} {ast.unparse(value)}")
            actions |= found
    return actions, unread


def test_every_recorded_action_is_grouped_or_left_under_all_deliberately():
    actions, unread = recorded_actions()
    assert not unread, f"read these audit actions in the test (FAMILIES): {unread}"
    actions |= PROPERTIES
    assert len(actions) > 150, "the scan lost the source"
    missing = sorted(actions - history.ACTION_KINDS.keys() - history.ALL_ONLY)
    assert not missing, f"Put these in core.history.ACTION_KINDS or ALL_ONLY: {missing}"
    assert not history.ACTION_KINDS.keys() & history.ALL_ONLY, "an action has one place"
    assert set(history.ACTION_KINDS.values()) == set(history.KINDS)


def test_the_mapping_names_only_actions_the_source_records():
    actions, _unread = recorded_actions()
    actions |= PROPERTIES
    stale = sorted((history.ACTION_KINDS.keys() | history.ALL_ONLY) - actions)
    assert not stale, f"no longer recorded; remove from core.history: {stale}"


@pytest.mark.parametrize(
    ("action", "kind"),
    [
        ("accession.corrected", history.CORRECTIONS),
        ("animal.updated", history.CORRECTIONS),
        ("result.changed", history.CORRECTIONS),
        ("specimen.decided", history.DECISIONS),
        ("orderedtest.reviewed", history.DECISIONS),
        ("hold.placed", history.DECISIONS),
        ("orderedtest.ordered", history.ORDERS),
        ("result.entered", history.ORDERS),
        ("accession.received", None),
        ("account.created", None),
        ("", None),
        (None, None),
        ("something.unknown", None),
    ],
)
def test_an_action_has_its_kind_or_none(action, kind):
    assert history.kind_of(action) == kind


def test_the_interval_basis_fields_are_those_an_interval_is_chosen_by():
    assert {"species", "sex", "birth_date", "estimated_age_value"} <= INTERVAL_BASIS_FIELDS
    assert COLLECTION_BASIS_FIELDS == {"collected_on"}


@pytest.mark.parametrize(
    ("before", "after", "fields", "changed"),
    [
        ({"sex": "male"}, {"sex": "female"}, INTERVAL_BASIS_FIELDS, True),
        ({"species": 1}, {"species": 2}, INTERVAL_BASIS_FIELDS, True),
        ({"birth_date": None}, {"birth_date": "2020-01-01"}, INTERVAL_BASIS_FIELDS, True),
        ({"estimated_age_value": "2"}, {"estimated_age_value": "3"}, INTERVAL_BASIS_FIELDS, True),
        ({"name": "Rex"}, {"name": "Max"}, INTERVAL_BASIS_FIELDS, False),
        ({"sex": "male"}, {"sex": "male"}, INTERVAL_BASIS_FIELDS, False),
        ({"sex": "male"}, {}, INTERVAL_BASIS_FIELDS, False),  # not written: not changed
        (
            {"collected_on": "2026-01-01"},
            {"collected_on": "2026-01-02"},
            COLLECTION_BASIS_FIELDS,
            True,
        ),
        ({"priority": "routine"}, {"priority": "stat"}, COLLECTION_BASIS_FIELDS, False),
        (None, None, COLLECTION_BASIS_FIELDS, False),
    ],
)
def test_changes_basis(before, after, fields, changed):
    assert history.changes_basis(before, after, fields) is changed


# --- The component -------------------------------------------------------------------------------


def staff_user(name="history-reader", role="technologist", **extra):
    user = User.objects.create_user(name, f"{name}@example.invalid", "test-password-729!", **extra)
    user.groups.add(Group.objects.get_or_create(name=role)[0])
    return user


def render(source, user, **context):
    request = RequestFactory().get("/records/1/")
    request.user = user
    request._vr_preferences = None
    template = Template("{% load ui %}" + source)
    # RequestContext: the csrf_token every page has (the order form carries it).
    return template.render(RequestContext(request, {"user": user, **context}))


ENTRIES = [
    {"title": "Accession received", "action": "accession.received", "n": 1},
    {"title": "Details corrected", "action": "accession.corrected", "n": 2},
    {"title": "Status followed its orders", "action": "accession.status_followed", "n": 3},
    {"title": "Accession cancelled", "action": "accession.cancelled", "n": 4},
]
LOOP = (
    "{% history_panel events=entries %}{% for e in entries %}"
    "{% history_item title=e.title action=e.action changes=e.changes reason=e.reason "
    "interval_basis=e.basis %}{% endfor %}{% endhistory_panel %}"
)


def titles(html):
    return re.findall(r'<span class="vr-timeline-title">([^<]+)</span>', html)


@pytest.mark.django_db
def test_entries_show_newest_first_by_default_and_oldest_first_by_choice():
    user = staff_user()
    html = render(LOOP, user, entries=ENTRIES)
    assert titles(html) == [e["title"] for e in reversed(ENTRIES)]
    assert 'data-vr-history="newest"' in html
    UserPreference.objects.create(user=user, key=history.ORDER_KEY, value=history.OLDEST)
    html = render(LOOP, user, entries=ENTRIES)
    assert titles(html) == [e["title"] for e in ENTRIES]
    assert 'data-vr-history="oldest"' in html
    # Entries given newest first come out the same way.
    given = (
        "{% history_panel events=entries newest_first=True %}{% for e in entries %}"
        "{% history_item title=e.title action=e.action %}{% endfor %}{% endhistory_panel %}"
    )
    assert titles(render(given, user, entries=list(reversed(ENTRIES)))) == [
        e["title"] for e in ENTRIES
    ]


@pytest.mark.django_db
def test_a_panel_without_a_body_orders_its_audit_events_too():
    from django.db import transaction

    from core.audit import record_event

    user = staff_user()
    with transaction.atomic():
        first = record_event(actor=user, action="client.created", obj=user, after={})
        second = record_event(actor=user, action="client.updated", obj=user, reason="Typo")
    html = render(
        "{% history_panel events=events %}{% endhistory_panel %}", user, events=[first, second]
    )
    assert titles(html) == ["Client updated", "Client created"]
    assert 'data-vr-history-kind="corrections"' in html


@pytest.mark.django_db
def test_filters_count_each_kind_and_are_hidden_until_the_script_runs():
    html = render(LOOP, staff_user(), entries=ENTRIES)
    filters = re.search(r"<div class=\"vr-history-filters\"[^>]*>", html).group(0)
    assert "hidden" in filters and 'role="group"' in filters
    counts = dict(re.findall(r'data-vr-history-filter="(\w*)" data-vr-count="(\d+)"', html))
    assert counts == {"": "4", "corrections": "1", "decisions": "1", "orders": "1"}
    assert re.search(r'aria-pressed="true"[^>]*data-vr-history-filter=""', html)
    assert html.count('aria-pressed="false"') == 3
    # An entry of no kind is under All only: it carries no kind.
    assert html.count("data-vr-history-kind=") == 3
    assert 'role="status"' in html


def test_an_entry_that_corrects_an_earlier_one_is_a_correction_whatever_action_it_reuses():
    assert history.kind_of("casedisposition.recorded") == history.DECISIONS
    assert history.kind_of("casedisposition.recorded", True) == history.CORRECTIONS
    assert history.kind_of("referral.assigned") == history.ORDERS
    assert history.kind_of("referral.received", True) == history.CORRECTIONS
    assert history.kind_of("results.case_assignment_changed") == history.CORRECTIONS
    assert history.kind_of("", True) == history.CORRECTIONS


@pytest.mark.django_db
def test_a_marked_correction_is_counted_under_corrections():
    entries = [
        {"title": "Disposition recorded", "action": "casedisposition.recorded"},
        {"title": "Disposition corrected", "action": "casedisposition.recorded", "fix": True},
    ]
    source = (
        "{% history_panel events=entries %}{% for e in entries %}"
        "{% history_item title=e.title action=e.action correction=e.fix %}"
        "{% endfor %}{% endhistory_panel %}"
    )
    html = render(source, staff_user(), entries=entries)
    counts = dict(re.findall(r'data-vr-history-filter="(\w*)" data-vr-count="(\d+)"', html))
    assert counts == {"": "2", "corrections": "1", "decisions": "1", "orders": "0"}


@pytest.mark.django_db
def test_a_filter_that_matches_nothing_says_so_and_offers_every_kind():
    html = render(LOOP, staff_user(), entries=ENTRIES)
    none = re.search(r"<div class=\"vr-history-none\"[^>]*>.*?</div>", html, re.S).group(0)
    assert "hidden" in none.split(">", 1)[0]  # the script shows it when a filter matches nothing
    assert "No entries of this kind." in none and ">Show every kind</button>" in none
    plain = [{"title": "Note", "action": ""}, {"title": "Other note", "action": ""}]
    assert "vr-history-none" not in render(LOOP, staff_user("history-plain"), entries=plain)


@pytest.mark.django_db
def test_without_the_pages_request_and_token_the_panel_offers_no_order():
    """An include rendered with `only` and without request and csrf_token: an Order form there
    could not be saved, so the panel leaves it out and keeps its filters."""
    template = Template("{% load ui %}" + LOOP)
    html = template.render(Context({"entries": ENTRIES}))
    assert "data-vr-history-order" not in html
    assert "data-vr-history-filters" in html
    assert 'data-vr-history="newest"' in html


@pytest.mark.django_db
def test_show_all_appears_only_past_five_entries_and_every_entry_is_drawn():
    user = staff_user()
    few = render(LOOP, user, entries=ENTRIES)
    assert "data-vr-history-more" not in few
    many = [{"title": f"Entry {n}", "action": "accession.corrected"} for n in range(1, 13)]
    html = render(LOOP, user, entries=many)
    assert len(titles(html)) == 12  # the server draws all; the script shows the latest five
    button = re.search(r"<button[^>]*data-vr-history-more[^>]*>([^<]*)</button>", html)
    assert button and "hidden" in button.group(0) and button.group(1) == "Show all 12 entries"
    assert 'data-vr-history-shown="5"' in html


@pytest.mark.django_db
def test_one_entry_has_no_tools_and_a_fixed_panel_keeps_its_order():
    user = staff_user()
    one = render(LOOP, user, entries=ENTRIES[:1])
    assert "data-vr-history-tools" not in one and "data-vr-history=" not in one
    fixed = (
        "{% history_panel events=entries fixed=True %}{% for e in entries %}"
        "{% history_item title=e.title action=e.action %}{% endfor %}{% endhistory_panel %}"
    )
    html = render(fixed, user, entries=ENTRIES)
    assert titles(html) == [e["title"] for e in ENTRIES]
    assert "data-vr-history-tools" not in html


@pytest.mark.django_db
def test_entries_without_kinds_have_the_order_but_no_filters():
    entries = [{"title": "Request submitted"}, {"title": "Accession opened"}]
    html = render(LOOP, staff_user(), entries=entries)
    assert "data-vr-history-order" in html and "data-vr-history-filters" not in html


@pytest.mark.django_db
def test_the_order_form_posts_to_the_view_and_comes_back_to_the_panel():
    html = render(LOOP, staff_user(), entries=ENTRIES)
    form = re.search(r"<form[^>]*data-vr-history-order[^>]*>.*?</form>", html, re.S).group(0)
    assert f'action="{reverse("history-order")}"' in form and 'method="post"' in form
    assert 'name="csrfmiddlewaretoken"' in form
    assert 'name="next" value="/records/1/#history-heading"' in form
    assert re.search(r'<option value="newest" selected\s*>Newest first</option>', form)
    assert re.search(r'<option value="oldest"\s*>Oldest first</option>', form)
    assert 'id="history-heading-order"' in form and 'for="history-heading-order"' in form
    assert ">Show</button>" in form


@pytest.mark.django_db
def test_a_correction_shows_field_was_and_now_and_its_reason_under_a_label():
    entries = [
        {
            "title": "Details corrected",
            "action": "accession.corrected",
            "changes": [("Collection date", "2026-01-02", "2026-01-01"), ("Priority", "", "STAT")],
            "reason": "Date misread\nfrom the form",
            "basis": True,
        },
        {"title": "Accession received", "action": "accession.received"},
    ]
    html = render(LOOP, staff_user(), entries=entries)
    table = re.search(r'<table class="table vr-table vr-history-changes">.*?</table>', html, re.S)
    assert table, html
    table = table.group(0)
    heads = re.findall(r'<th scope="col">(\w+)</th>', table)
    assert heads == ["Field", "Was", "Now"]
    assert (
        '<th scope="row">Collection date</th><td><del class="vr-prior">2026-01-02</del></td>'
        "<td>2026-01-01</td>" in table
    )
    assert (
        '<th scope="row">Priority</th><td><del class="vr-prior">blank</del></td><td>STAT</td>'
        in table
    )
    assert '<span class="vr-history-label">Reason</span> Date misread<br>from the form' in html
    assert html.count("Changes the interval basis") == 1
    marker = re.search(
        r'<span class="vr-status"[^>]*>.*?Changes the interval basis</span>', html, re.S
    )
    assert marker and 'data-tone="warning"' in marker.group(0)
    assert "vr-status-glyph" in marker.group(0)  # a glyph and words, never colour alone


@pytest.mark.django_db
def test_an_entry_leads_with_what_and_who_then_when():
    user = staff_user(first_name="Ada", last_name="Example")
    from django.utils import timezone

    html = render(
        "{% history_panel events=e %}{% history_item title='Hold placed' actor=user at=at %}"
        "{% endhistory_panel %}",
        user,
        e=[1],
        at=timezone.now(),
    )
    head = re.search(r'<div class="vr-timeline-head">.*?</div>', html, re.S).group(0)
    assert head.index("Hold placed") < head.index("by Ada Example") < head.index("<time")
    # The time format the page words itself (at_text) is kept.
    custom = render(
        "{% history_panel events=e %}{% history_item title='Changed' at=at at_text='2026-01-01 "
        "09:00:00 -05:00' %}{% endhistory_panel %}",
        user,
        e=[1],
        at=timezone.now(),
    )
    assert ">2026-01-01 09:00:00 -05:00</time>" in custom


# --- The person's language (core.language) --------------------------------------------------------

CHOSEN = [code for code, _name in settings.LANGUAGES if code != "en"]
CHANGE = {
    "title": "Details corrected",
    "action": "accession.corrected",
    "changes": [("Priority", "", "STAT")],
    "reason": "Misread",
    "basis": True,
}


@pytest.mark.django_db
@pytest.mark.parametrize("code", CHOSEN)
def test_the_tools_are_in_the_persons_language_and_an_english_entry_stays_english(code):
    """On a page still in English the tools name their language; the entries keep the page's."""
    entries = [CHANGE, *({"title": f"Entry {n}", "action": "hold.placed"} for n in range(6))]
    english = render(LOOP, staff_user(), entries=entries)
    with translation.override(code):
        html = render(LOOP, User.objects.get(), entries=entries)
        same = {"fr": {"Corrections"}}.get(code, set())
        for context, text in (
            ("history", "All"),
            ("history", "Order"),
            ("history", "Decisions"),
            (None, "Corrections"),
            (None, "Orders and results"),
            (None, "Newest first"),
            (None, "Oldest first"),
            (None, "Show"),
            (None, "Show entries of one kind"),
            (None, "No entries of this kind."),
            (None, "Show every kind"),
            (None, "Show all {count} entries"),
            (None, "{filter}: {count} entries"),
            (None, "{filter}: 1 entry"),
            (None, "{filter}: no entries"),
            (None, "{filter}: the latest {shown} of {count} entries"),
        ):
            own = translation.pgettext(context, text) if context else translation.gettext(text)
            assert own != text or text in same, text
            wrapped = re.compile(r'[>"]\s*' + re.escape(own) + r'\s*[<"]')
            assert wrapped.search(html), (text, own)
            assert re.search(r'[>"]\s*' + re.escape(text) + r'\s*[<"]', english), text
        more = translation.gettext("Show all {count} entries").replace("{count}", "7")
    assert f">{more}</button>" in html and ">Show all 7 entries</button>" in english
    tools = ("tools", "none", "more", "status")
    for hook in tools:
        tag = re.search(rf"<(?:div|button|p)[^>]* data-vr-history-{hook}[ >][^>]*", html).group(0)
        assert f'lang="{code}"' in tag, hook
    assert "lang=" not in english
    listed = re.compile(r'<ol class="vr-timeline".*?</ol>', re.S)
    entry = listed.search(html).group(0)
    assert entry == listed.search(english).group(0) and ">blank</del>" in entry
    assert "Changes the interval basis</span>" in entry


@pytest.mark.django_db
def test_an_entry_on_a_translated_page_words_its_labels_in_the_persons_language():
    source = (
        "{% history_panel events=entries title='Historial' %}{% for e in entries %}"
        "{% history_item title='Datos corregidos' changes=e.changes reason=e.reason "
        "interval_basis=e.basis translated=True %}{% endfor %}{% endhistory_panel %}"
    )
    with translation.override("es"):
        html = render(source, staff_user(), entries=[CHANGE])
    assert re.findall(r'<th scope="col">([^<]+)</th>', html) == ["Campo", "Antes", "Ahora"]
    assert '<caption class="visually-hidden">Qué ha cambiado</caption>' in html
    assert '<del class="vr-prior">en blanco</del>' in html
    assert "Cambia la base del intervalo de referencia</span>" in html
    assert '<span class="vr-history-label">Motivo</span> <bdi>Misread</bdi>' in html


@pytest.mark.django_db
def test_an_entry_on_a_translated_page_says_who_in_the_persons_language():
    """The person's name is set apart in a phrase of the language's own order; a caller's words
    before the name, and an entry on a page still in English, stay as they were."""
    person = staff_user()
    name = person.get_full_name() or person.get_username()
    source = (
        "{% history_panel events=entries title='H' fixed=True %}"
        "{% history_item title='T' actor=person translated=True %}"
        "{% history_item title='T' actor=person by='Released by' translated=True %}"
        "{% history_item title='T' actor=person %}{% endhistory_panel %}"
    )

    def actors(code):
        with translation.override(code):
            html = render(source, person, entries=[1], person=person)
        return re.findall(r'<span class="vr-timeline-actor">(.*?)</span>', html)

    others = [f"Released by {name}", f"by {name}"]
    assert actors("en") == [f"by <bdi>{name}</bdi>", *others]
    assert actors("es") == [f"por <bdi>{name}</bdi>", *others]
    assert actors("hi") == [f"<bdi>{name}</bdi> द्वारा", *others]


# --- The view ------------------------------------------------------------------------------------


@pytest.mark.django_db
def test_the_order_needs_a_signed_in_person(client):
    response = client.post(reverse("history-order"), {"order": "oldest"})
    assert response.status_code == 302 and "/accounts/login/" in response["Location"]
    assert not UserPreference.objects.exists()


@pytest.mark.django_db
def test_the_order_is_posted_only(client):
    client.force_login(staff_user())
    assert client.get(reverse("history-order")).status_code == 405


@pytest.mark.django_db
def test_the_order_needs_the_csrf_token():
    from django.test import Client

    browser = Client(enforce_csrf_checks=True)
    browser.force_login(staff_user())
    assert browser.post(reverse("history-order"), {"order": "oldest"}).status_code == 403
    assert not UserPreference.objects.filter(key=history.ORDER_KEY).exists()


@pytest.mark.django_db
def test_the_order_is_saved_for_the_requesting_person_only(client):
    me, other = staff_user("history-me"), staff_user("history-other")
    client.force_login(me)
    response = client.post(
        reverse("history-order"),
        {"order": "oldest", "next": "/accessions/1/#history-heading", "user": other.pk},
    )
    assert response.status_code == 302
    assert response["Location"] == "/accessions/1/#history-heading"
    assert UserPreference.objects.get(user=me, key=history.ORDER_KEY).value == "oldest"
    assert not UserPreference.objects.filter(user=other).exists()
    # Newest first is the default: choosing it removes the setting.
    client.post(reverse("history-order"), {"order": "newest"})
    assert not UserPreference.objects.filter(user=me).exists()


@pytest.mark.django_db
def test_a_background_save_answers_without_a_page(client):
    client.force_login(staff_user())
    response = client.post(
        reverse("history-order"), {"order": "oldest"}, HTTP_X_REQUESTED_WITH="fetch"
    )
    assert response.status_code == 204
    refused = client.post(
        reverse("history-order"), {"order": "sideways"}, HTTP_X_REQUESTED_WITH="fetch"
    )
    assert refused.status_code == 400
    assert UserPreference.objects.get(key=history.ORDER_KEY).value == "oldest"


@pytest.mark.django_db
def test_the_order_never_returns_to_another_site(client):
    client.force_login(staff_user())
    response = client.post(
        reverse("history-order"), {"order": "oldest", "next": "https://example.invalid/phish"}
    )
    assert response["Location"] == reverse("dashboard")


@pytest.mark.django_db
def test_a_stored_order_that_is_not_oldest_reads_as_newest(client):
    user = staff_user()
    UserPreference.objects.create(user=user, key=history.ORDER_KEY, value="sideways")
    request = RequestFactory().get("/")
    request.user = user
    assert history.order_for(request) == history.NEWEST


@pytest.mark.django_db
def test_scripts_cannot_set_the_order_through_the_general_preference_address(client):
    client.force_login(staff_user())
    response = client.post(
        reverse("preference"),
        {"key": history.ORDER_KEY, "value": "oldest"},
        content_type="application/json",
    )
    assert response.status_code == 400
    assert not UserPreference.objects.exists()
