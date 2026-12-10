"""accessions.order_selectors: a section's worklist (STAT first, then the oldest received; no
cancelled order and none of a cancelled accession; days waiting in the laboratory's zone), the
sections with their counts, an accession's and a specimen's orders, an order with its frozen
components, what an order form offers for a specimen, and that the worklist reads a fixed number of
queries however many orders it holds."""

import datetime

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from accessions.days import laboratory_date, laboratory_today
from accessions.order_models import OrderedTest, OrderStatus
from accessions.order_selectors import (
    accession_orders,
    active_test_ids,
    days_since_receipt,
    offered_tests,
    order_for_entry,
    section_worklist,
    specimen_orders,
    worklist_sections,
)
from accessions.services import cancel_accession
from accessions.specimen_models import Specimen
from catalog.lab_tests import add_component, update_component, update_test
from catalog.models import ResultKind, Section

from .order_fixtures import (
    cancel,
    place,
)

pytest_plugins = ["accessions.tests.order_fixtures"]


@pytest.fixture
def received(cs, receive, rex, add):
    """An accession received this many hours ago with one accepted serum specimen: (accession,
    specimen)."""

    def run(hours_ago):
        moment = timezone.now() - datetime.timedelta(hours=hours_ago)
        accession = receive(animals=[rex], received_at=moment, collected_on=laboratory_date(moment))
        specimen = add(
            accession_id=accession.pk, subject=accession.subjects.get().pk, decision="accepted"
        )
        return accession, specimen

    return run


def shows(*values):
    """Read these (a page showing them): the attribute reads are what is counted."""
    return values


def pks(rows):
    return [row.pk for row in rows]


# --- The section worklist -------------------------------------------------------------------------


@pytest.mark.django_db
def test_the_worklist_puts_stat_first_then_the_oldest_received(cs, received, chem, clinpath):
    (_, old), (_, middle), (_, recent), (_, stat_recent), (_, stat_old) = (
        received(hours) for hours in (120, 72, 24, 2, 50)
    )
    routine_recent = place(cs, recent, chem)[0]
    routine_old = place(cs, old, chem)[0]
    routine_middle = place(cs, middle, chem)[0]
    stat_new = place(cs, stat_recent, chem, priority="stat")[0]
    stat_older = place(cs, stat_old, chem, priority="stat")[0]
    assert pks(section_worklist(clinpath)) == pks(
        [stat_older, stat_new, routine_old, routine_middle, routine_recent]
    )


@pytest.mark.django_db
def test_orders_received_together_keep_the_order_they_were_placed_in(
    cs, specimen, add, chem, clinpath
):
    second, third = add(decision="accepted"), add(decision="accepted")
    placed = [place(cs, one, chem)[0] for one in (third, specimen, second)]
    assert pks(section_worklist(clinpath)) == pks(placed)


@pytest.mark.django_db
@pytest.mark.usefixtures("without_review_rules")
def test_the_worklist_is_the_orders_still_to_work_of_the_sections_tests(
    cs, received, add, chem, titre, cbc, clinpath, serology
):
    _, one = received(30)
    kept = place(cs, one, chem)[0]
    elsewhere = place(cs, one, titre)[0]
    to_cancel = place(cs, one, cbc, outside_reason="Asked for by the laboratory.")[0]
    cancel(cs, to_cancel)
    assert pks(section_worklist(clinpath)) == [kept.pk]
    assert pks(section_worklist(serology)) == [elsewhere.pk]
    assert pks(section_worklist(clinpath.pk)) == [kept.pk]  # an id will do
    # An order with results entered is still on the list; a finished one is not.
    OrderedTest.objects.filter(pk=kept.pk).update(status=OrderStatus.IN_PROGRESS)
    assert pks(section_worklist(clinpath)) == [kept.pk]
    OrderedTest.objects.filter(pk=kept.pk).update(status=OrderStatus.COMPLETE)
    assert pks(section_worklist(clinpath)) == []
    OrderedTest.objects.filter(pk=kept.pk).update(status=OrderStatus.REVIEWED)
    assert pks(section_worklist(clinpath)) == []


@pytest.mark.django_db
def test_the_orders_of_a_cancelled_accession_are_not_on_the_worklist(
    cs, received, chem, titre, clinpath, serology
):
    cancelled_accession, gone = received(40)
    _, staying = received(10)
    place(cs, gone, chem, titre)
    kept = place(cs, staying, chem)[0]
    cancel_accession(
        actor=cs, accession_id=cancelled_accession.pk, expected_revision=1, reason="Twice"
    )
    assert pks(section_worklist(clinpath)) == [kept.pk]
    assert pks(section_worklist(serology)) == []
    assert OrderedTest.objects.count() == 3  # kept as they were, only not on a list


@pytest.mark.django_db
def test_a_test_moved_to_another_section_moves_its_open_orders(
    cs, sup, received, chem, clinpath, serology
):
    _, one = received(5)
    (order,) = place(cs, one, chem)
    update_test(
        actor=sup,
        test_id=chem.pk,
        expected_revision=chem.revision,
        reason="Moved",
        section=serology,
    )
    assert pks(section_worklist(clinpath)) == []
    assert pks(section_worklist(serology)) == [order.pk]


@pytest.mark.django_db
def test_each_row_has_the_days_it_has_waited(cs, received, chem, clinpath):
    accession, one = received(75)
    (order,) = place(cs, one, chem, priority="stat")
    row = section_worklist(clinpath).get()
    assert row.pk == order.pk
    waited = (laboratory_today() - laboratory_date(accession.received_at)).days
    assert row.days_waiting == waited >= 2
    assert days_since_receipt(accession) == waited


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("zone", "received_at", "on_day", "days"),
    [
        # 23:30 on 9 March in New York (UTC-4 after the 8 March change), already 10 March in UTC.
        ("America/New_York", "2026-03-10T03:30:00+00:00", "2026-03-10", 1),
        ("America/New_York", "2026-03-10T04:00:00+00:00", "2026-03-10", 0),
        ("America/New_York", "2026-03-10T03:59:59+00:00", "2026-03-10", 1),
        ("America/New_York", "2026-03-10T03:59:59+00:00", "2026-03-09", 0),
        # 01:00 on 10 March in Auckland (UTC+13), still 9 March in UTC.
        ("Pacific/Auckland", "2026-03-09T12:00:00+00:00", "2026-03-10", 0),
        ("Pacific/Auckland", "2026-03-09T10:59:59+00:00", "2026-03-10", 1),
        ("UTC", "2026-03-09T23:59:59+00:00", "2026-03-10", 1),
    ],
)
def test_days_waiting_are_counted_in_the_laboratorys_zone_at_the_day_boundary(
    settings, cs, receive, rex, add, chem, clinpath, zone, received_at, on_day, days
):
    settings.TIME_ZONE = zone
    moment = datetime.datetime.fromisoformat(received_at)
    accession = receive(animals=[rex], received_at=moment, collected_on=datetime.date(2026, 3, 8))
    specimen = add(
        accession_id=accession.pk, subject=accession.subjects.get().pk, decision="accepted"
    )
    place(cs, specimen, chem)
    today = datetime.date.fromisoformat(on_day)
    assert section_worklist(clinpath, today).get().days_waiting == days
    assert days_since_receipt(accession, today) == days


@pytest.mark.django_db
def test_the_thread_zone_does_not_change_the_day_count(cs, received, chem, clinpath):
    accession, one = received(30)
    place(cs, one, chem)
    expected = section_worklist(clinpath).get().days_waiting
    with timezone.override("Pacific/Kiritimati"):  # UTC+14 on the thread
        assert section_worklist(clinpath).get().days_waiting == expected
        assert days_since_receipt(accession) == expected


@pytest.mark.django_db
def test_the_worklist_reads_a_fixed_number_of_queries_however_many_orders(
    cs, specimen, add, chem, clinpath
):
    def read():
        with CaptureQueriesContext(connection) as queries:
            rows = list(section_worklist(clinpath))
            for row in rows:  # what a worklist page shows of each order
                shows(
                    row.accession.number,
                    row.specimen.code,
                    row.specimen.specimen_type.name,
                    row.specimen.subject.animal.name,
                    row.specimen.subject.species.common_name,
                    row.test.section.name,
                    row.test_revision.number,
                    row.test_name,
                    row.ordered_by.username,
                    row.cancelled_by,
                    row.days_waiting,
                )
        return len(rows), len(queries)

    place(cs, specimen, chem)
    rows_few, few = read()
    for _ in range(8):
        place(cs, add(decision="accepted"), chem, priority="stat")
    rows_many, many = read()
    assert (rows_few, rows_many) == (1, 9)
    assert many == few <= 2


@pytest.mark.django_db
def test_the_counts_do_not_grow_the_query_count_either(cs, specimen, add, chem, titre):
    place(cs, specimen, chem, titre)
    with CaptureQueriesContext(connection) as few:
        worklist_sections()
    for _ in range(5):
        place(cs, add(decision="accepted"), chem, titre)
    with CaptureQueriesContext(connection) as many:
        worklist_sections()
    assert len(many) == len(few) <= 2


# --- Sections with their counts -------------------------------------------------------------------


@pytest.mark.django_db
def test_sections_are_counted_by_open_and_stat_orders(
    cs, received, add, chem, titre, clinpath, serology
):
    _, a = received(20)
    _, b = received(10)
    place(cs, a, chem, priority="stat")
    place(cs, b, chem)
    third = add(accession_id=a.accession_id, subject=a.subject_id, decision="accepted")
    place(cs, third, chem)
    place(cs, a, titre)
    cancelled = place(cs, b, titre, priority="stat")[0]
    cancel(cs, cancelled)
    by_code = {section.code: section for section in worklist_sections()}
    assert (by_code["CLINPATH"].open_count, by_code["CLINPATH"].stat_count) == (3, 1)
    assert (by_code["SEROLOGY"].open_count, by_code["SEROLOGY"].stat_count) == (1, 0)


@pytest.mark.django_db
def test_counts_leave_out_finished_orders_and_those_of_a_cancelled_accession(
    cs, received, chem, titre, clinpath, serology
):
    done_accession, done = received(20)
    gone_accession, gone = received(10)
    (finished,) = place(cs, done, chem)
    place(cs, gone, chem, titre, priority="stat")
    OrderedTest.objects.filter(pk=finished.pk).update(status=OrderStatus.COMPLETE)
    cancel_accession(actor=cs, accession_id=gone_accession.pk, expected_revision=1, reason="Twice")
    assert all(section.open_count == 0 for section in worklist_sections())
    # In progress counts as open.
    OrderedTest.objects.filter(pk=finished.pk).update(status=OrderStatus.IN_PROGRESS)
    by_code = {section.code: section for section in worklist_sections()}
    assert by_code["CLINPATH"].open_count == 1 and by_code["CLINPATH"].stat_count == 0


@pytest.mark.django_db
def test_a_retired_section_is_listed_only_while_it_has_open_orders(
    cs, specimen, chem, clinpath, serology
):
    assert [section.name for section in worklist_sections()] == [
        "Clinical pathology",
        "Serology",
    ]
    (order,) = place(cs, specimen, chem)
    Section.objects.filter(pk=serology.pk).update(is_active=False)
    Section.objects.filter(pk=clinpath.pk).update(is_active=False)
    listed = worklist_sections()
    assert [section.code for section in listed] == ["CLINPATH"]
    assert listed[0].open_count == 1
    cancel(cs, order)
    assert worklist_sections() == []


@pytest.mark.django_db
def test_sections_come_by_name(db):
    for code, name in (("B", "Bravo"), ("A", "Alpha"), ("C", "Charlie")):
        Section.objects.create(code=code, name=name)
    assert [section.name for section in worklist_sections()] == ["Alpha", "Bravo", "Charlie"]


# --- An accession's and a specimen's orders -------------------------------------------------------


@pytest.mark.django_db
def test_an_accessions_orders_are_all_of_them_by_specimen_and_then_as_placed(
    cs, specimen, add, chem, titre, receive, rex
):
    second = add(decision="accepted")
    elsewhere = receive(animals=[rex])
    other = add(accession_id=elsewhere.pk, subject=elsewhere.subjects.get().pk, decision="accepted")
    place(cs, other, chem)
    on_second = place(cs, second, chem)[0]
    on_first = place(cs, specimen, chem)[0]
    cancel(cs, on_first)
    again = place(cs, specimen, chem)[0]
    on_first_titre = place(cs, specimen, titre)[0]
    rows = accession_orders(specimen.accession_id)
    assert pks(rows) == pks([on_first, again, on_first_titre, on_second])
    assert pks(accession_orders(specimen.accession)) == pks(rows)  # a record will do
    assert [row.status for row in rows][0] == OrderStatus.CANCELLED  # cancelled ones too
    with CaptureQueriesContext(connection) as queries:
        for row in accession_orders(specimen.accession_id):
            shows(
                row.specimen.specimen_type.name,
                row.test.section.name,
                row.test_revision.number,
                row.ordered_by.username,
                row.accession.number,
            )
    assert len(queries) == 1


@pytest.mark.django_db
def test_a_specimens_orders_are_its_own_cancelled_ones_too_as_placed(
    cs, specimen, add, chem, titre
):
    other = add(decision="accepted")
    place(cs, other, chem)
    first = place(cs, specimen, chem)[0]
    cancel(cs, first)
    again = place(cs, specimen, chem)[0]
    extra = place(cs, specimen, titre)[0]
    assert pks(specimen_orders(specimen)) == pks([first, again, extra])
    assert pks(specimen_orders(specimen.pk)) == pks([first, again, extra])
    assert active_test_ids(specimen) == {chem.pk, titre.pk}
    cancel(cs, again)
    assert active_test_ids(specimen.pk) == {titre.pk}


# --- An order for entry ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_an_order_for_entry_has_the_components_its_frozen_revision_lists_in_print_order(
    cs, sup, specimen, chem
):
    (order,) = place(cs, specimen, chem)
    found = order_for_entry(order)
    assert found.order.pk == order.pk
    assert [line.code for line in found.components] == [
        "K",
        "NA",
    ]  # NA was added first, K printed first
    assert [line.order for line in found.components] == [1, 2]
    # The catalog changes: a new component printed first, another retired, a rename.
    add_component(
        actor=sup, test_id=chem.pk, code="CL", name="Chloride", kind=ResultKind.TEXT, order=0
    )
    na = chem.components.get(code="NA")
    update_component(
        actor=sup,
        component_id=na.pk,
        expected_revision=na.revision,
        reason="Retired",
        is_active=False,
    )
    update_test(
        actor=sup, test_id=chem.pk, expected_revision=chem.revision, reason="Rename", name="Renamed"
    )
    again = order_for_entry(order.pk)  # an id will do
    assert [line.code for line in again.components] == ["K", "NA"]
    assert again.order.test_name == "Chemistry panel"
    assert [line.component_id for line in again.components] == [
        line.component_id for line in found.components
    ]


@pytest.mark.django_db
def test_an_order_for_entry_reads_its_details_along_and_finds_nothing_for_no_order(
    cs, specimen, chem
):
    (order,) = place(cs, specimen, chem)
    with CaptureQueriesContext(connection) as queries:
        found = order_for_entry(order.pk)
        shows(
            found.order.specimen.specimen_type.name,
            found.order.specimen.subject.animal.name,
            found.order.test.section.name,
            found.order.ordered_by.username,
        )
    assert len(queries) <= 3  # the order, and the revision's components
    assert order_for_entry(987654) is None


# --- What an order form offers --------------------------------------------------------------------


@pytest.mark.django_db
def test_an_order_form_offers_the_catalogs_tests_and_the_others_that_need_a_reason(
    cs, sup, specimen, chem, titre, cbc, cow_pcr, make_test, clinpath, dog, serum
):
    empty = make_test("EMPTY", "Empty test", clinpath, [dog], [serum], components=())
    retired = make_test("OLD", "A retired test", clinpath, [dog], [serum])
    update_test(
        actor=sup,
        test_id=retired.pk,
        expected_revision=retired.revision,
        reason="Gone",
        is_active=False,
    )
    row = Specimen.objects.select_related("subject").get(pk=specimen.pk)
    inside, outside = offered_tests(row)
    assert [test.name for test in inside] == sorted([chem.name, titre.name])
    assert [test.name for test in outside] == sorted([cbc.name, cow_pcr.name])
    offered = {test.pk for test in inside} | {test.pk for test in outside}
    assert empty.pk not in offered and retired.pk not in offered
    assert not {test.pk for test in inside} & {test.pk for test in outside}
    with CaptureQueriesContext(connection) as queries:
        for test in [*inside, *outside]:
            shows(test.section.name, test.current_revision.number)
    assert len(queries) <= 2  # the two lists, nothing more per test


@pytest.mark.django_db
def test_a_test_of_a_retired_section_is_not_offered(specimen, chem, titre, clinpath):
    clinpath.is_active = False
    clinpath.save(update_fields=["is_active"])
    row = Specimen.objects.select_related("subject").get(pk=specimen.pk)
    inside, outside = offered_tests(row)
    offered = {test.pk for test in inside} | {test.pk for test in outside}
    assert chem.section_id == clinpath.pk and chem.pk not in offered
    assert titre.section_id != clinpath.pk and titre.pk in offered


@pytest.mark.django_db
def test_the_offer_follows_the_specimens_type(cs, add, edta, chem, cbc, titre):
    blood = add(specimen_type=edta.pk, decision="accepted")
    row = Specimen.objects.select_related("subject").get(pk=blood.pk)
    inside, outside = offered_tests(row)
    assert {test.code for test in inside} == {"CHEM", "CBC"}
    assert {test.code for test in outside} == {"TITRE"}


@pytest.mark.django_db
def test_days_since_receipt_counts_whole_laboratory_days(received):
    accession, _ = received(0)
    today = laboratory_date(accession.received_at)
    assert days_since_receipt(accession, today) == 0
    assert days_since_receipt(accession, today + datetime.timedelta(days=3)) == 3
    assert days_since_receipt(accession) == (laboratory_today() - today).days
