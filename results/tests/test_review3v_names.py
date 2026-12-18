"""Verification of ERM-04 at ca810ea (2026-12-10), with synthetic data: on the accession page,
every link and control the Results panel adds has a name nothing else on that page has, beside the
cases test_review3v_verify.py covers (AGENTS.md 5, docs/ui-standards.md section 3)."""

import pytest

from accessions.order_models import OrderedTest, OrderStatus
from accessions.tests.order_fixtures import cancel, place
from catalog.lab_tests import add_component, create_test, update_test
from catalog.models import ResultKind, Test
from catalog.tests.method_helpers import approve_for_orders
from results.tests.test_review3v_verify import accession_names, assert_unique

pytestmark = pytest.mark.django_db


@pytest.fixture
def admin(make_result_user):
    return make_result_user("review3v2-admin", "admin")


def rename_and_reuse(sup, panel, clinpath, dog, serum):
    """Rename the ordered test and give its old name to a new one (as test_review3v_verify)."""
    update_test(
        actor=sup,
        test_id=panel.pk,
        expected_revision=Test.objects.get(pk=panel.pk).revision,
        reason="Synthetic rename.",
        name="Biochemistry profile",
    )
    twin = create_test(
        actor=sup,
        code="BIOPANEL2",
        name="Biochemistry panel",
        section=clinpath,
        species=[dog],
        specimen_types=[serum],
    )
    add_component(
        actor=sup, test_id=twin.pk, code="NOTE2", name="Note line", kind=ResultKind.TEXT, order=1
    )
    return approve_for_orders(sup, twin)


def test_a_cancelled_order_beside_a_live_one_of_the_same_test(
    client, admin, tech, cs, specimen, order, panel
):
    cancel(cs, order, reason="Synthetic: ordered on the wrong request.")
    (live,) = place(tech, specimen, panel)
    statuses = sorted(
        OrderedTest.objects.filter(specimen=specimen).values_list("status", flat=True)
    )
    assert statuses == [OrderStatus.CANCELLED, OrderStatus.ORDERED]
    names = accession_names(client, admin, order.accession_id)
    assert_unique(names)
    results = [href for _, _, href in names.controls() if href.startswith("/results/orders/")]
    assert f"/results/orders/{live.pk}/" in results
    assert f"/results/orders/{order.pk}/" not in results  # the cancelled order is not listed


def test_the_same_frozen_name_on_two_specimens(
    client, admin, tech, sup, add, specimen, order, panel, clinpath, dog, serum
):
    twin = rename_and_reuse(sup, panel, clinpath, dog, serum)
    second = add(decision="accepted")
    place(tech, second, twin)
    place(tech, specimen, twin)  # and on the first specimen too: three orders, one name
    orders = OrderedTest.objects.filter(accession_id=order.accession_id)
    assert {o.test_name for o in orders} == {"Biochemistry panel"} and orders.count() == 3
    names = accession_names(client, admin, order.accession_id)
    assert_unique(names)
    enters = [n for _, n, h in names.controls() if h.endswith("/enter/")]
    assert len(enters) == 3 and len(set(enters)) == 3
