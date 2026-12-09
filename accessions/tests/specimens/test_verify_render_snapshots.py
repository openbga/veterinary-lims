"""Commit a concurrent edit after a real form's first relevant PostgreSQL SELECT."""

import re
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from html import unescape

import pytest
from django.core import signing
from django.db import connection, connections, transaction
from django.urls import reverse

from accessions.models import Accession, Specimen
from accessions.services import correct_accession
from accessions.specimen_forms import SHOWN_SALT
from accessions.specimen_models import RejectionReason
from accessions.specimens import (
    REASON_CHANGED,
    SPECIMEN_CHANGED,
    correct_specimen,
    update_rejection_reason,
)
from catalog.services import update_specimen_type
from core.models import AuditEvent

pytestmark = pytest.mark.django_db(transaction=True)


def get_during_change(client, url, model, change):
    """Run the normal view and template; let the first SELECT finish before the writer starts."""
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_backend_pid()")
        reader_pid = cursor.fetchone()[0]

    def write():
        try:
            with transaction.atomic():
                with connection.cursor() as cursor:
                    cursor.execute("SET LOCAL lock_timeout = '5s'")
                    cursor.execute("SELECT pg_backend_pid()")
                    assert cursor.fetchone()[0] != reader_pid
                change()
        finally:
            connections.close_all()

    committed = False

    def after_select(execute, sql, params, many, context):
        nonlocal committed
        result = execute(sql, params, many, context)
        if (
            not committed
            and sql.startswith("SELECT ")
            and not sql.startswith("SELECT COUNT(")
            and f'FROM "{model._meta.db_table}"' in sql
        ):
            pool.submit(write).result(timeout=30)
            committed = True
        return result

    with ThreadPoolExecutor(max_workers=1) as pool, connection.execute_wrapper(after_select):
        response = client.get(url)
    assert committed, f"Did not intercept a {model.__name__} read on {url}"
    assert response.status_code == 200
    return response.content.decode()


def input_value(html, name):
    match = re.search(rf'<input\b[^>]*\bname="{name}"[^>]*>', html)
    assert match, f"Missing input {name}"
    value = re.search(r'\bvalue="([^"]*)"', match[0])
    return unescape(value[1]) if value else ""


def option_label(html, name, pk):
    select = re.search(rf'<select\b[^>]*\bname="{name}"[^>]*>(.*?)</select>', html, re.S)
    assert select, f"Missing select {name}"
    option = re.search(rf'<option\b[^>]*\bvalue="{pk}"[^>]*>(.*?)</option>', select[1], re.S)
    assert option, f"Missing {name} choice {pk}"
    return unescape(option[1].strip())


def specimen_details(subject, serum, html):
    return {
        "subject": subject.pk,
        "specimen_type": serum.pk,
        "containers": "1",
        "collected_on": input_value(html, "collected_on"),
        "coolant_state": "cold",
    }


@pytest.mark.parametrize(
    ("page", "choice"),
    [
        ("add", "specimen_type"),
        ("add", "rejection_reason"),
        ("decide", "rejection_reason"),
        ("correct", "specimen_type"),
        ("correct", "rejection_reason"),
    ],
)
def test_choice_label_and_claim_match_during_a_committed_edit(
    client, cs, sup, accession, subject, serum, edta, leaked, add, page, choice
):
    specimen = None if page == "add" else add()
    pk = accession.pk if specimen is None else specimen.pk
    url = reverse(f"accessions:specimen-{page}", args=[pk])
    client.force_login(cs)

    if choice == "specimen_type":
        chosen = edta
        before, after = chosen.name, "EDTA whole blood for haematology"
        claim_key, audit_key = "t", "specimen_type_name"

        def change():
            update_specimen_type(
                actor=sup,
                specimen_type_id=chosen.pk,
                expected_revision=chosen.revision,
                reason="Use the catalogue terminology",
                name=after,
            )
    else:
        chosen = leaked
        before, after = chosen.label, "Container arrived empty"
        claim_key, audit_key = "r", "rejection_reason_label"

        def change():
            update_rejection_reason(
                actor=sup,
                reason_id=chosen.pk,
                expected_revision=chosen.revision,
                reason="Clarify the scope of this reason",
                label=after,
            )

    html = get_during_change(client, url, type(chosen), change)
    shown = input_value(html, "shown")
    claim = signing.loads(shown, salt=SHOWN_SALT)
    displayed = option_label(html, choice, chosen.pk)
    assert displayed in (before, after)
    data = {"shown": shown, "decision": "accepted"}
    if page != "decide":
        data.update(specimen_details(subject, serum, html))
    if specimen is not None:
        data["expected_revision"] = input_value(html, "expected_revision")
    if page == "correct":
        data["reason"] = "Verify the original receipt record"
    if choice == "rejection_reason":
        data.update(decision="rejected", rejection_note="Observed liquid inside the bag.")
    data[choice] = chosen.pk

    response = client.post(url, data)
    action = {
        "add": "specimen.added",
        "decide": "specimen.decided",
        "correct": "specimen.corrected",
    }
    event = AuditEvent.objects.filter(action=action[page]).last()
    recorded = event.after[audit_key] if event else None
    assert (claim[claim_key].get(str(chosen.pk)), response.status_code, recorded) == (
        displayed,
        200 if displayed == before else 302,
        None if displayed == before else displayed,
    ), f"Displayed option {displayed!r}, concurrent wording {after!r}, audited wording {recorded!r}"


@pytest.mark.parametrize("page", ["add", "correct"])
def test_collection_date_and_claim_match_during_accession_correction(
    client, cs, sup, accession, add, page
):
    pk = accession.pk if page == "add" else add().pk
    url = reverse(f"accessions:specimen-{page}", args=[pk])
    before = accession.collected_on
    after = before - timedelta(days=1)

    def change():
        correct_accession(
            actor=sup,
            accession_id=accession.pk,
            expected_revision=accession.revision,
            reason="Verify the day on the submission",
            collected_on=after,
        )

    client.force_login(cs)
    html = get_during_change(client, url, Accession if page == "add" else Specimen, change)
    claim = signing.loads(input_value(html, "shown"), salt=SHOWN_SALT)
    displayed = re.search(r'collected <time datetime="(\d{4}-\d{2}-\d{2})">\1</time>', html)
    assert displayed
    assert displayed[1] in (before.isoformat(), after.isoformat())
    assert claim["c"] == displayed[1] == input_value(html, "collected_on")
    accession.refresh_from_db()
    assert accession.collected_on == after


@pytest.mark.parametrize("page", ["decide", "correct"])
def test_specimen_form_retains_the_revision_read_before_the_concurrent_edit(
    client, cs, sup, add, subject, serum, page
):
    specimen = add()
    url = reverse(f"accessions:specimen-{page}", args=[specimen.pk])
    original_revision = specimen.revision

    def change():
        correct_specimen(
            actor=sup,
            specimen_id=specimen.pk,
            expected_revision=original_revision,
            reason="Recount the tubes",
            containers=2,
        )

    client.force_login(cs)
    html = get_during_change(client, url, Specimen, change)
    if page == "correct":
        assert input_value(html, "containers") == "1"
    revision = input_value(html, "expected_revision")
    assert revision == str(original_revision)
    data = {
        "shown": input_value(html, "shown"),
        "expected_revision": revision,
        "decision": "accepted",
    }
    if page == "correct":
        data.update(specimen_details(subject, serum, html))
        data.update(containers=3, reason="Record my count")
    response = client.post(url, data)
    assert SPECIMEN_CHANGED in response.content.decode()
    specimen.refresh_from_db()
    assert specimen.containers == 2
    assert specimen.revision == original_revision + 1


def test_reason_edit_retains_the_revision_of_the_wording_displayed(client, make_user, sup, leaked):
    url = reverse("accessions:rejection-reason-edit", args=[leaked.pk])
    old_label, old_revision = leaked.label, leaked.revision
    new_label = "Contents spilled during transport"

    def change():
        update_rejection_reason(
            actor=sup,
            reason_id=leaked.pk,
            expected_revision=old_revision,
            reason="Clarify the wording",
            label=new_label,
            is_active=False,
        )

    client.force_login(make_user("editor", "supervisor"))
    html = get_during_change(client, url, RejectionReason, change)
    assert input_value(html, "label") == old_label
    assert re.search(r'<input\b[^>]*name="is_active"[^>]*\bchecked\b[^>]*>', html)
    revision = input_value(html, "expected_revision")
    assert revision == str(old_revision)
    response = client.post(
        url,
        {
            "expected_revision": revision,
            "label": "Container was leaking",
            "reason": "Specify what staff saw",
            "is_active": "on",
        },
    )
    assert REASON_CHANGED in response.content.decode()
    leaked.refresh_from_db()
    assert leaked.label == new_label
    assert not leaked.is_active
    assert leaked.revision == old_revision + 1


def test_reason_create_has_no_existing_record_claim(client, sup):
    url = reverse("accessions:rejection-reason-create")
    client.force_login(sup)
    response = client.get(url)
    assert response.status_code == 200
    html = response.content.decode()
    assert 'name="shown"' not in html
    assert 'name="expected_revision"' not in html
    assert input_value(html, "code") == input_value(html, "label") == ""
