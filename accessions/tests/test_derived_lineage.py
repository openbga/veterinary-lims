"""Print order, related records and the lineage staff see on specimen and accession pages."""

import pytest
from django.urls import reverse
from django.utils.html import strip_tags

from accessions.days import laboratory_today
from accessions.derived import add_derived_specimen, correct_derived_specimen
from accessions.order_selectors import accession_orders
from accessions.specimen_models import DerivedKind
from accessions.specimen_selectors import deviation_statements, specimens_with_lineage

from .order_fixtures import place

pytest_plugins = ["accessions.tests.order_fixtures"]


@pytest.fixture
def derive(cs, serum):
    def make(parent, kind=DerivedKind.ALIQUOT):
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


def test_report_lineage_reads_one_accession_in_numeric_tree_order(
    accession, add, derive, receive, rex, django_assert_num_queries
):
    first = add(decision="accepted")
    second = add(decision="accepted")
    other = receive(animals=[rex])
    add(accession_id=other.pk, subject=other.subjects.get(), decision="accepted")
    with django_assert_num_queries(1):
        assert [r.specimen for r in specimens_with_lineage(accession)] == [first, second]

    # Interleave two branches. A text sort would put sibling 10 before sibling 2.
    child = derive(first)
    next_branch = derive(second)
    grandchild = derive(child)
    siblings = [derive(first) for _ in range(9)]
    great_grandchild = derive(grandchild)
    with django_assert_num_queries(1):
        rows = specimens_with_lineage(accession.pk)
        assert [r.specimen for r in rows] == [
            first,
            child,
            grandchild,
            great_grandchild,
            *siblings,
            second,
            next_branch,
        ]
        assert rows[0].children == (child, *siblings)
        assert rows[1].ancestors == (first,)
        assert rows[2].children == (great_grandchild,)
        assert rows[3].ancestors == (first, child, grandchild)
        assert rows[3].parent == grandchild and rows[3].received == first
        assert rows[3].children == ()
        for row in rows:
            assert row.specimen.parent is row.parent
            for one in (row.specimen, *row.ancestors, *row.children):
                assert one.specimen_type.name and one.subject.animal.number
                assert one.subject.species.common_name and one.accession.number


def test_pages_name_sources_direct_children_and_the_receipt_decision(
    client, cs, accession, add, derive, serum, edta, django_assert_max_num_queries
):
    # Ruled (Q2): the demonstration mark starts at receipt and follows this branch.
    root = add(
        is_demonstration=True,
        decision="deviation",
        deviation="Small sample.",
        report_statement="Volume may affect repeat measurements.",
    )
    child = derive(root, DerivedKind.BLOCK)
    leaf = derive(child, DerivedKind.SLIDE)
    assert child.is_demonstration and leaf.is_demonstration
    corrected = correct_derived_specimen(
        actor=cs,
        specimen_id=leaf.pk,
        expected_revision=leaf.revision,
        parent_revision=child.revision,
        specimen_type=edta,
        type_shown=edta.name,
        made_on=leaf.made_on,
        kind=DerivedKind.EXTRACT,
        reason="Checked the preparation record.",
    )
    client.force_login(cs)
    url = reverse("accessions:specimen-detail", args=[leaf.pk])
    accession_url = reverse("accessions:detail", args=[accession.pk])
    root_url = reverse("accessions:specimen-detail", args=[root.pk])
    child_url = reverse("accessions:specimen-detail", args=[child.pk])
    detail = client.get(url)
    assert detail.status_code == 200
    page = detail.content.decode()
    assert detail.context["lineage"].ancestors == (root, child)
    received = detail.context["lineage"].received
    assert dict(deviation_statements(accession))[received.code] == root.report_statement
    assert f'href="{root_url}"' in page and f'href="{child_url}"' in page
    assert child.display_code in strip_tags(page) and "Accepted with a deviation" in page
    assert "Receipt decision of source" in page
    assert 'id="arrival-heading"' not in page and 'id="decision-heading"' not in page
    assert "Derived specimen corrected" in page and "Checked the preparation record." in page
    changes = detail.context["history"][-1]["changes"]
    assert ("Kind", DerivedKind.SLIDE.label, DerivedKind.EXTRACT.label) in changes
    assert ("Specimen type", serum.name, edta.name) in changes
    assert corrected.specimen_type.name in page
    assert client.get(root_url).context["lineage"].children == (child,)
    assert client.get(child_url).context["lineage"].children == (leaf,)
    assert f'href="{url}"' in client.get(child_url).content.decode()
    accession_page = client.get(accession_url)
    assert (
        f"{DerivedKind.EXTRACT.label} from {child.display_code}" in accession_page.content.decode()
    )
    assert [r.specimen for r in accession_page.context["specimens"]] == [root, child, leaf]

    with django_assert_max_num_queries(48) as detail_few:
        client.get(url)
    with django_assert_max_num_queries(48) as accession_few:
        client.get(accession_url)
    leaf = corrected
    for _ in range(4):
        leaf = derive(leaf)
    with django_assert_max_num_queries(len(detail_few.captured_queries)):
        client.get(reverse("accessions:specimen-detail", args=[leaf.pk]))
    with django_assert_max_num_queries(len(accession_few.captured_queries)):
        client.get(accession_url)


@pytest.mark.parametrize("route", ["specimen-decide", "specimen-correct"])
def test_derived_records_are_outside_receipt_form_routes(client, cs, specimen, derive, route):
    child = derive(specimen)
    client.force_login(cs)
    url = reverse(f"accessions:{route}", args=[child.pk])
    assert client.get(url).status_code == client.post(url, {}).status_code == 404


def test_readers_can_trace_lineage_without_mutation_controls(client, make_user, specimen, derive):
    child = derive(specimen)
    client.force_login(make_user("reader", "billing"))
    page = client.get(reverse("accessions:specimen-detail", args=[child.pk])).content.decode()
    assert f'href="{reverse("accessions:specimen-detail", args=[specimen.pk])}"' in page
    for route in ("derived-add", "derived-correct", "specimen-decide", "specimen-correct"):
        assert f'href="{reverse(f"accessions:{route}", args=[child.pk])}"' not in page


def test_accession_orders_group_received_and_derived_with_the_same_sequence(
    cs, specimen, derive, chem, titre
):
    child = derive(specimen)
    assert child.sequence == specimen.sequence
    placed_first = place(cs, specimen, chem)[0]
    on_child = place(cs, child, chem)[0]
    placed_last = place(cs, specimen, titre)[0]
    assert list(accession_orders(specimen.accession_id)) == [placed_first, placed_last, on_child]
