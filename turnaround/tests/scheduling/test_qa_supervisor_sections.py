# ruff: noqa: F811 -- cattle and cow_pcr are imported pytest fixtures.
"""Independent verification of the supervisor's sections and receipt risks."""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime
from urllib.parse import parse_qs, urlsplit

import pytest
from django.db import connection
from django.urls import reverse
from django.utils import timezone

from accessions.days import laboratory_date
from accessions.derived import add_derived_specimen
from accessions.order_models import OrderedTest, OrderStatus
from accessions.services import cancel_accession
from accessions.specimen_models import DerivedKind
from accessions.tests.conftest import cattle  # noqa: F401
from accessions.tests.order_fixtures import cancel, cow_pcr, place  # noqa: F401
from catalog.lab_tests import update_test
from catalog.services import create_section, update_section
from turnaround.models import Target

from .test_review_bench_frame import DashboardText

pytestmark = pytest.mark.django_db

NO_LEAD = "You lead no section, so every section is shown."
REFUSAL_REASON = "Synthetic duplicate submission."


@pytest.fixture(autouse=True)
def plain_static_storage(settings):
    settings.STORAGES = {
        **settings.STORAGES,
        "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
    }


@pytest.fixture
def specimen_at(receive, rex, add):
    def make(instant, **fields):
        when = datetime.fromisoformat(instant)
        accession = receive(animals=[rex], received_at=when, collected_on=laboratory_date(when))
        return add(accession_id=accession.pk, subject=accession.subjects.get().pk, **fields)

    return make


@pytest.fixture
def wednesday(settings, monkeypatch):
    """Freeze the dashboard date after the test approves methods and places orders."""
    settings.TIME_ZONE = "America/New_York"

    def freeze():
        monkeypatch.setattr(timezone, "now", lambda: datetime(2024, 12, 25, 16, tzinfo=UTC))

    return freeze


def reassign(actor, section, **changes):
    section.refresh_from_db()
    return update_section(
        actor=actor,
        section_id=section.pk,
        expected_revision=section.revision,
        reason="Synthetic section assignment changed.",
        **changes,
    )


def cancel_submission(cs, specimen):
    accession = specimen.accession
    accession.refresh_from_db()
    return cancel_accession(
        actor=cs,
        accession_id=accession.pk,
        expected_revision=accession.revision,
        reason=REFUSAL_REASON,
    )


def dashboard(client):
    response = client.get(reverse("dashboard"))
    assert response.status_code == 200
    assert response.context["dashboard"].key == "supervisor"
    return response


def figure(response, key):
    (found,) = [item for item in response.context["figures"] if item["key"] == key]
    assert not found["failed"], key
    return found


def sections(response):
    return figure(response, "accessions.led_sections")


def link_query(url):
    split = urlsplit(url)
    return split.path, {key: value[0] for key, value in parse_qs(split.query).items()}


def exact_list(client, entry, wanted):
    response = client.get(entry["url"])
    assert response.status_code == 200, entry["url"]
    page = response.context["page_obj"]
    assert entry["count"] == page.paginator.count == len(wanted), entry["url"]
    listed = list(page)
    assert [item.pk for item in listed] == [item.pk for item in wanted], entry["url"]
    return listed


def test_led_sections_and_all_parts_match_current_worklists_after_catalog_changes(
    client,
    make_user,
    sup,
    cs,
    specimen_at,
    wednesday,
    chem,
    titre,
    cow_pcr,
    dog,
    cattle,
    serum,
    clinpath,
    serology,
    make_test,
):
    outsider = {"outside_reason": "Synthetic requisition specifies a different species."}
    past = specimen_at("2024-12-23T14:00:00+00:00", decision="accepted")
    now = specimen_at("2024-12-25T14:00:00+00:00", decision="accepted")
    (old_outside,) = place(cs, past, cow_pcr, priority="stat", **outsider)
    (now_outside,) = place(cs, now, cow_pcr, **outsider)
    (stat_inside,) = place(cs, now, titre, priority="stat")
    OrderedTest.objects.filter(pk=old_outside.pk).update(status=OrderStatus.IN_PROGRESS)
    (older_routine,) = place(
        cs, specimen_at("2024-12-20T15:00:00+00:00", decision="accepted"), chem
    )
    cancelled_item = specimen_at("2024-12-22T15:00:00+00:00", decision="accepted")
    (cancelled_order,) = place(cs, cancelled_item, cow_pcr, **outsider)
    cancel(cs, cancelled_order)
    cancelled_accession = specimen_at("2024-12-21T15:00:00+00:00", decision="accepted")
    place(cs, cancelled_accession, cow_pcr, priority="stat", **outsider)
    cancel_submission(cs, cancelled_accession)
    terminal = specimen_at("2024-12-19T15:00:00+00:00", decision="accepted")
    (finished,) = place(cs, terminal, cow_pcr, priority="stat", **outsider)
    OrderedTest.objects.filter(pk=finished.pk).update(status=OrderStatus.COMPLETE)

    cow_pcr = update_test(
        actor=sup,
        test_id=cow_pcr.pk,
        expected_revision=cow_pcr.revision,
        reason="Offer the synthetic assay for dogs from now on.",
        species=[dog, cattle],
    )
    (now_inside,) = place(
        cs, specimen_at("2024-12-25T15:30:00+00:00", decision="accepted"), cow_pcr
    )
    assert not now_inside.outside_rule

    other = make_user("supervisor-other-lead", "supervisor")
    unled = create_section(actor=sup, code="TOX", name="Toxicology", lead=other)
    unled_assay = make_test("TOXIC", "Toxicology check", unled, [dog], [serum])
    place(cs, now, unled_assay, priority="stat")
    unled_empty = create_section(actor=sup, code="CHEM2", name="Other empty bench", lead=other)
    mine_empty = create_section(actor=sup, code="HIST", name="Histology", lead=sup)
    reassign(sup, clinpath, lead=sup)
    reassign(sup, serology, lead=sup)
    for test in (chem, titre, cow_pcr):
        Target.objects.create(test=test, business_days=0)
    Target.objects.create(test=unled_assay, business_days=0, is_demo=True)

    wednesday()
    client.force_login(sup)
    response = dashboard(client)
    shown = sections(response)
    assert shown["count"] == 5
    assert not shown["notice"]
    assert shown["notes"] == []  # The other supervisor's demonstration deadline is out of scope.
    assert [row["code"] for row in shown["rows"]] == [serology.code, clinpath.code]
    serology_row, clinpath_row = shown["rows"]
    expected_rows = (
        (
            serology_row,
            serology,
            2,
            [old_outside, stat_inside, now_outside, now_inside],
            {
                "stat": [old_outside, stat_inside],
                "outside": [old_outside, now_outside],
                "overdue": [old_outside],
                "due_today": [stat_inside, now_outside, now_inside],
            },
        ),
        (
            clinpath_row,
            clinpath,
            5,
            [older_routine],
            {"stat": [], "outside": [], "overdue": [older_routine], "due_today": []},
        ),
    )
    for row, section, oldest, orders, parts in expected_rows:
        worklist = reverse("accessions:worklist", args=[section.pk])
        assert link_query(row["url"]) == (worklist, {})
        listed = exact_list(client, row, orders)
        assert row["oldest_days"] == max(order.days_waiting for order in listed) == oldest
        assert {part["key"] for part in row["parts"]} == set(parts)
        destinations = {
            "stat": (worklist, {"priority": "stat"}),
            "outside": (worklist, {"outside": "yes"}),
            "overdue": (
                reverse("turnaround:worklist"),
                {"section": str(section.pk), "deadline": "overdue"},
            ),
            "due_today": (
                reverse("turnaround:worklist"),
                {"section": str(section.pk), "deadline": "today"},
            ),
        }
        for part in row["parts"]:
            assert link_query(part["url"]) == destinations[part["key"]]
            exact_list(client, part, parts[part["key"]])

    assert shown["folded"] == {
        "count": 1,
        "label": "1 section with no open orders",
        "url": reverse("accessions:worklists"),
    }
    index = client.get(shown["folded"]["url"])
    assert index.status_code == 200
    empty = {section.pk for section in index.context["sections"] if section.open_count == 0}
    assert empty == {mine_empty.pk, unled_empty.pk}  # Worklists is the laboratory-wide index.
    assert b'aria-label="Serology (SEROLOGY), Ordered outside the rule: 2"' in response.content
    assert NO_LEAD.encode() not in response.content


def test_refresh_uses_current_lead_and_retirement_and_then_falls_back_to_all_sections(
    client,
    make_user,
    sup,
    cs,
    specimen_at,
    wednesday,
    chem,
    titre,
    clinpath,
    serology,
):
    other = make_user("supervisor-new-lead", "supervisor")
    place(cs, specimen_at("2024-12-23T15:00:00+00:00", decision="accepted"), chem)
    (serology_order,) = place(
        cs, specimen_at("2024-12-25T14:00:00+00:00", decision="accepted"), titre, priority="stat"
    )
    empty = create_section(actor=sup, code="EMPTY", name="Empty section")
    reassign(sup, serology, lead=sup)
    reassign(sup, clinpath, lead=other)
    wednesday()
    client.force_login(sup)
    first = dashboard(client)
    original = sections(first)
    assert [row["code"] for row in original["rows"]] == [serology.code]
    assert "no-store" in first["Cache-Control"]

    retired = reassign(sup, serology, is_active=False)
    assert retired.lead_id == sup.pk
    after_retirement = sections(dashboard(client))
    assert [row["label"] for row in after_retirement["rows"]] == ["Serology (retired)"]
    exact_list(client, after_retirement["rows"][0], [serology_order])

    cancel(cs, serology_order)
    after_cancellation = sections(dashboard(client))
    # Ruled (V1): the only section led is retired with nothing open, so no led section has a row
    # to show: the person is treated as leading none (every section, with the sentence).
    assert [row["code"] for row in after_cancellation["rows"]] == [clinpath.code]
    assert after_cancellation["folded"]["count"] == 1
    assert after_cancellation["notice"] == NO_LEAD

    reassign(sup, serology, lead=other)
    after_handover = dashboard(client)
    shown = sections(after_handover)
    assert [row["code"] for row in shown["rows"]] == [clinpath.code]
    assert shown["folded"]["count"] == 1
    assert shown["notice"] == NO_LEAD and NO_LEAD.encode() in after_handover.content
    index = client.get(shown["folded"]["url"])
    assert {section.pk for section in index.context["sections"]} == {clinpath.pk, empty.pk}
    exact_list(client, {**original["rows"][0], "count": 0}, [])

    reassign(sup, clinpath, lead=sup)
    assigned_again = sections(dashboard(client))
    assert [row["code"] for row in assigned_again["rows"]] == [clinpath.code]
    assert assigned_again["folded"] is None and not assigned_again["notice"]


def test_no_leads_fallback_includes_retired_open_work_but_no_empty_retired_sections(
    client,
    make_user,
    sup,
    cs,
    specimen_at,
    wednesday,
    chem,
    titre,
    clinpath,
    serology,
):
    (routine,) = place(cs, specimen_at("2024-12-23T15:00:00+00:00", decision="accepted"), chem)
    (stat,) = place(
        cs, specimen_at("2024-12-25T14:00:00+00:00", decision="accepted"), titre, priority="stat"
    )
    other = make_user("supervisor-assigned-elsewhere", "supervisor")
    create_section(actor=sup, code="EMPTY", name="Empty section")
    retired_empty = create_section(actor=sup, code="GONE", name="Closed section")
    reassign(sup, retired_empty, is_active=False)
    reassign(sup, serology, lead=other, is_active=False)
    wednesday()
    client.force_login(sup)
    response = dashboard(client)
    shown = sections(response)
    assert shown["notice"] == NO_LEAD and NO_LEAD.encode() in response.content
    assert [row["label"] for row in shown["rows"]] == ["Serology (retired)", clinpath.name]
    for row, order in zip(shown["rows"], (stat, routine), strict=True):
        exact_list(client, row, [order])
    assert shown["folded"]["count"] == 1


def test_no_leads_when_there_are_no_sections_still_shows_the_fallback_notice(client, sup):
    client.force_login(sup)
    response = dashboard(client)
    shown = sections(response)
    assert (shown["rows"], shown["count"], shown["folded"]) == ([], 0, None)
    assert shown["notice"] == NO_LEAD and NO_LEAD.encode() in response.content
    group = next(group for group in response.context["figure_groups"] if group["key"] == "now")
    assert group["clear"] and "nothing waiting" in DashboardText(response).words


@pytest.mark.django_db(transaction=True)
def test_concurrent_lead_handover_leaves_one_consistent_dashboard_reading(
    client, make_user, sup, cs, specimen_at, wednesday, chem, titre, clinpath, serology
):
    other = make_user("supervisor-concurrent-lead", "supervisor")
    place(cs, specimen_at("2024-12-23T15:00:00+00:00", decision="accepted"), chem)
    place(cs, specimen_at("2024-12-25T14:00:00+00:00", decision="accepted"), titre, priority="stat")
    reassign(sup, serology, lead=sup)
    reassign(sup, clinpath, lead=other)
    wednesday()
    client.force_login(sup)

    def state(response):
        shown = sections(response)
        count_rows = [(row["code"], row["count"]) for row in shown["rows"]]
        group = next(group for group in response.context["figure_groups"] if group["key"] == "now")
        assert ("nothing waiting" in DashboardText(response).words) is group["clear"]
        return count_rows, shown["notice"], group["clear"]

    first = state(dashboard(client))
    assert first == ([(serology.code, 1)], "", False)
    reader_pid = connection.connection.info.backend_pid
    writer_pids = []

    def handover():
        try:
            reassign(other, serology, lead=other)
            return connection.connection.info.backend_pid
        finally:
            connection.close()

    with ThreadPoolExecutor(max_workers=1) as worker:

        def step_after_first_section_scope_read(execute, sql, params, many, context):
            result = execute(sql, params, many, context)
            if not writer_pids and 'FROM "catalog_section"' in sql and '"lead_id"' in sql:
                # Complete the normal catalog service on an independent connection after the
                # dashboard's first scope statement, before it can issue another statement.
                writer_pids.append(worker.submit(handover).result(timeout=20))
            return result

        with connection.execute_wrapper(step_after_first_section_scope_read):
            during = state(dashboard(client))

    assert len(writer_pids) == 1 and writer_pids[0] != reader_pid
    after = state(dashboard(client))
    assert after == ([(serology.code, 1), (clinpath.code, 1)], NO_LEAD, False)
    assert during in (first, after)


def test_both_risk_counts_open_the_exact_specimens_across_the_laboratory_midnight(
    client,
    sup,
    cs,
    specimen_at,
    add,
    serum,
    settings,
    monkeypatch,
):
    settings.TIME_ZONE = "Pacific/Kiritimati"
    before = datetime.fromisoformat("2024-12-30T09:59:59+00:00")
    boundary = datetime.fromisoformat("2024-12-30T10:00:00+00:00")
    older_receipt = "2024-12-29T09:59:59+00:00"  # Sunday ends in the laboratory.
    current_receipt = "2024-12-29T10:00:00+00:00"  # Monday starts in the laboratory.
    early_decision = datetime.fromisoformat("2024-12-29T09:59:59+00:00")
    deviation = {
        "decision": "deviation",
        "deviation": "Synthetic sample arrived warm.",
        "report_statement": "Synthetic result may read high.",
    }
    monkeypatch.setattr(timezone, "now", lambda: early_decision)
    older = specimen_at(older_receipt)
    prior_deviation = specimen_at(older_receipt, **deviation)
    pending_cancelled = specimen_at(older_receipt)
    add(
        accession_id=pending_cancelled.accession_id,
        subject=pending_cancelled.subject_id,
        **deviation,
    )
    cancel_submission(cs, pending_cancelled)
    specimen_at(older_receipt, decision="accepted")

    decision_now = datetime.fromisoformat("2024-12-29T12:00:00+00:00")
    monkeypatch.setattr(timezone, "now", lambda: decision_now)
    current = specimen_at(current_receipt)
    current_deviation = specimen_at(current_receipt, **deviation)
    specimen_at(older_receipt, client_consulted=True, client_asked=True, **deviation)
    add_derived_specimen(
        actor=cs,
        parent_id=prior_deviation.pk,
        expected_revision=prior_deviation.revision,
        kind=DerivedKind.ALIQUOT,
        made_on=date(2024, 12, 30),
        specimen_type=serum,
        type_shown=serum.name,
    )

    client.force_login(sup)
    with timezone.override("America/Adak"):
        for now, received_to, pending in (
            (before, "2024-12-29", [older]),
            (boundary, "2024-12-30", [current, older]),
        ):
            monkeypatch.setattr(timezone, "now", lambda now=now: now)
            response = dashboard(client)
            risk = next(
                group for group in response.context["figure_groups"] if group["key"] == "risk"
            )
            assert not risk["clear"]
            wait = figure(response, "accessions.undecided_before_today")
            unconsulted = figure(response, "accessions.deviation_unconsulted")
            assert wait["group"] == unconsulted["group"] == "risk"
            list_path = reverse("accessions:specimen-list")
            assert link_query(wait["url"]) == (
                list_path,
                {"decision": "pending", "cancelled": "no", "received_to": received_to},
            )
            # Ruled (rule 26: release reports): that item narrows the figure to accessions with
            # no final version, so its link carries the list's filter for that.
            assert link_query(unconsulted["url"]) == (
                list_path,
                {
                    "decision": "deviation",
                    "consulted": "no",
                    "cancelled": "no",
                    "final_report": "no",
                },
            )
            exact_list(client, wait, pending)
            exact_list(client, unconsulted, [current_deviation, prior_deviation])
            assert wait["oldest_at"] == older.accession.received_at
            assert unconsulted["oldest_at"] == early_decision
