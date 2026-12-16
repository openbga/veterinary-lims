"""Run today's fixture writers on the exact pre-titre schema in migration rehearsals."""

from contextlib import ExitStack, contextmanager
from io import StringIO
from unittest.mock import patch

from django.core.management import call_command
from django.db import connection
from django.db.migrations.recorder import MigrationRecorder

from catalog.models import Component


@contextmanager
def before_titres(models, added):
    """Use only the predecessor's columns for ordinary fixture reads and writes.

    The services take current model instances, including related users and orders.
    Limit Django's projection to the actual columns while they run. No DDL, no
    replacement of services or triggers, and no allowances for unrelated drift.
    """
    with ExitStack() as scope, connection.cursor() as cursor:
        for model in models:
            options = model._meta
            columns = {
                column.name
                for column in connection.introspection.get_table_description(
                    cursor, options.db_table
                )
            }
            current = {field.column for field in options.concrete_fields}
            if columns == current:
                continue
            # The immediately following release adds only the calculation copy.
            # Check all columns exactly on each side of the titre release.
            applied = MigrationRecorder(connection).applied_migrations()
            titre_migration = {
                "catalog": "0009_titre_settings",
                "results": "0005_titre_results",
            }[options.app_label]
            missing = {"calculation"}
            if (options.app_label, titre_migration) not in applied:
                missing.update(added)
            assert columns == current - missing
            # Components read back from an old revision have no calculation.
            # A deferred descriptor would try to fetch that absent column.
            scope.enter_context(patch.object(model, "calculation", None))
            for name in ("concrete_fields", "local_concrete_fields", "db_returning_fields"):
                fields = tuple(f for f in getattr(options, name) if f.column in columns)
                scope.enter_context(patch.object(options, name, fields))
        yield


def before_titre_settings():
    return before_titres((Component,), {"titre"})


def restore_results_at_interval_release():
    """Interval rehearsals need the results tables without applying any later catalog migration."""
    call_command("migrate", "results", "0004", interactive=False, verbosity=0, stdout=StringIO())
    applied = MigrationRecorder(connection).applied_migrations()
    assert max(name for app, name in applied if app == "catalog") == "0006_reference_interval_rules"
    assert max(name for app, name in applied if app == "results") == "0004_review_database_rules"
