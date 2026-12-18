# ruff: noqa: F811, B023 (imported fixtures; each hook runs inside its own loop pass)
"""Verification of the supervisor dashboard's review round 3 (head 5213327), S1: the sections a
person leads, the rows and the "you lead no section" sentence describe one state, whichever point
of the page's work a lead handed over, a section retired or a second section given lands at.
Synthetic records only."""

from concurrent.futures import ThreadPoolExecutor

import pytest
from django.db import connection

from catalog.services import create_section

from .test_qa_supervisor_sections import (  # noqa: F401 - fixtures
    NO_LEAD,
    dashboard,
    place,
    reassign,
    sections,
    specimen_at,
    wednesday,
)

pytestmark = pytest.mark.django_db

TOUCHES = ('"catalog_section"', '"accessions_orderedtest"')


def _state(response):
    shown = sections(response)
    group = next(group for group in response.context["figure_groups"] if group["key"] == "now")
    folded = shown["folded"]["count"] if shown["folded"] else 0
    rows = [(row["label"], row["count"]) for row in shown["rows"]]
    return rows, folded, shown["notice"], group["clear"]


@pytest.fixture
def bench(make_user, sup, cs, specimen_at, wednesday, chem, titre, clinpath, serology):  # noqa: F811
    """The supervisor leads Serology (one STAT order) and an empty section; Clinical pathology
    (one routine order) is led by another supervisor."""
    other = make_user("supervisor-verify-other", "supervisor")
    place(cs, specimen_at("2024-12-23T15:00:00+00:00", decision="accepted"), chem)
    place(cs, specimen_at("2024-12-25T14:00:00+00:00", decision="accepted"), titre, priority="stat")
    empty = create_section(actor=sup, code="VEMPTY", name="Verify empty section")
    reassign(sup, serology, lead=sup)
    reassign(sup, empty, lead=sup)
    reassign(sup, clinpath, lead=other)
    wednesday()
    return {"other": other, "empty": empty}


CHANGES = {
    "handover": lambda sup, b, s: reassign(b["other"], s["serology"], lead=b["other"]),
    "retire-led": lambda sup, b, s: reassign(sup, s["serology"], is_active=False),
    "retire-led-empty": lambda sup, b, s: reassign(sup, b["empty"], is_active=False),
    "second-section": lambda sup, b, s: reassign(sup, s["clinpath"], lead=sup),
}


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("change", list(CHANGES))
def test_a_change_at_any_point_of_the_page_gives_one_state(
    client, sup, bench, serology, clinpath, change
):
    client.force_login(sup)
    before = _state(dashboard(client))
    # How many statements of the page read sections or orders: a change lands after each.
    seen = []

    def counting(execute, sql, params, many, context):
        if any(table in sql for table in TOUCHES):
            seen.append(sql)
        return execute(sql, params, many, context)

    with connection.execute_wrapper(counting):
        dashboard(client)
    points = len(seen)
    assert points >= 3  # the led ids, the grouped orders, the sections at least

    durings = []
    for point in range(1, points + 2):
        # Put the catalog back as it was before each run.
        for section, lead, active in (
            (serology, sup, True),
            (bench["empty"], sup, True),
            (clinpath, bench["other"], True),
        ):
            section.refresh_from_db()
            if section.lead_id != lead.pk or section.is_active != active:
                reassign(sup, section, lead=lead, is_active=active)
        assert _state(dashboard(client)) == before
        fired, landed = [], []

        def write():
            try:
                CHANGES[change](sup, bench, {"serology": serology, "clinpath": clinpath})
            finally:
                connection.close()

        with ThreadPoolExecutor(max_workers=1) as worker:

            def step(execute, sql, params, many, context, point=point):
                # The change commits just before the point-th statement (point 1: before the
                # page reads anything), or after the last one (point = points + 1).
                if any(table in sql for table in TOUCHES):
                    fired.append(sql)
                    if len(fired) == point:
                        worker.submit(write).result(timeout=20)
                result = execute(sql, params, many, context)
                if len(fired) == points and point == points + 1 and not landed:
                    landed.append(True)
                    worker.submit(write).result(timeout=20)
                return result

            with connection.execute_wrapper(step):
                during = _state(dashboard(client))
        after = _state(dashboard(client))
        assert during in (before, after), (change, point, fired[min(point, points) - 1][:200])
        durings.append(during)
    assert before != after  # the change is visible on a whole reading
    assert after in durings and before in durings  # the change landed on both sides


def test_a_supervisor_who_leads_only_a_retired_empty_section_is_told_so(
    client, sup, bench, serology
):
    """Next to S1: retiring a section keeps its lead. A supervisor whose sections are all retired
    with no open orders sees no row, no folded line and no sentence, while other sections have
    open STAT work: the page reads "Nothing waiting" as if every led section were clear."""
    reassign(sup, bench["empty"], is_active=False)
    reassign(bench["other"], serology, lead=bench["other"])  # Serology handed over
    client.force_login(sup)
    rows, folded, notice, clear = _state(dashboard(client))
    # Ruled (V1): a person who leads no section with a row to show is treated as leading none:
    # every section is shown (Serology's STAT work first), with the sentence.
    assert (rows, folded) == ([("Serology", 1), ("Clinical pathology", 1)], 0)
    assert notice, (rows, folded, notice, clear)
