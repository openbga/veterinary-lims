"""The code map pages: the list, a map's page and the forms that add, correct and end a map, as a
supervisor uses them. Refused saves keep what was typed (rule 7), no malformed input is a 500
(rule 9), every day comes from the laboratory's day helper (rule 15) and what the seed invented is
marked wherever it is shown (rule 24).

Synthetic data only.
"""

import html
import re
from datetime import timedelta

import pytest
from django.db import OperationalError, connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from animals.models import Species
from core.models import AuditEvent
from terminology import services
from terminology.models import CodeMap, LocalKind
from terminology.tests.pages import (
    CREATE,
    LIST,
    content,
    create_post,
    detail,
    edit,
    edit_post,
    field_value,
    species,
    state,
    text,
)

pytestmark = pytest.mark.django_db
HOSTILE = "<img src=x onerror=alert(1)>"
CHANGED = "This code map changed"
SAME_MOMENT = "Another change was saved at the same moment"


@pytest.fixture
def sup(client, keeper):
    client.force_login(keeper)
    return keeper


def seen(response):
    """The page's own content as a person reads it, entities decoded."""
    return html.unescape(content(response))


def selected(response, name, value):
    return f'<option value="{value}" selected' in text(response) and f'name="{name}"' in text(
        response
    )


class Cause(Exception):
    """What psycopg raises under a DatabaseError: it names the SQLSTATE."""

    def __init__(self, sqlstate):
        super().__init__(sqlstate)
        self.sqlstate = sqlstate


def contention(sqlstate="40P01"):
    error = OperationalError("the database refused the change")
    error.__cause__ = Cause(sqlstate)
    return error


# --- Adding a map ------------------------------------------------------------------------------


def test_a_map_is_added_through_the_form(client, sup, day):
    species()
    response = client.post(CREATE, create_post(day, note="Chosen with the laboratory"), follow=True)
    code_map = CodeMap.objects.get()
    assert response.redirect_chain == [(detail(code_map), 302)]
    assert "DOG mapped to EX-0001 in Example terms." in seen(response)
    assert (code_map.local_kind, code_map.local_code, code_map.code) == (
        "species",
        "DOG",
        "EX-0001",
    )
    assert code_map.valid_from == day - timedelta(days=30) and code_map.valid_to is None
    assert not code_map.is_demo and code_map.created_by == sup
    event = AuditEvent.objects.get(action="codemap.created")
    assert event.actor == sup and event.object_id == str(code_map.pk)
    assert event.after["code"] == "EX-0001" and event.after["is_demo"] is False
    # The page shows the map and its first history entry.
    body = seen(response)
    assert "Map added" in body and "Chosen with the laboratory" in body


def test_the_form_normalises_the_local_code_and_the_known_system(client, sup, day):
    client.post(CREATE, create_post(day, local_code=" dog ", system="loinc"))
    code_map = CodeMap.objects.get()
    assert (code_map.local_code, code_map.system) == ("DOG", "LOINC")


def test_the_new_map_page_defaults_the_first_day_to_the_laboratory_today(client, sup, day):
    response = client.get(CREATE)
    assert response.status_code == 200
    assert field_value(response, "valid_from") == day.isoformat()
    assert "Add map" in text(response)


def test_a_refused_overlap_keeps_everything_typed_and_names_the_other_map(
    client, sup, day, add_map
):
    add_map(local_code="CAT", display="Cat (example)")
    typed = create_post(
        day,
        local_code="cat",
        code="EX-7777",
        display="Cat again <b>",
        system_release="2026.9",
        note="My note",
        valid_from=(day - timedelta(days=5)).isoformat(),
    )
    before = state()
    response = client.post(CREATE, typed)
    assert response.status_code == 200 and state() == before
    body = seen(response)
    assert "already has a map in Example terms in use on some of these days" in body
    assert "EX-0001 (Cat (example))" in body
    for name in ("local_code", "system", "code", "display", "system_release", "valid_from", "note"):
        assert html.unescape(field_value(response, name)) == typed[name], name
    assert selected(response, "local_kind", "species")


def test_the_overlap_message_marks_a_demonstration_map(client, sup, day, keeper):
    services.create_map(
        actor=keeper,
        local_kind="species",
        local_code="DOG",
        system="Example terms",
        code="DEMO-1",
        valid_from=day - timedelta(days=3),
        is_demo=True,
    )
    response = client.post(CREATE, create_post(day))
    assert response.status_code == 200
    assert "DEMO-1, from" in seen(response) or "[Demonstration value]" in seen(response)
    assert "[Demonstration value]" in seen(response)


@pytest.mark.parametrize(
    ("over", "message", "field"),
    [
        (
            {"local_kind": "component", "local_code": "cbc"},
            "Write a test component as",
            "local_code",
        ),
        ({"local_kind": "species", "local_code": "do g"}, "Write the species", "local_code"),
        ({"local_code": ""}, "required", "local_code"),
        ({"local_kind": ""}, "required", "local_kind"),
        ({"code": ""}, "required", "code"),
        ({"system": "   "}, "required", "system"),
        ({"valid_from": ""}, "required", "valid_from"),
        ({"valid_from": "not-a-date"}, "valid date", "valid_from"),
        ({"code": "A" * 101}, "100 characters", "code"),
        ({"code": "bad\tcode"}, "do not print", "code"),
        ({"note": "x" * 1001}, "1000 characters", "note"),
    ],
)
def test_a_refused_create_shows_the_field_error_and_keeps_the_typing(
    client, sup, day, over, message, field
):
    typed = create_post(day, **{"display": "Typed display", "note": "Typed note", **over})
    before = state()
    response = client.post(CREATE, typed)
    assert response.status_code == 200 and state() == before
    assert message in seen(response)
    assert field in response.context["form"].errors
    for name in ("display", "system_release"):
        assert html.unescape(field_value(response, name)) == typed[name]


def test_an_end_before_the_start_is_refused_with_the_typing_kept(client, sup, day):
    typed = create_post(
        day,
        valid_from=day.isoformat(),
        valid_to=(day - timedelta(days=1)).isoformat(),
        display="Typed display",
    )
    response = client.post(CREATE, typed)
    assert response.status_code == 200 and not CodeMap.objects.exists()
    assert "The end must be after the first day in use." in seen(response)
    assert field_value(response, "valid_to") == typed["valid_to"]
    assert field_value(response, "valid_from") == typed["valid_from"]
    assert field_value(response, "display") == "Typed display"
    # The first day itself is no better.
    typed["valid_to"] = typed["valid_from"]
    assert client.post(CREATE, typed).status_code == 200 and not CodeMap.objects.exists()


def test_a_deadlock_while_adding_answers_with_the_stale_form_message(client, sup, day, monkeypatch):
    def refuse(**_):
        raise contention()

    monkeypatch.setattr("terminology.services.create_map", refuse)
    typed = create_post(day, display="Kept display", note="Kept note")
    response = client.post(CREATE, typed)
    assert response.status_code == 200 and not CodeMap.objects.exists()
    assert SAME_MOMENT in seen(response)
    assert field_value(response, "display") == "Kept display"
    assert field_value(response, "note") == "Kept note"


def test_the_new_map_form_is_filled_from_the_links_of_the_unmapped_page(client, sup, day):
    response = client.get(CREATE, {"kind": "component", "local_code": "CBC/WBC", "system": "LOINC"})
    assert response.status_code == 200
    assert selected(response, "local_kind", "component")
    assert field_value(response, "local_code") == "CBC/WBC"
    assert field_value(response, "system") == "LOINC"
    assert field_value(response, "valid_from") == day.isoformat()


@pytest.mark.parametrize(
    "query",
    [
        {"kind": "x", "local_code": "DOG", "system": "LOINC"},
        {"kind": "SPECIES"},
        {"kind": ["species", "test"], "local_code": ["A", "B"]},
        {"local_code": "A" * 500, "system": "S" * 500},
        {"local_code": "A" * 42, "system": "S" * 121},
        {"local_code": "A\x00B", "system": "bad\x07system"},
        {"local_code": "DOG\n", "system": "LOINC​"},
        {"local_code": "‮DOG", "system": "\x1b[31mred"},
        {"kind": "\x00", "local_code": "\x1f"},
        {"valid_from": "junk", "valid_to": "junk"},
    ],
)
def test_junk_query_values_are_ignored_and_never_a_500(client, sup, day, query):
    client.raise_request_exception = False
    response = client.get(CREATE, query)
    assert response.status_code == 200
    body = text(response)
    assert "\x00" not in body and "\x07" not in body and "\x1b" not in body
    assert field_value(response, "valid_from") == day.isoformat()
    sent = query.get("kind", "")
    sent = sent[-1] if isinstance(sent, list) else sent  # the last of repeated values counts
    chosen = re.findall(r'<option value="([^"]+)"[^>]*selected', body)
    assert chosen == ([sent] if sent in LocalKind.values else [])
    for name, limit in (("local_code", 41), ("system", 120)):
        sent = query.get(name, "")
        sent = sent[-1] if isinstance(sent, list) else sent
        taken = sent if isinstance(sent, str) and sent.isprintable() and len(sent) <= limit else ""
        assert html.unescape(field_value(response, name) or "") == taken, name


def test_only_the_printable_values_of_the_limit_are_taken_from_the_query(client, sup):
    response = client.get(CREATE, {"local_code": "A" * 41, "system": "S" * 120})
    assert field_value(response, "local_code") == "A" * 41
    assert field_value(response, "system") == "S" * 120
    response = client.get(CREATE, {"local_code": "A" * 42, "system": "S" * 121})
    assert not field_value(response, "local_code") and not field_value(response, "system")


# --- Correcting and ending a map ---------------------------------------------------------------


@pytest.fixture
def code_map(add_map):
    return add_map(display="Dog (example)", system_release="2026.1", note="First note")


def test_the_edit_page_shows_what_the_map_is_and_the_current_values(client, sup, code_map, day):
    response = client.get(edit(code_map))
    assert response.status_code == 200
    body = seen(response)
    assert "Edit DOG in Example terms" in body and "(in use)" in body
    assert field_value(response, "code") == "EX-0001"
    assert field_value(response, "expected_revision") == "1"
    assert field_value(response, "reason") == ""
    # What a map points at is text, not a field.
    for name in ("local_kind", "local_code", "system", "valid_from"):
        assert name not in response.context["form"].fields


def test_a_map_is_corrected_with_a_reason(client, sup, code_map):
    response = client.post(
        edit(code_map),
        edit_post(code_map, code="EX-0002", display="Canine", reason="The system renamed it"),
        follow=True,
    )
    assert response.redirect_chain == [(detail(code_map), 302)]
    body = seen(response)
    assert "Changes recorded with their reason." in body
    code_map.refresh_from_db()
    assert (code_map.code, code_map.display, code_map.revision) == ("EX-0002", "Canine", 2)
    event = AuditEvent.objects.get(action="codemap.updated")
    assert event.reason == "The system renamed it"
    assert event.before["code"] == "EX-0001" and event.after["code"] == "EX-0002"
    # The history shows the change with its reason, before and after.
    for part in (
        "Map changed",
        "The system renamed it",
        "EX-0001",
        "EX-0002",
        "Dog (example)",
        "Canine",
    ):
        assert part in body, part


def test_a_map_is_ended_today(client, sup, code_map, day):
    response = client.post(
        edit(code_map),
        edit_post(code_map, display=code_map.display, valid_to=day.isoformat()),
        follow=True,
    )
    code_map.refresh_from_db()
    assert code_map.valid_to == day and code_map.revision == 2
    body = seen(response)
    assert "Changes recorded with their reason." in body and "Ended" in body
    # An ended map's end no longer moves.
    again = client.post(
        edit(code_map),
        edit_post(code_map, valid_to=(day + timedelta(days=9)).isoformat()),
    )
    assert again.status_code == 200 and "This map has ended" in seen(again)
    code_map.refresh_from_db()
    assert code_map.valid_to == day


def test_an_end_in_the_past_is_refused_with_the_typing_kept(client, sup, code_map, day):
    before = state()
    typed = edit_post(
        code_map,
        valid_to=(day - timedelta(days=1)).isoformat(),
        display="Typed again",
        note="Typed note",
    )
    response = client.post(edit(code_map), typed)
    assert response.status_code == 200 and state() == before
    assert "An end is today or later" in seen(response)
    assert field_value(response, "display") == "Typed again"
    assert field_value(response, "note") == "Typed note"
    assert field_value(response, "reason") == typed["reason"]


def test_an_end_cannot_be_removed(client, sup, add_map, day):
    ending = add_map(local_code="CAT", valid_to=day + timedelta(days=10))
    response = client.post(edit(ending), edit_post(ending, valid_to=""))
    assert response.status_code == 200 and "never removed" in seen(response)


def test_a_stale_revision_is_refused_with_the_typing_kept(client, sup, code_map, keeper):
    stale = edit_post(code_map, display="Typed on the old page", note="Typed note")
    services.update_map(
        actor=keeper,
        map_id=code_map.pk,
        expected_revision=1,
        reason="Another person",
        note="Changed meanwhile",
    )
    before = state()
    response = client.post(edit(code_map), stale)
    assert response.status_code == 200 and state() == before
    assert CHANGED in seen(response)
    assert field_value(response, "display") == "Typed on the old page"
    assert field_value(response, "note") == "Typed note"
    assert field_value(response, "reason") == stale["reason"]
    # Reloading gives the current revision, and saving that works.
    fresh = edit_post(code_map)
    assert client.post(edit(code_map), fresh).status_code == 302


def test_a_stale_revision_with_another_field_refused_still_says_the_map_changed(
    client, sup, code_map, keeper
):
    stale = edit_post(code_map, reason="")
    services.update_map(
        actor=keeper, map_id=code_map.pk, expected_revision=1, reason="Another person", note="N"
    )
    response = client.post(edit(code_map), stale)
    body = seen(response)
    assert response.status_code == 200 and CHANGED in body and "required" in body


def test_a_change_that_changes_nothing_is_refused(client, sup, code_map):
    before = state()
    response = client.post(edit(code_map), edit_post(code_map, display=code_map.display))
    assert response.status_code == 200 and state() == before
    assert "Change at least one detail before saving." in seen(response)
    assert field_value(response, "reason") == "Corrected the display text"
    # Spaces around a value are no change either.
    padded = edit_post(code_map, display=f"  {code_map.display}  ")
    assert "Change at least one detail" in seen(client.post(edit(code_map), padded))
    assert state() == before


@pytest.mark.parametrize("reason", ["", "   ", "\t\n"])
def test_a_missing_reason_is_refused_with_the_typing_kept(client, sup, code_map, reason):
    before = state()
    response = client.post(edit(code_map), edit_post(code_map, display="Typed", reason=reason))
    assert response.status_code == 200 and state() == before
    assert "reason" in response.context["form"].errors
    assert field_value(response, "display") == "Typed"


@pytest.mark.parametrize(
    "revision", ["abc", "१२", "1" * 30, "-1", "0", "1.5", "", "1e3", "nan", "inf", " "]
)
def test_a_malformed_expected_revision_is_a_form_error_not_a_500(client, sup, code_map, revision):
    client.raise_request_exception = False
    before = state()
    response = client.post(
        edit(code_map), edit_post(code_map, display="Typed", expected_revision=revision)
    )
    assert response.status_code == 200, revision
    assert state() == before
    assert field_value(response, "display") == "Typed"
    # Either the form refused it, or it was a number that is not this map's revision.
    errors = response.context["form"].errors
    assert errors or CHANGED in seen(response)


def test_a_missing_expected_revision_is_refused(client, sup, code_map):
    data = edit_post(code_map)
    del data["expected_revision"]
    before = state()
    response = client.post(edit(code_map), data)
    assert response.status_code == 200 and state() == before
    assert "expected_revision" in response.context["form"].errors


def test_a_deadlock_while_correcting_answers_with_the_stale_form_message(
    client, sup, code_map, monkeypatch
):
    def refuse(**_):
        raise contention()

    monkeypatch.setattr("terminology.services.update_map", refuse)
    before = state()
    response = client.post(edit(code_map), edit_post(code_map, display="Kept display"))
    assert response.status_code == 200 and state() == before
    assert SAME_MOMENT in seen(response)
    assert field_value(response, "display") == "Kept display"
    assert field_value(response, "reason") == "Corrected the display text"


def test_a_serialization_failure_is_answered_the_same_way(client, sup, code_map, monkeypatch):
    error = contention("40001")
    monkeypatch.setattr("terminology.services.update_map", lambda **_: (_ for _ in ()).throw(error))
    response = client.post(edit(code_map), edit_post(code_map))
    assert response.status_code == 200 and SAME_MOMENT in seen(response)


# --- The list ----------------------------------------------------------------------------------


@pytest.fixture
def several(add_map, day):
    """Seven maps: in use, not yet in use, ended, ending today, starting today, other systems."""
    return {
        "dog": add_map(
            local_code="DOG",
            code="A-100",
            display="Dog term",
            system_release="r1",
            valid_to=day + timedelta(days=30),
        ),
        "cat": add_map(
            local_code="CAT", code="B-200", display="Cat term", valid_from=day + timedelta(days=5)
        ),
        "cbc": add_map(
            local_kind="test",
            local_code="CBC",
            system="loinc",
            code="C-300",
            display="Panel",
            system_release="r3",
            valid_from=day - timedelta(days=60),
            valid_to=day - timedelta(days=10),
        ),
        "ends": add_map(
            local_kind="specimen_type",
            local_code="SERUM",
            system="SNOMED CT",
            code="D-400",
            valid_from=day - timedelta(days=60),
            valid_to=day,
        ),
        "starts": add_map(
            local_kind="unit", local_code="MMOL-L", system="UCUM", code="E-500", valid_from=day
        ),
        "later": add_map(
            local_code="DOG",
            code="F-600",
            display="Dog later",
            valid_from=day + timedelta(days=40),
        ),
    }


def listed(client, **params):
    response = client.get(LIST, params)
    assert response.status_code == 200, params
    return response


def codes(response):
    return [code_map.code for code_map in response.context["page_obj"]]


def test_the_list_shows_every_map_with_its_status(client, sup, several):
    response = listed(client)
    assert sorted(codes(response)) == sorted(m.code for m in several.values())
    body = seen(response)
    for label in ("In use", "Not yet in use", "Ended"):
        assert label in body
    assert "Not yet mapped" in body and f'href="{detail(several["dog"])}' in body


@pytest.mark.parametrize(
    ("params", "expected"),
    [
        ({"kind": "species"}, {"A-100", "B-200", "F-600"}),
        ({"kind": "test"}, {"C-300"}),
        ({"kind": "unit"}, {"E-500"}),
        ({"status": "in_use"}, {"A-100", "E-500"}),
        ({"status": "scheduled"}, {"B-200", "F-600"}),
        ({"status": "ended"}, {"C-300", "D-400"}),
        ({"system": "loinc"}, {"C-300"}),
        ({"system": "LOINC"}, {"C-300"}),
        ({"system": "snomed ct"}, {"D-400"}),
        ({"system": "example TERMS"}, {"A-100", "B-200", "F-600"}),
        ({"system": "  ucum "}, {"E-500"}),
        ({"q": "dog"}, {"A-100", "F-600"}),
        ({"q": "c-300"}, {"C-300"}),
        ({"q": "panel"}, {"C-300"}),
        ({"q": "R3"}, {"C-300"}),
        ({"q": "ucum"}, {"E-500"}),
        ({"kind": "species", "status": "scheduled", "q": "later"}, {"F-600"}),
        ({"kind": "species", "status": "ended"}, set()),
        ({"q": "no such thing"}, set()),
    ],
)
def test_the_list_filters(client, sup, several, params, expected):
    assert set(codes(listed(client, **params))) == expected


def test_a_map_that_ends_today_is_ended_and_one_that_starts_today_is_in_use(client, sup, several):
    assert "D-400" in codes(listed(client, status="ended"))
    assert "D-400" not in codes(listed(client, status="in_use"))
    assert "E-500" in codes(listed(client, status="in_use"))


@pytest.mark.parametrize(
    "params",
    [
        {"kind": "bogus"},
        {"status": "bogus"},
        {"kind": "species", "status": "yesterday"},
        {"system": "S" * 121},
        {"kind": "SPECIES"},
    ],
)
def test_an_invalid_filter_shows_no_rows_and_says_so(client, sup, several, params):
    response = listed(client, **params)
    assert codes(response) == []
    assert "Correct the highlighted filter" in seen(response)


@pytest.mark.parametrize("params", [{"per_page": "7"}, {"per_page": "abc"}, {"per_page": "1" * 40}])
def test_a_bad_page_size_is_answered_with_a_400_not_a_500(client, sup, several, params):
    client.raise_request_exception = False
    assert client.get(LIST, params).status_code == 400


@pytest.mark.parametrize("number", ["abc", "0", "-3", "999", "१२", "1" * 40])
def test_a_bad_page_number_falls_back_to_a_page(client, sup, several, number):
    client.raise_request_exception = False
    assert client.get(LIST, {"page": number}).status_code == 200


SORTS = {
    "kind": lambda m: m.local_kind,
    "local_code": lambda m: m.local_code,
    "system": lambda m: m.system.lower(),
    "code": lambda m: m.code,
    "display": lambda m: m.display,
    "release": lambda m: m.system_release,
    "valid_from": lambda m: m.valid_from,
    "valid_to": lambda m: (m.valid_to is None, m.valid_to),
}


def rows_by(response):
    return [code_map.pk for code_map in response.context["page_obj"]]


@pytest.mark.parametrize("column", sorted(SORTS))
def test_the_list_sorts_by_each_column(client, sup, several, column):
    """Ascending, then descending; ties break by id ascending both ways (core.grids). PostgreSQL
    puts nulls last ascending and first descending, which the key of valid_to mirrors."""
    maps = sorted(CodeMap.objects.all(), key=lambda m: m.pk)
    ascending = sorted(maps, key=SORTS[column])  # stable: ties stay in id order
    descending = sorted(maps, key=SORTS[column], reverse=True)
    # reverse=True keeps equal items in their original order, as the database does with its ties.
    assert rows_by(listed(client, sort=column)) == [m.pk for m in ascending], column
    assert rows_by(listed(client, sort=f"-{column}")) == [m.pk for m in descending], column


def test_an_unknown_sort_falls_back_to_the_default(client, sup, several):
    got = rows_by(listed(client, sort="nonsense"))
    assert got == rows_by(listed(client, sort="local_code"))


def test_the_list_pages_with_a_query_count_that_does_not_grow(
    client, sup, keeper, day, add_map, django_assert_max_num_queries
):
    def more(start, count):
        CodeMap.objects.bulk_create(
            CodeMap(
                local_kind="species",
                local_code=f"SP-{n:04d}",
                system="Example terms",
                code=f"X-{n:04d}",
                display=f"Example {n}",
                valid_from=day - timedelta(days=30),
                created_by=keeper,
            )
            for n in range(start, start + count)
        )

    more(1, 3)
    client.get(LIST, {"per_page": 25})  # warm what is read once and save the page size
    with CaptureQueriesContext(connection) as few:
        assert len(client.get(LIST, {"per_page": 25}).context["page_obj"]) == 3
    few_queries = len(few)
    more(4, 57)
    with CaptureQueriesContext(connection) as many:
        response = client.get(LIST, {"per_page": 25})
    page = response.context["page_obj"]
    assert page.paginator.count == 60 and len(page) == 25 and page.paginator.num_pages == 3
    assert len(many) == few_queries  # no query per row
    with django_assert_max_num_queries(few_queries + 1):
        client.get(LIST, {"per_page": 25, "page": 3, "q": "Example"})
    assert len(client.get(LIST, {"per_page": 25, "page": 3}).context["page_obj"]) == 10


def test_the_list_says_when_there_are_no_maps(client, sup):
    body = seen(listed(client))
    assert "No code maps yet" in body and "ships no codes" in body


# --- A map's page ------------------------------------------------------------------------------


def test_the_detail_page_shows_the_map_its_record_and_its_history(client, sup, code_map, keeper):
    dog = species()
    services.update_map(
        actor=keeper,
        map_id=code_map.pk,
        expected_revision=1,
        reason="Spelled out in full",
        display="Canine",
        note="Second note",
    )
    response = client.get(detail(code_map))
    body = seen(response)
    for part in ("EX-0001", "Example terms", "2026.1", "Canine", "Second note", "Species"):
        assert part in body, part
    assert f'href="{reverse("animals:species-detail", args=[dog.pk])}"' in body
    assert "no record with this code yet" not in body and "(retired)" not in body
    # History: changed, then added (newest first), with reasons and before and after.
    assert body.index("Map changed") < body.index("Map added")  # newest first
    for part in ("Spelled out in full", "Dog (example)", "First note", "Kim Keeper"):
        assert part in body, part


def test_the_detail_page_says_when_the_laboratory_has_no_such_record(client, sup, code_map):
    body = seen(client.get(detail(code_map)))
    assert "no record with this code yet" in body
    assert "(retired)" not in body


def test_a_retired_record_is_marked(client, sup, code_map):
    dog = species()
    Species.objects.filter(pk=dog.pk).update(is_active=False)
    body = seen(client.get(detail(code_map)))
    assert "(retired)" in body
    assert "no record with this code yet" not in body


def test_the_other_maps_of_the_same_key_are_listed(client, sup, add_map, day):
    now = add_map(code="NOW-1", display="Current term", valid_to=day + timedelta(days=20))
    older = add_map(
        code="OLD-1",
        display="Older term",
        valid_from=day - timedelta(days=90),
        valid_to=day - timedelta(days=30),
    )
    add_map(code="NEXT-1", display="Later term", valid_from=day + timedelta(days=20))
    add_map(system="LOINC", code="LOINC-1")
    add_map(local_code="CAT", code="CAT-1")
    body = seen(client.get(detail(now)))
    assert "OLD-1" in body and "NEXT-1" in body and "Older term" in body
    assert "LOINC-1" not in body and "CAT-1" not in body
    assert body.index("OLD-1") < body.index("NEXT-1")  # by first day
    # The system is compared without regard to capitals.
    add_map(
        system="example TERMS",
        code="SPELL-1",
        valid_from=day - timedelta(days=200),
        valid_to=day - timedelta(days=100),
    )
    assert "SPELL-1" in seen(client.get(detail(now)))
    assert "NOW-1" in seen(client.get(detail(older)))


def test_a_map_with_no_other_maps_says_so(client, sup, code_map):
    assert "No other maps" in seen(client.get(detail(code_map)))


def test_the_detail_page_keeps_the_list_the_person_came_from(client, sup, code_map):
    response = client.get(detail(code_map), {"list": "kind=species&q=dog&evil=1&sort=-code"})
    url = response.context["list_url"]
    assert url.startswith(LIST) and "kind=species" in url and "q=dog" in url
    assert "evil" not in url


def test_html_in_the_text_a_person_wrote_is_escaped_everywhere(client, sup, add_map, day):
    species(name=HOSTILE)
    first = add_map(
        code=HOSTILE,
        display=HOSTILE,
        system_release=HOSTILE,
        note=HOSTILE,
        system="Example <i>terms</i>",
        valid_from=day - timedelta(days=90),
        valid_to=day - timedelta(days=30),
    )
    second = add_map(system="Example <i>terms</i>", code="OK-2", display=HOSTILE, note=HOSTILE)
    services.update_map(
        actor=sup, map_id=second.pk, expected_revision=1, reason=HOSTILE, note=f"{HOSTILE} again"
    )
    pages = [
        client.get(LIST),
        client.get(LIST, {"q": "img"}),
        client.get(detail(first)),
        client.get(detail(second)),
        client.get(edit(second)),
        client.post(
            edit(second),
            edit_post(
                second, note=second.note, reason=HOSTILE, display=HOSTILE + "x", code=HOSTILE
            ),
        ),
    ]
    for response in pages:
        body = text(response)
        assert response.status_code in (200, 302)
        assert "<img src=x" not in body and "<i>terms</i>" not in body
    assert "&lt;img src=x onerror=alert(1)&gt;" in text(pages[2])
    assert "&lt;img src=x onerror=alert(1)&gt;" in text(pages[3])
    assert "&lt;img src=x onerror=alert(1)&gt;" in text(pages[4])


# --- The demonstration mark (rule 24) ----------------------------------------------------------


@pytest.fixture
def demo_pair(keeper, day):
    """An ended real map and a demonstration map of the same key in the same system."""
    real = services.create_map(
        actor=keeper,
        local_kind="species",
        local_code="DOG",
        system="Example terms",
        code="REAL-1",
        valid_from=day - timedelta(days=90),
        valid_to=day - timedelta(days=30),
    )
    demo = services.create_map(
        actor=keeper,
        local_kind="species",
        local_code="DOG",
        system="Example terms",
        code="DEMO-1",
        valid_from=day - timedelta(days=10),
        is_demo=True,
    )
    return real, demo


def test_the_demonstration_mark_is_shown_on_every_page_that_shows_a_demonstration_map(
    client, sup, demo_pair
):
    real, demo = demo_pair
    mark = services.DEMO_MARK
    assert mark in seen(client.get(LIST))
    assert mark in seen(client.get(detail(demo)))
    assert "invented for the demonstration" in seen(client.get(detail(demo)))
    assert mark in seen(client.get(edit(demo)))
    # The real map's own page carries none of its own, but the other-maps table marks the
    # demonstration map it lists.
    page = client.get(detail(real))
    assert "invented for the demonstration" not in seen(page)
    assert mark in seen(page)
    assert response_has_mark_in_others(seen(page), mark)


def response_has_mark_in_others(body, mark):
    start = body.index("Other maps of this record")
    return mark in body[start:] and "DEMO-1" in body[start:]


def test_a_real_map_carries_no_demonstration_mark_anywhere(client, sup, code_map):
    mark = services.DEMO_MARK
    for url in (LIST, detail(code_map), edit(code_map)):
        assert mark not in seen(client.get(url)), url


def test_the_demonstration_mark_marks_only_the_demonstration_row_of_the_list(
    client, sup, demo_pair
):
    body = seen(client.get(LIST))
    assert body.count(services.DEMO_MARK) == 1


# --- Details the review notes ask for ------------------------------------------------------------


def test_the_audit_of_a_map_holds_no_person_s_name_or_address(client, sup, code_map, keeper):
    client.post(edit(code_map), edit_post(code_map, reason="Corrected"))
    events = AuditEvent.objects.filter(object_type="terminology.codemap")
    assert events.count() == 2
    for event in events:
        written = f"{event.before} {event.after} {event.reason}"
        assert keeper.email not in written and "Keeper" not in written and "Kim" not in written


def test_the_edit_page_tells_the_person_not_to_write_contact_details_in_the_reason(
    client, sup, code_map
):
    assert "Do not put a person's contact details here." in seen(client.get(edit(code_map)))


@pytest.mark.parametrize("posted", [False, True])
def test_the_form_pages_are_drawn_in_a_transaction_of_their_own(
    client, sup, code_map, monkeypatch, posted
):
    """Rule 8: the typing a session limit kept is taken and the page rendered in one
    transaction, which the view opens after its own work: the render runs one level deeper than
    the check at the start of the view."""
    from terminology import views

    depth = {}
    real_keeper, real_render = views.require_map_keeper, views.render

    def start(user):
        depth["start"] = len(connection.savepoint_ids)
        return real_keeper(user)

    def render(*args, **kwargs):
        depth["render"] = len(connection.savepoint_ids)
        return real_render(*args, **kwargs)

    monkeypatch.setattr(views, "require_map_keeper", start)
    monkeypatch.setattr(views, "render", render)
    for url, data in ((CREATE, create_post(services.today(), code="")), (edit(code_map), {})):
        depth.clear()
        response = client.post(url, data) if posted else client.get(url)
        assert response.status_code == 200
        assert depth["render"] > depth["start"], url
