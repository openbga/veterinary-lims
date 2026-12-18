"""Ordering decisions across the synthetic method and test revision history."""

import runpy
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, time, timedelta
from html import unescape
from pathlib import Path
from threading import Event
from zoneinfo import ZoneInfo

import pytest
from django.db import connection, transaction
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from catalog import methods
from catalog.lab_tests import update_test
from catalog.models import TestRevision

from . import method_helpers as h

reg = h.reg


@pytest.mark.parametrize(("env", "allowed"), [(None, False), ("false", False), ("true", True)])
def test_deployment_detects_the_obsolete_ordering_setting_at_startup(monkeypatch, env, allowed):
    if env is None:
        monkeypatch.delenv("ORDER_TESTS_WITHOUT_METHOD", raising=False)
    else:
        monkeypatch.setenv("ORDER_TESTS_WITHOUT_METHOD", env)
    root = Path(__file__).resolve().parents[2]
    release = runpy.run_path(str(root / "config" / "settings.py"))
    assert release["ORDER_TESTS_WITHOUT_METHOD"] is allowed


def saved_revision(test):
    test.refresh_from_db()
    return test.current_revision


def change_content(reg, name):
    reg.test.refresh_from_db()
    update_test(
        actor=reg.keeper,
        test_id=reg.test.pk,
        expected_revision=reg.test.revision,
        name=name,
        reason="Update the synthetic test label",
    )
    return saved_revision(reg.test)


@pytest.mark.django_db
@pytest.mark.parametrize("allow_unregistered", [True, False])
def test_orderability_and_frozen_method_across_the_register_lifecycle(
    reg, settings, allow_unregistered
):
    settings.ORDER_TESTS_WITHOUT_METHOD = allow_unregistered
    first_revision = saved_revision(reg.test)
    answer = h.ask(reg.test)
    # The old deployment switch is informational only. All orders require approval.
    assert not answer.allowed
    assert "none has been recorded" in answer.reason
    assert answer.method is None and answer.revision_id == first_revision.pk

    first = h.developing(reg)
    answer = h.ask(reg.test)
    assert not answer.allowed and "development" in answer.reason
    first = h.approve(reg.approver, first)
    with_method = saved_revision(reg.test)
    assert with_method.content == first_revision.content
    assert with_method.method_id == first.pk
    assert h.ask(reg.test, first.approved_on).method.pk == first.pk
    yesterday = h.ask(reg.test, first.approved_on - timedelta(days=1))
    assert not yesterday.allowed and first.approved_on.isoformat() in yesterday.reason

    after_edit = change_content(reg, "Synthetic revised label")
    assert after_edit.method_id == first.pk
    second = h.developing(reg)
    assert h.ask(reg.test).method.pk == first.pk
    h.approve(reg.approver2, second, replaces=first.pk)
    replacement_revision = saved_revision(reg.test)
    answer = h.ask(reg.test)
    assert answer.allowed and answer.revision_id == replacement_revision.pk
    assert replacement_revision.method_id == answer.method.pk == second.pk

    h.retire(reg.keeper, second)
    assert saved_revision(reg.test).pk == replacement_revision.pk
    refused = h.ask(reg.test)
    assert not refused.allowed and "retired" in refused.reason
    without_method = change_content(reg, "Synthetic label after retirement")
    assert without_method.method_id is None
    assert list(reg.test.revisions.order_by("number").values_list("method_id", flat=True)) == [
        None,
        first.pk,
        first.pk,
        second.pk,
        None,
    ]


@pytest.mark.django_db
@pytest.mark.parametrize("allow_unregistered", [True, False])
def test_orderable_returns_its_reason_when_the_revision_names_an_older_method(
    reg, settings, allow_unregistered
):
    settings.ORDER_TESTS_WITHOUT_METHOD = allow_unregistered
    first = h.approved(reg)
    second = h.approved(reg)
    current = saved_revision(reg.test)
    assert current.method_id == second.pk
    # Model a committed import referencing an earlier method of the same test.
    # Both foreign keys and the existing newest-revision rule remain valid.
    with transaction.atomic():
        imported = TestRevision.objects.create(
            test=reg.test,
            number=current.number + 1,
            method=first,
            content=current.content,
            created_by=reg.keeper,
            reason="Synthetic import",
        )
        reg.test.current_revision = imported
        reg.test.save(update_fields=["current_revision"])
        with connection.cursor() as cursor:
            cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
    answer = h.ask(reg.test)
    assert not answer.allowed and answer.reason.strip()
    assert answer.revision_id == imported.pk


@pytest.mark.django_db
def test_test_detail_explains_the_ordering_refusal_after_a_laboratory_zone_change(
    reg, settings, monkeypatch, client
):
    candidate = h.developing(reg)
    instant = datetime.combine(h.db_today(), time(1, 30), UTC)
    monkeypatch.setattr(timezone, "now", lambda: instant)
    settings.TIME_ZONE = "UTC"
    approved = h.approve(reg.approver, candidate)
    settings.TIME_ZONE = "America/New_York"
    assert instant.astimezone(ZoneInfo(settings.TIME_ZONE)).date() < approved.approved_on
    answer = h.ask(reg.test)
    assert not answer.allowed and answer.reason
    client.force_login(reg.keeper)
    page = client.get(reverse("catalog:test-detail", args=[reg.test.pk]))
    assert page.status_code == 200
    # The panel's stated purpose is to give staff the reason a test cannot be ordered.
    visible = unescape(page.content.decode().split("<template data-vr-documentation-source>")[0])
    assert page.context["ordering_note"] and page.context["ordering_note"] in visible


@pytest.mark.django_db
def test_order_reader_holds_test_before_methods_in_id_order(reg):
    first = h.approved(reg)
    second = h.developing(reg)
    with transaction.atomic(), CaptureQueriesContext(connection) as statements:
        assert methods.orderable(reg.test).allowed
    locks = [item["sql"] for item in statements if "FOR SHARE" in item["sql"]]
    assert len(locks) == 2
    assert '"catalog_test"' in locks[0] and '"catalog_method"' in locks[1]
    assert 'ORDER BY "id"' in locks[1] and first.pk < second.pk


@pytest.mark.django_db(transaction=True)
def test_default_order_day_is_current_after_waiting_for_a_midnight_approval(
    reg, monkeypatch, settings
):
    candidate = h.developing(reg)
    settings.TIME_ZONE = "UTC"
    midnight = datetime.combine(h.db_today(), time.min, UTC)
    before, after = midnight - timedelta(microseconds=1), midnight
    next_day, locking = Event(), Event()
    monkeypatch.setattr(timezone, "now", lambda: after if next_day.is_set() else before)

    def reader():
        def observe(execute, sql, params, many, context):
            if "FOR SHARE" in sql and '"catalog_test"' in sql:
                locking.set()
            return execute(sql, params, many, context)

        with transaction.atomic(), connection.execute_wrapper(observe):
            return methods.orderable(reg.test.pk)

    with ThreadPoolExecutor(max_workers=1) as pool:
        with transaction.atomic():
            type(reg.test).objects.select_for_update().get(pk=reg.test.pk)
            result = h.other_thread(pool, reader)
            assert locking.wait(30), "The reader did not reach its test lock"
            next_day.set()
            approved = h.approve(reg.approver, candidate)
            assert approved.approved_on == after.date()
        answer = result.result(timeout=30)
    assert answer.allowed, answer.reason
    assert answer.method.pk == approved.pk
