"""Ordered tests, and the accession's in-progress status.

An order (OrderedTest) is one test of the catalog on one specimen of an accession, with the test
revision it was made against, its priority, who asked for it and, when it was ordered outside the
catalog's rule, why. A specimen has at most one order of a test that is not cancelled (a partial
unique index). The accession's status gains "in progress", which it takes once one of its orders
has results (accessions.orders.follow_orders).

Reversing this migration is refused while any record of the accessions app, or any audit event of
one, exists (GUARD).
"""

import django.db.models.deletion
import django.utils.timezone
from django.conf import settings
from django.db import migrations, models

# Refuse the reverse while any record of the accessions app is kept, not only this migration's own:
# the app is never left part-way down (0002's and 0004's guards refuse the same, later). First hold
# every table of the app, in the order its writers take them (a writer under way finishes first,
# and none starts), then look. Plain SQL, self-contained; the last operation, so the first run on
# the way down.
GUARD = """
DO $$
BEGIN
    LOCK TABLE accessions_accession, accessions_subject, accessions_accessionsettings,
        accessions_accessioncounter, accessions_rejectionreason, accessions_specimen,
        accessions_orderedtest
        IN ACCESS EXCLUSIVE MODE;
    IF EXISTS (SELECT 1 FROM accessions_accession)
        OR EXISTS (SELECT 1 FROM accessions_subject)
        OR EXISTS (SELECT 1 FROM accessions_accessionsettings)
        OR EXISTS (SELECT 1 FROM accessions_accessioncounter)
        OR EXISTS (SELECT 1 FROM accessions_rejectionreason)
        OR EXISTS (SELECT 1 FROM accessions_specimen)
        OR EXISTS (SELECT 1 FROM accessions_orderedtest)
        OR EXISTS (SELECT 1 FROM core_auditevent WHERE object_type LIKE 'accessions.%')
    THEN
        RAISE EXCEPTION 'Accession records or their history exist (accessions, their animals, '
            'specimens, ordered tests, rejection reasons, the numbering settings or counter): '
            'this migration is not reversed while they are kept. Nothing of the accessions app '
            'was changed; a migration of another app unapplied before this refusal is applied '
            'again by running "manage.py migrate".' USING ERRCODE = 'check_violation';
    END IF;
END;
$$;
"""


class Migration(migrations.Migration):
    dependencies = [
        ("accessions", "0004_specimen_database_rules"),
        ("catalog", "0004_test_catalog_rules"),
        ("clients", "0002_database_rules"),
        ("core", "0001_initial"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="OrderedTest",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                (
                    "priority",
                    models.CharField(
                        choices=[("routine", "Routine"), ("stat", "STAT")],
                        default="routine",
                        max_length=10,
                    ),
                ),
                (
                    "requested_by",
                    models.CharField(
                        choices=[
                            ("submitter", "The submitter, on the submission form"),
                            ("laboratory", "The laboratory"),
                        ],
                        default="submitter",
                        max_length=20,
                        verbose_name="Asked for by",
                    ),
                ),
                (
                    "outside_rule",
                    models.BooleanField(
                        default=False,
                        editable=False,
                        help_text="The catalog did not offer the test for the animal's species, or the test does not accept the specimen's type, when it was ordered.",
                        verbose_name="Ordered outside the catalog's rule",
                    ),
                ),
                (
                    "outside_reason",
                    models.TextField(
                        blank=True,
                        editable=False,
                        help_text="Why the test is run although the catalog does not offer it here. Do not repeat a person's name or contact details here; it is kept in the record's history.",
                        max_length=2000,
                        verbose_name="Reason for ordering outside the catalog's rule",
                    ),
                ),
                (
                    "status",
                    models.CharField(
                        choices=[
                            ("ordered", "Ordered"),
                            ("in_progress", "In progress"),
                            ("complete", "Complete"),
                            ("reviewed", "Reviewed"),
                            ("cancelled", "Cancelled"),
                        ],
                        default="ordered",
                        editable=False,
                        max_length=20,
                    ),
                ),
                (
                    "cancel_reason",
                    models.TextField(
                        blank=True, editable=False, verbose_name="Reason for cancelling"
                    ),
                ),
                ("cancelled_at", models.DateTimeField(blank=True, editable=False, null=True)),
                ("revision", models.PositiveIntegerField(default=1)),
                (
                    "ordered_at",
                    models.DateTimeField(default=django.utils.timezone.now, editable=False),
                ),
            ],
            options={
                "verbose_name": "ordered test",
                "ordering": ["accession", "specimen", "pk"],
            },
        ),
        migrations.RemoveConstraint(
            model_name="accession",
            name="accession_status_value",
        ),
        migrations.AlterField(
            model_name="accession",
            name="status",
            field=models.CharField(
                choices=[
                    ("received", "Received"),
                    ("in_progress", "In progress"),
                    ("cancelled", "Cancelled"),
                ],
                default="received",
                editable=False,
                max_length=20,
            ),
        ),
        migrations.AddConstraint(
            model_name="accession",
            constraint=models.CheckConstraint(
                condition=models.Q(("status__in", ["received", "in_progress", "cancelled"])),
                name="accession_status_value",
                violation_error_message="Choose a status from the list.",
            ),
        ),
        migrations.AddField(
            model_name="orderedtest",
            name="accession",
            field=models.ForeignKey(
                editable=False,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="orders",
                to="accessions.accession",
            ),
        ),
        migrations.AddField(
            model_name="orderedtest",
            name="cancelled_by",
            field=models.ForeignKey(
                blank=True,
                editable=False,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="+",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AddField(
            model_name="orderedtest",
            name="ordered_by",
            field=models.ForeignKey(
                editable=False,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="+",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AddField(
            model_name="orderedtest",
            name="specimen",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.PROTECT,
                related_name="orders",
                to="accessions.specimen",
            ),
        ),
        migrations.AddField(
            model_name="orderedtest",
            name="test",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.PROTECT, related_name="+", to="catalog.test"
            ),
        ),
        migrations.AddField(
            model_name="orderedtest",
            name="test_revision",
            field=models.ForeignKey(
                editable=False,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="+",
                to="catalog.testrevision",
                verbose_name="test revision ordered",
            ),
        ),
        migrations.AddIndex(
            model_name="orderedtest",
            index=models.Index(
                condition=models.Q(("status__in", ("ordered", "in_progress"))),
                fields=["status", "accession"],
                name="orderedtest_open_idx",
            ),
        ),
        migrations.AddConstraint(
            model_name="orderedtest",
            constraint=models.UniqueConstraint(
                condition=models.Q(("status", "cancelled"), _negated=True),
                fields=("specimen", "test"),
                name="orderedtest_one_open_per_specimen",
                violation_error_message="This test is already ordered on this specimen.",
            ),
        ),
        migrations.AddConstraint(
            model_name="orderedtest",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    ("status__in", ["ordered", "in_progress", "complete", "reviewed", "cancelled"])
                ),
                name="orderedtest_status_value",
                violation_error_message="Choose a status from the list.",
            ),
        ),
        migrations.AddConstraint(
            model_name="orderedtest",
            constraint=models.CheckConstraint(
                condition=models.Q(("priority__in", ["routine", "stat"])),
                name="orderedtest_priority_value",
                violation_error_message="Choose routine or STAT.",
            ),
        ),
        migrations.AddConstraint(
            model_name="orderedtest",
            constraint=models.CheckConstraint(
                condition=models.Q(("requested_by__in", ["submitter", "laboratory"])),
                name="orderedtest_requested_by_value",
                violation_error_message="Choose who asked for the test.",
            ),
        ),
        migrations.AddConstraint(
            model_name="orderedtest",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(
                        (
                            "outside_reason__regex",
                            "[^\\u0009\\u000a\\u000b\\u000c\\u000d\\u001c\\u001d\\u001e\\u001f\\u0020\\u0085\\u00a0\\u1680\\u2000\\u2001\\u2002\\u2003\\u2004\\u2005\\u2006\\u2007\\u2008\\u2009\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000]",
                        ),
                        ("outside_rule", True),
                    ),
                    models.Q(("outside_reason", ""), ("outside_rule", False)),
                    _connector="OR",
                ),
                name="orderedtest_outside_with_reason",
                violation_error_message="A test ordered outside the catalog's rule records why; one inside it records no reason.",
            ),
        ),
        migrations.AddConstraint(
            model_name="orderedtest",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(
                        ("cancelled_at__isnull", False),
                        ("cancelled_by__isnull", False),
                        ("status", "cancelled"),
                        (
                            "cancel_reason__regex",
                            "[^\\u0009\\u000a\\u000b\\u000c\\u000d\\u001c\\u001d\\u001e\\u001f\\u0020\\u0085\\u00a0\\u1680\\u2000\\u2001\\u2002\\u2003\\u2004\\u2005\\u2006\\u2007\\u2008\\u2009\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000]",
                        ),
                    ),
                    models.Q(
                        models.Q(("status", "cancelled"), _negated=True),
                        ("cancel_reason", ""),
                        ("cancelled_at__isnull", True),
                        ("cancelled_by__isnull", True),
                    ),
                    _connector="OR",
                ),
                name="orderedtest_cancelled_with_reason",
                violation_error_message="A cancelled order records who cancelled it, when and why.",
            ),
        ),
        migrations.RunSQL(migrations.RunSQL.noop, GUARD),
    ]
