"""Writer-first decisions, membership of committed prints and renames after preview."""

import time
from concurrent.futures import ThreadPoolExecutor
from queue import Queue

import pypdfium2 as pdfium
import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError, connection, connections, transaction
from django.urls import reverse

from accessions.services import cancel_accession
from accessions.specimens import decide_specimen
from animals.services import update_animal
from catalog.services import update_specimen_type
from core.models import AuditEvent
from labels import render
from labels.models import LabelPrint, PrintedSpecimen
from labels.services import update_label_size
from labels.tests.conftest import *  # noqa: F403


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("change", ["reject", "cancel", "first_size"])
def test_committed_writer_wins_before_print_decides(
    change, add, accession, cs, sup, leaked, claim, print_now, monkeypatch
):
    specimen = add()
    accession.refresh_from_db()
    shown = claim(accession)
    backend = Queue()

    def printing():
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_backend_pid()")
                backend.put(cursor.fetchone()[0])
            return print_now([specimen], actor=cs, shown=shown)
        finally:
            connections.close_all()

    def unexpected_pdf(*args, **kwargs):
        pytest.fail("The old preview reached the renderer")

    with monkeypatch.context() as patch, ThreadPoolExecutor(1) as pool:
        patch.setattr(render, "pdf", unexpected_pdf)
        with transaction.atomic():
            if change == "reject":
                decide_specimen(
                    actor=sup,
                    specimen_id=specimen.pk,
                    expected_revision=specimen.revision,
                    decision="rejected",
                    rejection_reason=leaked.pk,
                    reason_shown=leaked.label,
                    rejection_note="Synthetic leaking tube",
                )
            elif change == "cancel":
                cancel_accession(
                    actor=sup,
                    accession_id=accession.pk,
                    expected_revision=accession.revision,
                    reason="Duplicate receipt",
                )
            else:
                update_label_size(
                    actor=sup,
                    expected_revision=1,  # Ruled (revision 0): the stored revision of the default
                    width_mm="80",
                    height_mm="40",
                    reason="First stock delivery",
                )
            pending = pool.submit(printing)
            reader_pid = backend.get(timeout=60)
            deadline = time.monotonic() + 60
            with connection.cursor() as cursor:
                while True:
                    cursor.execute(
                        "SELECT pg_backend_pid() = ANY(pg_blocking_pids(%s))", [reader_pid]
                    )
                    if cursor.fetchone()[0]:
                        break
                    if pending.done():
                        pending.result()
                        pytest.fail("The print finished while the writer still held its locks")
                    assert time.monotonic() < deadline, "Did not observe the writer blocking print"
                    time.sleep(0.02)
        with pytest.raises(ValidationError):
            pending.result(timeout=60)

    assert not LabelPrint.objects.exists()
    assert not PrintedSpecimen.objects.exists()
    assert not AuditEvent.objects.filter(action="labels.printed").exists()
    if change == "first_size":
        issued, data = print_now([specimen], actor=cs)
        assert (issued.width_mm, issued.height_mm) == (80, 40)
        with pdfium.PdfDocument(data) as document:
            assert document[0].get_size() == pytest.approx((80 * 72 / 25.4, 40 * 72 / 25.4))


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("method", ["sql", "upsert"])
def test_a_fresh_insert_cannot_extend_a_committed_print(method, add, print_now):
    first, second = add(), add()
    issued, _ = print_now([first])
    assert not connection.in_atomic_block
    statement = (
        "INSERT INTO labels_printedspecimen (label_print_id, position, specimen_id, code) "
        "VALUES (%s, %s, %s, %s)"
    )
    if method == "upsert":
        statement += " ON CONFLICT (label_print_id, position) DO UPDATE SET code = EXCLUDED.code"
    with pytest.raises(IntegrityError), transaction.atomic(), connection.cursor() as cursor:
        cursor.execute(statement, [issued.pk, 2, second.pk, second.code])
    audit = AuditEvent.objects.get(action="labels.printed")
    assert (
        list(issued.items.values_list("code", flat=True))
        == audit.after["specimens"]
        == [first.code]
    )


@pytest.mark.django_db
@pytest.mark.parametrize("renamed", ["animal", "type"])
def test_another_rename_after_the_fallback_preview_requires_review(
    renamed, add, accession, cs, sup, rex, serum, client
):
    specimen = add()
    if renamed == "animal":

        def rename(record, value):
            return update_animal(
                actor=sup,
                animal_id=record.pk,
                expected_revision=record.revision,
                reason="Synthetic name correction",
                name=value,
            )

        record = rex
    else:

        def rename(record, value):
            return update_specimen_type(
                actor=sup,
                specimen_type_id=record.pk,
                expected_revision=record.revision,
                reason="Synthetic type correction",
                name=value,
            )

        record = serum
    updated = rename(record, "甲")
    client.force_login(cs)
    url = reverse("labels:accession", args=[accession.pk])
    before = client.get(url)
    assert b"The label font cannot draw some names as written" in before.content
    posted = {
        "shown": before.context["form"]["shown"].value(),
        "specimens": [str(specimen.pk)],
        "copies": "1",
    }
    changed = rename(updated, "乙")
    assert changed.name == "乙"
    response = client.post(url, posted)
    assert response["Content-Type"].startswith("text/html"), (
        f"A second {renamed} name replaced the first after preview; "
        f"received {response['Content-Type']} and {LabelPrint.objects.count()} print(s)"
    )
    assert not LabelPrint.objects.exists()
    assert not AuditEvent.objects.filter(action="labels.printed").exists()


# Ruled (L07): the service takes a list, tuple or set, as the order service does; the case runs on
# those three instead of a ctypes array.
@pytest.mark.django_db
@pytest.mark.parametrize("collection", [list, tuple, set])
def test_print_accepts_a_specimen_collection_using_the_python_sequence_protocol(
    collection, add, accession, claim, cs
):
    from labels.services import print_labels

    specimen = add()
    chosen = collection([specimen.pk])
    assert list(chosen) == [specimen.pk]
    issued, data = print_labels(
        actor=cs, accession_id=accession.pk, specimens=chosen, copies=1, shown=claim(accession)
    )
    assert data.startswith(b"%PDF") and issued.items.get().code == specimen.code
