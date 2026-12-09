"""Independent review (2026-12-08, specimens): free text escaped wherever drawn, what the audit
payloads hold, the selectors the next item reads, and query counts that do not grow with rows.
Synthetic data only."""

# ruff: noqa: B018 (the bare expressions read related rows; lint only, added by the author)

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from accessions.services import cancel_accession
from accessions.specimen_models import RejectionReason
from accessions.specimen_selectors import (
    accession_specimens,
    deviation_statements,
    orderable_specimens,
    rejected_specimens,
)
from accessions.specimens import correct_specimen, decide_specimen, update_rejection_reason
from core.models import AuditEvent

XSS = '<script>alert("x")</script><img src=x onerror=alert(1)>'


@pytest.mark.django_db
def test_free_text_is_escaped_on_every_page_that_draws_it(client, cs, sup, add, accession):
    reason = RejectionReason.objects.create(code="XSS", label=f"Leaked {XSS}")
    deviation = add(
        decision="deviation",
        deviation=f"Warm {XSS}",
        report_statement=f"Statement {XSS}",
        client_consulted=True,
    )
    rejected = add(decision="rejected", rejection_reason=reason.pk, rejection_note=f"Note {XSS}")
    correct_specimen(
        actor=cs,
        specimen_id=deviation.pk,
        expected_revision=1,
        reason=f"Correction {XSS}",
        deviation=f"Warmer {XSS}",
    )
    update_rejection_reason(
        actor=sup,
        reason_id=reason.pk,
        expected_revision=1,
        reason=f"Reworded {XSS}",
        label=f"Leaked badly {XSS}",
    )
    client.force_login(sup)
    pages = [
        reverse("accessions:detail", args=[accession.pk]),
        reverse("accessions:specimen-detail", args=[deviation.pk]),
        reverse("accessions:specimen-detail", args=[rejected.pk]),
        reverse("accessions:specimen-correct", args=[rejected.pk]),
        reverse("accessions:specimen-correct", args=[deviation.pk]),
        reverse("accessions:rejection-reason-list"),
        reverse("accessions:rejection-reason-detail", args=[reason.pk]),
        reverse("accessions:rejection-reason-edit", args=[reason.pk]),
    ]
    for url in pages:
        page = client.get(url).content.decode()
        assert "<script>alert" not in page and "<img src=x" not in page, url
    # the escaped text is there (it was drawn, not dropped)
    page = client.get(pages[1]).content.decode()
    assert "&lt;script&gt;" in page


@pytest.mark.django_db
def test_audit_payloads_hold_no_persons_details(cs, add, accession, vet, leaked):
    specimen = add(decision="rejected", rejection_reason=leaked.pk, rejection_note="Dry tube")
    events = AuditEvent.objects.filter(object_type="accessions.specimen")
    text = " ".join(str(e.before) + str(e.after) for e in events)
    for detail in (
        vet.name,
        vet.email,
        cs.email,
        cs.username,
        accession.owner_name or "\x00",
        accession.veterinarian_licence or "\x00",
    ):
        assert detail not in text, detail
    after = events.get().after
    assert after["animal"] == specimen.subject.animal.number
    assert set(after) >= {"code", "decision", "rejection_reason_label", "rejection_note"}


@pytest.mark.django_db
def test_selectors_give_the_right_specimens(cs, add, receive, rex, leaked, accession):
    accepted = add(decision="accepted")
    deviation = add(
        decision="deviation", deviation="Haemolysed", report_statement="Potassium may read high"
    )
    add(decision="rejected", rejection_reason=leaked.pk, rejection_note="Dry")
    pending = add()
    cancelled = receive(animals=[rex])
    on_cancelled = add(
        accession_id=cancelled.pk, subject=cancelled.subjects.get().pk, decision="accepted"
    )
    cancel_accession(
        actor=cs, accession_id=cancelled.pk, expected_revision=cancelled.revision, reason="twice"
    )
    assert list(orderable_specimens()) == [accepted, deviation]
    assert list(orderable_specimens(accession)) == [accepted, deviation]
    assert list(orderable_specimens(accession.pk)) == [accepted, deviation]
    assert on_cancelled not in orderable_specimens(cancelled)
    assert [s.code for s in rejected_specimens(accession)] == [f"{accession.number}-3"]
    assert deviation_statements(accession) == [(deviation.code, "Potassium may read high")]
    decide_specimen(actor=cs, specimen_id=pending.pk, expected_revision=1, decision="accepted")
    assert len(orderable_specimens(accession)) == 3


def _drawn(client, url):
    with CaptureQueriesContext(connection) as queries:
        assert client.get(url).status_code == 200
    return len(queries)


@pytest.mark.django_db
def test_query_counts_do_not_grow_with_rows(client, cs, add, accession, leaked):
    client.force_login(cs)
    add(decision="rejected", rejection_reason=leaked.pk, rejection_note="Dry")
    page = reverse("accessions:detail", args=[accession.pk])
    reasons = reverse("accessions:rejection-reason-list")
    _drawn(client, page), _drawn(client, reasons)  # warm: session, caches
    few = (_drawn(client, page), _drawn(client, reasons))
    for n in range(25):
        add(decision="rejected", rejection_reason=leaked.pk, rejection_note=f"Dry {n}")
        RejectionReason.objects.create(code=f"R{n}", label=f"Reason {n}")
    many = (_drawn(client, page), _drawn(client, reasons))
    assert many == few
    with CaptureQueriesContext(connection) as queries:
        rows = list(orderable_specimens()) + list(rejected_specimens(accession))
        for row in rows:
            (row.subject.animal.number, row.specimen_type.name, row.accession.number)
            (row.rejection_reason and row.rejection_reason.label)
    assert len(queries) == 2
    with CaptureQueriesContext(connection) as queries:
        deviation_statements(accession)
        list(accession_specimens(accession))
    assert len(queries) == 2
