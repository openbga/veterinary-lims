"""The reverse of the method register's migrations (0021 tables, 0022 rules): each refuses while any
method, evidence record, correction, file attached to evidence, or audit event of one exists (each
alone is enough, and TRUNCATE leaves audit events); 0022 refuses first so the tables never lose
their rules; an empty database unapplies to 0020 and applies again; each guard waits for an open
writer and is then refused. Every test restores the latest catalog migration. Synthetic data."""

import importlib
from concurrent.futures import ThreadPoolExecutor

import pytest
from django.db import DatabaseError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.db.migrations.recorder import MigrationRecorder

from attachments.models import Attachment
from catalog.method_models import Method
from core.models import AuditEvent

from . import method_helpers as helpers
from .method_helpers import (
    approved,
    blocked,
    developing,
    other_thread,
    raw,
    raw_correction,
    raw_evidence,
    raw_method,
    record,
)

reg = helpers.reg
pytestmark = pytest.mark.django_db(transaction=True)

LATEST = "0022_method_register_rules"
APPLIED = [("catalog", LATEST)]
BEFORE_RULES = [("catalog", "0021_method_register")]
BEFORE = [("catalog", "0020_susceptibility")]
TABLES = {"catalog_method", "catalog_methodevidence", "catalog_methodcorrection"}
RULES = {
    "catalog_method_is_written_in_development",
    "catalog_method_is_fixed",
    "catalog_method_is_kept",
    "catalog_methodevidence_is_dated",
    "catalog_methodevidence_is_fixed",
    "catalog_methodevidence_is_kept",
    "catalog_methodcorrection_is_kept",
    "catalog_testrevision_names_own_method",
}
CANNOT = "cannot be unapplied"


def migrate(targets):
    executor = MigrationExecutor(connection)
    executor.loader.build_graph()
    executor.migrate(targets)


def rules():
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT tgname FROM pg_trigger WHERE NOT tgisinternal AND tgname = ANY(%s)",
            [sorted(RULES)],
        )
        return {row[0] for row in cursor.fetchall()}


def tables():
    return TABLES & set(connection.introspection.table_names())


def revision_has_method_column():
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT 1 FROM information_schema.columns "
            "WHERE table_name = 'catalog_testrevision' AND column_name = 'method_id'"
        )
        return cursor.fetchone() is not None


def applied_names():
    return {
        name for app, name in MigrationRecorder(connection).applied_migrations() if app == "catalog"
    }


def guard(name):
    """The reverse guard of catalog migration `name`, as its SQL."""
    return importlib.import_module(f"catalog.migrations.{name}").REFUSE_WHILE_KEPT


def run_guard(name):
    with transaction.atomic(), connection.cursor() as cursor:
        cursor.execute(guard(name))


def without_method_rows():
    """Leave the evidence or correction alone in the rollback-only test transaction.
    No orphan can commit. The deferred references and the deletion guard are restored on
    rollback, without needing privileges over PostgreSQL's own triggers."""
    with connection.cursor() as cursor:
        cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
        cursor.execute("SET CONSTRAINTS ALL DEFERRED")
        cursor.execute("ALTER TABLE catalog_method DISABLE TRIGGER catalog_method_is_kept")
        cursor.execute("DELETE FROM catalog_method")
        assert not Method.objects.exists()


def keep_method(reg):
    raw_method(reg)


def keep_evidence(reg):
    raw_evidence(reg, raw_method(reg))
    without_method_rows()


def keep_correction(reg):
    raw_correction(reg, raw_method(reg), 2, past_rules=True)
    without_method_rows()


def keep_attachment(reg):
    Attachment.objects.create(
        owner_type="catalog.methodevidence",
        owner_id="1",
        original_name="report.pdf",
        extension="pdf",
        content_type="application/pdf",
        size=10,
        sha256="0" * 64,
        uploaded_by=reg.keeper,
    )


def keeper_of_audit(object_type):
    def keep(reg):
        AuditEvent.objects.create(
            actor=reg.keeper, action="synthetic.kept", object_type=object_type, object_id="1"
        )

    return keep


def keep_everything(reg):
    method = approved(reg)
    method.refresh_from_db()
    raw_correction(reg, method.pk, method.revision + 1, past_rules=True)


KEPT = {
    "a method": keep_method,
    "an evidence record": keep_evidence,
    "a correction": keep_correction,
    "a file attached to evidence": keep_attachment,
    "an audit event of a method": keeper_of_audit("catalog.method"),
    "an audit event of evidence": keeper_of_audit("catalog.methodevidence"),
    "an audit event of a correction": keeper_of_audit("catalog.methodcorrection"),
    "all of them, through the services": keep_everything,
}


@pytest.mark.parametrize("kept", sorted(KEPT))
@transaction.atomic
def test_unapplying_refuses_while_anything_of_the_register_is_kept(reg, kept):
    KEPT[kept](reg)
    try:
        # 0022 refuses first, so a refused unapply never leaves the tables without their rules.
        with pytest.raises(DatabaseError, match=f"0022_method_register_rules {CANNOT}"):
            migrate(BEFORE)
        assert rules() == RULES and tables() == TABLES and revision_has_method_column()
        assert {"0021_method_register", LATEST} <= applied_names()
        for name in ("0021_method_register", LATEST):
            with pytest.raises(DatabaseError, match=f"{name} {CANNOT}"):
                run_guard(name)
        with pytest.raises(DatabaseError, match="manage.py migrate"):
            migrate(BEFORE)
    finally:
        migrate(APPLIED)
    assert rules() == RULES and tables() == TABLES
    transaction.set_rollback(True)


def test_the_history_alone_is_enough_after_truncate(reg):
    """reset_demo empties the tables with TRUNCATE, which leaves the audit events: ids would be
    reused by new records, so the unapply is refused."""
    method = developing(reg)
    raw("TRUNCATE catalog_method, catalog_methodevidence, catalog_methodcorrection CASCADE")
    assert not Method.objects.exists()
    assert AuditEvent.objects.filter(object_type="catalog.method", object_id=str(method.pk))
    try:
        with pytest.raises(DatabaseError, match=f"0022_method_register_rules {CANNOT}"):
            migrate(BEFORE)
        assert rules() == RULES
    finally:
        migrate(APPLIED)


def test_an_empty_database_unapplies_to_0020_and_applies_again(reg):
    try:
        migrate(BEFORE_RULES)  # only the rules go
        assert tables() == TABLES and not rules()
        migrate(BEFORE)
        assert not tables() and not revision_has_method_column() and not rules()
        assert not {"0021_method_register", LATEST} & applied_names()
    finally:
        migrate(APPLIED)
    assert tables() == TABLES and rules() == RULES and revision_has_method_column()
    # The rules are in force again.
    method = developing(reg)
    with pytest.raises(DatabaseError, match="keeps every record"):
        raw("DELETE FROM catalog_method WHERE id = %s", [method.pk])


@pytest.mark.parametrize("name", ["0021_method_register", LATEST])
def test_each_guard_passes_an_empty_database(name):
    run_guard(name)


@pytest.mark.parametrize("reverse", ["unapply", "0021_method_register", LATEST])
def test_an_unapply_waits_for_an_open_writer_and_is_then_refused(reg, reverse):
    """Each guard locks the tables it checks before counting: a method recorded in a transaction
    open when the unapply starts is seen once it commits, and nothing is dropped. Run through
    migrate (0022's guard refuses first) and each guard on its own."""
    holder = helpers.Holder()

    def unapply():
        if reverse == "unapply":
            migrate(BEFORE)
        else:
            run_guard(reverse)

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            writing = other_thread(pool, holder(lambda: record(reg.keeper, reg.test)))
            assert holder.held.wait(15)
            reversing = other_thread(pool, unapply)
            assert blocked(reversing)  # waits for the writer's open transaction
            holder.release()
            writing.result(15)
            with pytest.raises(DatabaseError, match=CANNOT):
                reversing.result(30)
        assert Method.objects.count() == 1
        assert tables() == TABLES and rules() == RULES
    finally:
        migrate(APPLIED)
