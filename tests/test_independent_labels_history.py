"""Print history and stock at the PostgreSQL and service boundaries."""

import time
from concurrent.futures import ThreadPoolExecutor
from queue import Queue

import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError, connection, connections, transaction
from django.urls import reverse

from accessions.services import cancel_accession
from accessions.specimens import decide_specimen
from core.models import AuditEvent
from labels import render
from labels.models import LabelPrint, LabelSettings, PrintedSpecimen
from labels.services import print_labels, update_label_size
from labels.tests.conftest import *  # noqa: F403

pytestmark = pytest.mark.django_db


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("change", ["reject", "cancel", "first stock save"])
def test_print_agrees_with_state_committed_before_pdf_is_drawn(
    change, add, accession, cs, sup, leaked, claim, monkeypatch
):
    specimen = add()
    accession.refresh_from_db()
    shown = claim(accession)
    real_pdf = render.pdf
    writer_pid = Queue()

    def write():
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_backend_pid()")
                writer_pid.put(cursor.fetchone()[0])
            if change == "reject":
                decide_specimen(
                    actor=sup,
                    specimen_id=specimen.pk,
                    expected_revision=specimen.revision,
                    decision="rejected",
                    rejection_reason=leaked.pk,
                    reason_shown=leaked.label,
                    rejection_note="Received leaking",
                )
            elif change == "cancel":
                cancel_accession(
                    actor=sup,
                    accession_id=accession.pk,
                    expected_revision=accession.revision,
                    reason="Duplicate",
                )
            else:
                update_label_size(
                    actor=sup,
                    expected_revision=1,  # Ruled (revision 0): the stored revision of the default
                    width_mm="80",
                    height_mm="40",
                    reason="Changed physical stock",
                )
        finally:
            connections.close_all()

    # Hand the processor to the writer after eligibility was read. If the print actually holds
    # a conflicting lock, allow it to finish first, as a correct serialization would require.
    with ThreadPoolExecutor(1) as pool:
        writers = []

        def draw(*args, **kwargs):
            writer = pool.submit(write)
            writers.append(writer)
            pid = writer_pid.get(timeout=30)
            deadline = time.monotonic() + 30
            while not writer.done():
                with connection.cursor() as cursor:
                    cursor.execute("SELECT pg_backend_pid() = ANY(pg_blocking_pids(%s))", [pid])
                    if cursor.fetchone()[0]:
                        break
                assert time.monotonic() < deadline, "concurrent writer made no progress"
                time.sleep(0.01)
            if writer.done():
                writer.result()
            return real_pdf(*args, **kwargs)

        monkeypatch.setattr(render, "pdf", draw)
        try:
            result, document = print_labels(
                actor=cs, accession_id=accession.pk, specimens=[specimen.pk], copies=1, shown=shown
            )
        except ValidationError:
            assert not LabelPrint.objects.exists()
            return
        for writer in writers:
            writer.result(timeout=30)
    assert document.startswith(b"%PDF")
    print_event = AuditEvent.objects.get(action="labels.printed")
    action = {
        "reject": "specimen.decided",
        "cancel": "accession.cancelled",
        "first stock save": "labels.size_set",
    }[change]
    changed = AuditEvent.objects.get(action=action)
    assert print_event.after["specimens"] == [specimen.code]
    assert result.printed_at <= changed.occurred_at, (
        f"{change} recorded at {changed.occurred_at}; print recorded at {result.printed_at}, "
        f"{len(document)} PDF bytes, stock {result.size_text}"
    )


@pytest.mark.django_db(transaction=True)
def test_committed_print_history_matches_the_pdf_and_audit(add, print_now):
    first, second = add(), add()
    issued, document = print_now([first])
    assert document.startswith(b"%PDF")
    audit = AuditEvent.objects.get(action="labels.printed")
    assert audit.after["specimens"] == [first.code]
    try:
        with transaction.atomic():
            PrintedSpecimen.objects.create(
                label_print=issued, position=2, specimen=second, code=second.code
            )
    except IntegrityError:
        pass
    history = list(issued.items.order_by("position").values_list("code", flat=True))
    assert history == audit.after["specimens"]


@pytest.mark.parametrize("table", ["labels_labelprint", "labels_printedspecimen"])
@pytest.mark.parametrize(
    "method", ["orm", "update", "delete", "upsert", "merge-update", "merge-delete"]
)
def test_existing_print_rows_refuse_all_changes(table, method, add, print_now):
    issued, _ = print_now([add()])
    row = issued if table == "labels_labelprint" else issued.items.get()
    field = "copies" if table == "labels_labelprint" else "position"
    with pytest.raises(IntegrityError, match="never changed or deleted"), transaction.atomic():
        if method == "orm":
            type(row).objects.filter(pk=row.pk).update(**{field: 2})
            return
        if method == "upsert":
            sql = (
                f"INSERT INTO {table} SELECT * FROM {table} WHERE id=%s "
                f"ON CONFLICT (id) DO UPDATE SET {field}=2"
            )
        elif method.startswith("merge"):
            operation = "DELETE" if method == "merge-delete" else f"UPDATE SET {field}=2"
            sql = (
                f"MERGE INTO {table} t USING (VALUES (%s::bigint)) s(id) ON t.id=s.id "
                f"WHEN MATCHED THEN {operation}"
            )
        else:
            sql = (
                f"DELETE FROM {table}" if method == "delete" else f"UPDATE {table} SET {field}=2"
            ) + " WHERE id=%s"
        with connection.cursor() as cursor:
            cursor.execute(sql, [row.pk])


def test_non_iterable_specimen_argument_is_a_validation_error(add, cs, accession, claim):
    specimen = add()
    with pytest.raises(ValidationError):
        print_labels(
            actor=cs,
            accession_id=accession.pk,
            specimens=specimen.pk,
            copies=1,
            shown=claim(accession),
        )


@pytest.mark.parametrize("width", ["50,8", "0", "-1", "29.9", "150.1"])
def test_invalid_width_is_reported_without_a_size_or_audit(client, sup, width):
    client.force_login(sup)
    response = client.post(
        reverse("labels:size"),
        # Ruled (revision 0): the form posts the stored revision of the default, 1
        {"width_mm": width, "height_mm": "30", "expected_revision": 1, "reason": "New stock"},
    )
    assert response.status_code == 200
    assert response.context["form"].errors
    assert response.context["form"]["width_mm"].value() == width
    assert LabelSettings.objects.get().revision == 1  # Ruled (revision 0): the default, unchanged
    assert not AuditEvent.objects.filter(action="labels.size_set").exists()


def test_size_form_accepts_exact_tenths_with_trailing_zeroes(client, sup):
    client.force_login(sup)
    response = client.post(
        reverse("labels:size"),
        # Ruled (revision 0): the form posts the stored revision of the default, 1; the save makes 2
        {"width_mm": "57.20", "height_mm": "31.80", "expected_revision": 1, "reason": "New stock"},
    )
    assert response.status_code == 302, response.context["form"].errors.as_data()
    assert LabelSettings.objects.get().revision == 2


def test_print_and_stock_writes_roll_back_if_audit_fails(monkeypatch, add, print_now, sup):
    specimen = add()

    class AuditUnavailable(Exception):
        pass

    def unavailable(**kwargs):
        raise AuditUnavailable

    monkeypatch.setattr("labels.services.record_event", unavailable)
    with pytest.raises(AuditUnavailable):
        print_now([specimen])
    with pytest.raises(AuditUnavailable):
        update_label_size(
            actor=sup, expected_revision=1, width_mm="57.2", height_mm="31.8", reason="New stock"
        )  # Ruled (revision 0): the stored revision of the default
    assert not PrintedSpecimen.objects.exists()
    assert not LabelPrint.objects.exists()
    assert LabelSettings.objects.get().revision == 1  # Ruled (revision 0): the default, rolled back
    assert not AuditEvent.objects.filter(action__startswith="labels.").exists()
