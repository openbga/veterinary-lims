# ruff: noqa: F811 -- specimen_at and wednesday are imported fixtures.
"""Check the cases next to the supervisor fallback ruling on the train."""

from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock
from urllib.parse import urlencode

import pytest
from django.apps import apps
from django.db import connection
from django.db.models import Q
from django.test import modify_settings
from django.urls import reverse

from accessions.dashboard import sections as section_registry
from accessions.days import laboratory_today
from accessions.order_models import OrderStatus
from accessions.tests.order_fixtures import place
from authorizations.tests.helpers import authorize
from catalog.services import create_section
from core import dashboards as dashboard_registry
from results.tests.conftest import complete, enter
from turnaround.models import Target

from .test_qa_supervisor_sections import (
    NO_LEAD,
    dashboard,
    exact_list,
    reassign,
    sections,
    specimen_at,  # noqa: F401
    wednesday,  # noqa: F401
)
from .test_review_bench_frame import DashboardText

pytestmark = pytest.mark.django_db

DEMO = "Some open orders use demonstration targets."
PAST = "2024-12-23T15:00:00+00:00"
TODAY = "2024-12-25T14:00:00+00:00"


@pytest.fixture
def open_elsewhere(sup, cs, make_user, chem, clinpath, specimen_at, wednesday):
    other = make_user("supervisor-train-other", "supervisor")
    reassign(sup, clinpath, lead=other)
    (order,) = place(cs, specimen_at(PAST, decision="accepted"), chem)
    Target.objects.create(test=chem, business_days=0, is_demo=True)
    return other, order


def section_state(shown):
    rows = [(row["label"], row["count"]) for row in shown["rows"]]
    folded = shown["folded"]["count"] if shown["folded"] else 0
    return rows, folded, shown.get("notice", ""), shown["notes"]


def state(response):
    group = next(group for group in response.context["figure_groups"] if group["key"] == "now")
    assert ("nothing waiting" in DashboardText(response).words) is group["clear"]
    return (*section_state(sections(response)), group["clear"])


@pytest.mark.parametrize("has_orders", [False, True], ids=["active-empty", "active-open"])
def test_an_active_led_section_stays_in_scope_alongside_an_empty_retired_section(
    client,
    sup,
    cs,
    open_elsewhere,
    specimen_at,
    wednesday,
    serology,
    titre,
    has_orders,
):
    retired = create_section(actor=sup, code="RETIRED", name="Retired bench", lead=sup)
    reassign(sup, retired, is_active=False)
    reassign(sup, serology, lead=sup)
    if has_orders:
        (one,) = place(cs, specimen_at(TODAY, decision="accepted"), titre, priority="stat")
    create_section(actor=sup, code="OTHER", name="Other empty section")
    wednesday()
    client.force_login(sup)

    response = dashboard(client)
    if has_orders:
        assert state(response) == ([("Serology", 1)], 0, "", [], False)
        exact_list(client, sections(response)["rows"][0], [one])
    else:
        assert state(response) == ([], 1, "", [], True)
        assert b"1 section with no open orders" in response.content
    assert NO_LEAD.encode() not in response.content

    # The retired assignment stays present, but no longer has visible work or an active neighbor.
    reassign(sup, serology, lead=None if not has_orders else open_elsewhere[0])
    response = dashboard(client)
    expected = (
        [("Serology", 1), ("Clinical pathology", 1)] if has_orders else [("Clinical pathology", 1)]
    )
    assert state(response) == (expected, 1 if has_orders else 2, NO_LEAD, [DEMO], False)
    assert NO_LEAD.encode() in response.content


@pytest.fixture
def last_led_order(sup, cs, make_user, specimen_at, titre, serology, open_elsewhere, wednesday):
    other, _elsewhere = open_elsewhere
    reassign(sup, serology, lead=sup)
    tech = make_user("supervisor-train-entrant", "technologist")
    authorize(sup, tech, test=titre)
    (one,) = place(cs, specimen_at(TODAY, decision="accepted"), titre, priority="stat")
    enter(tech, one, {"RESULT": "Synthetic observation."})
    one.refresh_from_db()
    assert one.status == OrderStatus.IN_PROGRESS
    create_section(actor=sup, code="EMPTY", name="Other empty bench", lead=other)
    wednesday()
    return one, tech, other


def during_write(client, point, write):
    """Commit the normal service on another connection after one specific dashboard statement."""
    reader_pid = connection.connection.info.backend_pid
    writer_pids = []

    def commit():
        try:
            write()
            return connection.connection.info.backend_pid
        finally:
            connection.close()

    with ThreadPoolExecutor(max_workers=1) as worker:

        def step(execute, sql, params, many, context):
            result = execute(sql, params, many, context)
            if not writer_pids and all(fragment in sql for fragment in point):
                writer_pids.append(worker.submit(commit).result(timeout=20))
            return result

        with connection.execute_wrapper(step):
            during = state(dashboard(client))
    assert len(writer_pids) == 1 and reader_pid != writer_pids[0]
    return during


AFTER_LED_IDS = ('FROM "catalog_section"', '"lead_id"')
AFTER_ORDER_AGGREGATE = ('FROM "accessions_orderedtest"', "GROUP BY", 'AS "open"')


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("retired", [False, True], ids=["active", "retired"])
@pytest.mark.parametrize("point", [AFTER_LED_IDS, AFTER_ORDER_AGGREGATE], ids=["led-ids", "orders"])
def test_completing_the_last_led_order_during_a_read_keeps_a_valid_dashboard_state(
    client,
    sup,
    serology,
    last_led_order,
    retired,
    point,
):
    order, tech, _other = last_led_order
    if retired:
        reassign(sup, serology, is_active=False)
    client.force_login(sup)
    before = state(dashboard(client))
    assert before == ([("Serology (retired)" if retired else "Serology", 1)], 0, "", [], False)

    during = during_write(client, point, lambda: complete(tech, order))
    order.refresh_from_db()
    assert order.status == OrderStatus.COMPLETE
    after = state(dashboard(client))
    if retired:
        assert after == ([("Clinical pathology", 1)], 1, NO_LEAD, [DEMO], False)
    else:
        assert after == ([], 1, "", [], True)
    assert during in (before, after)


@pytest.mark.django_db(transaction=True)
def test_handover_then_last_order_completion_does_not_mix_distinct_dashboard_states(
    client,
    sup,
    serology,
    last_led_order,
):
    order, tech, other = last_led_order
    client.force_login(sup)
    before = state(dashboard(client))
    assert before == ([("Serology", 1)], 0, "", [], False)
    committed = []

    def hand_over_then_complete():
        reassign(other, serology, lead=other)  # The first commit moves the viewer to the fallback.
        reading = section_registry.led_section_rows(sup, laboratory_today())
        committed.append(section_state(reading))
        complete(tech, order)  # The second commit removes the completed order from that fallback.

    during = during_write(client, AFTER_LED_IDS, hand_over_then_complete)
    after = state(dashboard(client))
    assert after == ([("Clinical pathology", 1)], 2, NO_LEAD, [DEMO], False)
    between_commits = ([("Serology", 1), ("Clinical pathology", 1)], 1, NO_LEAD, [DEMO], False)
    assert committed == [between_commits[:4]]
    assert during in (before, between_commits, after)


def register_routine_part(app, monkeypatch):
    dashboard_registry.figures()
    registry = section_registry.SECTION_ROW_PROVIDERS
    monkeypatch.setattr(registry, "_entries", registry._entries.copy())
    prepare = Mock(side_effect=lambda rows, today: rows)
    return section_registry.register_provider(
        section_registry.SectionRowProvider(
            app=app,
            prepare=prepare,
            parts=(
                section_registry.SectionPart(
                    "routine",
                    "Routine",
                    lambda today: Q(priority="routine"),
                    lambda section, today: (
                        reverse("accessions:worklist", args=[section.pk])
                        + "?"
                        + urlencode({"priority": "routine"})
                    ),
                ),
            ),
        )
    )


def test_switching_turnaround_off_keeps_other_registered_parts_on_a_led_section(
    client,
    sup,
    cs,
    specimen_at,
    wednesday,
    titre,
    serology,
    monkeypatch,
):
    reassign(sup, serology, lead=sup)
    (routine,) = place(cs, specimen_at(TODAY, decision="accepted"), titre)
    place(cs, specimen_at(TODAY, decision="accepted"), titre, priority="stat")
    Target.objects.create(test=titre, business_days=0, is_demo=True)
    provider = register_routine_part("catalog", monkeypatch)
    wednesday()
    client.force_login(sup)

    def check(turnaround):
        response = dashboard(client)
        shown = sections(response)
        assert shown["count"] == 2 and not shown["notice"]
        (row,) = shown["rows"]
        expected = {"stat": 1, "outside": 0, "routine": 1}
        if turnaround:
            expected.update({"overdue": 0, "due_today": 2})
        assert {part["key"]: part["count"] for part in row["parts"]} == expected
        assert shown["notes"] == ([DEMO] if turnaround else [])
        (part,) = [part for part in row["parts"] if part["key"] == "routine"]
        exact_list(client, part, [routine])

    check(turnaround=True)
    with modify_settings(INSTALLED_APPS={"remove": ["turnaround"]}):
        check(turnaround=False)
    check(turnaround=True)
    assert provider.prepare.call_count == 3


@pytest.mark.parametrize("key", ["label", "name"], ids=["documented-label", "registry-name"])
def test_a_provider_from_an_installed_app_can_count_when_its_name_and_label_differ(
    client,
    sup,
    cs,
    specimen_at,
    wednesday,
    titre,
    serology,
    monkeypatch,
    key,
):
    reassign(sup, serology, lead=sup)
    (routine,) = place(cs, specimen_at(TODAY, decision="accepted"), titre)
    owner = apps.get_app_config("admin")
    assert owner.name != owner.label and apps.is_installed(owner.name)
    provider = register_routine_part(getattr(owner, key), monkeypatch)
    wednesday()
    client.force_login(sup)

    def listed_part(row):
        (part,) = [part for part in row["parts"] if part["key"] == "routine"]
        exact_list(client, part, [routine])

    if key == "label":
        # The pre-train dashboard iterated a list and checked membership in app_configs.
        legacy = [*section_registry.SECTION_ROW_PROVIDERS, provider]
        with monkeypatch.context() as patch:
            patch.setattr(section_registry, "SECTION_ROW_PROVIDERS", legacy)
            (row,) = sections(dashboard(client))["rows"]
            assert provider.prepare.call_count == 1
            listed_part(row)
        provider.prepare.reset_mock()

    registered = any(item is provider for item in section_registry.SECTION_ROW_PROVIDERS)
    (row,) = sections(dashboard(client))["rows"]
    assert provider.prepare.call_count == 1, (provider.app, registered)
    listed_part(row)
