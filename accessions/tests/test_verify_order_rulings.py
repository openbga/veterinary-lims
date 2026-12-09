"""Independent checks of the ruled worklist, retired-section and service behavior."""

from types import MappingProxyType

import pytest
from django.core.exceptions import ValidationError

from accessions.order_models import OrderedTest
from accessions.order_selectors import section_worklist
from accessions.orders import order_tests
from accessions.tests.order_fixtures import place, shown
from accessions.tests.test_order_concurrency import race
from accessions.tests.test_order_views import (
    offered_boxes,
    order_url,
    other_options,
    worklist_orders,
)
from catalog.lab_tests import update_test
from catalog.services import update_section
from core.models import AuditEvent

pytest_plugins = ["accessions.tests.order_fixtures"]
pytestmark = pytest.mark.django_db


def test_worklist_sorts_identical_frozen_names_by_code_across_pages(
    client, cs, sup, specimen, add, make_test, clinpath, dog, serum
):
    name = "Synthetic review panel"
    first_test = make_test("Z-PANEL", name, clinpath, [dog], [serum])
    (old_order,) = place(cs, specimen, first_test)
    update_test(
        actor=sup,
        test_id=first_test.pk,
        expected_revision=first_test.revision,
        name="Alternate panel",
        reason="The laboratory changed the catalog label.",
    )
    second_test = make_test("A-PANEL", name, clinpath, [dog], [serum])
    specimens = [specimen, *(add(decision="accepted") for _ in range(24))]
    later_ids = [place(cs, sample, second_test)[0].pk for sample in specimens]

    client.force_login(cs)
    for sort, expected in (
        ("test", [*later_ids, old_order.pk]),
        ("-test", [old_order.pk, *later_ids]),
    ):
        rows = [
            row
            for page in (1, 2)
            for row in worklist_orders(client, clinpath, sort=sort, page=page, per_page=25)
        ]
        assert all(row.test_name == name for row in rows)
        assert [row.pk for row in rows] == expected

    for search in ("z-panel", "alternate"):
        assert [row.pk for row in worklist_orders(client, clinpath, q=search)] == [old_order.pk]
    assert {row.pk for row in worklist_orders(client, clinpath, q="REVIEW PANEL", per_page=50)} == {
        old_order.pk,
        *later_ids,
    }


def test_order_on_retired_section_refuses_whole_batch_and_retains_work(
    client, cs, sup, specimen, add, chem, cbc, titre, cow_pcr, serology
):
    (existing,) = place(cs, specimen, titre)
    fresh = add(decision="accepted")
    client.force_login(cs)
    page = client.get(order_url(fresh)).content.decode()
    assert offered_boxes(page) == {chem.pk, titre.pk}
    assert other_options(page) == {cbc.pk, cow_pcr.pk}
    update_section(
        actor=sup,
        section_id=serology.pk,
        expected_revision=serology.revision,
        is_active=False,
        reason="Retire the bench while its outstanding work is completed.",
    )

    page = client.get(order_url(fresh)).content.decode()
    assert offered_boxes(page) == {chem.pk}
    assert other_options(page) == {cbc.pk}
    with pytest.raises(ValidationError) as refused:
        place(cs, fresh, chem, titre, cow_pcr, outside_reason="Additional specimen check.")
    reasons = refused.value.message_dict["tests"]
    for test in (titre, cow_pcr):
        assert any(
            test.name in reason and "move the test to an active section" in reason.lower()
            for reason in reasons
        )
    assert list(OrderedTest.objects.values_list("pk", flat=True)) == [existing.pk]
    assert AuditEvent.objects.filter(action="orderedtest.ordered").count() == 1
    assert [row.pk for row in worklist_orders(client, serology)] == [existing.pk]


@pytest.mark.parametrize("kind", ["none", "scalar", "boolean", "mapping", "mixed"])
def test_order_service_returns_a_tests_field_error_for_invalid_collections(
    cs, specimen, chem, kind
):
    revisions = shown(chem)
    selection = {
        "none": None,
        "scalar": chem.pk,
        "boolean": True,
        "mapping": MappingProxyType(revisions),
        "mixed": [chem, False],
    }[kind]
    try:
        order_tests(
            actor=cs,
            specimen_id=specimen.pk,
            expected_revision=specimen.revision,
            tests=selection,
            revisions_shown=revisions,
        )
    except ValidationError as refused:
        assert set(refused.message_dict) == {"tests"}
    else:
        orders = OrderedTest.objects.count()
        audits = AuditEvent.objects.filter(action="orderedtest.ordered").count()
        pytest.fail(f"Invalid selection accepted: {orders} order(s), {audits} placement event(s)")
    assert not OrderedTest.objects.exists()
    assert not AuditEvent.objects.filter(action="orderedtest.ordered").exists()


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("first", ["order", "retire"])
def test_section_retirement_and_new_order_respect_commit_order(
    cs, sup, specimen, chem, clinpath, first
):
    def order():
        return place(cs, specimen, chem)

    def retire():
        return update_section(
            actor=sup,
            section_id=clinpath.pk,
            expected_revision=clinpath.revision,
            is_active=False,
            reason="Close the synthetic section.",
        )

    if first == "order":
        orders, section = race(order, retire)
        assert not section.is_active
        assert [row.pk for row in section_worklist(section)] == [orders[0].pk]
        assert AuditEvent.objects.filter(action="orderedtest.ordered").count() == 1
    else:
        section, error = race(retire, order)
        assert not section.is_active
        assert isinstance(error, ValidationError)
        assert "active section first" in str(error.message_dict["tests"])
        assert not OrderedTest.objects.exists()
        assert not AuditEvent.objects.filter(action="orderedtest.ordered").exists()
