"""Independent check (2026-12-10) of the author round's demonstration mark: set at receipt, typed
at the service boundary, inherited by every derived specimen in the service, held by the database
on every row (no update sets or clears it, on received, parent, child or nested rows), never
settable from a form, plain identifiers in audit payloads, and the mark shown in a receipt
correction's refusal. Synthetic data only."""

import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError, connection, transaction
from django.urls import reverse

from accessions.days import laboratory_today
from accessions.derived import add_derived_specimen, correct_derived_specimen
from accessions.services import correct_accession
from accessions.specimen_models import DerivedKind, Specimen
from accessions.specimens import correct_specimen
from accessions.tests.specimens.test_verify_recovery import RecordForm
from core.models import AuditEvent

from .order_fixtures import cancel, place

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


def form_values(client, url):
    response = client.get(url)
    assert response.status_code == 200
    return RecordForm(response.content.decode()).values


@pytest.mark.parametrize("marked", [True, False])
def test_every_generation_inherits_the_receipts_mark(add, derive, marked):
    row = add(decision="accepted", is_demonstration=marked)
    for kind in (DerivedKind.BLOCK, DerivedKind.SLIDE, DerivedKind.EXTRACT):
        row = derive(row, kind)
        assert Specimen.objects.get(pk=row.pk).is_demonstration is marked
        assert row.display_code == (f"{row.code} (demonstration)" if marked else row.code)


@pytest.mark.parametrize("flag", [1, 0, None, "True", "false"])
def test_the_receipt_flag_is_a_real_boolean(add, flag):
    with pytest.raises(ValidationError):
        add(decision="accepted", is_demonstration=flag)
    assert not Specimen.objects.exists()


@pytest.mark.parametrize("marked", [True, False])
@pytest.mark.parametrize("which", ["lone received", "parent", "child", "nested"])
def test_no_update_sets_or_clears_the_mark_on_any_row(add, derive, marked, which):
    lone = add(decision="accepted", is_demonstration=marked)
    parent = add(decision="accepted", is_demonstration=marked)
    child = derive(parent)
    nested = derive(child, DerivedKind.SLIDE)
    row = {"lone received": lone, "parent": parent, "child": child, "nested": nested}[which]
    with pytest.raises(IntegrityError, match="demonstration mark"), transaction.atomic():
        Specimen.objects.filter(pk=row.pk).update(is_demonstration=not marked)
    with pytest.raises(IntegrityError, match="demonstration mark"), transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute(
                "UPDATE accessions_specimen SET is_demonstration = %s WHERE id = %s",
                [not marked, row.pk],
            )
    # A whole family changed in one statement is refused too.
    family = [parent.pk, child.pk, nested.pk]
    with pytest.raises(IntegrityError, match="demonstration mark"), transaction.atomic():
        Specimen.objects.filter(pk__in=family).update(is_demonstration=not marked)
    assert set(Specimen.objects.values_list("is_demonstration", flat=True)) == {marked}


def test_no_form_post_sets_or_clears_the_mark(client, cs, accession, add, edta, serum):
    client.force_login(cs)
    marked = add(decision="accepted", is_demonstration=True)
    plain = add(decision="accepted")
    for parent, posted in ((marked, ""), (marked, "false"), (plain, "on"), (plain, "true")):
        url = reverse("accessions:derived-add", args=[parent.pk])
        data = form_values(client, url) | {
            "kind": DerivedKind.ALIQUOT.value,
            "specimen_type": str(edta.pk),
            "made_on": laboratory_today().isoformat(),
            "is_demonstration": posted,
        }
        response = client.post(url, data)
        assert response.status_code == 302, response.content.decode()[:2000]
        made = Specimen.objects.filter(parent=parent).order_by("-pk").first()
        assert made.is_demonstration is parent.is_demonstration
    url = reverse("accessions:specimen-add", args=[accession.pk])
    data = form_values(client, url) | {
        "subject": str(accession.subjects.get().pk),
        "specimen_type": str(serum.pk),
        "containers": "1",
        "coolant_state": "cold",
        "decision": "accepted",
        "is_demonstration": "on",
    }
    count = Specimen.objects.count()
    response = client.post(url, data)
    assert response.status_code == 302, response.content.decode()[:2000]
    assert Specimen.objects.count() == count + 1
    assert Specimen.objects.order_by("-pk").first().is_demonstration is False


def test_audit_payloads_name_demonstration_specimens_by_their_plain_identifiers(
    cs, tech, add, derive, chem, edta
):
    root = add(decision="accepted", is_demonstration=True)
    child = derive(root)
    nested = derive(child, DerivedKind.SLIDE)
    root = Specimen.objects.get(pk=root.pk)
    correct_specimen(
        actor=cs,
        specimen_id=root.pk,
        expected_revision=root.revision,
        reason="Two tubes came in",
        containers=2,
    )
    child = Specimen.objects.get(pk=child.pk)
    correct_derived_specimen(
        actor=cs,
        specimen_id=child.pk,
        expected_revision=child.revision,
        reason="Recorded as the wrong kind",
        kind=DerivedKind.BLOCK,
        specimen_type=child.specimen_type_id,
        type_shown=child.specimen_type.name,
        made_on=child.made_on,
        parent_revision=Specimen.objects.get(pk=root.pk).revision,
    )
    (order,) = place(tech, nested, chem)
    cancel(cs, order)
    events = list(AuditEvent.objects.all())
    assert {"specimen.added", "specimen.derived", "specimen.corrected"} <= {
        e.action for e in events
    }
    for event in events:
        text = f"{event.before} {event.after} {event.reason}"
        assert "(demonstration)" not in text, (event.action, text)
    added = AuditEvent.objects.get(action="specimen.added")
    assert added.after["code"] == root.code and added.after["is_demonstration"] is True
    derived = AuditEvent.objects.filter(action="specimen.derived").order_by("occurred_at")
    assert [(e.after["code"], e.after["parent"]) for e in derived] == [
        (child.code, root.code),
        (nested.code, child.code),
    ]
    assert all(e.after["is_demonstration"] is True for e in derived)


def test_a_receipt_correction_refused_by_a_demonstration_specimens_date_names_it_with_its_label(
    cs, receive, rex, add, today
):
    import datetime

    accession = receive(animals=[rex], collected_on=today - datetime.timedelta(days=10))
    received_at = accession.received_at
    own = today - datetime.timedelta(days=2)
    specimen = add(
        accession_id=accession.pk,
        subject=accession.subjects.get().pk,
        decision="accepted",
        collected_on=own,
        collected_shown=accession.collected_on,
        is_demonstration=True,
    )
    with pytest.raises(ValidationError) as refused:
        correct_accession(
            actor=cs,
            accession_id=accession.pk,
            expected_revision=accession.revision,
            reason="Received earlier than written",
            received_at=received_at - datetime.timedelta(days=5),
        )
    text = " ".join(refused.value.messages)
    assert specimen.display_code in text, text
