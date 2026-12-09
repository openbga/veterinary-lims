"""The reverse of terminology 0001_initial drops the code map table and its rules, so it is refused
while any map, or any audit event of a map or of a map import, exists (the migration's
REFUSE_WHILE_KEPT, the first operation of the reverse). An empty database reverses cleanly and
applies again.

These tests migrate the test database; each always migrates it forward again in a `finally`.
Synthetic data only.
"""

from datetime import timedelta

import pytest
from django.core.exceptions import ValidationError
from django.db import DatabaseError, connection
from django.db.migrations.executor import MigrationExecutor

from core.models import AuditEvent
from terminology import services
from terminology.models import CodeMap

pytestmark = pytest.mark.django_db(transaction=True)

REFUSED = "terminology.0001_initial cannot be unapplied"
RULE_FUNCTION = "terminology_codemap_rules"
TRIGGERS = {"terminology_codemap_rules", "terminology_codemap_is_kept"}


def migrate(targets=None):
    executor = MigrationExecutor(connection)
    executor.loader.build_graph()
    executor.migrate(targets or executor.loader.graph.leaf_nodes())


def unapply():
    migrate([("terminology", None)])


def applied():
    with connection.cursor() as cursor:
        cursor.execute("SELECT name FROM django_migrations WHERE app = 'terminology' ORDER BY name")
        return [row[0] for row in cursor.fetchall()]


def has_table():
    return "terminology_codemap" in connection.introspection.table_names()


def triggers():
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT tgname FROM pg_trigger WHERE NOT tgisinternal "
            "AND tgrelid::regclass::text = 'terminology_codemap'"
        )
        return {row[0] for row in cursor.fetchall()}


def has_function():
    with connection.cursor() as cursor:
        cursor.execute("SELECT count(*) FROM pg_proc WHERE proname = %s", [RULE_FUNCTION])
        return cursor.fetchone()[0] == 1


def assert_still_applied():
    assert applied() == ["0001_initial"]
    assert has_table() and has_function() and triggers() == TRIGGERS


def audit_event(actor, object_type, object_id="1", action="x"):
    return AuditEvent.objects.create(
        actor=actor, action=action, object_type=object_type, object_id=object_id
    )


def test_the_reverse_is_refused_while_a_map_exists(keeper, add_map):
    code_map = add_map()
    try:
        with pytest.raises(DatabaseError, match=REFUSED):
            unapply()
        assert_still_applied()
        assert CodeMap.objects.get().pk == code_map.pk
        assert AuditEvent.objects.filter(object_type="terminology.codemap").count() == 1
        # The message says what to do.
        with pytest.raises(DatabaseError, match="manage.py migrate"):
            unapply()
    finally:
        migrate()


def test_the_reverse_is_refused_while_only_a_codemap_audit_event_exists(keeper):
    """No map row (as after the demonstration's reset empties the table), the history kept: a
    table made again would number its maps from 1 and the old events would name them."""
    audit_event(keeper, "terminology.codemap", object_id="7", action="codemap.created")
    try:
        assert not CodeMap.objects.exists()
        with pytest.raises(DatabaseError, match=REFUSED):
            unapply()
        assert_still_applied()
        assert AuditEvent.objects.filter(object_type="terminology.codemap").count() == 1
    finally:
        migrate()


def test_the_reverse_is_refused_while_only_an_import_audit_event_exists(keeper):
    audit_event(keeper, "terminology.import", object_id="a" * 64, action="codemap.file_imported")
    try:
        assert not CodeMap.objects.exists()
        with pytest.raises(DatabaseError, match=REFUSED):
            unapply()
        assert_still_applied()
    finally:
        migrate()


def test_the_reverse_is_refused_after_the_rows_were_emptied_and_history_kept(keeper, add_map):
    add_map()
    with connection.cursor() as cursor:
        cursor.execute("TRUNCATE terminology_codemap")  # as reset_demo and the test flush do
    try:
        assert not CodeMap.objects.exists()
        assert AuditEvent.objects.filter(object_type="terminology.codemap").exists()
        with pytest.raises(DatabaseError, match=REFUSED):
            unapply()
        assert_still_applied()
    finally:
        migrate()


def test_the_events_of_other_apps_do_not_keep_the_migration(keeper):
    """A guard sees only its own app (by design): an event of another object type is no reason."""
    audit_event(keeper, "catalog.section")
    audit_event(keeper, "terminology.other")
    try:
        unapply()
        assert applied() == []
        assert not has_table() and not has_function() and not triggers()
    finally:
        migrate()
    assert_still_applied()


def test_an_empty_database_reverses_and_applies_again(keeper, day):
    try:
        assert_still_applied()
        unapply()
        assert applied() == []
        assert not has_table()
        assert not has_function()
        assert not triggers()
        migrate()
        assert_still_applied()
        # The rules work again: a map is added and the overlap rule holds.
        first = services.create_map(
            actor=keeper,
            local_kind="species",
            local_code="DOG",
            system="Example terms",
            code="EX-1",
            valid_from=day - timedelta(days=30),
        )
        assert first.pk
        with pytest.raises(ValidationError, match="already has a map"):
            services.create_map(
                actor=keeper,
                local_kind="species",
                local_code="DOG",
                system="EXAMPLE TERMS",
                code="EX-2",
                valid_from=day,
            )
    finally:
        migrate()
    assert_still_applied()


def test_after_a_refusal_nothing_was_dropped_and_the_maps_still_work(keeper, add_map, day):
    add_map()
    try:
        with pytest.raises(DatabaseError, match=REFUSED):
            unapply()
        migrate()  # forward again: nothing to do
        other = add_map(local_code="CAT", code="EX-2")
        assert other.pk
        assert CodeMap.objects.count() == 2
        assert triggers() == TRIGGERS
    finally:
        migrate()
