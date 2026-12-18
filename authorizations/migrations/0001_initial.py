import django.db.models.deletion
import django.utils.timezone
from django.conf import settings
from django.db import migrations, models

# Additive only. Existing people, decisions and signed records are untouched.
HISTORY = """
CREATE TRIGGER authorization_immutable BEFORE UPDATE OR DELETE ON authorizations_authorization
FOR EACH ROW EXECUTE FUNCTION prevent_record_mutation();
CREATE TRIGGER authorization_withdrawal_immutable BEFORE UPDATE OR DELETE ON authorizations_withdrawal
FOR EACH ROW EXECUTE FUNCTION prevent_record_mutation();
CREATE TRIGGER authorization_notice_immutable BEFORE UPDATE OR DELETE ON authorizations_notice
FOR EACH ROW EXECUTE FUNCTION prevent_record_mutation();
"""

REVERSE = """
DO $$
BEGIN
    LOCK TABLE authorizations_authorization, authorizations_withdrawal, authorizations_notice
        IN ACCESS EXCLUSIVE MODE;
    IF EXISTS (SELECT FROM authorizations_authorization)
        OR EXISTS (SELECT FROM authorizations_withdrawal)
        OR EXISTS (SELECT FROM authorizations_notice)
        OR EXISTS (SELECT FROM core_auditevent WHERE object_type LIKE 'authorizations.%')
    THEN
        RAISE EXCEPTION 'Staff authorization records exist. Keep this migration in place.'
            USING ERRCODE = 'check_violation';
    END IF;
END;
$$;
"""


class Migration(migrations.Migration):
    initial = True

    dependencies = [
        ("catalog", "0014_official_forms"),
        ("core", "0002_database_rules"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="Authorization",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                (
                    "recorded_at",
                    models.DateTimeField(default=django.utils.timezone.now, editable=False),
                ),
                (
                    "action",
                    models.CharField(
                        choices=[
                            ("entry", "Enter results"),
                            ("review", "Review results"),
                            ("both", "Enter and review"),
                            ("certification", "Proficiency certification"),
                        ],
                        max_length=16,
                    ),
                ),
                ("starts_on", models.DateField(verbose_name="First day")),
                ("ends_on", models.DateField(blank=True, null=True, verbose_name="Last day")),
                ("reference", models.CharField(max_length=200, verbose_name="Evidence reference")),
                (
                    "recorded_by",
                    models.ForeignKey(
                        editable=False,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "section",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to="catalog.section",
                    ),
                ),
                (
                    "test",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to="catalog.test",
                    ),
                ),
                (
                    "user",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
        ),
        migrations.CreateModel(
            name="Notice",
            fields=[
                (
                    "recorded_at",
                    models.DateTimeField(default=django.utils.timezone.now, editable=False),
                ),
                (
                    "revision",
                    models.PositiveIntegerField(editable=False, primary_key=True, serialize=False),
                ),
                ("days", models.PositiveIntegerField(verbose_name="Notice period in days")),
                (
                    "recorded_by",
                    models.ForeignKey(
                        editable=False,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
        ),
        migrations.CreateModel(
            name="Withdrawal",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                (
                    "recorded_at",
                    models.DateTimeField(default=django.utils.timezone.now, editable=False),
                ),
                ("reason", models.TextField(max_length=2000)),
                (
                    "authorization",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="withdrawal",
                        to="authorizations.authorization",
                    ),
                ),
                (
                    "recorded_by",
                    models.ForeignKey(
                        editable=False,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
        ),
        migrations.AddIndex(
            model_name="authorization",
            index=models.Index(fields=["ends_on"], name="authorization_end_idx"),
        ),
        migrations.AddConstraint(
            model_name="authorization",
            constraint=models.CheckConstraint(
                condition=models.Q(("action__in", ["entry", "review", "both", "certification"])),
                name="authorization_action",
            ),
        ),
        migrations.AddConstraint(
            model_name="authorization",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(("section__isnull", False), ("test__isnull", True)),
                    models.Q(("section__isnull", True), ("test__isnull", False)),
                    _connector="OR",
                ),
                name="authorization_one_scope",
            ),
        ),
        migrations.AddConstraint(
            model_name="authorization",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(("action", "certification"), _negated=True),
                    models.Q(("ends_on__isnull", False), ("test__isnull", False)),
                    _connector="OR",
                ),
                name="authorization_certificate_test_end",
            ),
        ),
        migrations.AddConstraint(
            model_name="authorization",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    ("ends_on__isnull", True),
                    ("ends_on__gte", models.F("starts_on")),
                    _connector="OR",
                ),
                name="authorization_dates",
            ),
        ),
        migrations.AddConstraint(
            model_name="authorization",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    (
                        "reference__regex",
                        "[^\\u0009\\u000a\\u000b\\u000c\\u000d\\u001c\\u001d\\u001e\\u001f\\u0020\\u0085\\u00a0\\u1680\\u2000\\u2001\\u2002\\u2003\\u2004\\u2005\\u2006\\u2007\\u2008\\u2009\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000]",
                    )
                ),
                name="authorization_reference",
            ),
        ),
        migrations.AddConstraint(
            model_name="notice",
            constraint=models.CheckConstraint(
                condition=models.Q(("days__lte", 3652058), ("revision__gte", 1)),
                name="authorization_notice_range",
            ),
        ),
        migrations.AddConstraint(
            model_name="withdrawal",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    (
                        "reason__regex",
                        "[^\\u0009\\u000a\\u000b\\u000c\\u000d\\u001c\\u001d\\u001e\\u001f\\u0020\\u0085\\u00a0\\u1680\\u2000\\u2001\\u2002\\u2003\\u2004\\u2005\\u2006\\u2007\\u2008\\u2009\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000]",
                    )
                ),
                name="authorization_withdrawal_reason",
            ),
        ),
        migrations.RunSQL(HISTORY, REVERSE),
    ]
