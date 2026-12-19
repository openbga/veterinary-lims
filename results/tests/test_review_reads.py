"""Independent acceptance checks of the records exposed to the next review/reporting item."""

import logging
import re
from html import escape

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from accessions.order_selectors import order_for_entry
from accessions.tests.order_fixtures import cancel, place
from authorizations.models import Authorization
from core.models import AuditEvent
from results.models import OrderComment, Result
from results.selectors import accession_results, order_history, order_results, value_authors
from results.tests.conftest import complete, enter
from results.tests.test_views import post_data

pytestmark = pytest.mark.django_db


def test_authors_history_round_trip_and_not_done(
    client, tech, sup, pathologist, make_result_user, order, add, panel, value
):
    other_entrant = make_result_user("other-entrant", "technologist")
    commenter = make_result_user("commenter-only", "technologist")
    finisher = make_result_user("completion-only", "supervisor")
    other_order = place(tech, add(decision="accepted"), panel)[0]
    enter(other_entrant, other_order, {"NOTE": "Other order only."})
    enter(commenter, order, {}, comment="First comment.")
    assert value_authors(order.pk) == set()
    enter(commenter, order, {}, comment="Second comment.", reason="Expanded comment.")
    enter(tech, order, {"RATIO": "4", "ALB": "1.0", "HW": value("NEG"), "NOTE": "First note."})
    enter(sup, order, {"RATIO": "5"}, reason="Repeated count.")
    enter(pathologist, order, {"RATIO": "4"}, reason="Verified first count.")
    enter(sup, order, {"GLU": ("not done", "First aliquot exhausted.")})
    enter(pathologist, order, {"GLU": "5.50"}, reason="Second aliquot available.")
    complete(finisher, order)

    assert value_authors(order) == value_authors(order.pk) == {tech.pk, sup.pk, pathologist.pk}
    entries = order_history(order_for_entry(order).order)
    assert [e.at for e in entries] == sorted(e.at for e in entries)
    by_code = {}
    for entry in entries:
        if rev := entry.revision:
            assert (entry.at, entry.actor.pk, entry.reason) == (
                rev.changed_at,
                rev.changed_by_id,
                rev.reason,
            )
            by_code.setdefault(rev.result.component.code, []).append(
                (rev.number, rev.value_text, rev.not_done_reason, entry.actor.pk, entry.reason)
            )
    assert by_code["RATIO"] == [
        (1, "4", "", tech.pk, ""),
        (2, "5", "", sup.pk, "Repeated count."),
        (3, "4", "", pathologist.pk, "Verified first count."),
    ]
    assert by_code["GLU"] == [
        (1, "", "First aliquot exhausted.", sup.pk, ""),
        (2, "5.50", "", pathologist.pk, "Second aliquot available."),
    ]
    # Ruled (ER-05): the comment is written on its own page and is not a result: writing it
    # leaves the order as it is, and results start with the first value saved.
    assert [(e.title, e.actor.pk, e.detail, e.reason) for e in entries if e.revision is None] == [
        ("Comment written", commenter.pk, "First comment.", ""),
        ("Comment changed", commenter.pk, "Second comment.", "Expanded comment."),
        ("Results started", tech.pk, "", ""),
        ("Marked complete", finisher.pk, "", ""),
    ]

    client.force_login(tech)
    page = client.get(reverse("results:order", args=[order.pk]))
    assert page.status_code == 200
    body = page.content.decode()
    for expected in (
        "First comment.",
        "Second comment.",
        "Expanded comment.",
        "First aliquot exhausted.",
        "Repeated count.",
        "Verified first count.",
        "Second aliquot available.",
        commenter.username,
        finisher.username,
        pathologist.username,
    ):
        assert expected in body
    assert "Other order only." not in body
    assert re.search(r"<del[^>]*>5</del>", body)


def test_values_escaped_and_demo_labels_follow_each_revision(client, tech, sup, order, value):
    previous = "<b>Synthetic aliquot A</b>"
    current = "<i>Synthetic aliquot B</i>"
    comment = "<em>Synthetic comment</em>"
    enter(
        tech,
        order,
        {"NOTE": previous, "ALB": "< 1.0", "HW": value("NEG")},
        demo=True,
        comment=comment,
    )
    enter(sup, order, {"NOTE": current}, reason="Different slide.")
    client.force_login(tech)
    for route in ("results:order", "accessions:order-detail", "results:complete", "results:enter"):
        response = client.get(reverse(route, args=[order.pk]))
        assert response.status_code == 200, route
        body = response.content.decode()
        assert escape(current) in body
        assert current not in body and previous not in body and comment not in body
        assert "&lt; 1.0 g/L (demonstration value)" in body, route
        assert "Negative (demonstration value)" in body, route
        assert escape(current) + " (demonstration value)" not in body, route
        if route == "results:order":
            assert f"{escape(previous)} (demonstration value)" in body
            assert escape(comment) in body
    response = client.get(reverse("accessions:detail", args=[order.accession_id]))
    assert response.status_code == 200 and "Demonstration values" in response.content.decode()


def test_http_audit_records_identify_revisions_without_logging_the_result(
    client, tech, sup, order, caplog
):
    caplog.set_level(logging.INFO, logger="veterinary_lims.request")
    typed = "Synthetic aliquot 47 observation"
    amended = "Synthetic aliquot 48 observation"
    first_comment = "Synthetic instrument comment one"
    next_comment = "Synthetic instrument comment two"
    why = "Synthetic repeat observation reason"
    refs = []
    # Ruled (ER-05): the comment is posted on its own page, with the comment's own revision.
    comment_refs = []
    for revision, (actor, text, comment, reason) in enumerate(
        [(tech, typed, first_comment, ""), (sup, amended, next_comment, why)]
    ):
        client.force_login(actor)
        response = client.post(
            reverse("results:enter", args=[order.pk]),
            post_data(order, {"NOTE": text}, reason=reason),
        )
        assert response.status_code == 302
        refs.append(response.headers["X-Request-ID"])
        response = client.post(
            reverse("results:comment", args=[order.pk]),
            {"expected_revision": revision, "text": comment, "reason": reason},
        )
        assert response.status_code == 302
        comment_refs.append(response.headers["X-Request-ID"])
    result = Result.objects.get(order=order)
    revisions = list(result.revisions.order_by("number"))
    events = list(AuditEvent.objects.filter(object_type="results.result", object_id=str(result.pk)))
    assert [(e.action, e.actor_id, e.request_ref, e.reason) for e in events] == [
        ("result.entered", tech.pk, refs[0], ""),
        ("result.changed", sup.pk, refs[1], why),
    ]
    for event, rev in zip(events, revisions, strict=True):
        assert event.after == {
            "accession": order.accession.number,
            "specimen": order.specimen.code,
            "order": order.pk,
            "test_code": order.test_code,
            "component": result.component_id,
            "component_code": "NOTE",
            "revision": rev.number,
            "not_done": False,
            "changed_at": rev.changed_at.isoformat(),
            "authorization": Authorization.objects.get(user_id=event.actor_id, action="entry").pk,
        }
    comment = OrderComment.objects.get(order=order)
    events = list(
        AuditEvent.objects.filter(object_type="results.ordercomment", object_id=str(comment.pk))
    )
    assert [(e.after["text"], e.before.get("text"), e.reason) for e in events] == [
        (first_comment, None, ""),
        (next_comment, first_comment, why),
    ]
    assert [e.request_ref for e in events] == comment_refs
    assert events[1].after["written_at"] == comment.written_at.isoformat()
    log = "\n".join(r.getMessage() for r in caplog.records)
    assert "method=POST" in log
    for text in (typed, amended, first_comment, next_comment, why):
        assert text not in log


def test_accession_selector_reads_all_orders_with_two_queries(
    tech, cs, order, accession, specimen, chem, add, panel, value
):
    enter(tech, order, {"ALB": "1.0", "HW": value("NEG")})
    chemistry = place(tech, specimen, chem)[0]
    enter(tech, chemistry, {"K": "First sample."})
    withdrawn = place(tech, add(decision="accepted"), panel)[0]
    cancel(cs, withdrawn)
    with CaptureQueriesContext(connection) as queries:
        data = [
            (
                obj.pk,
                [
                    (line.component.code, line.result.value_text if line.result else None)
                    for line in lines
                ],
            )
            for obj, lines in accession_results(accession)
        ]
    assert len(queries) == 2
    assert data == [
        (
            order.pk,
            [("ALB", "1.0"), ("GLU", None), ("RATIO", None), ("HW", "Negative"), ("NOTE", None)],
        ),
        (chemistry.pk, [("K", "First sample."), ("NA", None)]),
        (
            withdrawn.pk,
            [("ALB", None), ("GLU", None), ("RATIO", None), ("HW", None), ("NOTE", None)],
        ),
    ]


@pytest.mark.parametrize("selector", ["order", "accession"])
def test_result_relations_promised_to_readers_do_not_query_per_line(selector, tech, order):
    # order_results documents unit and author relations as "read along"; accession_results
    # documents identical lines in two total queries. Consume those relations as a caller would.
    enter(tech, order, {"ALB": "2.1", "GLU": "3.40"})
    ordered = order_for_entry(order).order
    with CaptureQueriesContext(connection) as queries:
        if selector == "order":
            lines = order_results(ordered)
        else:
            [(found, lines)] = accession_results(order.accession_id)
            assert found.pk == order.pk
        details = [
            (r.unit.code, r.entered_by.username, r.changed_by.username)
            for line in lines
            if (r := line.result)
        ]
    assert details == [
        ("G-L", tech.username, tech.username),
        ("MMOL-L", tech.username, tech.username),
    ]
    expected_queries = 1 if selector == "order" else 2
    assert len(queries) == expected_queries, f"{len(queries)} queries to consume two saved lines"


def test_entry_worklist_query_count_across_page_boundary(
    client, tech, specimen, panel, chem, add, clinpath
):
    client.force_login(tech)
    url = reverse("results:worklist", args=[clinpath.pk])
    first = place(tech, specimen, panel)[0]
    enter(tech, first, {"ALB": "3.0"})
    client.get(url)
    with CaptureQueriesContext(connection) as one:
        response = client.get(url)
        assert response.status_code == 200
        assert "1 of 5" in response.content.decode()
    for _ in range(13):
        place(tech, add(decision="accepted"), panel, chem)
    with CaptureQueriesContext(connection) as many:
        response = client.get(url)
        assert response.status_code == 200
        assert len(response.context["page_obj"]) == 25
        assert response.context["page_obj"].paginator.count == 27
    assert len(many) <= len(one)
    next_page = client.get(url, {"page": 2})
    assert next_page.status_code == 200
    assert len(next_page.context["page_obj"]) == 2


def test_not_done_only_entrants_remain_authors_after_the_line_gets_a_value(
    tech, sup, pathologist, order
):
    enter(tech, order, {"NOTE": ("not done", "Insufficient volume.")})
    assert value_authors(order) == {tech.pk}
    enter(
        sup,
        order,
        {"NOTE": ("not done", "Insufficient aliquot.")},
        reason="Clarified the reason for not performing the test.",
    )
    enter(pathologist, order, {"NOTE": "Sample available."}, reason="Repeat aliquot received.")
    assert value_authors(order) == {tech.pk, sup.pk, pathologist.pk}
