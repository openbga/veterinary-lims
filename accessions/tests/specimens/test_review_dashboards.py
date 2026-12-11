"""Independent review of "Dashboards by role, starting with client services" (2026-12-11).

Synthetic records only. Each test asserts the intended behaviour (docs/roadmap.md, the item's
"Delivers" text, and the rules in AGENTS.md / rules-from-reviews.md); a failing test is a finding.
"""

import datetime
from html.parser import HTMLParser
from zoneinfo import ZoneInfo

import pytest
from django.contrib.auth.models import Group
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from accessions.models import Accession, Status
from accessions.services import cancel_accession
from accessions.specimen_models import Specimen
from accounts.roles import ROLES
from clients.views import CLIENT_LIST
from core import dashboards
from core.dashboards import Figure, Part
from core.models import UserPreference

pytestmark = pytest.mark.django_db

DASHBOARD = reverse("dashboard")
SPECIMENS = reverse("accessions:specimen-list")
ACCESSIONS = reverse("accessions:list")
RECEIPT_FIGURES = (
    "accessions.undecided",
    "accessions.no_specimen",
    "accessions.deviation_unconsulted",
    "accessions.received_today",
)


@pytest.fixture
def declare():
    dashboards.figures()
    added = []

    def add(figure):
        added.append(dashboards.register(figure).key)
        return figure

    yield add
    for key in added:
        dashboards._FIGURES.pop(key, None)


def _by_key(response):
    return {figure["key"]: figure for figure in response.context["figures"]}


def _listed(client, url):
    response = client.get(url)
    assert response.status_code == 200, url
    return response.context["page_obj"].paginator.count


def _cancel(accession):
    accession.refresh_from_db()
    cancel_accession(
        actor=accession.created_by,
        accession_id=accession.pk,
        expected_revision=accession.revision,
        reason="Synthetic review cancel",
    )


def _received_at(accession, moment):
    Accession.objects.filter(pk=accession.pk).update(received_at=moment)


@pytest.fixture
def board(add, accession, receive, rex, leaked, edta):
    """Records for every receipt figure, with the cases on either side of each definition."""
    pending = add()  # on the dog's accession, received now
    add(decision="accepted")
    add(
        decision="deviation",
        deviation="Under-filled tube.",
        client_consulted=True,
        client_asked=True,
        report_statement="Indices may read low.",
    )
    add(
        specimen_type=edta.pk,
        decision="deviation",
        deviation="Haemolysed.",
        report_statement="Potassium may read high.",
    )
    add(decision="rejected", rejection_reason=leaked.pk, rejection_note="Arrived empty.")
    # An older accession, received three days ago, with a pending specimen.
    old = receive(animals=[rex])
    add(accession_id=old.pk, subject=old.subjects.get().pk)
    _received_at(old, timezone.now() - datetime.timedelta(days=3))
    # A cancelled accession with a pending specimen and an unconsulted deviation.
    gone = receive(animals=[rex], priority="stat")
    add(accession_id=gone.pk, subject=gone.subjects.get().pk)
    add(
        accession_id=gone.pk,
        subject=gone.subjects.get().pk,
        decision="deviation",
        deviation="Warm.",
        report_statement="May read high.",
    )
    _cancel(gone)
    # Status Received with no specimen: one routine, one STAT.
    empty = receive(animals=[rex])
    stat_empty = receive(animals=[rex], priority="stat")
    # Status Received, no specimen, then cancelled: not counted.
    _cancel(receive(animals=[rex]))
    return {"pending": pending, "old": old, "gone": gone, "empty": empty, "stat": stat_empty}


# --- 1. Each count is its list, for the person reading ------------------------------------------


def _person(make_user, name, *roles):
    return make_user(name, *roles)


@pytest.mark.parametrize(
    "roles,view",
    [
        (("client_services",), None),
        (("admin",), "client_services"),
        (("technologist", "client_services"), "client_services"),
        (("billing", "client_services"), "client_services"),
    ],
)
def test_each_receipt_figure_and_part_is_its_list(client, make_user, board, roles, view):
    client.force_login(make_user("reader-" + "-".join(roles), *roles))
    response = client.get(DASHBOARD, {"view": view} if view else {})
    assert response.status_code == 200
    shown = _by_key(response)
    for key in RECEIPT_FIGURES:
        figure = shown[key]
        assert not figure["failed"], key
        assert _listed(client, figure["url"]) == figure["count"], key
        for part in figure["parts"]:
            assert _listed(client, part["url"]) == part["count"], (key, part["key"])
    assert shown["accessions.undecided"]["count"] == 2  # not the cancelled accession's
    assert shown["accessions.undecided"]["parts"][0]["count"] == 1  # three days old
    assert shown["accessions.deviation_unconsulted"]["count"] == 1
    assert shown["accessions.no_specimen"]["count"] == 2
    received_today = shown["accessions.received_today"]
    assert received_today["count"] == 3  # the dog's, the two empty ones; not the cancelled
    assert received_today["parts"][0]["count"] == 1  # the STAT empty one; not the cancelled STAT


@pytest.mark.parametrize("role", [r for r in ROLES if r not in ("admin", "client_services")])
def test_a_role_without_the_client_services_dashboard_sees_no_receipt_count(
    client, make_user, board, role
):
    client.force_login(make_user(f"other-{role}", role))
    # Bench dashboard item (rule 26): the Technologist dashboard, which a Pathologist also sees,
    # shows Specimens not decided yet, as the client services dashboard defines it.
    expected = {"accessions.undecided"} if role in ("technologist", "pathologist") else set()
    # Laboratory supervisor dashboard item (rule 26): Deviations without client consultation, as
    # the client services dashboard defines it, is at risk on the supervisor's dashboard.
    if role == "supervisor":
        expected = {"accessions.deviation_unconsulted"}
    for view in (None, "client_services"):
        response = client.get(DASHBOARD, {"view": view} if view else {})
        assert response.status_code == 200
        assert set(RECEIPT_FIGURES) & set(_by_key(response)) == expected, role


def test_oldest_dates_are_the_oldest_rows_of_the_list(client, make_user, board):
    client.force_login(make_user("oldest-cs", "client_services"))
    shown = _by_key(client.get(DASHBOARD))
    board["old"].refresh_from_db()
    assert shown["accessions.undecided"]["oldest_at"] == board["old"].received_at
    board["empty"].refresh_from_db()
    assert shown["accessions.no_specimen"]["oldest_at"] == board["empty"].received_at
    deviation = (
        Specimen.objects.filter(decision="deviation", client_consulted=False)
        .exclude(accession__status=Status.CANCELLED)
        .get()
    )
    assert shown["accessions.deviation_unconsulted"]["oldest_at"] == deviation.decided_at


def test_a_figure_whose_filters_cannot_be_built_reads_could_not_be_counted(
    client, make_user, board, declare
):
    """Roadmap: a figure whose query fails reads "Could not be counted" while the rest of the
    page shows. The filters a figure counts with are part of its query (core.dashboards.count
    builds them before its savepoint)."""

    def broken(today):
        raise LookupError("synthetic failure while building the filters")

    declare(
        Figure(
            key="clients.review_broken_params",
            label="Example figure with broken filters",
            definition="Review figure.",
            group="now",
            roles=("client_services",),
            url="clients:client-list",
            query=CLIENT_LIST,
            params=broken,
        )
    )
    client.raise_request_exception = False
    client.force_login(make_user("broken-params", "client_services"))
    response = client.get(DASHBOARD)
    assert response.status_code == 200
    shown = _by_key(response)
    assert shown["clients.review_broken_params"]["failed"] is True
    assert shown["accessions.undecided"]["count"] == 2


def test_a_part_whose_filters_cannot_be_built_reads_could_not_be_counted(
    client, make_user, board, declare
):
    def broken(today):
        raise LookupError("synthetic failure while building a part's filters")

    declare(
        Figure(
            key="clients.review_broken_part",
            label="Example figure with a broken part",
            definition="Review figure.",
            group="now",
            roles=("client_services",),
            url="clients:client-list",
            query=CLIENT_LIST,
            params={"active": "yes"},
            parts=(Part("broken", "Broken part", broken),),
        )
    )
    client.raise_request_exception = False
    client.force_login(make_user("broken-part", "client_services"))
    response = client.get(DASHBOARD)
    assert response.status_code == 200
    assert _by_key(response)["clients.review_broken_part"]["failed"] is True


def test_a_failed_figure_leaves_the_request_transaction_usable(client, make_user, board, declare):
    from django.db.models.expressions import RawSQL

    from core.lists import ListQuery

    broken = ListQuery(
        rows=lambda user: Specimen.objects.annotate(boom=RawSQL("1 / 0", ())).filter(boom=1),
        form_class=CLIENT_LIST.form_class,
    )
    declare(
        Figure(
            key="accessions.review_broken_sql",
            label="Example figure whose statement fails",
            definition="Review figure.",
            group="now",
            order=1,
            roles=("client_services",),
            url="clients:client-list",
            query=broken,
        )
    )
    client.force_login(make_user("broken-sql", "client_services"))
    response = client.get(DASHBOARD)
    assert response.status_code == 200
    shown = _by_key(response)
    assert shown["accessions.review_broken_sql"]["failed"] is True
    assert all(not shown[key]["failed"] for key in RECEIPT_FIGURES)
    assert Specimen.objects.exists()  # the test's own transaction still answers


def test_the_page_query_count_does_not_grow_with_accessions(client, make_user, board, receive, rex):
    client.force_login(make_user("bound-cs", "client_services"))
    client.get(DASHBOARD)

    def measured():
        with CaptureQueriesContext(connection) as queries:
            assert client.get(DASHBOARD).status_code == 200
        return len(queries)

    before = measured()
    for _ in range(5):
        receive(animals=[rex], priority="stat")
    assert measured() == before


def test_nothing_is_cached(client, make_user, board, receive, rex):
    client.force_login(make_user("fresh-cs", "client_services"))
    first = client.get(DASHBOARD)
    assert "no-cache" in first["Cache-Control"] or "max-age=0" in first["Cache-Control"]
    receive(animals=[rex])
    again = _by_key(client.get(DASHBOARD))
    assert (
        again["accessions.no_specimen"]["count"]
        == _by_key(first)["accessions.no_specimen"]["count"] + 1
    )


# --- 2. Each figure means what the roadmap says: the laboratory's midnight ---------------------


@pytest.mark.parametrize("zone", ["Pacific/Kiritimati", "Pacific/Pago_Pago"])
@pytest.mark.parametrize("minutes_after_midnight", [5, 60 * 23 + 55])
def test_received_before_today_turns_at_the_laboratorys_midnight(
    client,
    make_user,
    settings,
    monkeypatch,
    add,
    accession,
    receive,
    rex,
    zone,
    minutes_after_midnight,
):
    settings.TIME_ZONE = zone
    lab = ZoneInfo(zone)
    # Pin the clock to a moment in the laboratory's day.
    day = datetime.date(2026, 12, 9)
    now = datetime.datetime.combine(day, datetime.time(), tzinfo=lab) + datetime.timedelta(
        minutes=minutes_after_midnight
    )
    monkeypatch.setattr(timezone, "now", lambda: now)
    midnight = datetime.datetime.combine(day, datetime.time(), tzinfo=lab)
    add()  # on `accession`
    before = receive(animals=[rex], collected_on=day - datetime.timedelta(days=2))
    add(accession_id=before.pk, subject=before.subjects.get().pk)
    _received_at(accession, midnight)  # the first instant of today
    _received_at(before, midnight - datetime.timedelta(seconds=1))  # the last of yesterday
    stat_yesterday = receive(
        animals=[rex], priority="stat", collected_on=day - datetime.timedelta(days=2)
    )
    _received_at(stat_yesterday, midnight - datetime.timedelta(seconds=1))
    client.force_login(make_user("midnight-cs", "client_services"))
    shown = _by_key(client.get(DASHBOARD))
    undecided = shown["accessions.undecided"]
    assert undecided["count"] == 2
    assert undecided["parts"][0]["count"] == 1
    assert _listed(client, undecided["parts"][0]["url"]) == 1
    today = shown["accessions.received_today"]
    assert today["count"] == 1  # `accession` only, at 00:00:00 today
    assert today["parts"][0]["count"] == 0
    assert _listed(client, today["url"]) == 1


# --- 3. Which dashboard a person gets ---------------------------------------------------------


def test_view_values_never_fail(client, make_user, db):
    client.force_login(make_user("view-cs", "client_services", "technologist"))
    for query in (
        "view=client_services&view=billing",
        "view=billing&view=client_services",
        "view[]=client_services",
        "view=%00",
        "view=" + "x" * 5000,
        "view=CLIENT_SERVICES",
        "view=client_services%20",
    ):
        response = client.get(f"{DASHBOARD}?{query}")
        assert response.status_code == 200, query
        assert response.context["dashboard"].key in ("client_services", "technologist"), query


def test_a_staff_account_with_no_role_portal_and_anonymous(client, make_user, db, clinic):
    client.force_login(make_user("no-role"))
    assert client.get(DASHBOARD).status_code == 403
    assert client.get(SPECIMENS).status_code == 403
    portal = make_user("portal-review", client=clinic)
    client.force_login(portal)
    assert client.get(DASHBOARD).status_code == 302
    assert client.get(SPECIMENS).status_code in (302, 403, 404)
    client.logout()
    response = client.get(SPECIMENS)
    assert response.status_code == 302 and "login" in response["Location"]


def test_the_saved_choice_after_the_role_is_taken_away(client, make_user, db):
    person = make_user("taken", "client_services", "technologist")
    client.force_login(person)
    client.get(DASHBOARD, {"view": "client_services"})
    assert UserPreference.objects.get(user=person, key="dashboard.view").value == "client_services"
    person.groups.remove(Group.objects.get(name="client_services"))
    response = client.get(DASHBOARD)
    assert response.status_code == 200
    assert response.context["dashboard"].key == "technologist"
    # Bench dashboard item (rule 26): the Technologist dashboard keeps Specimens not decided yet;
    # the client services dashboard's other receipt figures leave with the role.
    assert set(RECEIPT_FIGURES) & set(_by_key(response)) == {"accessions.undecided"}


# --- 4. The Specimens list and the Accessions list's filters -----------------------------------

HOSTILE = (
    "received_to=9999-12-31",
    "decided_to=9999-12-31",
    "received_from=0001-01-01",
    "decided_from=0001-01-01",
    "received_from=9999-12-31&received_to=9999-12-31",
    "reason=99999999999999999999",
    "reason=-1",
    "reason=abc",
    "reason=1.5",
    "decision=bogus",
    "decision=",
    "cancelled=maybe",
    "consulted=x",
    "q=%00",
    "q=" + "a" * 500,
    "q=%25",
    "q=_",
    "q=%27%20OR%201%3D1--",
    "received_from=2026-13-40",
    "received_from=2026-12-10&received_to=2026-12-01",
    "page=-1",
    "page=abc",
    "page=999999",
    "per_page=0",
    "per_page=-5",
    "per_page=100000",
    "per_page=abc",
    "sort=bogus",
    "sort=__class__",
    "sort=-",
    "decision=pending&decision=rejected",
)


@pytest.mark.parametrize("query", HOSTILE)
def test_the_specimens_list_never_fails_on_hostile_values(client, make_user, board, query):
    client.raise_request_exception = False
    client.force_login(make_user("hostile-reader", "billing"))
    response = client.get(f"{SPECIMENS}?{query}")
    assert response.status_code in (200, 400), (query, response.status_code)


ACCESSION_HOSTILE = (
    "received_to=9999-12-31",
    "received_from=0001-01-01",
    "specimens=some",
    "specimens=none&cancelled=yes",
    "cancelled=maybe",
)


@pytest.mark.parametrize("query", ACCESSION_HOSTILE)
def test_the_accessions_list_never_fails_on_hostile_values(client, make_user, board, query):
    client.raise_request_exception = False
    client.force_login(make_user("hostile-acc", "pathologist"))
    response = client.get(f"{ACCESSIONS}?{query}")
    assert response.status_code in (200, 400), (query, response.status_code)


@pytest.mark.parametrize("zone", ["Pacific/Kiritimati", "Pacific/Pago_Pago"])
@pytest.mark.parametrize("query", ["received_from=0001-01-01", "received_to=9999-12-31"])
def test_extreme_dates_in_far_zones(client, make_user, board, settings, zone, query):
    settings.TIME_ZONE = zone
    client.raise_request_exception = False
    client.force_login(make_user("far-reader", "technologist"))
    for url in (SPECIMENS, ACCESSIONS):
        response = client.get(f"{url}?{query}")
        assert response.status_code in (200, 400), (url, query, response.status_code)


def test_search_by_identifier_accession_and_animal(client, make_user, board, rex):
    client.force_login(make_user("search-reader", "pathologist"))
    pending = board["pending"]
    assert pending.code in {
        s.code for s in client.get(SPECIMENS, {"q": pending.code}).context["page_obj"]
    }
    number = pending.accession.number
    found = {s.accession_id for s in client.get(SPECIMENS, {"q": number}).context["page_obj"]}
    assert found == {pending.accession_id}
    by_animal = client.get(SPECIMENS, {"q": rex.name}).context["page_obj"].paginator.count
    assert by_animal == Specimen.objects.count()


@pytest.mark.parametrize(
    "sort",
    ["specimen", "-accession", "animal", "type", "received", "-decision", "decided", "-reason"],
)
def test_every_sort_answers(client, make_user, board, sort):
    client.force_login(make_user(f"sort-{sort}", "technologist"))
    response = client.get(SPECIMENS, {"sort": sort, "per_page": 100})
    assert response.status_code == 200
    assert response.context["page_obj"].paginator.count == Specimen.objects.count()


def test_a_cancelled_accessions_specimens(client, make_user, board):
    client.force_login(make_user("cancel-reader", "billing"))
    gone = board["gone"]
    cancelled = client.get(SPECIMENS, {"cancelled": "yes"}).context["page_obj"]
    assert {s.accession_id for s in cancelled} == {gone.pk}
    response = client.get(SPECIMENS, {"cancelled": "no"})
    assert gone.pk not in {s.accession_id for s in response.context["page_obj"]}
    whole = client.get(SPECIMENS, {"per_page": 100})
    assert "Cancelled" in whole.content.decode()


def test_a_row_without_a_receipt_decision_is_never_listed_or_counted(client, make_user, board):
    """A derived specimen (feature/derived-specimens, migration 0030) is a row of the same table
    with decision NULL. Emulated here by lifting the column's NOT NULL and the decision checks in
    this test's transaction, then copying a pending specimen with decision NULL."""
    table = Specimen._meta.db_table
    with connection.cursor() as cursor:
        cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
        cursor.execute(
            "SELECT conname FROM pg_constraint WHERE conrelid = %s::regclass AND contype = 'c'",
            [table],
        )
        for (name,) in cursor.fetchall():
            cursor.execute(f'ALTER TABLE "{table}" DROP CONSTRAINT "{name}"')
        cursor.execute(f'ALTER TABLE "{table}" ALTER COLUMN decision DROP NOT NULL')
        # The branch's own trigger allows a derived row; this one's does not know it.
        cursor.execute(f'ALTER TABLE "{table}" DISABLE TRIGGER USER')
    pending = board["pending"]
    client.force_login(make_user("derived-cs", "client_services"))
    before = _by_key(client.get(DASHBOARD))
    listed_before = _listed(client, SPECIMENS)
    derived = Specimen.objects.get(pk=pending.pk)
    derived.pk = None
    derived.code = pending.code + "-D1"
    derived.decision = None
    derived.sequence = 900  # the branch numbers derived rows under their parent instead
    derived.client_consulted = False
    Specimen.objects.bulk_create([derived])
    after = _by_key(client.get(DASHBOARD))
    for key in RECEIPT_FIGURES:
        assert after[key]["count"] == before[key]["count"], key
    assert _listed(client, SPECIMENS) == listed_before


# --- 7. Status as text and icon; unique accessible names ---------------------------------------


class _Names(HTMLParser):
    """Accessible names of links and buttons, and the labels of the dashboard's lists."""

    def __init__(self):
        super().__init__()
        self.stack = []
        self.names = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag in ("a", "button"):
            self.stack.append([tag, attrs.get("aria-label"), []])
        if tag == "ul" and attrs.get("aria-label"):
            self.names.append(("list", attrs["aria-label"]))

    def handle_endtag(self, tag):
        if tag in ("a", "button") and self.stack:
            kind, label, text = self.stack.pop()
            name = label or " ".join("".join(text).split())
            self.names.append((kind, name))

    def handle_data(self, data):
        for open_ in self.stack:
            open_[2].append(data)


def test_every_link_on_the_dashboard_has_a_name_nothing_else_has(client, make_user, board):
    client.force_login(make_user("names", "client_services", "technologist"))
    response = client.get(DASHBOARD, {"view": "client_services"})
    html = response.content.decode()
    assert "Turnaround by section" in html
    parser = _Names()
    parser.feed(html)
    names = [name for kind, name in parser.names if kind == "a" and name]
    duplicates = sorted({name for name in names if names.count(name) > 1})
    assert duplicates == []


# --- 3b. The choice saved on a GET, when the page then fails -----------------------------------


@pytest.mark.django_db(transaction=True)
def test_a_choice_is_not_kept_from_a_page_that_failed(client, make_user, monkeypatch):
    """The handoff: following a choice link saves the preference on that GET. When the page then
    fails, the choice should not have been kept: otherwise the plain dashboard address keeps
    opening the failing dashboard. (The database is real-commit here, as in production, where
    ATOMIC_REQUESTS is off.)

    Ruled (F1): a figure that fails no longer fails the page, so the page is made to fail after
    the figures are counted by the turnaround panel it draws (core.views.section_deadlines)."""
    from core import views as core_views

    def broken(actor):
        raise LookupError("synthetic failure while building the page")

    person = make_user("kept-on-failure", "client_services", "technologist")
    client.raise_request_exception = False
    client.force_login(person)
    assert client.get(DASHBOARD).context["dashboard"].key == "technologist"
    monkeypatch.setattr(core_views, "section_deadlines", broken)
    failed = client.get(DASHBOARD, {"view": "client_services"})
    assert failed.status_code == 500
    assert not UserPreference.objects.filter(user=person, key="dashboard.view").exists()


# --- 5. The seed either side of the laboratory's midnight --------------------------------------


@pytest.mark.parametrize(
    "zone, moment",
    [
        ("Pacific/Kiritimati", datetime.datetime(2026, 12, 9, 10, 0, 30, tzinfo=datetime.UTC)),
        ("Pacific/Pago_Pago", datetime.datetime(2026, 12, 10, 10, 59, 30, tzinfo=datetime.UTC)),
        ("America/New_York", datetime.datetime(2026, 12, 10, 4, 59, 30, tzinfo=datetime.UTC)),
        ("America/New_York", datetime.datetime(2026, 12, 10, 5, 0, 30, tzinfo=datetime.UTC)),
    ],
)
def test_seeded_twice_and_reset_every_figure_counts_at_the_midnight(
    client, settings, monkeypatch, zone, moment
):
    from io import StringIO

    from django.core.management import call_command

    from accounts.models import User

    settings.TIME_ZONE = zone
    monkeypatch.setattr(timezone, "now", lambda: moment)
    monkeypatch.setenv("DEMO_PASSWORD", "synthetic-test-password-only")
    monkeypatch.delenv("DEMO_ADMIN_PASSWORD", raising=False)
    monkeypatch.setenv("ALLOW_DEMO_RESET", "true")
    from collections import Counter

    def references():
        return Counter(Accession.objects.values_list("client_reference", flat=True))

    call_command("seed_demo", verbosity=0, stdout=StringIO())
    first = references()
    call_command("seed_demo", verbosity=0, stdout=StringIO())
    for step in ("twice", "reset"):
        if step == "reset":
            call_command("reset_demo", interactive=False, verbosity=0, stdout=StringIO())
        assert not Accession.objects.filter(received_at__gt=moment).exists(), step
        assert not Specimen.objects.filter(decided_at__gt=moment).exists(), step
        assert references() == first, step  # nothing added twice
        client.force_login(User.objects.get(username="demo_client_services"))
        shown = _by_key(client.get(DASHBOARD))
        for key in (*RECEIPT_FIGURES, "clients.no_contact"):
            assert shown[key]["count"] > 0, (step, key)
            assert _listed(client, shown[key]["url"]) == shown[key]["count"], (step, key)
            for part in shown[key]["parts"]:
                assert part["count"] > 0, (step, key, part["key"])
                assert _listed(client, part["url"]) == part["count"], (step, key, part["key"])


def _stored(person):
    import json

    return {
        (key, json.dumps(value, sort_keys=True))
        for key, value in UserPreference.objects.filter(user=person).values_list("key", "value")
    }


def test_a_link_from_elsewhere_changes_only_the_dashboard_choice(client, make_user, board):
    person = make_user("link-target", "client_services", "technologist")
    client.force_login(person)
    client.get(DASHBOARD)  # the shell's first-visit What's new mark (any page, not this item)
    before = _stored(person)
    response = client.get(
        f"{DASHBOARD}?view=client_services&per_page=100&sort=-received&nav.collapsed=true"
    )
    assert response.status_code == 200
    after = _stored(person)
    assert after - before == {("dashboard.view", '"client_services"')}
