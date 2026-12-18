"""Many-animal receipt, identity, atomicity and replay at the service boundary."""

import datetime
import uuid
from dataclasses import replace
from decimal import Decimal

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone

from accessions import bulk
from accessions.bulk_models import BulkReceipt, BulkRow
from accessions.bulk_rows import MAX_BYTES, parse
from accessions.models import Accession, AccessionCounter, Subject
from accessions.order_models import OrderedTest
from accessions.specimen_models import Specimen
from accessions.tests.order_fixtures import shown
from accessions.tests.test_order_concurrency import race
from animals.models import Animal, AnimalIdentifier, AnimalNumberCounter
from catalog.lab_tests import add_component
from catalog.models import ResultKind
from catalog.tests.method_helpers import retire
from core.models import AuditEvent

pytest_plugins = ["accessions.tests.order_fixtures"]
pytestmark = pytest.mark.django_db

MIXED = (
    "identifier,tube,name,sex,age\n"
    ',003,"Hazel, Jr.",female,1.25 years\n'
    "AN-000901,,Rex,castrated male,\n"
    ",T-5,,unknown,0 days"
)


@pytest.fixture
def submission(clinic, dog, rex, chem, titre, serum, today):
    return bulk.Submission(
        submitter=clinic.pk,
        details=dict(collected_on=today, received_at=timezone.now(), route="courier"),
        species=dog.pk,
        species_revision=dog.revision,
        specimen_type=serum.pk,
        type_revision=serum.revision,
        type_shown=serum.name,
        coolant_state="cold",
        decision="accepted",
        requested_by="submitter",
        tests=shown(chem, titre),
        text=MIXED,
        nonce=uuid.uuid4(),
    )


def counts():
    return tuple(
        model.objects.count()
        for model in (
            Accession,
            AccessionCounter,
            Animal,
            AnimalNumberCounter,
            Subject,
            Specimen,
            OrderedTest,
            BulkReceipt,
            BulkRow,
            AuditEvent,
        )
    )


def test_a_missing_method_refuses_every_row_and_leaves_no_receipt(
    cs, submission, chem, make_test, clinpath, dog, serum
):
    waiting = make_test("WAIT", "Waiting", clinpath, [dog], [serum], approved=False)
    before = counts()
    preview = bulk.preview(actor=cs, submission=replace(submission, tests=shown(chem, waiting)))
    assert not preview.token and preview.refused == len(preview.rows) == 3
    assert all(any("has no approved method" in err for err in row.errors) for row in preview.rows)
    assert counts() == before


def test_a_method_retired_after_preview_refuses_every_order_and_receipt(cs, submission, chem, sup):
    token = bulk.preview(actor=cs, submission=submission).token
    assert token
    retire(sup, chem.current_revision.method)
    before = counts()
    with pytest.raises(ValidationError, match="has no approved method") as refused:
        bulk.commit(actor=cs, submission=submission, token=token)
    assert len(refused.value.messages) == 3
    assert counts() == before


def test_mixed_rows_commit_once_in_input_order(cs, submission, rex):
    before = counts()
    preview = bulk.preview(actor=cs, submission=submission)
    assert preview.refused == 0 and preview.token
    assert counts() == before
    assert [r.line for r in preview.rows] == [2, 3, 4]
    assert preview.rows[1].animal == rex
    accession = bulk.commit(actor=cs, submission=submission, token=preview.token)
    assert accession.sequence == 1
    rows = list(accession.bulk.rows.all())
    assert [r.label for r in rows] == ["Tube 003", "AN-000901", "Tube T-5"]
    assert [r.subject.sequence for r in rows] == [1, 2, 3]
    assert [r.specimen.subject for r in rows] == [r.subject for r in rows]
    assert [r.specimen.sequence for r in rows] == [1, 2, 3]
    assert rows[0].subject.animal.name == "Hazel, Jr."
    assert rows[0].subject.estimated_age_value == Decimal("1.25")
    assert rows[2].subject.age_days == 0
    assert rows[1].subject.animal == rex
    assert not AnimalIdentifier.objects.exists()
    for row in rows:
        assert row.specimen.decision == "accepted" and row.specimen.decided_by == cs
        assert {
            o.test_id: o.test_revision.number for o in row.specimen.orders.all()
        } == submission.tests
    audit = AuditEvent.objects.get(action="accession.animals_imported")
    assert audit.actor == cs and audit.after["rows"] == 3
    assert (
        len(audit.after["orders"]) == 6
        and audit.after["source_sha256"] == accession.bulk.source_sha256
    )
    assert "Hazel" not in str(audit.after)
    with pytest.raises(ValidationError, match="already been received"):
        bulk.commit(actor=cs, submission=submission, token=preview.token)
    for write in (
        lambda: BulkReceipt.objects.update(nonce=uuid.uuid4()),
        lambda: BulkRow.objects.update(reference="other"),
        lambda: BulkRow.objects.all().delete(),
    ):
        with pytest.raises(IntegrityError), transaction.atomic():
            write()


def test_identities_are_scoped_and_checked_together(
    cs, submission, rex, rex2, other, dog, farm, cow
):
    outside = Animal.objects.create(number="AN-000945", species=dog, client=other)
    owned = Animal.objects.create(number="AN-000946", species=dog, client=farm)
    for animal, tag in ((rex, "TWICE"), (rex2, "TWICE"), (rex, "tag-5"), (owned, "FARM")):
        AnimalIdentifier.objects.create(animal=animal, scheme="other", value=tag)
    data = replace(
        submission,
        details={**submission.details, "owner": farm.pk},
        text=f"identifier,tube,name,sex,age\n{outside.number},,,,\n{cow.number},,,,\n"
        "twice,,,,\nAN-000901,,,,\nTAG 5,,,,\n,003,,,\n,0-03,,,\n"
        "FARM,,Aster,male,4 years\n,004,Bee,female,\nthis,that,,,\n"
        ",005,,invalid,NaN days\n,006,\n,,a,,\n",
    )
    before = counts()
    preview = bulk.preview(actor=cs, submission=data)
    assert counts() == before and preview.refused == 12 and not preview.token
    messages = [" ".join(row.errors) for row in preview.rows]
    assert "No active" in messages[0] and "another species" in messages[1]
    assert "Several animals" in messages[2]
    assert all("animal also" in message for message in messages[3:5])
    assert all("reference also" in message for message in messages[5:7])
    assert all(word in messages[7] for word in ("name", "sex", "age"))
    assert not messages[8] and "either" in messages[9]
    assert "age" in messages[10] and "female" in messages[10]
    assert "Expected" in messages[11] and "either" in messages[12]
    approved = replace(data, text="identifier\ttube\nFARM\t\n\t007")
    preview = bulk.preview(actor=cs, submission=approved)
    accession = bulk.commit(actor=cs, submission=approved, token=preview.token)
    assert [s.animal.client for s in accession.subjects.all()] == [farm, farm]


@pytest.mark.parametrize(
    ("typed", "agrees"),
    [
        ("3 years", True),
        ("38 months", True),
        ("166 weeks", False),
        ("167 weeks", True),
        ("1169 days", True),
        ("3.2 years", False),
        ("4 years", False),
        ("39 months", False),
    ],
)
def test_a_typed_age_agrees_exactly_or_in_completed_units(cs, submission, rex, typed, agrees):
    # Rex was born on 2020-01-01: 1,169 days, or 3 years and 2 months, at collection.
    collected = {**submission.details, "collected_on": datetime.date(2023, 3, 15)}
    data = replace(
        submission, details=collected, text=f"identifier,name,age\nAN-000901,REX,{typed}"
    )
    (row,) = bulk.preview(actor=cs, submission=data).rows
    assert row.animal == rex
    differs = "The age differs from the animal’s age at collection."
    assert row.errors == ([] if agrees else [differs])
    assert (row.name, row.age) == ("Rex", "3 years")


@pytest.mark.parametrize(
    "text",
    [
        "x",
        "tube,tube\nA,B",
        "tube,species\n1,dog",
        "tube\n" + "a" * MAX_BYTES,
        "tube\n1\x00",
        "tube\n" + "1\n" * 101,
        "identifier\n",
    ],
)
def test_source_limits(text):
    with pytest.raises(ValidationError):
        parse(text)


def test_receipt_permission_decision_and_preview_binding(
    cs, submission, tech, sup, site, other, monkeypatch
):
    before = counts()
    with pytest.raises(PermissionDenied):
        bulk.preview(actor=tech, submission=submission)
    with pytest.raises(ValidationError, match="accepted"):
        bulk.preview(actor=cs, submission=replace(submission, decision="pending"))
    with pytest.raises(ValidationError, match="site"):
        bulk.preview(
            actor=cs,
            submission=replace(
                submission,
                submitter=other.pk,
                details={**submission.details, "submitter_site": site.pk},
            ),
        )
    token = bulk.preview(actor=cs, submission=submission).token
    for actor, data, claim in (
        (sup, submission, token),
        (cs, replace(submission, text="tube\n7"), token),
        (
            cs,
            replace(submission, details={**submission.details, "client_reference": "other"}),
            token,
        ),
        (cs, submission, token + "x"),
        (cs, submission, None),
    ):
        with pytest.raises(ValidationError):
            bulk.commit(actor=actor, submission=data, token=claim)
    monkeypatch.setattr(bulk, "LIFETIME", -1)
    with pytest.raises(ValidationError, match="15 minutes"):
        bulk.commit(actor=cs, submission=submission, token=token)
    monkeypatch.setattr(bulk, "LIFETIME", 900)
    cs.groups.clear()
    with pytest.raises(PermissionDenied):
        bulk.commit(actor=cs, submission=submission, token=token)
    assert counts() == before


def test_changed_identity_and_test_refuse_without_writes(cs, submission, rex, chem, sup):
    tag = AnimalIdentifier.objects.create(animal=rex, scheme="other", value="ABC-9")
    data = replace(submission, text="identifier\nABC9")
    token = bulk.preview(actor=cs, submission=data).token
    tag.is_active = False
    tag.save()
    AnimalIdentifier.objects.create(animal=rex, scheme="other", value="ABC-9")
    with pytest.raises(ValidationError, match="changed"):
        bulk.commit(actor=cs, submission=data, token=token)
    token = bulk.preview(actor=cs, submission=data).token
    # A legacy writer may change a displayed identity without advancing its revision.
    Animal.objects.filter(pk=rex.pk).update(name="New register name")
    with pytest.raises(ValidationError, match="changed"):
        bulk.commit(actor=cs, submission=data, token=token)
    Animal.objects.filter(pk=rex.pk).update(name=rex.name)
    token = bulk.preview(actor=cs, submission=submission).token
    add_component(actor=sup, test_id=chem.pk, code="NOTE", name="Remark", kind=ResultKind.TEXT)
    before = counts()
    with pytest.raises(ValidationError, match="Line 2"):
        bulk.commit(actor=cs, submission=submission, token=token)
    assert counts() == before


def test_domain_refusal_reports_each_row_and_rolls_back_commit(cs, submission, monkeypatch):
    token = bulk.preview(actor=cs, submission=submission).token
    original = bulk.order_tests
    before = counts()

    def fail_outer(**values):
        placed = original(**values)
        if placed[0].specimen.subject.sequence in (1, 3):
            raise ValidationError("The record changed.")
        return placed

    monkeypatch.setattr(bulk, "order_tests", fail_outer)
    preview = bulk.preview(actor=cs, submission=submission)
    assert preview.refused == 2 and not preview.token
    assert [r.line for r in preview.rows if r.errors] == [2, 4]
    with pytest.raises(ValidationError, match="Line 4"):
        bulk.commit(actor=cs, submission=submission, token=token)
    assert counts() == before


@pytest.mark.django_db(transaction=True)
def test_two_concurrent_commits_receive_exactly_once(cs, submission):
    token = bulk.preview(actor=cs, submission=submission).token

    def save():
        return bulk.commit(actor=cs, submission=submission, token=token)

    created, refused = race(save, save)
    assert isinstance(created, Accession)
    assert isinstance(refused, ValidationError) and "already been received" in str(refused)
    assert Accession.objects.count() == BulkReceipt.objects.count() == 1
    assert BulkRow.objects.count() == 3 and OrderedTest.objects.count() == 6
