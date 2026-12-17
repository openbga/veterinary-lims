"""Report coverage, amendments, referrals and additions stay independent of pricing."""

from decimal import Decimal as D
from unittest.mock import patch

import pytest
from django.db import IntegrityError, transaction
from django.utils import timezone

from accessions.tests.order_fixtures import cancel, place
from accessions.tests.test_add_ons import record
from billing.models import Charge, Item, Readiness
from billing.selectors import charges, ready_charges
from core.models import AuditEvent
from referrals.tests.conftest import assign, receive_file, ship
from reports.models import ReportedOrder, ReportVersion
from reports.tests.conftest import finish, pdf_text, release
from reports.tests.test_amendments import amend

from .conftest import price
from .test_charges import _adjust, _resolve

pytestmark = pytest.mark.django_db


def test_a_preliminary_is_insufficient_and_an_amended_final_qualifies_once(
    accession,
    clerk,
    tech,
    specimen,
    titre,
    extra,
    releaser,
    sup,
):
    price(clerk, tests={titre.pk: D("79.87"), extra.pk: D("23.61")}, accession_fee=D("5"))
    first, second = place(tech, specimen, titre, extra)
    finish(first, tech, releaser)
    adjustment = _adjust(
        clerk,
        accession,
        kind=Item.CREDIT,
        amount=D("0.17"),
        description="Synthetic confidential credit",
    )
    initial = release(releaser, accession).version
    assert not initial.is_final
    assert not ready_charges(clerk).exists()
    with pytest.raises(IntegrityError, match="covering final"), transaction.atomic():
        Readiness.objects.create(
            charge=adjustment, version=initial, recorded_by=clerk, recorded_at=timezone.now()
        )
    amend(sup, accession, details={"client_reference": "Updated reference"})
    finish(second, tech, releaser)
    final = release(releaser, accession).version
    assert final.is_final and final.amendment_id
    assert ready_charges(clerk).count() == 4
    assert not Readiness.objects.exclude(
        version=final, recorded_at=final.released_at, recorded_by=releaser
    ).exists()
    frozen = list(Readiness.objects.order_by("pk").values())
    amend(sup, accession, details={"client_reference": "Corrected again"})
    assert ready_charges(clerk).count() == 4
    replacement = release(releaser, accession).version
    assert replacement.amendment_id and replacement.is_final
    assert list(Readiness.objects.order_by("pk").values()) == frozen
    assert AuditEvent.objects.filter(action="billing.ready").count() == 4
    for version in (initial, final, replacement):
        rendered = version.content + version.release + " ".join(pdf_text(version.pdf))
        assert all(
            private not in rendered
            for private in (
                "79.87",
                "23.61",
                "Synthetic confidential credit",
                "Approved additional service",
            )
        )
    for event in AuditEvent.objects.filter(
        action__in=("orderedtest.ordered", "reportversion.released")
    ):
        assert "79.87" not in str(event.after) and "price_list" not in event.after


def test_no_list_does_not_block_release_and_add_on_needs_its_own_final(
    clerk,
    accession,
    tech,
    cs,
    specimen,
    titre,
    extra,
    releaser,
):
    (first,) = place(tech, specimen, titre)
    finish(first, tech, releaser)
    initial = release(releaser, accession).version
    assert initial.is_final and not Readiness.objects.exists()
    price(clerk)
    (add_on,) = record(cs, specimen, extra)
    old = Charge.objects.get(members__order=first)
    new = Charge.objects.get(members__order=add_on)
    _resolve(clerk, accession, old, amount=D("1.11"))
    _resolve(clerk, accession, new, amount=D("7.31"))
    manual = _adjust(clerk, accession, description="Handling", amount=D("1.50"))
    assert ready_charges(clerk).get() == old
    assert Readiness.objects.get().version == initial
    with pytest.raises(IntegrityError, match="covering final"), transaction.atomic():
        Readiness.objects.create(
            charge=new, version=initial, recorded_by=clerk, recorded_at=timezone.now()
        )
    finish(add_on, tech, releaser)
    later = release(releaser, accession).version
    assert set(ready_charges(clerk)) == {old, new, manual}
    assert Readiness.objects.filter(version=later).count() == 2
    assert Readiness.objects.get(charge=old).version == initial
    extra_credit = _adjust(
        clerk, accession, description="Allowance", kind=Item.CREDIT, amount=D("0.01")
    )
    assert Readiness.objects.get(charge=extra_credit).version == later


def test_cancelled_add_on_restores_previous_final_and_leaves_earlier_readiness(
    clerk,
    accession,
    tech,
    cs,
    specimen,
    titre,
    extra,
    releaser,
):
    price(clerk, tests={titre.pk: D("1")})
    (initial,) = place(tech, specimen, titre)
    finish(initial, tech, releaser)
    final = release(releaser, accession).version
    original = Readiness.objects.get()
    revision = price(clerk, tests={extra.pk: D("3.10")}, accession_fee=D("1.12"))
    (addition,) = record(cs, specimen, extra)
    pending = charges(clerk).get(state="waiting")
    assert pending.price_list == revision and pending.source_order == addition
    added = _adjust(clerk, accession, description="Travel", amount=D("2.43"))
    assert not Readiness.objects.filter(charge=added).exists()
    cancel(cs, addition)
    assert charges(clerk).get(state="reversed") == pending
    assert set(ready_charges(clerk)) == {original.charge, added}
    assert Readiness.objects.get(charge=added).version == final
    assert Readiness.objects.get(charge=original.charge) == original


def test_original_referred_order_keeps_one_charge_through_release(
    clerk, cs, accession, specimen, titre, tech, outside, releaser
):
    price(clerk, tests={titre.pk: D("12.99")})
    (order,) = place(tech, specimen, titre)
    line = Charge.objects.get()
    assign(cs, order, outside)
    ship(cs, order)
    receive_file(cs, order)
    finish(order, tech, releaser)
    final = release(releaser, accession).version
    assert final.is_final and Charge.objects.count() == 1
    assert ready_charges(clerk).get() == line
    assert (line.source_order, line.amount) == (order, D("12.99"))


def test_release_and_readiness_roll_back_together(
    clerk, accession, specimen, titre, tech, releaser
):
    price(clerk, tests={titre.pk: D("0.02")})
    (order,) = place(tech, specimen, titre)
    finish(order, tech, releaser)
    accession.refresh_from_db()
    before = (accession.status, accession.revision, AuditEvent.objects.count())
    with (
        patch("billing.charges.record_event", side_effect=RuntimeError),
        pytest.raises(RuntimeError),
    ):
        release(releaser, accession)
    accession.refresh_from_db()
    assert before == (accession.status, accession.revision, AuditEvent.objects.count())
    assert not ReportedOrder.objects.exists() and not ReportVersion.objects.exists()
    assert not Readiness.objects.exists()
    assert release(releaser, accession).version.is_final
    assert ready_charges(clerk).count() == 1


def test_late_decision_keeps_the_latest_covering_final(
    clerk, second, tech, accession, releaser, sup
):
    finish(second, tech, releaser)
    previous = release(releaser, accession).version
    amend(sup, accession, details={"client_reference": "Corrected submission"})
    amended = release(releaser, accession).version
    assert amended.amendment_id and previous.is_final and amended.is_final
    price(clerk)
    line = Charge.objects.get()
    assigned = _resolve(clerk, accession, line, amount=D("38.12"))
    ready = Readiness.objects.get()
    assert ready.version == amended and ready.recorded_at == assigned.recorded_at


def test_correcting_the_payer_of_ready_work_preserves_its_source_amount_and_final(
    clerk, tech, cs, accession, specimen, clinic, farm, titre, releaser
):
    from accessions.services import correct_accession

    price(clerk, tests={titre.pk: D("5.76")})
    (order,) = place(tech, specimen, titre)
    finish(order, tech, releaser)
    version = release(releaser, accession).version
    original = ready_charges(clerk).get()
    accession.refresh_from_db()
    changed = correct_accession(
        actor=cs,
        accession_id=accession.pk,
        expected_revision=accession.revision,
        bill_to=farm.pk,
        reason="Confirmed producer account",
    )
    ready = ready_charges(clerk).get()
    assert ready == original and ready.payer == clinic
    assert ready.bill_to_id == changed.bill_to_id == farm.pk
    assert ready.signed_amount == D("5.76") and ready.price == original.price
    assert ready.payer_changes.get().recorded_by == cs
    assert Readiness.objects.get().version == version and ready.ready_at == original.ready_at
