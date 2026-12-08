"""Independent review, round 3 (219703d): the catalog's one lock order. Real deadlocks raised by
PostgreSQL on the pages, the race update_choice_value leaves open, and the out-of-order refusal.
Tests named test_finding_* assert the intended behaviour and fail on 219703d; test_question_*
record what happens now. Synthetic data only."""

import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from django.core.exceptions import ValidationError
from django.db import DatabaseError, IntegrityError, connection, connections, transaction
from django.test import Client
from django.urls import reverse

from catalog import choice_lists, lab_tests
from catalog.models import ChoiceList, ChoiceValue, Section, Test
from catalog.revisions import CHANGED_MEANWHILE
from core.models import AuditEvent

WAIT = 20


def backend_waiting(pid, seconds=WAIT):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_stat_clear_snapshot()")
            cursor.execute("SELECT wait_event_type FROM pg_stat_activity WHERE pid = %s", [pid])
            row = cursor.fetchone()
        if row and row[0] == "Lock":
            return True
        time.sleep(0.02)
    return False


def deadlock_a_page(keeper, url, data, held_sql, held_params):
    """Post `data` to `url` as `keeper` in another session while this one holds `held_sql` (a
    row the page's change will wait for); once the page waits, this session asks for the
    keeper's account FOR UPDATE, which the page's change holds FOR KEY SHARE (hold_actor): a
    deadlock PostgreSQL resolves by aborting the session that waited first, the page's. Returns
    the page's response, or the exception the page raised."""
    pids = {}

    def post():
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_backend_pid()")
                pids["page"] = cursor.fetchone()[0]
            browser = Client()
            browser.force_login(keeper)
            try:
                return browser.post(url, data)
            except Exception as error:  # noqa: BLE001
                return error
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=1) as pool:
        with transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute(held_sql, held_params)
            page = pool.submit(post)
            deadline = time.monotonic() + WAIT
            while "page" not in pids and time.monotonic() < deadline:
                time.sleep(0.01)
            assert backend_waiting(pids["page"]), "the page did not wait for the held row"
            with connection.cursor() as cursor:
                cursor.execute("SET LOCAL lock_timeout = '15s'")
                cursor.execute("SELECT id FROM accounts_user WHERE id = %s FOR UPDATE", [keeper.pk])
            transaction.set_rollback(True)
        return page.result(timeout=WAIT)


@pytest.mark.django_db(transaction=True)
def test_a_real_deadlock_on_the_test_edit_page_is_a_stale_form_keeping_the_input(
    keeper, antibody_test
):
    url = reverse("catalog:test-edit", args=[antibody_test.pk])
    data = {
        "name": "Typed test name",
        "section": antibody_test.section_id,
        "species": [s.pk for s in antibody_test.species.all()],
        "specimen_types": [t.pk for t in antibody_test.specimen_types.all()],
        "turnaround": "Typed turnaround",
        "submitter_note": "",
        "is_active": "on",
        "expected_revision": antibody_test.revision,
        "reason": "Typed reason",
    }
    response = deadlock_a_page(
        keeper, url, data, "SELECT id FROM catalog_test WHERE id = %s FOR SHARE", [antibody_test.pk]
    )
    assert not isinstance(response, Exception), repr(response)
    assert response.status_code == 200
    page = response.content.decode().replace("&#x27;", "'")
    assert CHANGED_MEANWHILE in page
    assert "Typed test name" in page and "Typed turnaround" in page and "Typed reason" in page
    antibody_test.refresh_from_db()
    assert antibody_test.name == "Example antibody test"
    assert not AuditEvent.objects.filter(action="test.updated").exists()


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("kind", ["section", "specimen-type", "unit"])
def test_finding_a_real_deadlock_on_a_section_type_or_unit_page_is_a_server_error(
    keeper, serology, serum, mmol, kind
):
    """The coordinator's contract (binding for the whole catalog app) and docs/architecture.md:
    "a deadlock or serialization failure PostgreSQL still raises (raw SQL, a migration) is
    answered on the page with the stale-form message, keeping what was typed, never as a server
    error". The section, specimen type and unit pages of the same app (catalog/views.py, _create
    and _edit) catch ValidationError only: a deadlock reaches the person as a server error."""
    obj, table, data = {
        "section": (serology, "catalog_section", {"name": "Typed name", "lead": ""}),
        "specimen-type": (
            serum,
            "catalog_specimentype",
            {"name": "Typed name", "container": "", "coolant": "ambient"},
        ),
        "unit": (mmol, "catalog_unit", {"symbol": "typed/L", "ucum_code": "", "description": ""}),
    }[kind]
    data |= {"expected_revision": obj.revision, "reason": "Typed reason", "is_active": "on"}
    url = reverse(f"catalog:{kind}-edit", args=[obj.pk])
    response = deadlock_a_page(
        keeper, url, data, f"SELECT id FROM {table} WHERE id = %s FOR SHARE", [obj.pk]
    )
    assert not isinstance(response, Exception), f"server error: {response!r}"[:300]
    assert response.status_code == 200
    page = response.content.decode().replace("&#x27;", "'")
    assert "Reload" in page and "Typed reason" in page


@pytest.mark.django_db
@pytest.mark.parametrize(
    "cause",
    ["integrity-check", "lock-timeout", "undefined-table"],
)
def test_other_database_errors_on_a_test_catalog_page_still_surface(
    client, keeper, antibody_test, monkeypatch, cause
):
    """Only 40P01 and 40001 are answered as a stale form; a lock timeout (55P03), a check
    violation (23514) or anything else is still raised."""
    from psycopg import errors

    exc_type, cause_type = {
        "integrity-check": (IntegrityError, errors.CheckViolation),
        "lock-timeout": (DatabaseError, errors.LockNotAvailable),
        "undefined-table": (DatabaseError, errors.UndefinedTable),
    }[cause]

    def failing(**kwargs):
        error = exc_type(cause)
        error.__cause__ = cause_type(cause)
        raise error

    monkeypatch.setattr(lab_tests, "update_test", failing)
    client.force_login(keeper)
    with pytest.raises(exc_type):
        client.post(
            reverse("catalog:test-edit", args=[antibody_test.pk]),
            {
                "name": "x",
                "section": antibody_test.section_id,
                "species": [s.pk for s in antibody_test.species.all()],
                "specimen_types": [t.pk for t in antibody_test.specimen_types.all()],
                "turnaround": "Typed turnaround",
                "submitter_note": "",
                "expected_revision": antibody_test.revision,
                "reason": "y",
                "is_active": "on",
            },
        )


@pytest.mark.django_db
def test_a_serialization_failure_is_answered_as_a_stale_form(client, keeper, pos_neg, monkeypatch):
    from psycopg import errors

    def failing(**kwargs):
        error = DatabaseError("could not serialize access")
        error.__cause__ = errors.SerializationFailure("could not serialize access")
        raise error

    monkeypatch.setattr(choice_lists, "update_choice_list", failing)
    client.force_login(keeper)
    response = client.post(
        reverse("catalog:choice-list-edit", args=[pos_neg.pk]),
        {"name": "Typed list name", "is_active": "on", "expected_revision": 1, "reason": "Typed"},
    )
    assert response.status_code == 200
    page = response.content.decode().replace("&#x27;", "'")
    assert CHANGED_MEANWHILE in page and "Typed list name" in page


@pytest.mark.django_db(transaction=True)
def test_question_a_value_reactivated_while_its_list_is_retired(
    keeper, make_user, pos_neg, monkeypatch
):
    """Recorded behaviour of update_choice_value, which locks only the value and reads its list:
    a value reactivated while its list is being retired reads the list active, waits for nothing,
    and is saved active after the list's retirement commits. The rows are what the two changes
    make in the other order (the value first, then the list), which the rules allow; the audit
    history shows the value reactivated after the list was retired, an order the service itself
    refuses ("Reactivate it before adding or reactivating its values")."""
    other = make_user("other-keeper", "supervisor")
    value = pos_neg.values.get(code="POS")
    value = choice_lists.update_choice_value(
        actor=keeper, choice_value_id=value.pk, expected_revision=value.revision, reason="r",
        is_active=False,
    )  # fmt: skip
    read_list, go_on = threading.Event(), threading.Event()
    original_get = ChoiceList.objects.get

    def paused_get(*args, **kwargs):
        row = original_get(*args, **kwargs)
        if threading.current_thread().name == "reactivate":
            read_list.set()
            assert go_on.wait(WAIT)
        return row

    monkeypatch.setattr(ChoiceList.objects, "get", paused_get)

    def reactivate():
        threading.current_thread().name = "reactivate"
        try:
            return choice_lists.update_choice_value(
                actor=keeper, choice_value_id=value.pk, expected_revision=value.revision,
                reason="Back in use", is_active=True,
            )  # fmt: skip
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(reactivate)
        assert read_list.wait(WAIT)
        choice_lists.update_choice_list(
            actor=other, choice_list_id=pos_neg.pk, expected_revision=pos_neg.revision,
            reason="Retired", is_active=False,
        )  # fmt: skip
        go_on.set()
        pending.result(timeout=WAIT)
    pos_neg.refresh_from_db()
    assert not pos_neg.is_active
    assert ChoiceValue.objects.get(pk=value.pk).is_active
    retired = AuditEvent.objects.get(action="choicelist.updated", object_id=str(pos_neg.pk))
    reactivated = AuditEvent.objects.filter(
        action="choicevalue.updated", object_id=str(value.pk)
    ).latest("occurred_at")
    assert reactivated.occurred_at > retired.occurred_at
    # The serial check the service makes now refuses the same change on this state.
    again = ChoiceValue.objects.get(pk=value.pk)
    choice_lists.update_choice_value(
        actor=keeper, choice_value_id=again.pk, expected_revision=again.revision, reason="r",
        is_active=False,
    )  # fmt: skip
    again.refresh_from_db()
    with pytest.raises(ValidationError, match="retired"):
        choice_lists.update_choice_value(
            actor=keeper, choice_value_id=again.pk, expected_revision=again.revision, reason="r",
            is_active=True,
        )  # fmt: skip


@pytest.mark.django_db
def test_no_service_path_reaches_the_out_of_order_refusal(
    keeper, antibody_test, serology, serum, whole_blood, dog, cat, mmol, pos_neg, monkeypatch
):
    """Every reference record a change's freeze reads is planned before it (catalog.lab_tests
    _references, under the test's lock): a References asked, during any service, for a record it
    has not planned would be a lock out of order. Count such requests across every kind of change
    a page makes, including the ones that change what the freeze reads (a new unit, a reactivated
    line, a changed section, species and specimen types)."""
    import catalog.revisions as revisions
    from catalog.models import Unit

    late = []
    hold = revisions.References.hold

    def watching(self, model, ids):
        before = {k: set(v) for k, v in self.rows.items()}
        result = hold(self, model, ids)
        if getattr(self, "planned", False):
            new = set(self.rows.get(model, {})) - before.get(model, set())
            if new:
                late.append((model.__name__, sorted(new)))
        return result

    original_references = lab_tests._references

    def planning(*args, **kwargs):
        held = original_references(*args, **kwargs)
        held.planned = True
        return held

    monkeypatch.setattr(revisions.References, "hold", watching)
    monkeypatch.setattr(lab_tests, "_references", planning)
    other_unit = Unit.objects.create(code="UMOL-L", symbol="umol/L")
    other_section = Section.objects.create(code="OTHER", name="Other section")
    other_list = choice_lists.create_choice_list(actor=keeper, code="OTHER", name="Other list")
    t = antibody_test
    line = t.components.get(code="TITRE-IDX")
    from .test_review_revisions import change_component, change_test

    change_component(keeper, line, unit=other_unit)
    line.refresh_from_db()
    line = change_component(keeper, line, is_active=False)
    line.refresh_from_db()
    change_component(keeper, line, is_active=True, unit=mmol)
    t.refresh_from_db()
    change_test(keeper, t, section=other_section, species=[cat], specimen_types=[whole_blood])
    lab_tests.add_component(
        actor=keeper, test_id=t.pk, code="NEWC", name="New choice", kind="choice",
        choice_list=other_list,
    )  # fmt: skip
    lab_tests.create_test(
        actor=keeper, code="NEWT", name="New test", section=serology, species=[dog, cat],
        specimen_types=[serum, whole_blood],
    )  # fmt: skip
    assert late == []
    assert Test.objects.get(code="NEWT").current_revision.number == 1
