"""Independent follow-up cases for revision freezing, demonstration upgrades and ordering."""

from concurrent.futures import ThreadPoolExecutor
from html import unescape
from io import StringIO
from queue import Queue

import pytest
from django.core.management import call_command
from django.db import IntegrityError, connection, transaction
from django.urls import reverse

from catalog.lab_tests import update_test
from catalog.method_models import Method, MethodEvidence
from catalog.models import TestRevision
from core.models import AuditEvent

from . import method_helpers as h
from . import test_method_seed as seed_cases
from . import test_method_upgrade as upgrades
from .test_independent_method_migrations import previous_worker_changes_note, schema_at_0020
from .test_unapply_race import waiting_on_a_lock

reg = h.reg
at_0020 = upgrades.at_0020
demo_env = seed_cases.demo_env
pytestmark = pytest.mark.django_db(transaction=True)


def test_previous_release_freezes_only_the_current_approval(reg):
    old_schema = schema_at_0020()
    recorded = []

    def write(expected_method):
        if recorded:
            # The two worker versions alternate contact notes. Each old-worker
            # request therefore changes content and genuinely needs a new revision.
            reg.test.refresh_from_db()
            update_test(
                actor=reg.keeper2,
                test_id=reg.test.pk,
                expected_revision=reg.test.revision,
                reason="Revise the synthetic contact note.",
                submitter_note="Contact the synthetic review office.",
            )
        pk = previous_worker_changes_note(old_schema, reg.test.pk, reg.keeper.pk)
        recorded.append((pk, expected_method))
        assert (
            list(
                TestRevision.objects.filter(pk__in=[pk for pk, _ in recorded])
                .order_by("number")
                .values_list("pk", "method_id")
            )
            == recorded
        )

    write(None)
    candidate = h.developing(reg)
    write(None)
    h.approve(reg.approver, candidate)
    write(candidate.pk)
    replacement = h.developing(reg)
    write(candidate.pk)
    h.approve(reg.approver2, replacement, replaces=candidate.pk)
    write(replacement.pk)
    h.retire(reg.keeper, replacement)
    write(None)


@pytest.mark.parametrize("first", ["old-worker", "replacement"])
def test_rolling_revision_and_replacement_wait_for_the_same_test(reg, first):
    previous = h.approved(reg)
    candidate = h.developing(reg)
    old_schema = schema_at_0020()
    pid = Queue()

    def old_write():
        return previous_worker_changes_note(old_schema, reg.test.pk, reg.keeper.pk)

    def approve_replacement():
        return h.approve(reg.approver2, candidate, replaces=previous.pk)

    leading, following = (
        (old_write, approve_replacement)
        if first == "old-worker"
        else (approve_replacement, old_write)
    )

    def wait_to_write():
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_backend_pid()")
            pid.put(cursor.fetchone()[0])
        return following()

    with ThreadPoolExecutor(max_workers=1) as pool:
        with transaction.atomic():
            first_result = leading()
            follower = h.other_thread(pool, wait_to_write)
            assert waiting_on_a_lock(pid.get(timeout=60), seconds=60)
        second_result = follower.result(60)
    old_revision = first_result if first == "old-worker" else second_result
    assert TestRevision.objects.get(pk=old_revision).method_id == (
        previous.pk if first == "old-worker" else candidate.pk
    )
    reg.test.refresh_from_db()
    assert reg.test.current_revision.method_id == candidate.pk


def test_upgraded_sealed_demo_gets_whole_examples_on_ordinary_reset(at_0020):
    upgrades.migrate(upgrades.LATEST)
    # This is a sealed demonstration with the complete pre-register seed but no methods.
    events = list(AuditEvent.objects.order_by("pk").values_list("pk", flat=True))
    seed_cases.seed()
    assert not Method.objects.exists() and not MethodEvidence.objects.exists()
    assert list(AuditEvent.objects.order_by("pk").values_list("pk", flat=True)) == events

    call_command("reset_demo", interactive=False, verbosity=0, stdout=StringIO())
    assert seed_cases.statuses() == seed_cases.STATUS | seed_cases.EXAMPLES
    for method in Method.objects.select_related("test"):
        evidence = method.evidence.get()
        assert evidence.method_id == method.pk and evidence.recorded_by == method.created_by
        assert method.is_demo
        if method.approved_by_id:
            assert method.approved_by.username == "demo_pathologist"
            assert method.test.revisions.filter(method=method).exists()
        else:
            assert method.status == "development"
            assert not method.test.revisions.filter(method=method).exists()


@pytest.mark.parametrize("allow_unregistered", [False, True])
def test_setting_page_and_test_page_match_the_ordering_decision(
    reg, settings, client, make_user, allow_unregistered
):
    settings.ORDER_TESTS_WITHOUT_METHOD = allow_unregistered
    client.force_login(make_user("synthetic-method-setting-reader", "admin"))
    response = client.get(reverse("security-settings"))
    assert response.status_code == 200
    body = response.content.decode()
    start = body.index("Ordering a test without an approved method")
    setting_row = unescape(body[start : body.index("</tr>", start)])
    assert "ORDER_TESTS_WITHOUT_METHOD" in setting_row
    assert "Refused" in setting_row
    assert ("Remove ORDER_TESTS_WITHOUT_METHOD" in setting_row) is allow_unregistered

    url = reverse("catalog:test-detail", args=[reg.test.pk])

    def check(allowed):
        answer = h.ask(reg.test)
        page = client.get(url)
        assert page.status_code == 200 and answer.allowed is allowed
        visible = unescape(
            page.content.decode().split("<template data-vr-documentation-source>")[0]
        )
        if allowed:
            assert not answer.reason
            assert answer.method is not None
            assert not page.context["ordering_note"]
        else:
            assert answer.reason and page.context["ordering_note"] == answer.reason
            assert answer.reason in visible

    check(False)
    candidate = h.developing(reg)
    check(False)
    h.approve(reg.approver, candidate)
    check(True)
    h.retire(reg.keeper, candidate)
    check(False)


@pytest.mark.parametrize("surface", ["service", "test-page"])
def test_ordering_refuses_a_committed_draft_with_an_open_ended_import_timestamp(
    reg, client, surface
):
    """The register's days and times cannot hold an infinite value (a CHECK in
    migration 0021), so this import is refused and the state cannot exist; with nothing imported
    the test, which has no method, is refused for ordering on both surfaces."""
    with pytest.raises(IntegrityError, match="method_times_finite"), transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO catalog_method
                    (test_id, version, name, procedure_ref, summary, revision, status,
                     is_demo, created_by_id, created_at, retired_reason)
                VALUES (%s, 1, 'Synthetic import', 'SYN-IMPORT', '', 1, 'development',
                        false, %s, '-infinity'::timestamptz, '')
                """,
                [reg.test.pk, reg.keeper.pk],
            )
    assert not Method.objects.filter(test=reg.test).exists()
    if surface == "test-page":
        client.force_login(reg.keeper)
        response = client.get(reverse("catalog:test-detail", args=[reg.test.pk]))
        assert response.status_code == 200
        assert response.context["ordering_note"]
    else:
        answer = h.ask(reg.test)
        assert not answer.allowed and answer.reason
        assert answer.revision_id == reg.test.current_revision_id


def test_test_page_explains_a_current_revision_that_names_the_previous_approval(reg, client):
    first = h.approved(reg)
    replacement = h.approved(reg)
    reg.test.refresh_from_db()
    before = reg.test.current_revision
    assert before.method_id == replacement.pk
    with transaction.atomic():
        imported = TestRevision.objects.create(
            test=reg.test,
            number=before.number + 1,
            method=first,
            content=before.content,
            created_by=reg.keeper,
            reason="Synthetic imported revision.",
        )
        reg.test.current_revision = imported
        reg.test.save(update_fields=["current_revision"])
    answer = h.ask(reg.test)
    assert not answer.allowed and answer.revision_id == imported.pk
    client.force_login(reg.keeper)
    page = client.get(reverse("catalog:test-detail", args=[reg.test.pk]))
    assert page.status_code == 200 and page.context["ordering_note"] == answer.reason
    visible = page.content.decode().partition("<template data-vr-documentation-source>")[0]
    assert answer.reason in unescape(visible)
