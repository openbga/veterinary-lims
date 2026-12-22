"""Independent regression checks for catalog revisions and PostgreSQL transaction boundaries."""

import json
import time
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from django.core.exceptions import ValidationError
from django.db import connection, connections, transaction

from catalog import choice_lists, lab_tests, revisions, services
from catalog.models import Component
from core.models import AuditEvent

pytestmark = pytest.mark.django_db


def change_test(actor, test, **fields):
    return lab_tests.update_test(
        actor=actor,
        test_id=test.pk,
        expected_revision=test.revision,
        reason="Review edit",
        **fields,
    )


def change_component(actor, component, **fields):
    return lab_tests.update_component(
        actor=actor,
        component_id=component.pk,
        expected_revision=component.revision,
        reason="Review line edit",
        **fields,
    )


def worker(fn):
    """Each future gets its own PostgreSQL session with bounded statement waits."""
    try:
        with connection.cursor() as cursor:
            cursor.execute("SET statement_timeout TO '12s'")
        return fn()
    finally:
        connections.close_all()


@pytest.mark.parametrize("operation", ["create", "update"])
def test_specimen_iterable_remains_required(
    keeper, antibody_test, serology, whole_blood, operation
):
    chosen = iter([whole_blood])
    if operation == "create":
        saved = lab_tests.create_test(
            actor=keeper,
            code="ITER",
            name="Iterator panel",
            section=serology,
            specimen_types=chosen,
        )
    else:
        saved = change_test(keeper, antibody_test, specimen_types=chosen)
    assert list(saved.specimen_types.all()) == [whole_blood]
    assert saved.current_revision.content["test"]["specimen_types"][0]["id"] == whole_blood.pk


def test_exact_report_content_and_independent_edits(
    keeper, antibody_test, serology, serum, whole_blood, cat, dog, mmol, pos_neg
):
    initial = antibody_test.current_revision
    original = initial.content
    unit = services.update_unit(
        actor=keeper,
        unit_id=mmol.pk,
        expected_revision=mmol.revision,
        reason="Correct glyphs",
        symbol="×10³/µL",
    )
    choice = choice_lists.update_choice_list(
        actor=keeper,
        choice_list_id=pos_neg.pk,
        expected_revision=pos_neg.revision,
        reason="Printed name",
        name="Revised interpretation",
    )
    line = antibody_test.components.get(code="TITRE-IDX")
    change_component(keeper, line, order=5, decimals=6)
    antibody_test.refresh_from_db()
    assert antibody_test.current_revision.number == initial.number + 1
    changed = change_test(
        keeper,
        antibody_test,
        species=[dog, cat],
        specimen_types=[whole_blood, serum],
        name="Example revised panel",
        turnaround="By next day",
        submitter_note="Keep upright",
    )
    revision = changed.current_revision
    assert revision.number == initial.number + 2
    note = changed.components.get(code="NOTE")
    result = changed.components.get(code="RESULT")
    assert revision.content == {
        "schema": "vl.test-revision/1",
        "test": {
            "code": changed.code,
            "id": changed.pk,
            "name": changed.name,
            "section": {"code": serology.code, "name": serology.name, "id": serology.pk},
            "species": [
                {"id": x.pk, "code": x.code, "common_name": x.common_name} for x in (cat, dog)
            ],
            "specimen_types": [
                {"id": x.pk, "code": x.code, "name": x.name} for x in (serum, whole_blood)
            ],
            "turnaround": "By next day",
            "submitter_note": "Keep upright",
        },
        "components": [
            {
                "code": result.code,
                "name": result.name,
                "id": result.pk,
                "order": 2,
                "kind": "choice",
                "choice_list": {"id": choice.pk, "code": choice.code, "name": choice.name},
                "unit": None,
                "decimals": None,
            },
            {
                "code": note.code,
                "name": note.name,
                "id": note.pk,
                "order": 3,
                "kind": "text",
                "choice_list": None,
                "unit": None,
                "decimals": None,
            },
            {
                "code": line.code,
                "name": line.name,
                "id": line.pk,
                "order": 5,
                "kind": "numeric",
                "choice_list": None,
                "unit": {"id": unit.pk, "code": unit.code, "symbol": "×10³/µL"},
                "decimals": 6,
            },
        ],
    }
    initial.refresh_from_db()
    assert initial.content == original


def test_audit_payloads_exclude_account_contact_data(keeper, antibody_test, caplog):
    change_test(keeper, antibody_test, name="Another example")
    events = list(AuditEvent.objects.filter(object_type__startswith="catalog."))
    assert {e.object_type for e in events} >= {
        "catalog.test",
        "catalog.component",
        "catalog.choicelist",
        "catalog.choicevalue",
    }
    for event in events:
        assert event.actor_id == keeper.pk
        assert keeper.email not in json.dumps([event.before, event.after, event.reason])
    assert keeper.email not in caplog.text


@pytest.mark.django_db(transaction=True)
def test_concurrent_test_and_component_edits_freeze_in_serial_order(
    keeper, antibody_test, cat, whole_blood
):
    test = antibody_test
    line = test.components.get(code="NOTE")
    first = test.current_revision
    barrier = Barrier(2, timeout=10)

    def edit_test():
        barrier.wait()
        return change_test(keeper, test, species=[cat], specimen_types=[whole_blood])

    def edit_line():
        barrier.wait()
        return change_component(keeper, line, name="New note", order=0)

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(worker, fn) for fn in (edit_test, edit_line)]
        for future in futures:
            future.result(timeout=20)
    versions = list(test.revisions.filter(number__gte=first.number).order_by("number"))
    assert [r.number for r in versions] == list(range(first.number, first.number + 3))
    test.refresh_from_db()
    assert test.current_revision_id == versions[-1].pk
    flags = []
    for version in versions:
        frozen = version.content["test"]
        changed_species = [x["id"] for x in frozen["species"]] == [cat.pk]
        assert changed_species == ([x["id"] for x in frozen["specimen_types"]] == [whole_blood.pk])
        components = version.content["components"]
        moved = components[0]["id"] == line.pk
        assert moved == any(x["name"] == "New note" for x in components)
        flags.append((changed_species, moved))
    assert flags[0] == (False, False)
    assert flags[1] in [(False, True), (True, False)]
    assert flags[2] == (True, True)


def wait_for_row_waiter(future):
    """Wait for the other session to finish or queue behind this transaction."""
    deadline = time.monotonic() + 8
    with connection.cursor() as cursor:
        while time.monotonic() < deadline:
            if future.done():
                future.result()
                return
            cursor.execute("SELECT pg_stat_clear_snapshot()")
            cursor.execute("""
                SELECT EXISTS (
                    SELECT 1 FROM pg_stat_activity WHERE datname = current_database()
                    AND pg_backend_pid() = ANY(pg_blocking_pids(pid))
                )
            """)
            if cursor.fetchone()[0]:
                return
            time.sleep(0.02)
    pytest.fail("The second transaction did not reach the row lock")


@pytest.mark.django_db(transaction=True)
def test_waiting_edit_of_an_inactive_line_does_not_duplicate_latest_revision(keeper, antibody_test):
    line = antibody_test.components.get(code="NOTE")
    line = change_component(keeper, line, is_active=False)
    with ThreadPoolExecutor(max_workers=1) as pool:
        with transaction.atomic():
            changed = change_test(keeper, antibody_test, turnaround="One day")
            latest = changed.current_revision
            pending = pool.submit(
                worker, lambda: change_component(keeper, line, name="Dormant line")
            )
            wait_for_row_waiter(pending)
        pending.result(timeout=15)
    antibody_test.refresh_from_db()
    assert antibody_test.current_revision.content == latest.content
    assert antibody_test.current_revision_id == latest.pk
    assert list(antibody_test.revisions.filter(number__gt=latest.number)) == []


@pytest.mark.django_db(transaction=True)
def test_one_revision_reads_reference_labels_from_one_committed_state(
    keeper, antibody_test, mmol, serology, monkeypatch
):
    """Pause between the section and unit reads while both labels change in one transaction."""

    def correct_labels():
        with transaction.atomic():
            services.update_section(
                actor=keeper,
                section_id=serology.pk,
                expected_revision=serology.revision,
                reason="Reference refresh",
                name="Corrected section",
            )
            services.update_unit(
                actor=keeper,
                unit_id=mmol.pk,
                expected_revision=mmol.revision,
                reason="Reference refresh",
                symbol="µmol/L",
            )

    named = revisions._named
    line = antibody_test.components.get(code="NOTE")
    with ThreadPoolExecutor(max_workers=1) as pool:
        corrections = []

        def pause_after_section(obj, *fields):
            value = named(obj, *fields)
            if isinstance(obj, type(serology)) and not corrections:
                corrections.append(pool.submit(worker, correct_labels))
                wait_for_row_waiter(corrections[0])
            return value

        monkeypatch.setattr(revisions, "_named", pause_after_section)
        change_component(keeper, line, name="Changed note")
        assert len(corrections) == 1
        corrections[0].result(timeout=15)
    antibody_test.refresh_from_db()
    frozen = antibody_test.current_revision.content
    pair = (frozen["test"]["section"]["name"], frozen["components"][0]["unit"]["symbol"])
    assert pair in [(serology.name, mmol.symbol), ("Corrected section", "µmol/L")]


@pytest.mark.django_db(transaction=True)
def test_retired_line_success_message_describes_only_the_submitted_change(
    client, monkeypatch, keeper, antibody_test
):
    from django.contrib.messages import get_messages
    from django.urls import reverse

    line = change_component(keeper, antibody_test.components.get(code="NOTE"), is_active=False)
    client.force_login(keeper)
    url = reverse("catalog:component-edit", args=[antibody_test.pk, line.pk])
    assert client.get(url).status_code == 200
    edit_line = lab_tests.update_component

    def interleaved_save(**kwargs):
        with ThreadPoolExecutor(max_workers=1) as pool:
            other = pool.submit(
                worker, lambda: change_test(keeper, antibody_test, turnaround="Soon")
            )
            other.result(timeout=15)
        return edit_line(**kwargs)

    monkeypatch.setattr(lab_tests, "update_component", interleaved_save)
    response = client.post(
        url,
        {
            "expected_revision": line.revision,
            "name": "Retired note corrected",
            "order": line.order,
            "reason": "Correct retired label",
        },
    )
    assert response.status_code == 302
    assert antibody_test.revisions.order_by("-number").first().reason == "Review edit"
    messages = [str(m) for m in get_messages(response.wsgi_request)]
    assert any("No revision was made" in text for text in messages), messages


@pytest.mark.django_db(transaction=True)
def test_concurrent_service_default_orders_append_values(keeper, pos_neg):
    def add(code):
        return choice_lists.add_choice_value(
            actor=keeper, choice_list_id=pos_neg.pk, code=code, label=code
        )

    last = pos_neg.values.order_by("-order").first().order
    with ThreadPoolExecutor(max_workers=1) as pool:
        with transaction.atomic():
            first = add("LOW")
            pending = pool.submit(worker, lambda: add("HIGH"))
            wait_for_row_waiter(pending)
        second = pending.result(timeout=15)
    assert [first.order, second.order] == [last + 1, last + 2]


@pytest.mark.django_db(transaction=True)
def test_catalog_retirement_and_edit_lock_stress(keeper, antibody_test, serology, mmol, pos_neg):
    """Seven ordinary transactions per round contend on one test and its references."""
    panel = antibody_test
    line = panel.components.get(code="TITRE-IDX")

    def run_round(index):
        for row in (panel, line, serology, mmol, pos_neg):
            row.refresh_from_db()
        barrier = Barrier(7, timeout=10)

        def synchronize(fn):
            barrier.wait()
            try:
                fn()
            except ValidationError as error:
                # New lines cannot acquire a reference once its retirement commits.
                assert "is retired" in str(error), error

        def new_line(code, **detail):
            return lab_tests.add_component(
                actor=keeper, test_id=panel.pk, code=code, name=code, **detail
            )

        jobs = [
            lambda: change_test(keeper, panel, turnaround=f"Round {index}", section=serology),
            lambda: change_component(keeper, line, name=f"Measurement {index}", unit=mmol),
            lambda: new_line(f"N{index}", kind="numeric", decimals=0, unit=mmol),
            lambda: new_line(f"C{index}", kind="choice", choice_list=pos_neg),
            lambda: services.update_section(
                actor=keeper,
                section_id=serology.pk,
                expected_revision=serology.revision,
                reason="Toggle",
                is_active=not serology.is_active,
            ),
            lambda: services.update_unit(
                actor=keeper,
                unit_id=mmol.pk,
                expected_revision=mmol.revision,
                reason="Toggle",
                is_active=not mmol.is_active,
            ),
            lambda: choice_lists.update_choice_list(
                actor=keeper,
                choice_list_id=pos_neg.pk,
                expected_revision=pos_neg.revision,
                reason="Toggle",
                is_active=not pos_neg.is_active,
            ),
        ]
        with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
            futures = [pool.submit(worker, lambda fn=fn: synchronize(fn)) for fn in jobs]
            for future in futures:
                future.result(timeout=20)
        panel.refresh_from_db()
        numbered = list(panel.revisions.order_by("number").values_list("number", flat=True))
        assert numbered == list(range(1, panel.current_revision.number + 1))
        assert panel.current_revision.content == revisions.content(panel)

    for index in range(8):
        run_round(index)


@pytest.mark.parametrize("reference", ["choice_list", "unit"])
def test_new_component_requires_active_reference_in_the_service_not_the_database(
    keeper, antibody_test, pos_neg, mmol, reference
):
    if reference == "choice_list":
        choice_lists.update_choice_list(
            actor=keeper,
            choice_list_id=pos_neg.pk,
            expected_revision=pos_neg.revision,
            reason="Retired reference",
            is_active=False,
        )
        detail = {"kind": "choice", "choice_list": pos_neg}
    else:
        services.update_unit(
            actor=keeper,
            unit_id=mmol.pk,
            expected_revision=mmol.revision,
            reason="Retired reference",
            is_active=False,
        )
        detail = {"kind": "numeric", "unit": mmol, "decimals": 1}
    # Ruled (TC-08): that a newly chosen unit or list is active is the service's rule, decided
    # under a lock on it; the database keeps identity and the kind's details, not workflow state.
    with pytest.raises(ValidationError, match="retired"):
        lab_tests.add_component(
            actor=keeper, test_id=antibody_test.pk, code="NEW", name="New", **detail
        )
    assert not Component.objects.filter(code="NEW").exists()
    with transaction.atomic():
        Component.objects.create(test=antibody_test, code="NEW", name="New", order=10, **detail)
        with connection.cursor() as cursor:
            cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
    assert Component.objects.filter(test=antibody_test, code="NEW").exists()


def test_submitter_contact_in_note_stays_out_of_request_logs_and_audit_payloads(
    client, keeper, antibody_test, serology, serum, dog, caplog
):
    from django.urls import reverse

    contact = "avery.review@example.invalid"
    client.force_login(keeper)
    url = reverse("catalog:test-edit", args=[antibody_test.pk])
    response = client.post(
        url,
        {
            "expected_revision": antibody_test.revision,
            "reason": "Update routing instructions",
            "name": antibody_test.name,
            "section": serology.pk,
            "specimen_types": [serum.pk],
            "species": [dog.pk],
            "turnaround": antibody_test.turnaround,
            "is_active": "on",
            "submitter_note": f"Contact Avery Example at {contact} before submitting.",
        },
    )
    assert response.status_code == 302
    assert contact not in caplog.text
    # Ruled (TC-09): the note is the laboratory's own published text, and its history belongs in
    # the audit event; the field's help asks for no one's contact details.
    event = AuditEvent.objects.get(action="test.updated", object_id=str(antibody_test.pk))
    assert event.after["submitter_note"] == f"Contact Avery Example at {contact} before submitting."
    assert event.reason == "Update routing instructions"


@pytest.mark.django_db(transaction=True)
def test_new_test_form_keeps_recovered_typing_if_rendering_fails(client, keeper, monkeypatch):
    from hashlib import sha256

    from django.urls import reverse
    from django.utils import timezone

    from accounts import kept
    from accounts.models import AccountSession, KeptDraft

    client.force_login(keeper)
    url = reverse("catalog:test-create")
    assert client.get(url).status_code == 200
    browser = client.cookies[kept.BROWSER_COOKIE].value
    ended = AccountSession.objects.create(
        user=keeper, ending=AccountSession.Ending.INACTIVITY, ended_at=timezone.now()
    )
    draft = KeptDraft.objects.create(
        user=keeper,
        session=ended,
        form="test-new",
        browser=sha256(browser.encode()).hexdigest(),
        values={"name": "Unfinished example panel"},
    )

    class RenderFailure(Exception):
        pass

    def fail_to_draw(*args, **kwargs):
        raise RenderFailure

    with monkeypatch.context() as patch:
        patch.setattr(kept, "_put_back", fail_to_draw)
        with pytest.raises(RenderFailure):
            client.get(url)

    draft.refresh_from_db()
    assert draft.values == {"name": "Unfinished example panel"}
    assert "Unfinished example panel" in client.get(url).content.decode()


def test_history_names_changed_species_and_specimen_sets_and_escapes_printed_text(
    keeper, client, antibody_test, cat, dog, whole_blood, serum
):
    from django.urls import reverse
    from django.utils.html import escape

    client.force_login(keeper)
    label = "Panel <em>Q</em> & review"
    note = "<b>Example</b> & collection"
    reason = "Add <strong>new</strong> references"
    panel = lab_tests.update_test(
        actor=keeper,
        test_id=antibody_test.pk,
        expected_revision=antibody_test.revision,
        reason=reason,
        species=[],
        specimen_types=[whole_blood, serum],
        name=label,
        submitter_note=note,
    )
    changed = change_test(keeper, panel, species=[cat, dog], specimen_types=[whole_blood])
    response = client.get(reverse("catalog:test-detail", args=[panel.pk]))
    history = (
        response.content.decode()
        .split('<ol class="vr-timeline"', 1)[1]
        .split(">", 1)[1]
        .split("</ol>", 1)[0]
    )
    for previous in [dog.common_name, "Every species", serum.name]:
        assert f'<del class="vr-prior">{escape(previous)}</del>' in history
    for items in ((cat, dog), (whole_blood, serum)):
        names = ", ".join(map(str, sorted(items, key=lambda item: item.pk)))
        assert escape(names) in history

    for url, fields in (
        (reverse("catalog:test-list"), (label,)),
        (reverse("catalog:test-detail", args=[panel.pk]), (label, note, reason)),
        (
            reverse("catalog:test-revision", args=[panel.pk, changed.current_revision.number - 1]),
            (label, note, reason),
        ),
        (reverse("catalog:test-edit", args=[panel.pk]), (label, note)),
    ):
        html = client.get(url).content.decode()
        for field in fields:
            assert str(escape(field)) in html
            assert field not in html
