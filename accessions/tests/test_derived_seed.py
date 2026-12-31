"""The demonstration keeps each derived specimen independently and labels its identifier."""

import io

import pytest
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db.models import BigIntegerField
from django.db.models.functions import Cast
from django.urls import reverse
from django.utils.html import strip_tags

from accessions import derived_seed
from accessions.days import laboratory_date, laboratory_today
from accessions.order_models import OrderedTest
from accessions.specimen_models import DerivedKind, Specimen
from core.models import AuditEvent

from .conftest import PASSWORD


@pytest.fixture
def seed(db, monkeypatch):
    monkeypatch.setenv("DEMO_PASSWORD", PASSWORD)
    monkeypatch.delenv("DEMO_ADMIN_PASSWORD", raising=False)
    # The susceptibility example adds an isolate of its own (results.susceptibility_seed).
    monkeypatch.setattr(
        "results.susceptibility_seed.seed_susceptibility", lambda ctx, **actors: None
    )

    def run():
        output = io.StringIO()
        call_command("seed_demo", stdout=output, verbosity=1)
        return output.getvalue()

    return run


def test_seed_records_siblings_and_nested_specimen_once_and_marks_them_where_shown(seed, client):
    output = seed()
    assert "example derived specimen" not in output
    assert "example order on a derived specimen" not in output
    derived = Specimen.objects.filter(parent__isnull=False).select_related("accession", "parent")
    first, second, nested = derived.order_by("pk")
    root = first.parent
    assert [row.code for row in (first, second, nested)] == [
        f"{root.code}.1",
        f"{root.code}.2",
        f"{root.code}.1.1",
    ]
    assert second.parent_id == root.pk and nested.parent_id == first.pk
    for row in (first, second, nested):
        assert row.is_demonstration and row.kind == DerivedKind.ALIQUOT
        assert row.made_on == laboratory_date(row.accession.received_at) <= laboratory_today()
        assert row.subject_id == root.subject_id and row.specimen_type_id == root.specimen_type_id
        assert row.decision is None and row.decided_by_id is None
    # Ruled (D-01): a creation event's specimen ID breaks ties if two times are identical.
    events = AuditEvent.objects.filter(action="specimen.derived").order_by(
        "occurred_at", Cast("object_id", BigIntegerField())
    )
    assert [event.after["parent"] for event in events] == [root.code, root.code, first.code]
    assert all(event.after["is_demonstration"] for event in events)
    (order,) = OrderedTest.objects.filter(specimen__in=derived).select_related("test")
    assert order.test.code == "BVDV-PCR" and order.specimen_id == nested.pk
    assert order.status == "ordered" and not order.outside_rule

    client.force_login(nested.created_by)
    for view, pk in (
        ("detail", root.accession_id),
        ("specimen-detail", first.pk),
        ("specimen-detail", nested.pk),
        ("order-detail", order.pk),
        ("worklist", order.test.section_id),
    ):
        response = client.get(reverse(f"accessions:{view}", args=[pk]))
        assert response.status_code == 200
        assert f"{nested.code} (demonstration)" in strip_tags(response.content.decode()), view

    client.force_login(root.created_by)
    for view, row in (
        ("specimen-detail", root),
        ("specimen-correct", root),
        ("specimen-decide", Specimen.objects.get(decision="pending")),
    ):
        page = client.get(reverse(f"accessions:{view}", args=[row.pk]))
        assert page.status_code == 200
        shown = strip_tags(page.content.decode())
        assert row.display_code in shown
        assert f">{row.code}<" not in page.content.decode().replace(
            f'<span class="vr-id-text">{row.code}</span> (demonstration)', row.display_code
        )

    snapshot = list(derived.order_by("pk").values())
    counts = (AuditEvent.objects.count(), OrderedTest.objects.count())
    seed()
    assert list(derived.order_by("pk").values()) == snapshot
    assert (AuditEvent.objects.count(), OrderedTest.objects.count()) == counts


def test_a_refused_preparation_discards_its_own_work_and_reports_its_dependants(seed, monkeypatch):
    add = derived_seed.add_derived_specimen
    attempts = []

    def refuse_first(**values):
        child = add(**values)
        attempts.append(child.pk)
        if len(attempts) == 1:
            raise ValidationError("Synthetic laboratory refusal of this preparation.")
        return child

    monkeypatch.setattr(derived_seed, "add_derived_specimen", refuse_first)
    output = seed()
    assert "Left out 2 example derived specimens" in output
    assert "Left out 1 example order on a derived specimen" in output
    (sibling,) = Specimen.objects.filter(parent__isnull=False)
    assert sibling.pk == attempts[1]
    assert sibling.code == f"{sibling.parent.code}.1"
    assert not OrderedTest.objects.filter(specimen__parent__isnull=False).exists()
    assert list(
        AuditEvent.objects.filter(action="specimen.derived").values_list("object_id", flat=True)
    ) == [str(sibling.pk)]


def test_combined_seed_keeps_the_later_items_on_received_specimens_and_the_portion_open(seed):
    """The derived seed runs inside the accessions seed, before the later items' seeds. The
    referral laboratory's number goes on the survey's received serum, never on an aliquot that
    also holds place 1; the portion's BVDV-PCR is open work of its section with no results; and the
    results seed moves on only its own examples."""
    from accessions.order_selectors import section_worklist
    from accounts.models import User
    from external_ids.models import ExternalIdentifier
    from results.models import Result
    from turnaround.selectors import scheduled_orders

    seed()
    (portion_order,) = OrderedTest.objects.filter(specimen__parent__isnull=False)
    survey = portion_order.accession
    # The serum and both aliquots of its first branch hold place 1: the place alone picks none.
    assert Specimen.objects.filter(accession=survey, sequence=1).count() == 3
    referral = ExternalIdentifier.objects.get(kind="specimen", value="RL-778120", ended_at=None)
    assert referral.specimen.accession_id == survey.pk
    assert referral.specimen.parent_id is None and referral.specimen.code == f"{survey.number}-1"
    assert not ExternalIdentifier.objects.filter(specimen__parent__isnull=False).exists()

    assert portion_order.status == "ordered" and survey.status == "received"
    assert not Result.objects.filter(order=portion_order).exists()
    assert portion_order in section_worklist(portion_order.test.section_id)
    supervisor = User.objects.get(username="demo_supervisor")
    (scheduled,) = scheduled_orders(supervisor).filter(pk=portion_order.pk)
    assert scheduled.due_day >= laboratory_today()  # received hours ago: not overdue
    # The results seed's examples are its own orders on received specimens.
    assert not Result.objects.filter(order__specimen__parent__isnull=False).exists()
    assert set(
        OrderedTest.objects.filter(status="complete").values_list("specimen__parent", flat=True)
    ) == {None}
