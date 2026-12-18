"""Run today's fixture writers on the exact pre-titre schema in migration rehearsals."""

from contextlib import ExitStack, contextmanager
from io import StringIO
from unittest.mock import patch

from django.core.management import call_command
from django.db import connection
from django.db.migrations.recorder import MigrationRecorder

from catalog.interval_models import ReferenceInterval
from catalog.models import Component, TestRevision


@contextmanager
def before_titres(models, added):
    """Use only the predecessor's columns for ordinary fixture reads and writes.

    The services take current model instances, including related users and orders.
    Limit Django's projection to the actual columns while they run. No DDL, no
    replacement of services or triggers, and no allowances for unrelated drift.
    """
    with ExitStack() as scope, connection.cursor() as cursor:
        applied = MigrationRecorder(connection).applied_migrations()
        if ("results", "0009_narrative") not in applied:
            scope.enter_context(patch("results.narrative_seed.seed_narrative", return_value=None))
        if ("results", "0010_order_images") not in applied:
            from results.models import OrderFileRevision

            # No image rows or examples exist on a pre-image installation.
            scope.enter_context(patch("results.narrative_seed.seed_images", return_value=None))
            scope.enter_context(
                patch.object(
                    OrderFileRevision.objects,
                    "filter",
                    return_value=OrderFileRevision.objects.none(),
                )
            )
        if ("results", "0011_necropsy_cases") not in applied:
            from accessions.order_models import OrderedTest
            from results.case_models import NecropsyCase

            # An order could have no case or signed summary on this predecessor.
            scope.enter_context(patch.object(OrderedTest, "necropsy_case", new_callable=property))
            scope.enter_context(patch.object(NecropsyCase, "objects", NecropsyCase.objects.none()))
        if ("results", "0013_susceptibility") not in applied or (
            "catalog",
            "0020_susceptibility",
        ) not in applied:
            # No breakpoints, susceptibility kinds or copies exist on this predecessor.
            scope.enter_context(
                patch("results.susceptibility_seed.seed_susceptibility", return_value=None)
            )
        if ("results", "0012_pathology_assignments") not in applied:
            # The dashboard's additional demo order is assigned in the same transaction.
            scope.enter_context(patch("results.pathology_seed.seed_pathology", return_value=None))
        if ("reports", "0009_necropsy_cases") not in applied:
            from reports.models import ReportedOrder

            scope.enter_context(
                patch("reports.case_records._reported", return_value=ReportedOrder.objects.none())
            )
        if ("catalog", "0021_method_register") not in applied and (
            "catalog",
            "0003_test_catalog",
        ) in applied:
            scope.enter_context(patch("catalog.revisions.approved_method_id", return_value=None))
            scope.enter_context(patch("catalog.demo_methods.seed_methods", return_value=None))
            scope.enter_context(patch("accessions.orders.method_refusals", return_value={}))
            models = (*models, TestRevision)
        for model in models:
            if (
                model._meta.label == "reports.ReportedOrder"
                and ("reports", "0001_reports") not in applied
            ):
                continue
            if (
                model._meta.label == "reports.Amendment"
                and ("reports", "0004_amended_reports") not in applied
            ):
                continue
            if model._meta.label == "results.Review":
                if ("results", "0003_review_and_completion") not in applied:
                    continue
                if ("results", "0009_narrative") not in applied:
                    scope.enter_context(
                        patch("results.review_selectors.REVIEW_LINKS", ("reviewed_by",))
                    )
            if (
                model is ReferenceInterval
                and ("catalog", "0005_reference_intervals") not in applied
            ):
                continue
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
            # Every gap must match exactly the releases still to be applied.
            missing = set()
            if options.label == "results.Review":
                if ("results", "0009_narrative") not in applied:
                    missing.add("sign_off_id")
                if ("results", "0010_order_images") not in applied:
                    missing.add("image_manifest")
            elif options.label in {"reports.Amendment", "reports.ReportedOrder"}:
                assert ("reports", "0009_necropsy_cases") not in applied
                missing.add(
                    "case_summaries" if options.label == "reports.Amendment" else "case_approval_id"
                )
            elif model is TestRevision:
                missing.add("method_id")
            elif model is ReferenceInterval:
                assert ("catalog", "0011_critical_limits") not in applied
                missing.update({"critical_low", "critical_high"})
                scope.enter_context(patch("catalog.demo_intervals.DEMO_CRITICAL", {}))
            else:
                app = options.app_label
                if app == "catalog" and (app, "0012_culture_lists") not in applied:
                    missing.update({"amount_list_id", "identification_list_id"})
                    scope.enter_context(
                        patch("results.finding_seed.seed_findings", return_value=None)
                    )
                if app == "results" and (app, "0013_susceptibility") not in applied:
                    missing.add("susceptibility")
                if app == "results" and (app, "0009_narrative") not in applied:
                    missing.add("narrative")
                if app == "results" and (app, "0008_culture_findings") not in applied:
                    missing.add("findings")
                if app == "results" and (app, "0007_critical_results") not in applied:
                    missing.update({"critical_low", "critical_high", "critical_flag"})
                calculation = {
                    "catalog": "0010_calculation_settings",
                    "results": "0006_calculated_results",
                }[app]
                if (app, calculation) not in applied:
                    missing.add("calculation")
                titre = {"catalog": "0009_titre_settings", "results": "0005_titre_results"}[app]
                if (app, titre) not in applied:
                    missing.update(added)
            assert columns == current - missing
            # Avoid deferred fetches for absent columns on old fixture records.
            for name in missing:
                scope.enter_context(
                    patch.object(model, name, options.get_field(name).get_default())
                )
            for name in ("concrete_fields", "local_concrete_fields", "db_returning_fields"):
                fields = tuple(f for f in getattr(options, name) if f.column in columns)
                scope.enter_context(patch.object(options, name, fields))
        yield


def before_titre_settings():
    return before_titres((Component, ReferenceInterval), {"titre"})


def restore_results_at_interval_release():
    """Interval rehearsals need the results tables without applying any later catalog migration."""
    call_command("migrate", "results", "0004", interactive=False, verbosity=0, stdout=StringIO())
    applied = MigrationRecorder(connection).applied_migrations()
    assert max(name for app, name in applied if app == "catalog") == "0006_reference_interval_rules"
    assert max(name for app, name in applied if app == "results") == "0004_review_database_rules"
