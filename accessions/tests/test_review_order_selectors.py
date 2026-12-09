"""Independent checks of the ordered-test read APIs and the pages that use them."""

import datetime
from concurrent.futures import ThreadPoolExecutor

import pytest
from django.db import connection, connections
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from accessions.days import laboratory_date
from accessions.order_forms import TestChoices as CatalogChoices
from accessions.order_models import OrderedTest, OrderStatus
from accessions.order_selectors import (
    accession_orders,
    active_test_ids,
    days_since_receipt,
    offered_tests,
    open_orders,
    order_for_entry,
    section_worklist,
    specimen_orders,
    worklist_sections,
)
from accessions.services import cancel_accession
from accessions.specimen_models import Specimen
from accessions.specimens import correct_specimen
from catalog.lab_tests import update_component, update_test
from core.models import AuditEvent

from .order_fixtures import cancel, place
from .test_order_views import hidden, order_data, order_url

pytest_plugins = ["accessions.tests.order_fixtures"]


def order_rows(response):
    assert response.status_code == 200
    return list(response.context["page_obj"])


def claim_from(response):
    assert response.status_code == 200
    html = response.content.decode()
    return {name: hidden(html, name) for name in ("shown", "expected_revision")}


def change_during_render(monkeypatch, test, change):
    """Commit a correction from another connection after a displayed test has been read."""
    original = CatalogChoices.label_from_instance
    done = []

    def commit():
        try:
            with connection.cursor() as cursor:
                cursor.execute("SET statement_timeout = '5s'")
            return change()
        finally:
            connections.close_all()

    def label(field, instance):
        text = original(field, instance)
        if instance.pk == test.pk and not done:
            with ThreadPoolExecutor(max_workers=1) as worker:
                done.append(worker.submit(commit).result())
        return text

    monkeypatch.setattr(CatalogChoices, "label_from_instance", label)
    return done


@pytest.mark.django_db(transaction=True)
def test_a_catalog_change_during_render_cannot_pair_an_old_label_with_a_new_claim(
    client, cs, specimen, chem, sup, monkeypatch
):
    client.force_login(cs)
    new_name = "Electrolytes only"
    sodium = chem.components.get(code="NA")

    def revise_catalog():
        update_component(
            actor=sup,
            component_id=sodium.pk,
            expected_revision=sodium.revision,
            reason="Sodium has moved to a separate test.",
            is_active=False,
        )
        return update_test(
            actor=sup,
            test_id=chem.pk,
            expected_revision=chem.revision,
            reason="Clarify what the test measures.",
            name=new_name,
        )

    done = change_during_render(
        monkeypatch,
        chem,
        revise_catalog,
    )
    response = client.get(order_url(specimen))
    assert done[0].name == new_name
    assert f"{chem.name} ({chem.code})" in response.content.decode()
    assert new_name not in response.content.decode()

    saved = client.post(order_url(specimen), order_data(claim_from(response), tests=[chem]))

    rows = [
        (row.test_name, [line.code for line in order_for_entry(row).components])
        for row in OrderedTest.objects.select_related("test_revision")
    ]
    assert rows == [], f"POST returned {saved.status_code} and ordered the unseen revision."
    assert not AuditEvent.objects.filter(action="orderedtest.ordered").exists()


@pytest.mark.django_db(transaction=True)
def test_a_specimen_correction_during_render_cannot_pass_as_the_drawn_specimen(
    client, cs, specimen, chem, edta, sup, monkeypatch
):
    client.force_login(cs)
    done = change_during_render(
        monkeypatch,
        chem,
        lambda: correct_specimen(
            actor=sup,
            specimen_id=specimen.pk,
            expected_revision=specimen.revision,
            reason="Correct the tube recorded at receiving.",
            specimen_type=edta.pk,
            type_shown=edta.name,
        ),
    )
    response = client.get(order_url(specimen))
    assert done[0].specimen_type_id == edta.pk
    assert f", {specimen.specimen_type.name}, of " in response.content.decode()
    assert f", {edta.name}, of " not in response.content.decode()

    saved = client.post(order_url(specimen), order_data(claim_from(response), tests=[chem]))

    types = list(OrderedTest.objects.values_list("specimen__specimen_type__name", flat=True))
    assert types == [], (
        f"POST returned {saved.status_code} and ordered on the unseen specimen type."
    )
    assert not AuditEvent.objects.filter(action="orderedtest.ordered").exists()


@pytest.mark.django_db
def test_completed_form_that_grows_stale_refuses_group_and_keeps_other_test(
    client, cs, specimen, chem, cbc, sup
):
    client.force_login(cs)
    url = order_url(specimen)
    original = claim_from(client.get(url))
    potassium = chem.components.get(code="K")
    update_component(
        actor=sup,
        component_id=potassium.pk,
        expected_revision=potassium.revision,
        reason="Change the print order.",
        order=3,
    )
    reason = "Confirm a separate laboratory finding."
    posted = order_data(original, tests=[chem], other=[cbc], priority="stat", reason=reason)

    stale = client.post(url, posted)

    refreshed = claim_from(stale)
    form = stale.context["form"]
    assert chem.name in str(form.errors)
    assert not OrderedTest.objects.exists()
    assert not AuditEvent.objects.filter(action="orderedtest.ordered").exists()
    for field in ("tests", "other_tests", "outside_reason", "priority"):
        assert form[field].value() == posted[field]
    assert refreshed["shown"] != original["shown"]
    assert client.post(url, {**posted, **refreshed}).status_code == 302
    assert set(OrderedTest.objects.values_list("test_id", "outside_rule", "outside_reason")) == {
        (chem.pk, False, ""),
        (cbc.pk, True, reason),
    }


@pytest.mark.django_db
def test_worklist_search_matches_the_test_name_it_shows(client, cs, specimen, chem, sup):
    (order,) = place(cs, specimen, chem)
    update_test(
        actor=sup,
        test_id=chem.pk,
        expected_revision=chem.revision,
        reason="Update the catalog display name.",
        name="Electrolytes only",
    )
    client.force_login(cs)
    url = reverse("accessions:worklist", args=[chem.section_id])
    listing = client.get(url)
    assert [row.pk for row in order_rows(listing)] == [order.pk]
    assert chem.name in listing.content.decode()

    matching = order_rows(client.get(url, {"q": chem.name.lower()}))

    assert [row.pk for row in matching] == [order.pk]


@pytest.mark.django_db
def test_worklist_sort_by_test_orders_the_frozen_names_it_displays(
    client, cs, specimen, chem, make_test, clinpath, dog, serum, sup
):
    stool = make_test("STOOL", "Stool screen", clinpath, [dog], [serum])
    (chem_order,) = place(cs, specimen, chem)
    (stool_order,) = place(cs, specimen, stool)
    update_test(
        actor=sup,
        test_id=chem.pk,
        expected_revision=chem.revision,
        reason="Update the catalog display name.",
        name="Zinc assay",
    )
    client.force_login(cs)
    url = reverse("accessions:worklist", args=[clinpath.pk])

    rows = order_rows(client.get(url, {"sort": "test"}))

    assert [(row.pk, row.test_name) for row in rows] == [
        (chem_order.pk, chem.name),
        (stool_order.pk, stool.name),
    ]


@pytest.mark.django_db
def test_stat_remains_first_for_every_receipt_date_allowed_by_the_service(
    cs, receive, rex2, add, chem, clinpath
):
    moment = datetime.datetime(1900, 5, 1, 12, tzinfo=datetime.UTC)
    old = receive(animals=[rex2], received_at=moment, collected_on=laboratory_date(moment))
    old_specimen = add(accession_id=old.pk, subject=old.subjects.get().pk, decision="accepted")
    recent = receive(animals=[rex2])
    recent_specimen = add(
        accession_id=recent.pk, subject=recent.subjects.get().pk, decision="accepted"
    )
    (routine,) = place(cs, old_specimen, chem)
    (stat,) = place(cs, recent_specimen, chem, priority="stat")

    assert [row.pk for row in section_worklist(clinpath)] == [stat.pk, routine.pk]


@pytest.mark.django_db
def test_reorder_after_section_move_keeps_both_frozen_revisions_and_routes_open_work(
    cs, sup, specimen, chem, clinpath, serology
):
    (older,) = place(cs, specimen, chem)
    cancel(sup, older)
    potassium = chem.components.get(code="K")
    update_component(
        actor=sup,
        component_id=potassium.pk,
        expected_revision=potassium.revision,
        reason="Change the print order.",
        name="Potassium",
        order=3,
    )
    update_test(
        actor=sup,
        test_id=chem.pk,
        expected_revision=chem.revision,
        reason="Transfer the workbench.",
        section=serology,
        name="New chemistry panel",
    )
    (newer,) = place(cs, specimen, chem, priority="stat")

    before = order_for_entry(older.pk)
    after = order_for_entry(newer)
    assert [row.pk for row in section_worklist(serology.pk)] == [newer.pk]
    assert not section_worklist(clinpath).exists()
    assert [row.pk for row in open_orders()] == [newer.pk]
    assert [(row.code, row.open_count, row.stat_count) for row in worklist_sections()] == [
        (clinpath.code, 0, 0),
        (serology.code, 1, 1),
    ]
    assert [row.pk for row in accession_orders(specimen.accession_id)] == [older.pk, newer.pk]
    assert [row.pk for row in specimen_orders(specimen)] == [older.pk, newer.pk]
    assert active_test_ids(specimen.pk) == {chem.pk}
    assert before.order.status == OrderStatus.CANCELLED
    assert before.order.test_name == chem.name
    assert before.order.test_revision.content["test"]["section"]["id"] == clinpath.pk
    assert [line.code for line in before.components] == ["K", "NA"]
    assert [line.name for line in before.components] == ["K", "Na"]
    assert after.order.test_name == "New chemistry panel"
    assert after.order.test_revision_id != before.order.test_revision_id
    assert [line.code for line in after.components] == ["NA", "K"]
    assert [line.name for line in after.components] == ["Na", "Potassium"]


@pytest.mark.django_db
def test_selector_reads_stay_bounded_when_multiple_orders_include_retained_history(
    cs, sup, specimen, add, chem, titre, cbc, cow_pcr, clinpath, serology
):
    (first,) = place(cs, specimen, chem)

    def read():
        with CaptureQueriesContext(connection) as queries:
            rows = [
                (
                    row.pk,
                    row.accession.number,
                    row.specimen.specimen_type.name,
                    row.specimen.subject.animal.number,
                    row.specimen.subject.species.common_name,
                    row.test_name,
                    row.test.section.name,
                    row.test_revision.number,
                    row.ordered_by.username,
                    row.cancelled_by and row.cancelled_by.username,
                )
                for row in accession_orders(specimen.accession_id)
            ]
        return rows, len(queries)

    one, before = read()
    cancel(sup, first)
    place(cs, specimen, chem, titre)
    for _ in range(3):
        place(cs, add(decision="accepted"), chem, titre)
    many, after = read()

    assert len(one) == 1
    assert len(many) == 9
    assert before == after == 1
    assert many[0][-1] == sup.username
    assert len(list(section_worklist(clinpath))) == 4
    loaded_specimen = Specimen.objects.select_related("subject").get(pk=specimen.pk)
    with CaptureQueriesContext(connection) as offer_queries:
        inside, outside = offered_tests(loaded_specimen)
        assert {test.current_revision_id: test.section.name for test in inside} == {
            chem.current_revision_id: clinpath.name,
            titre.current_revision_id: serology.name,
        }
        assert {test.current_revision_id: test.section_id for test in outside} == {
            cbc.current_revision_id: cbc.section_id,
            cow_pcr.current_revision_id: cow_pcr.section_id,
        }
    assert len(offer_queries) == 2


@pytest.mark.django_db
def test_worklist_paginates_priority_order_with_a_fixed_query_count(
    client, cs, specimen, add, chem, clinpath
):
    (routine,) = place(cs, specimen, chem)
    client.force_login(cs)
    url = reverse("accessions:worklist", args=[clinpath.pk])
    assert len(order_rows(client.get(url))) == 1

    def page(**filters):
        with CaptureQueriesContext(connection) as queries:
            rows = order_rows(client.get(url, filters))
        return [row.pk for row in rows], len(queries)

    few, before = page()
    stat_orders = []
    for _ in range(25):
        (stat,) = place(cs, add(decision="accepted"), chem, priority="stat")
        stat_orders.append(stat.pk)

    first_page, many = page()
    second_page, last = page(page=2)

    assert few == second_page == [routine.pk]
    assert first_page == stat_orders
    assert before == many == last


@pytest.mark.django_db
def test_open_work_and_detail_agree_across_lab_midnight_despite_a_different_thread_zone(
    cs, receive, rex2, add, chem, clinpath, settings, monkeypatch
):
    settings.TIME_ZONE = "Asia/Kathmandu"
    boundary = datetime.datetime(2026, 9, 1, 18, 15, tzinfo=datetime.UTC)
    receipts = [boundary - datetime.timedelta(microseconds=1), boundary]
    pairs = []
    for moment in receipts:
        accession = receive(
            animals=[rex2], received_at=moment, collected_on=laboratory_date(moment)
        )
        sample = add(
            accession_id=accession.pk, subject=accession.subjects.get().pk, decision="accepted"
        )
        (order,) = place(cs, sample, chem)
        pairs.append((accession, order))
    monkeypatch.setattr(timezone, "now", lambda: boundary)

    with timezone.override("Pacific/Honolulu"):
        assert [(row.pk, row.days_waiting) for row in section_worklist(clinpath)] == [
            (pairs[0][1].pk, 1),
            (pairs[1][1].pk, 0),
        ]
        assert [days_since_receipt(accession) for accession, _ in pairs] == [1, 0]

    accession, order = pairs[0]
    cancel_accession(
        actor=cs,
        accession_id=accession.pk,
        expected_revision=accession.revision,
        reason="Submission entered in duplicate.",
    )
    assert [row.pk for row in open_orders()] == [pairs[1][1].pk]
    assert order_for_entry(order).order.status == OrderStatus.ORDERED
