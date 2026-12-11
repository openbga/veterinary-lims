"""Independent review, verification round (head 4bbd0fa): F1 to F3 and the cases next to each,
and rulings Q3 and Q4 on real derived specimens. Synthetic records only."""

import datetime
import json
from types import SimpleNamespace

import pytest
from django.urls import reverse

from accessions.days import laboratory_today
from accessions.derived import add_derived_specimen
from accessions.specimen_models import Specimen
from clients.views import CLIENT_LIST
from core import dashboards
from core import views as core_views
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


def _figure(key, **changes):
    values = dict(
        key=key,
        label=f"Example {key}",
        definition="Review figure.",
        group="now",
        roles=("client_services",),
        url="clients:client-list",
        query=CLIENT_LIST,
        params={"active": "yes"},
    )
    values.update(changes)
    return Figure(**values)


def _raise(today):
    raise LookupError("synthetic failure")


# --- F1 and the cases next to it --------------------------------------------------------------


@pytest.mark.parametrize(
    "case,changes,link_kept",
    [
        ("params", {"params": _raise}, True),
        ("link", {"url": "clients:no-such-page"}, False),
        ("part", {"parts": (Part("p", "Broken part", _raise),)}, True),
        ("part-invalid", {"parts": (Part("p", "Invalid part", {"contacts": "bogus"}),)}, True),
        ("params-invalid", {"params": {"active": "bogus"}}, True),
        ("oldest", {"oldest": "no_such_field"}, True),
    ],
)
def test_one_figure_fails_alone(client, make_user, add, declare, case, changes, link_kept):
    add()  # a pending specimen, so a receipt figure has a count
    key = f"clients.review_verify_{case.replace('-', '_')}"
    declare(_figure(key, order=1, **changes))
    client.raise_request_exception = False
    client.force_login(make_user(f"f1-{case}", "client_services"))
    response = client.get(DASHBOARD)
    assert response.status_code == 200, case
    shown = _by_key(response)
    assert shown[key]["failed"] is True, case
    assert shown[key]["parts"] == [], case
    assert (shown[key]["url"] == reverse("clients:client-list")) is link_kept, case
    assert shown["accessions.undecided"]["count"] == 1, case
    assert "Could not be counted" in response.content.decode()


# --- F2: first and last representable dates on every date filter, far zones ------------------

FILTERS = {
    SPECIMENS: ("received", "decided"),
    ACCESSIONS: ("received",),
}
FIRST, LAST = datetime.date.min.isoformat(), datetime.date.max.isoformat()


@pytest.mark.parametrize("zone", ["Pacific/Kiritimati", "Pacific/Pago_Pago", "America/New_York"])
def test_first_and_last_dates_on_every_date_filter(client, make_user, add, settings, zone):
    settings.TIME_ZONE = zone
    add(decision="accepted")
    client.raise_request_exception = False
    client.force_login(make_user("f2-reader", "technologist"))
    for url, prefixes in FILTERS.items():
        everything = _listed(client, url)
        assert everything >= 1
        for prefix in prefixes:
            for query, expected in (
                ({f"{prefix}_from": FIRST}, everything),
                ({f"{prefix}_to": LAST}, everything),
                ({f"{prefix}_from": FIRST, f"{prefix}_to": LAST}, everything),
                ({f"{prefix}_from": LAST}, 0),
                ({f"{prefix}_from": LAST, f"{prefix}_to": LAST}, 0),
                ({f"{prefix}_to": FIRST}, 0),
                ({f"{prefix}_from": FIRST, f"{prefix}_to": FIRST}, 0),
            ):
                response = client.get(url, query)
                assert response.status_code == 200, (zone, url, query, response.status_code)
                assert response.context["page_obj"].paginator.count == expected, (url, query)


# --- F3: kept only after the page is built; nothing else written ------------------------------


def _stored(person):
    return {
        (key, json.dumps(value, sort_keys=True))
        for key, value in UserPreference.objects.filter(user=person).values_list("key", "value")
    }


class _Boom:
    """Recently added organizations that fail while the template is being rendered."""

    def __getitem__(self, item):
        return self

    def __iter__(self):
        raise LookupError("synthetic failure while rendering")

    def __len__(self):
        raise LookupError("synthetic failure while rendering")

    def __bool__(self):
        raise LookupError("synthetic failure while rendering")


@pytest.mark.django_db(transaction=True)
def test_a_choice_is_not_kept_when_the_template_fails_part_way(client, make_user, monkeypatch):
    person = make_user("f3-partial", "client_services", "technologist")
    client.raise_request_exception = False
    client.force_login(person)
    client.get(DASHBOARD)  # the shell's first-visit mark, on any page
    before = _stored(person)
    fake = SimpleNamespace(objects=SimpleNamespace(order_by=lambda *args: _Boom()))
    monkeypatch.setattr(core_views, "Client", fake)
    failed = client.get(DASHBOARD, {"view": "client_services"})
    assert failed.status_code == 500
    assert _stored(person) == before
    monkeypatch.undo()
    client.force_login(person)
    shown = client.get(DASHBOARD, {"view": "client_services"})
    assert shown.status_code == 200
    assert _stored(person) - before == {("dashboard.view", '"client_services"')}
    assert client.get(DASHBOARD).context["dashboard"].key == "client_services"


# --- Q3 and Q4 on real derived specimens -------------------------------------------------------


@pytest.fixture
def derived(add, receive, rex, edta, accession):
    """An accepted specimen and an unconsulted deviation, each with a derived child; plus an
    accession with no specimen."""
    accepted = add(decision="accepted")
    deviation = add(
        specimen_type=edta.pk,
        decision="deviation",
        deviation="Haemolysed.",
        report_statement="Potassium may read high.",
    )
    add()  # pending
    receive(animals=[rex])  # no specimen
    return accepted, deviation


def _derive(parent, edta, actor):
    parent.refresh_from_db()
    return add_derived_specimen(
        actor=actor,
        parent_id=parent.pk,
        expected_revision=parent.revision,
        specimen_type=edta.pk,
        type_shown=edta.name,
        kind="aliquot",
        made_on=laboratory_today(),
    )


def test_a_real_derived_specimen_is_in_no_receipt_reading(client, make_user, derived, edta, cs):
    client.force_login(make_user("q4-cs", "client_services"))
    before = _by_key(client.get(DASHBOARD))
    listed = {
        query: _listed(client, f"{SPECIMENS}?{query}")
        for query in ("", "decision=testable", "decision=pending", "cancelled=no", "consulted=no")
    }
    children = [_derive(parent, edta, cs) for parent in derived]
    grandchild = _derive(children[0], edta, cs)
    assert all(child.parent_id for child in (*children, grandchild))
    after = _by_key(client.get(DASHBOARD))
    for key in RECEIPT_FIGURES:
        assert after[key]["count"] == before[key]["count"], key
        assert [p["count"] for p in after[key]["parts"]] == [
            p["count"] for p in before[key]["parts"]
        ], key
        assert _listed(client, after[key]["url"]) == after[key]["count"], key
    for query, count in listed.items():
        assert _listed(client, f"{SPECIMENS}?{query}") == count, query
    for child in (*children, grandchild):
        assert _listed(client, f"{SPECIMENS}?q={child.code}") == 0, child.code


def test_the_list_shows_the_demonstration_label_and_finds_the_plain_identifier(client, monkeypatch):
    from django.core.management import call_command

    from accounts.models import User

    monkeypatch.setenv("DEMO_PASSWORD", "synthetic-test-password-only")
    monkeypatch.delenv("DEMO_ADMIN_PASSWORD", raising=False)
    call_command("seed_demo", verbosity=0)
    # The dashboards item's own seeded specimen (CAH-8841's serum) and every other seeded one.
    own = Specimen.objects.get(accession__client_reference="CAH-8841")
    assert own.is_demonstration
    client.force_login(User.objects.get(username="demo_billing"))
    response = client.get(SPECIMENS, {"q": own.code})
    assert response.status_code == 200
    assert [s.pk for s in response.context["page_obj"]] == [own.pk]
    assert f"{own.code} (demonstration)" in response.content.decode()
    whole = client.get(SPECIMENS, {"per_page": 100})
    html = whole.content.decode()
    for specimen in whole.context["page_obj"]:
        assert specimen.is_demonstration, specimen.code
        assert f">{specimen.code} (demonstration)<" in html, specimen.code
