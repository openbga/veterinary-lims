"""Independent check (2026-12-10) of ruling D-02 ("the accession's Orders panel ... uses numeric
print order for specimen identifiers (children after their parent), the same order
specimens_with_lineage gives. One ordering function"): the panel's order rows and its "Order tests
on" links. Synthetic data only."""

import re

import pytest
from django.urls import reverse

from accessions.days import laboratory_today
from accessions.derived import add_derived_specimen
from accessions.specimen_models import DerivedKind, Specimen
from accessions.specimen_selectors import specimens_with_lineage

from .order_fixtures import place

pytest_plugins = ["accessions.tests.order_fixtures"]
pytestmark = pytest.mark.django_db


@pytest.fixture
def derive(cs, serum):
    def make(parent, kind=DerivedKind.ALIQUOT):
        parent = Specimen.objects.get(pk=parent.pk)
        return add_derived_specimen(
            actor=cs,
            parent_id=parent.pk,
            expected_revision=parent.revision,
            kind=kind,
            made_on=laboratory_today(),
            specimen_type=serum,
            type_shown=serum.name,
        )

    return make


def order_links(page):
    """The specimens of the Orders panel's "Order tests on" links, in the order drawn."""
    group = page.split('aria-label="Order tests on a specimen"', 1)[1].split("</div>", 1)[0]
    return [int(pk) for pk in re.findall(r'href="/accessions/specimens/(\d+)/orders/new/"', group)]


def test_the_orders_panels_order_tests_links_follow_print_order(
    client, cs, tech, accession, add, derive, chem
):
    first = add(decision="accepted")
    second = add(decision="accepted")
    second_child = derive(second)
    first_child = derive(first)
    nested = derive(first_child, DerivedKind.SLIDE)
    expected = [row.specimen.pk for row in specimens_with_lineage(accession)]
    assert expected == [first.pk, first_child.pk, nested.pk, second.pk, second_child.pk]
    for specimen in (second_child, first):
        place(tech, specimen, chem)
    client.force_login(cs)
    page = client.get(reverse("accessions:detail", args=[accession.pk])).content.decode()
    # The order rows follow print order (D-02, met).
    rows = page.split('aria-labelledby="orders-heading"', 1)[1].split("</table>", 1)[0]
    assert rows.index(first.code) < rows.index(second_child.code)
    # The links in the same panel: each received specimen, then its branch.
    assert order_links(page) == expected, [
        Specimen.objects.get(pk=pk).code for pk in order_links(page)
    ]
