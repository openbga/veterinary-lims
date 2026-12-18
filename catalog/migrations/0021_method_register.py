"""The method register's tables: methods, their evidence and corrections, and the method each new
test revision names (catalog.method_models).

Unapplying this migration drops the tables and the revisions' method column, but the history of a
method stays (audit events are append-only, and files attached to evidence stay in the attachments
app), and tables made again number their rows from 1: that history would then show on a new
record with the same id. So the reverse is refused while any method, evidence record or correction,
any file attached to evidence, or any audit event of one exists (REFUSE_WHILE_KEPT, the last
operation, so on the reverse it runs first). A test revision names a method only if one exists,
so the column is empty when the reverse goes ahead. An empty database reverses cleanly. Plain SQL
on purpose: nothing here depends on application code that may change later; 0022 copies it.
"""

import django.db.models.deletion
import django.utils.timezone
from django.conf import settings
from django.db import migrations, models

REFUSE_WHILE_KEPT = """
DO $$
BEGIN
    -- The checks below decide from what is committed when the locks are held, which a statement
    -- sees only at READ COMMITTED: at a stricter isolation a row committed after the transaction
    -- began would be missed, so the reverse is refused there.
    IF current_setting('transaction_isolation') NOT IN ('read committed', 'read uncommitted')
    THEN
        RAISE EXCEPTION '% cannot be unapplied at % isolation: run "manage.py migrate catalog" '
            'at READ COMMITTED.', 'catalog.0021_method_register', upper(current_setting('transaction_isolation'))
            USING ERRCODE = 'invalid_transaction_state';
    END IF;
    -- Wait for every transaction writing to these tables, then count what it committed: without
    -- the lock, a method recorded in a transaction still open would not be seen here, the drop
    -- would wait for that transaction and then go ahead with its history left behind. The tables
    -- are locked in the order a writer takes them (the method, its evidence or correction, a
    -- file, then the audit event), so the two never wait for each other in a circle. The
    -- migration's transaction keeps the locks until it ends, so nothing is written between this
    -- check and the drop.
    LOCK TABLE catalog_method, catalog_methodevidence, catalog_methodcorrection,
        attachments_attachment, core_auditevent IN ACCESS EXCLUSIVE MODE;
    IF EXISTS (SELECT 1 FROM catalog_method)
        OR EXISTS (SELECT 1 FROM catalog_methodevidence)
        OR EXISTS (SELECT 1 FROM catalog_methodcorrection)
        OR EXISTS (
            SELECT 1 FROM attachments_attachment WHERE owner_type = 'catalog.methodevidence'
        )
        OR EXISTS (
            SELECT 1 FROM core_auditevent
            WHERE object_type IN (
                'catalog.method', 'catalog.methodevidence', 'catalog.methodcorrection'
            )
        )
    THEN
        RAISE EXCEPTION 'catalog.0021_method_register cannot be unapplied: the database holds '
            'methods, their evidence or files, or the recorded history of one. Dropping the '
            'tables would keep that history and attach it to new records with the same ids. Run '
            '"manage.py migrate catalog" to apply the catalog migrations again.'
            USING ERRCODE = 'object_in_use';
    END IF;
END
$$;
"""


# The register's days and instants are finite: PostgreSQL's 'infinity' and '-infinity' are dates
# and times no record of the laboratory has, and Python has no value for them.
FINITE = """
ALTER TABLE catalog_method ADD CONSTRAINT method_times_finite CHECK (
    isfinite(created_at)
    AND (approved_on IS NULL OR isfinite(approved_on))
    AND (approved_at IS NULL OR isfinite(approved_at))
    AND (retired_on IS NULL OR isfinite(retired_on))
    AND (retired_at IS NULL OR isfinite(retired_at))
);
ALTER TABLE catalog_methodevidence ADD CONSTRAINT methodevidence_times_finite CHECK (
    isfinite(completed_on)
    AND isfinite(recorded_at)
    AND (withdrawn_at IS NULL OR isfinite(withdrawn_at))
);
ALTER TABLE catalog_methodcorrection ADD CONSTRAINT methodcorrection_times_finite CHECK (
    isfinite(corrected_at)
);
"""
FINITE_DROP = """
ALTER TABLE catalog_methodcorrection DROP CONSTRAINT IF EXISTS methodcorrection_times_finite;
ALTER TABLE catalog_methodevidence DROP CONSTRAINT IF EXISTS methodevidence_times_finite;
ALTER TABLE catalog_method DROP CONSTRAINT IF EXISTS method_times_finite;
"""


class Migration(migrations.Migration):
    dependencies = [
        ("attachments", "0002_database_rules"),  # attachments_attachment, which the reverse reads
        ("catalog", "0020_susceptibility"),
        ("core", "0001_initial"),  # core_auditevent, which the reverse reads
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="Method",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                (
                    "version",
                    models.PositiveIntegerField(
                        help_text="1 for a test's first method, then 2, 3, ... It never changes once saved."
                    ),
                ),
                (
                    "name",
                    models.CharField(
                        help_text="A short name for the method, for example Chemistry record A.",
                        max_length=120,
                    ),
                ),
                (
                    "procedure_ref",
                    models.CharField(
                        help_text="The identifier and revision of the laboratory's document, for example EXAMPLE-04 revision 3.",
                        max_length=200,
                        verbose_name="Procedure document",
                    ),
                ),
                (
                    "summary",
                    models.TextField(
                        blank=True,
                        help_text="Optional. Summarize the intended use and scope. Keep procedural details in the referenced document. Do not put a person's details here.",
                        max_length=2000,
                        verbose_name="Principle and scope",
                    ),
                ),
                (
                    "status",
                    models.CharField(
                        choices=[
                            ("development", "In development"),
                            ("approved", "Approved"),
                            ("retired", "Retired"),
                        ],
                        default="development",
                        max_length=12,
                    ),
                ),
                (
                    "is_demo",
                    models.BooleanField(
                        default=False,
                        help_text="Invented by the demonstration seed; pages mark it as a demonstration value.",
                        verbose_name="Demonstration value",
                    ),
                ),
                ("created_at", models.DateTimeField(default=django.utils.timezone.now)),
                (
                    "approved_on",
                    models.DateField(blank=True, null=True, verbose_name="Approved on"),
                ),
                ("approved_at", models.DateTimeField(blank=True, null=True)),
                ("retired_on", models.DateField(blank=True, null=True, verbose_name="Retired on")),
                ("retired_at", models.DateTimeField(blank=True, null=True)),
                (
                    "retired_reason",
                    models.TextField(
                        blank=True, max_length=1000, verbose_name="Reason for retiring"
                    ),
                ),
                ("revision", models.PositiveIntegerField(default=1)),
                (
                    "approved_by",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
                        verbose_name="Approved by",
                    ),
                ),
                (
                    "created_by",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "retired_by",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
                        verbose_name="Retired by",
                    ),
                ),
                (
                    "test",
                    models.ForeignKey(
                        help_text="The test the method performs. It never changes once saved.",
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="methods",
                        to="catalog.test",
                    ),
                ),
            ],
            options={
                "ordering": ["test", "-version"],
            },
        ),
        migrations.AddField(
            model_name="testrevision",
            name="method",
            field=models.ForeignKey(
                blank=True,
                editable=False,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="test_revisions",
                to="catalog.method",
            ),
        ),
        migrations.CreateModel(
            name="MethodCorrection",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                (
                    "revision",
                    models.PositiveIntegerField(
                        help_text="The method's revision this correction made."
                    ),
                ),
                ("before", models.JSONField()),
                ("after", models.JSONField()),
                ("reason", models.TextField(max_length=1000)),
                ("corrected_at", models.DateTimeField(default=django.utils.timezone.now)),
                (
                    "corrected_by",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "method",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="corrections",
                        to="catalog.method",
                    ),
                ),
            ],
            options={
                "ordering": ["method", "-revision"],
            },
        ),
        migrations.CreateModel(
            name="MethodEvidence",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                (
                    "kind",
                    models.CharField(
                        choices=[
                            ("validation", "Validation"),
                            ("verification", "Verification"),
                            ("other", "Other documented evidence"),
                        ],
                        max_length=16,
                    ),
                ),
                (
                    "title",
                    models.CharField(
                        help_text="A short name, for example Verification against the manufacturer's claims.",
                        max_length=160,
                    ),
                ),
                (
                    "report_ref",
                    models.CharField(
                        help_text="The report with its revision, as kept in the laboratory's document system.",
                        max_length=200,
                        verbose_name="Report",
                    ),
                ),
                (
                    "completed_on",
                    models.DateField(
                        help_text="The day the report was completed. Not in the future.",
                        verbose_name="Completed on",
                    ),
                ),
                (
                    "statement",
                    models.TextField(
                        help_text="The report's conclusion about the method's fitness for its intended use, with any conditions. Do not put a person's details here.",
                        max_length=2000,
                        verbose_name="What it shows",
                    ),
                ),
                ("recorded_at", models.DateTimeField(default=django.utils.timezone.now)),
                ("withdrawn_at", models.DateTimeField(blank=True, null=True)),
                ("withdrawal_reason", models.TextField(blank=True, max_length=1000)),
                (
                    "method",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="evidence",
                        to="catalog.method",
                    ),
                ),
                (
                    "recorded_by",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "withdrawn_by",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
            options={
                "verbose_name": "method evidence record",
                "ordering": ["method", "-completed_on", "-pk"],
            },
        ),
        migrations.AddConstraint(
            model_name="method",
            constraint=models.UniqueConstraint(
                fields=("test", "version"),
                name="method_test_version",
                violation_error_message="Another method of this test has this number.",
            ),
        ),
        migrations.AddConstraint(
            model_name="method",
            constraint=models.UniqueConstraint(
                condition=models.Q(("status", "approved")),
                fields=("test",),
                name="method_one_approved",
                violation_error_message="Another method of this test is approved.",
            ),
        ),
        migrations.AddConstraint(
            model_name="method",
            constraint=models.CheckConstraint(
                condition=models.Q(("version__gte", 1)), name="method_version"
            ),
        ),
        migrations.AddConstraint(
            model_name="method",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    (
                        "name__regex",
                        "[^\\u0009\\u000a\\u000b\\u000c\\u000d\\u001c\\u001d\\u001e\\u001f\\u0020\\u0085\\u00a0\\u1680\\u2000\\u2001\\u2002\\u2003\\u2004\\u2005\\u2006\\u2007\\u2008\\u2009\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000]",
                    ),
                    (
                        "procedure_ref__regex",
                        "[^\\u0009\\u000a\\u000b\\u000c\\u000d\\u001c\\u001d\\u001e\\u001f\\u0020\\u0085\\u00a0\\u1680\\u2000\\u2001\\u2002\\u2003\\u2004\\u2005\\u2006\\u2007\\u2008\\u2009\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000]",
                    ),
                ),
                name="method_stated",
                violation_error_message="Give the method's name and procedure document.",
            ),
        ),
        migrations.AddConstraint(
            model_name="method",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(
                        ("approved_at__isnull", True),
                        ("approved_by__isnull", True),
                        ("approved_on__isnull", True),
                        ("status", "development"),
                    ),
                    models.Q(
                        models.Q(("status", "development"), _negated=True),
                        ("approved_at__isnull", False),
                        ("approved_by__isnull", False),
                        ("approved_on__isnull", False),
                    ),
                    models.Q(
                        ("approved_at__isnull", True),
                        ("approved_by__isnull", True),
                        ("approved_on__isnull", True),
                        ("status", "retired"),
                    ),
                    _connector="OR",
                ),
                name="method_approval_complete",
                violation_error_message="An approved method names who approved it and when; a method in development names neither.",
            ),
        ),
        migrations.AddConstraint(
            model_name="method",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(
                        models.Q(("status", "retired"), _negated=True),
                        ("retired_at__isnull", True),
                        ("retired_by__isnull", True),
                        ("retired_on__isnull", True),
                        ("retired_reason", ""),
                    ),
                    models.Q(
                        models.Q(
                            (
                                "retired_reason__regex",
                                "[^\\u0009\\u000a\\u000b\\u000c\\u000d\\u001c\\u001d\\u001e\\u001f\\u0020\\u0085\\u00a0\\u1680\\u2000\\u2001\\u2002\\u2003\\u2004\\u2005\\u2006\\u2007\\u2008\\u2009\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000]",
                            )
                        ),
                        ("retired_at__isnull", False),
                        ("retired_by__isnull", False),
                        ("retired_on__isnull", False),
                        ("status", "retired"),
                    ),
                    _connector="OR",
                ),
                name="method_retirement_complete",
                violation_error_message="A retired method names who retired it, when and why.",
            ),
        ),
        migrations.AddConstraint(
            model_name="methodcorrection",
            constraint=models.UniqueConstraint(
                fields=("method", "revision"), name="methodcorrection_method_revision"
            ),
        ),
        migrations.AddConstraint(
            model_name="methodcorrection",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    (
                        "reason__regex",
                        "[^\\u0009\\u000a\\u000b\\u000c\\u000d\\u001c\\u001d\\u001e\\u001f\\u0020\\u0085\\u00a0\\u1680\\u2000\\u2001\\u2002\\u2003\\u2004\\u2005\\u2006\\u2007\\u2008\\u2009\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000]",
                    )
                ),
                name="methodcorrection_reason",
            ),
        ),
        migrations.AddConstraint(
            model_name="methodevidence",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    (
                        "title__regex",
                        "[^\\u0009\\u000a\\u000b\\u000c\\u000d\\u001c\\u001d\\u001e\\u001f\\u0020\\u0085\\u00a0\\u1680\\u2000\\u2001\\u2002\\u2003\\u2004\\u2005\\u2006\\u2007\\u2008\\u2009\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000]",
                    ),
                    (
                        "report_ref__regex",
                        "[^\\u0009\\u000a\\u000b\\u000c\\u000d\\u001c\\u001d\\u001e\\u001f\\u0020\\u0085\\u00a0\\u1680\\u2000\\u2001\\u2002\\u2003\\u2004\\u2005\\u2006\\u2007\\u2008\\u2009\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000]",
                    ),
                    (
                        "statement__regex",
                        "[^\\u0009\\u000a\\u000b\\u000c\\u000d\\u001c\\u001d\\u001e\\u001f\\u0020\\u0085\\u00a0\\u1680\\u2000\\u2001\\u2002\\u2003\\u2004\\u2005\\u2006\\u2007\\u2008\\u2009\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000]",
                    ),
                ),
                name="methodevidence_stated",
                violation_error_message="Give the title, the report and what it shows.",
            ),
        ),
        migrations.AddConstraint(
            model_name="methodevidence",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(
                        ("withdrawal_reason", ""),
                        ("withdrawn_at__isnull", True),
                        ("withdrawn_by__isnull", True),
                    ),
                    models.Q(
                        models.Q(
                            (
                                "withdrawal_reason__regex",
                                "[^\\u0009\\u000a\\u000b\\u000c\\u000d\\u001c\\u001d\\u001e\\u001f\\u0020\\u0085\\u00a0\\u1680\\u2000\\u2001\\u2002\\u2003\\u2004\\u2005\\u2006\\u2007\\u2008\\u2009\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000]",
                            )
                        ),
                        ("withdrawn_at__isnull", False),
                        ("withdrawn_by__isnull", False),
                    ),
                    _connector="OR",
                ),
                name="methodevidence_withdrawal_complete",
                violation_error_message="A withdrawn record names who withdrew it, when and why.",
            ),
        ),
        migrations.AddConstraint(
            model_name="method",
            constraint=models.CheckConstraint(
                condition=models.Q(("status__in", ["development", "approved", "retired"])),
                name="method_status_known",
                violation_error_message="A method is in development, approved or retired.",
            ),
        ),
        migrations.RunSQL(FINITE, FINITE_DROP),
        migrations.RunSQL(migrations.RunSQL.noop, REFUSE_WHILE_KEPT),
    ]
