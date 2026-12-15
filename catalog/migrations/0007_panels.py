"""Panels: a named set of catalog tests ordered together, and the revisions that freeze each one.

Unapplying this migration is refused while any panel, its tests or species, any panel revision or
any audit event of a panel exists (REFUSE_WHILE_KEPT, the last operation, so on the reverse it runs
first): the tables would go but the history would stay, and tables made again number their rows
from 1. An empty database unapplies cleanly.
"""

import django.core.validators
import django.db.models.deletion
import django.db.models.functions.text
import django.utils.timezone
from django.conf import settings
from django.db import migrations, models

# Plain SQL, self-contained: nothing here depends on application code that may change later.
REFUSE_WHILE_KEPT = """
DO $$
BEGIN
    -- Wait for any transaction writing to these tables, then look at what it committed. The
    -- migration's transaction keeps the lock until it ends, so nothing is written meanwhile.
    LOCK TABLE catalog_panel, catalog_panel_tests, catalog_panel_species, catalog_panelrevision
        IN ACCESS EXCLUSIVE MODE;
    IF EXISTS (SELECT 1 FROM catalog_panel)
        OR EXISTS (SELECT 1 FROM catalog_panel_tests)
        OR EXISTS (SELECT 1 FROM catalog_panel_species)
        OR EXISTS (SELECT 1 FROM catalog_panelrevision)
        OR EXISTS (SELECT 1 FROM core_auditevent WHERE object_type = 'catalog.panel')
    THEN
        RAISE EXCEPTION 'catalog.0007_panels cannot be unapplied: the database holds panels or '
            'the recorded history of one. Dropping them would keep that history and attach it to '
            'new records with the same ids. Run "manage.py migrate catalog" to apply the catalog '
            'migrations again.'
            USING ERRCODE = 'object_in_use';
    END IF;
END
$$;
"""


class Migration(migrations.Migration):
    dependencies = [
        ("animals", "0002_database_rules"),
        ("catalog", "0006_reference_interval_rules"),
        ("core", "0001_initial"),  # core_auditevent, which the reverse reads
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="Panel",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                (
                    "code",
                    models.CharField(
                        error_messages={"unique": "Another panel already uses this code."},
                        help_text="The laboratory's short code. Letters are saved as capitals. It never changes once saved. For example WELLNESS.",
                        max_length=20,
                        unique=True,
                        validators=[
                            django.core.validators.RegexValidator(
                                "^[A-Z0-9][A-Z0-9_-]*$",
                                "Use capital letters, digits, hyphens and underscores, starting with a letter or digit.",
                            )
                        ],
                    ),
                ),
                (
                    "name",
                    models.CharField(
                        help_text="The name staff order it by, for example Canine wellness screen.",
                        max_length=120,
                    ),
                ),
                ("is_active", models.BooleanField(default=True, verbose_name="Active")),
                ("revision", models.PositiveIntegerField(default=1)),
                (
                    "species",
                    models.ManyToManyField(
                        blank=True,
                        help_text="Leave empty to offer the panel for every species.",
                        related_name="catalog_panels",
                        to="animals.species",
                        verbose_name="Offered for species",
                    ),
                ),
                (
                    "tests",
                    models.ManyToManyField(
                        help_text="Each test is ordered on the specimen when the panel is.",
                        related_name="panels",
                        to="catalog.test",
                        verbose_name="Tests it orders",
                    ),
                ),
            ],
            options={
                "ordering": ["name", "pk"],
            },
        ),
        migrations.CreateModel(
            name="PanelRevision",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                ("number", models.PositiveIntegerField()),
                ("content", models.JSONField()),
                ("reason", models.TextField(blank=True)),
                ("created_at", models.DateTimeField(default=django.utils.timezone.now)),
                (
                    "created_by",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "panel",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="revisions",
                        to="catalog.panel",
                    ),
                ),
            ],
            options={
                "ordering": ["panel", "-number"],
            },
        ),
        migrations.AddField(
            model_name="panel",
            name="current_revision",
            field=models.ForeignKey(
                blank=True,
                editable=False,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="+",
                to="catalog.panelrevision",
            ),
        ),
        migrations.AddConstraint(
            model_name="panelrevision",
            constraint=models.UniqueConstraint(
                fields=("panel", "number"), name="panelrevision_panel_number"
            ),
        ),
        migrations.AddConstraint(
            model_name="panelrevision",
            constraint=models.CheckConstraint(
                condition=models.Q(("number__gte", 1)), name="panelrevision_number"
            ),
        ),
        migrations.AddConstraint(
            model_name="panel",
            constraint=models.UniqueConstraint(
                django.db.models.functions.text.Lower("name"),
                condition=models.Q(("is_active", True)),
                name="panel_active_name",
                violation_error_message="Another active panel already has this name.",
            ),
        ),
        migrations.AddConstraint(
            model_name="panel",
            constraint=models.CheckConstraint(
                condition=models.Q(("code__regex", "^[A-Z0-9][A-Z0-9_-]*$")),
                name="panel_code_format",
                violation_error_message="Use capital letters, digits, hyphens and underscores in the code.",
            ),
        ),
        migrations.AddConstraint(
            model_name="panel",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    (
                        "name__regex",
                        "[^\\u0009\\u000a\\u000b\\u000c\\u000d\\u001c\\u001d\\u001e\\u001f\\u0020\\u0085\\u00a0\\u1680\\u2000\\u2001\\u2002\\u2003\\u2004\\u2005\\u2006\\u2007\\u2008\\u2009\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000]",
                    )
                ),
                name="panel_name_given",
                violation_error_message="Give the panel's name.",
            ),
        ),
        migrations.RunSQL(migrations.RunSQL.noop, REFUSE_WHILE_KEPT),
    ]
