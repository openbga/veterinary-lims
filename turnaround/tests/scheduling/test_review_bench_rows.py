"""Independent bench dashboard review against its linked worklists."""

from datetime import date, datetime
from urllib.parse import parse_qs, urlsplit

import pytest
from django.contrib.auth.models import Group
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from accessions.days import laboratory_date
from accessions.derived import add_derived_specimen
from accessions.order_models import OrderedTest, OrderStatus
from accessions.orders import order_panel
from accessions.services import cancel_accession
from accessions.specimen_models import DerivedKind
from accessions.tests.order_fixtures import cancel, place, shown
from authorizations.tests.helpers import authorize
from catalog.models import Section
from catalog.panels import create_panel
from catalog.services import update_section
from results.tests.conftest import complete as complete_result
from results.tests.conftest import enter, grant_review, review
from turnaround.models import MONDAY_TO_FRIDAY, Holiday, Target, WorkingWeek

pytestmark = pytest.mark.django_db

BEFORE_MIDNIGHT = datetime.fromisoformat("2024-12-30T09:59:59+00:00")
AFTER_MIDNIGHT = datetime.fromisoformat("2024-12-30T10:00:00+00:00")
THURSDAY = "2024-12-26T09:59:59+00:00"
FRIDAY = "2024-12-26T10:00:00+00:00"
MONDAY = "2024-12-30T08:00:00+00:00"


@pytest.fixture
def laboratory_zones(settings):
    settings.TIME_ZONE = "Pacific/Kiritimati"
    # Neither UTC nor the request's active zone turns over on Kiritimati's midnight.
    with timezone.override("America/Adak"):
        yield


@pytest.fixture
def sampled(receive, rex, add, laboratory_zones):
    def make(receipt):
        at = datetime.fromisoformat(receipt)
        accession = receive(animals=[rex], received_at=at, collected_on=laboratory_date(at))
        return add(
            accession_id=accession.pk, subject=accession.subjects.get().pk, decision="accepted"
        )

    return make


def retire(actor, section):
    update_section(
        actor=actor,
        section_id=section.pk,
        expected_revision=section.revision,
        reason="Section closed",
        is_active=False,
    )


@pytest.fixture
def queue(chem, titre, sampled, cs, sup, serum, add, make_user):
    WorkingWeek.objects.create(mask=MONDAY_TO_FRIDAY)
    Holiday.objects.create(day=date(2024, 12, 27), name="Laboratory closure")
    Target.objects.create(test=chem, business_days=1)
    Target.objects.create(test=titre, business_days=0)

    original = sampled(THURSDAY)  # Just before Thursday ends, locally.
    derived = add_derived_specimen(
        actor=cs,
        parent_id=original.pk,
        expected_revision=original.revision,
        kind=DerivedKind.ALIQUOT,
        made_on=date(2024, 12, 30),
        specimen_type=serum,
        type_shown=serum.name,
    )
    panel = create_panel(actor=sup, code="SCREEN", name="Screening panel", tests=[chem, titre])
    panel_orders = order_panel(
        actor=cs,
        specimen_id=derived.pk,
        expected_revision=derived.revision,
        panel=panel.pk,
        panel_revision_shown=panel.current_revision.number,
        revisions_shown=shown(chem, titre),
    )
    from_panel = {order.test_id: order for order in panel_orders}
    (stat,) = place(cs, sampled(FRIDAY), chem, priority="stat")  # Just after Friday begins.
    OrderedTest.objects.filter(pk=stat.pk).update(status=OrderStatus.IN_PROGRESS)
    later = sampled(MONDAY)
    newer_chem, newer_titre = place(cs, later, chem, titre)

    (cancelled,) = place(cs, sampled(FRIDAY), titre, priority="stat")
    cancel(cs, cancelled)
    cancelled_specimen = sampled(FRIDAY)
    place(cs, cancelled_specimen, chem, titre, priority="stat")
    accession = cancelled_specimen.accession
    accession.refresh_from_db()
    cancel_accession(
        actor=cs,
        accession_id=accession.pk,
        expected_revision=accession.revision,
        reason="Duplicate submission",
    )
    complete, reviewed = place(
        cs, sampled("2024-12-20T15:00:00+00:00"), chem, titre, priority="stat"
    )
    OrderedTest.objects.filter(pk=complete.pk).update(status=OrderStatus.COMPLETE)
    # Ruled (rule 26: independent review): an order becomes reviewed only through an accepting
    # review at its revision (results_order_review_state). The titre's one line is entered and
    # the order marked complete by the supervisor, then accepted by a pathologist holding Can
    # review and release results who entered nothing. Both hold the relevant personal grant.
    authorize(sup, sup, test=titre)
    enter(sup, reviewed, {"RESULT": "1:64"})
    complete_result(sup, reviewed)
    reviewer = grant_review(make_user("bench-review-reviewer", "pathologist"))
    authorize(sup, reviewer, test=titre, action="review")
    review(reviewer, reviewed)
    assert OrderedTest.objects.get(pk=reviewed.pk).status == OrderStatus.REVIEWED

    empty = Section.objects.create(code="HISTO", name="Histology")
    empty_retired = Section.objects.create(code="PARA", name="Parasitology")
    retire(sup, empty_retired)

    pending = [add(accession_id=s.accession_id, subject=s.subject_id) for s in (original, later)]
    return from_panel[chem.pk], from_panel[titre.pk], stat, newer_chem, newer_titre, pending, empty


def dashboard(client, view="technologist"):
    response = client.get(reverse("dashboard"), {"view": view})
    assert response.status_code == 200
    assert response.context["dashboard"].key == view
    return response


def figure(response, key):
    (found,) = [item for item in response.context["figures"] if item["key"] == key]
    assert found["failed"] is False
    return found


def page(client, url, wanted):
    response = client.get(url)
    assert response.status_code == 200, url
    listed = response.context["page_obj"]
    assert listed.paginator.count == len(wanted), url
    assert [row.pk for row in listed] == [row.pk for row in wanted], url
    return list(listed)


@pytest.mark.parametrize(
    ("roles", "view"),
    [
        (("technologist",), "technologist"),
        (("pathologist",), "pathologist"),
        (("billing", "pathologist", "technologist"), "technologist"),
        (("admin",), "pathologist"),
    ],
)
@pytest.mark.parametrize("now", [BEFORE_MIDNIGHT, AFTER_MIDNIGHT], ids=["monday", "tuesday"])
def test_the_bench_links_show_exactly_the_counted_orders_and_local_dates(
    client, make_user, queue, clinpath, serology, monkeypatch, roles, view, now
):
    panel_chem, panel_titre, stat, newer_chem, newer_titre, pending, empty = queue
    monday = now == BEFORE_MIDNIGHT
    oldest = 4 if monday else 5
    monkeypatch.setattr(timezone, "now", lambda: now)
    reader = make_user("bench-review", *roles)
    client.force_login(reader)
    response = dashboard(client, view)
    if view == "pathologist":
        # The ordinary orders below stay on the bench. A person with both roles
        # can still open the full bench by choosing the Technologist dashboard.
        keys = {row["key"] for row in response.context["figures"]}
        assert keys.isdisjoint({"accessions.sections", "accessions.undecided"})
        for key in ("results.your_cases", "results.unassigned_cases"):
            cases = figure(response, key)
            assert cases["count"] == 0
            page(client, cases["url"], [])
        if "admin" not in roles:
            assert (
                client.get(reverse("dashboard"), {"view": "technologist"}).context["dashboard"].key
                == "pathologist"
            )
            reader.groups.add(Group.objects.get_or_create(name="technologist")[0])
        response = dashboard(client, "technologist")
    assert "results.your_cases" not in {row["key"] for row in response.context["figures"]}
    sections = figure(response, "accessions.sections")
    assert sections["count"] == 5
    assert [row["label"] for row in sections["rows"]] == [
        "Clinical pathology",
        "Serology",
    ]

    wanted = (
        (
            clinpath,
            [stat, panel_chem, newer_chem],
            [stat],
            [] if monday else [stat, panel_chem],
            [stat, panel_chem] if monday else [newer_chem],
        ),
        (
            serology,
            [panel_titre, newer_titre],
            [],
            [panel_titre] if monday else [panel_titre, newer_titre],
            [newer_titre] if monday else [],
        ),
    )
    for row, (section, orders, stats, overdue, due_today) in zip(
        sections["rows"], wanted, strict=True
    ):
        assert row["url"] == reverse("accessions:worklist", args=[section.pk])
        assert row["count"] == len(orders)
        listed = page(client, row["url"], orders)
        assert row["oldest_days"] == max(order.days_waiting for order in listed) == oldest
        assert row["note"] == f"oldest {oldest} days since receipt"

        assert [part["key"] for part in row["parts"]] == ["stat", "overdue", "due_today"]
        for part, expected, path, filters in zip(
            row["parts"],
            (stats, overdue, due_today),
            (row["url"], reverse("turnaround:worklist"), reverse("turnaround:worklist")),
            (
                {"priority": ["stat"]},
                {"section": [str(section.pk)], "deadline": ["overdue"]},
                {"section": [str(section.pk)], "deadline": ["today"]},
            ),
            strict=True,
        ):
            link = urlsplit(part["url"])
            assert (link.path, parse_qs(link.query)) == (path, filters)
            assert part["count"] == len(expected)
            matched = page(client, part["url"], expected)
            if part["key"] == "due_today":
                assert all(order.due_day == laboratory_date(now) for order in matched)

    folded = sections["folded"]
    assert folded["label"] == "1 section with no open orders"
    assert folded["url"] == reverse("accessions:worklists")
    worklists = client.get(folded["url"])
    assert worklists.status_code == 200
    indexed = worklists.context["sections"]
    assert {section.pk: section.open_count for section in indexed} == {
        clinpath.pk: 3,
        serology.pk: 2,
        empty.pk: 0,
    }
    assert folded["count"] == sum(section.open_count == 0 for section in indexed)
    assert b"1 section with no open orders" in response.content

    undecided = figure(response, "accessions.undecided")
    assert undecided["count"] == 2
    page(client, undecided["url"], pending[::-1])
    (earlier,) = undecided["parts"]
    assert earlier["count"] == (1 if monday else 2)
    page(client, earlier["url"], pending[:1] if monday else pending[::-1])


def test_the_bench_figures_are_hidden_from_a_person_who_cannot_read_the_worklists(
    client, make_user, clinic, queue, clinpath
):
    urls = (
        reverse("accessions:worklists"),
        reverse("accessions:worklist", args=[clinpath.pk]),
        reverse("turnaround:worklist"),
    )
    for user, dashboard_status in (
        (make_user("bench-review-no-role", is_superuser=True), 403),
        (make_user("bench-review-portal", client=clinic), 302),
    ):
        client.force_login(user)
        response = client.get(reverse("dashboard"), {"view": "technologist"})
        assert response.status_code == dashboard_status
        assert b"Open orders by section" not in response.content
        assert b"Clinical pathology" not in response.content
        for url in urls:
            assert client.get(url).status_code == 403, url


def test_database_query_count_is_constant_when_populated_sections_and_orders_grow(
    client, make_user, sampled, make_test, cs, chem, serum, monkeypatch
):
    place(cs, sampled(THURSDAY), chem)
    Target.objects.create(test=chem, business_days=1)
    client.force_login(make_user("bench-review-scale", "technologist"))
    url = reverse("dashboard")
    client.get(url)

    def read():
        with monkeypatch.context() as clock, CaptureQueriesContext(connection) as queries:
            clock.setattr(timezone, "now", lambda: BEFORE_MIDNIGHT)
            response = client.get(url)
        assert response.status_code == 200
        return len(queries), figure(response, "accessions.sections")

    before, small = read()
    assert (len(small["rows"]), small["count"]) == (1, 1)
    for position in range(6):
        section = Section.objects.create(code=f"ROW{position}", name=f"Section {position}")
        assay = make_test(f"ASSAY{position}", f"Assay {position}", section, [], [serum])
        Target.objects.create(test=assay, business_days=1)
        for _ in range(3):
            place(cs, sampled(FRIDAY), chem, assay, priority="stat")
    after, large = read()
    assert (len(large["rows"]), large["count"]) == (7, 37)
    assert after == before


def test_the_oldest_receipt_breaks_ties_within_the_same_laboratory_day(
    client, make_user, sampled, cs, chem, titre, monkeypatch
):
    place(cs, sampled("2024-12-30T06:00:00+00:00"), chem, priority="stat")
    place(cs, sampled("2024-12-29T12:00:00+00:00"), titre, priority="stat")
    monkeypatch.setattr(timezone, "now", lambda: BEFORE_MIDNIGHT)
    client.force_login(make_user("bench-review-oldest-tie", "technologist"))
    rows = figure(dashboard(client), "accessions.sections")["rows"]
    assert [row["oldest_days"] for row in rows] == [0, 0]
    assert [row["label"] for row in rows] == ["Serology", "Clinical pathology"]


def test_the_bench_has_one_row_per_active_section_with_open_orders(
    client, make_user, sampled, cs, sup, chem, clinpath, titre, serology, monkeypatch
):
    place(cs, sampled(THURSDAY), chem)
    place(cs, sampled(FRIDAY), titre)
    retire(sup, serology)
    monkeypatch.setattr(timezone, "now", lambda: BEFORE_MIDNIGHT)
    client.force_login(make_user("bench-review-active-only", "technologist"))
    # The Worklists index deliberately keeps closed sections that still have work.
    index = client.get(reverse("accessions:worklists"))
    assert index.status_code == 200
    sections = {section.pk: section for section in index.context["sections"]}
    assert sections[serology.pk].open_count == 1
    assert sections[serology.pk].is_active is False

    rows = figure(dashboard(client), "accessions.sections")["rows"]
    # Ruled (Q1): a retired section keeps its row, marked retired, until its orders are done, as
    # the worklist still lists that work.
    assert sorted(row["url"] for row in rows) == sorted(
        reverse("accessions:worklist", args=[section.pk]) for section in (clinpath, serology)
    )
    retired = next(r for r in rows if r["url"].endswith(f"/{serology.pk}/"))
    assert "(retired)" in retired["label"] and retired["count"] == 1
