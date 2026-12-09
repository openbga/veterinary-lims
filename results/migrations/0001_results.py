"""Results of ordered tests: a line per component of the order's test revision (Result), each
save of a line kept as a numbered revision (ResultRevision), and the comment on an order
(OrderComment). A number names the reference interval it was judged against (`interval`,
catalog.ReferenceInterval, PROTECT) with its copy, or neither, from this first migration on: no
state of the app holds a judged number without its interval. The database's own rules are in 0002.

Reversing this migration is refused while any record of the results app, or any audit event of
one, exists (GUARD).
"""

import django.db.models.deletion
import django.utils.timezone
from django.conf import settings
from django.db import migrations, models

import results.models

# Refuse the reverse while any record of the results app is kept, not only this migration's own:
# the app is never left part-way down (0002's guard refuses the same, earlier). First hold every
# table of the app, in the order its writers take them (a writer under way finishes first, and
# none starts), then look. Plain SQL, self-contained; the last operation, so the first run on the
# way down.
GUARD = """
DO $$
BEGIN
    LOCK TABLE results_result, results_resultrevision, results_ordercomment
        IN ACCESS EXCLUSIVE MODE;
    IF EXISTS (SELECT 1 FROM results_result)
        OR EXISTS (SELECT 1 FROM results_resultrevision)
        OR EXISTS (SELECT 1 FROM results_ordercomment)
        OR EXISTS (SELECT 1 FROM core_auditevent WHERE object_type LIKE 'results.%')
    THEN
        RAISE EXCEPTION 'Results or their history exist (result lines, their revisions, comments '
            'on orders): this migration is not reversed while they are kept. Nothing of the '
            'results app was changed; a migration of another app unapplied before this refusal '
            'is applied again by running "manage.py migrate".' USING ERRCODE = 'check_violation';
    END IF;
END;
$$;
"""


class Migration(migrations.Migration):
    initial = True

    dependencies = [
        ("accessions", "0006_ordered_test_database_rules"),
        ("catalog", "0006_reference_interval_rules"),
        ("core", "0001_initial"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="Result",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                (
                    "value_text",
                    models.TextField(
                        blank=True,
                        editable=False,
                        help_text="The number with its qualifier as typed, the label of the value chosen, or the text. Empty for a line not done.",
                        verbose_name="Value as entered",
                    ),
                ),
                (
                    "qualifier",
                    models.CharField(
                        blank=True,
                        choices=[("", "Exact"), ("<", "Less than"), (">", "Greater than")],
                        default="",
                        editable=False,
                        max_length=1,
                    ),
                ),
                (
                    "value_decimal",
                    results.models.ExactDecimalField(
                        blank=True,
                        decimal_places=6,
                        editable=False,
                        max_digits=18,
                        null=True,
                        verbose_name="Number",
                    ),
                ),
                (
                    "not_done_reason",
                    models.TextField(
                        blank=True, editable=False, verbose_name="Why it was not done"
                    ),
                ),
                ("unit_symbol", models.CharField(blank=True, editable=False, max_length=40)),
                (
                    "collected_on",
                    models.DateField(
                        blank=True,
                        editable=False,
                        null=True,
                        verbose_name="Collection day judged on",
                    ),
                ),
                (
                    "age_days",
                    models.DecimalField(
                        blank=True,
                        decimal_places=6,
                        editable=False,
                        max_digits=14,
                        null=True,
                        verbose_name="Age in days judged on",
                    ),
                ),
                (
                    "judgement",
                    models.CharField(
                        choices=[
                            ("not_judged", "Not compared"),
                            ("judged", "Compared with the reference interval"),
                            ("no_interval", "No reference interval matches"),
                            (
                                "other_unit",
                                "The reference interval is in another unit: not compared",
                            ),
                        ],
                        default="not_judged",
                        editable=False,
                        max_length=20,
                    ),
                ),
                (
                    "interval_revision",
                    models.PositiveIntegerField(blank=True, editable=False, null=True),
                ),
                (
                    "interval_low",
                    results.models.ExactDecimalField(
                        blank=True,
                        decimal_places=6,
                        editable=False,
                        max_digits=18,
                        null=True,
                        verbose_name="Low limit",
                    ),
                ),
                (
                    "interval_high",
                    results.models.ExactDecimalField(
                        blank=True,
                        decimal_places=6,
                        editable=False,
                        max_digits=18,
                        null=True,
                        verbose_name="High limit",
                    ),
                ),
                (
                    "interval_unit_symbol",
                    models.CharField(blank=True, editable=False, max_length=40),
                ),
                ("interval_is_demo", models.BooleanField(default=False, editable=False)),
                (
                    "flag",
                    models.CharField(
                        blank=True,
                        choices=[("", "Not flagged"), ("low", "Low"), ("high", "High")],
                        default="",
                        editable=False,
                        max_length=10,
                    ),
                ),
                (
                    "is_demo",
                    models.BooleanField(
                        default=False, editable=False, verbose_name="Demonstration value"
                    ),
                ),
                (
                    "kind",
                    models.CharField(
                        choices=[
                            ("numeric", "Numeric"),
                            ("choice", "Choice from a list"),
                            ("text", "Text"),
                        ],
                        editable=False,
                        max_length=20,
                    ),
                ),
                ("revision", models.PositiveIntegerField(default=1, editable=False)),
                (
                    "entered_at",
                    models.DateTimeField(default=django.utils.timezone.now, editable=False),
                ),
                (
                    "changed_at",
                    models.DateTimeField(default=django.utils.timezone.now, editable=False),
                ),
                (
                    "changed_by",
                    models.ForeignKey(
                        editable=False,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "choice",
                    models.ForeignKey(
                        blank=True,
                        editable=False,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to="catalog.choicevalue",
                    ),
                ),
                (
                    "component",
                    models.ForeignKey(
                        editable=False,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to="catalog.component",
                    ),
                ),
                (
                    "entered_by",
                    models.ForeignKey(
                        editable=False,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "order",
                    models.ForeignKey(
                        editable=False,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="results",
                        to="accessions.orderedtest",
                    ),
                ),
                (
                    "unit",
                    models.ForeignKey(
                        blank=True,
                        editable=False,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to="catalog.unit",
                    ),
                ),
            ],
            options={
                "verbose_name": "result",
                "ordering": ["order", "pk"],
            },
        ),
        migrations.CreateModel(
            name="ResultRevision",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                (
                    "value_text",
                    models.TextField(
                        blank=True,
                        editable=False,
                        help_text="The number with its qualifier as typed, the label of the value chosen, or the text. Empty for a line not done.",
                        verbose_name="Value as entered",
                    ),
                ),
                (
                    "qualifier",
                    models.CharField(
                        blank=True,
                        choices=[("", "Exact"), ("<", "Less than"), (">", "Greater than")],
                        default="",
                        editable=False,
                        max_length=1,
                    ),
                ),
                (
                    "value_decimal",
                    results.models.ExactDecimalField(
                        blank=True,
                        decimal_places=6,
                        editable=False,
                        max_digits=18,
                        null=True,
                        verbose_name="Number",
                    ),
                ),
                (
                    "not_done_reason",
                    models.TextField(
                        blank=True, editable=False, verbose_name="Why it was not done"
                    ),
                ),
                ("unit_symbol", models.CharField(blank=True, editable=False, max_length=40)),
                (
                    "collected_on",
                    models.DateField(
                        blank=True,
                        editable=False,
                        null=True,
                        verbose_name="Collection day judged on",
                    ),
                ),
                (
                    "age_days",
                    models.DecimalField(
                        blank=True,
                        decimal_places=6,
                        editable=False,
                        max_digits=14,
                        null=True,
                        verbose_name="Age in days judged on",
                    ),
                ),
                (
                    "judgement",
                    models.CharField(
                        choices=[
                            ("not_judged", "Not compared"),
                            ("judged", "Compared with the reference interval"),
                            ("no_interval", "No reference interval matches"),
                            (
                                "other_unit",
                                "The reference interval is in another unit: not compared",
                            ),
                        ],
                        default="not_judged",
                        editable=False,
                        max_length=20,
                    ),
                ),
                (
                    "interval_revision",
                    models.PositiveIntegerField(blank=True, editable=False, null=True),
                ),
                (
                    "interval_low",
                    results.models.ExactDecimalField(
                        blank=True,
                        decimal_places=6,
                        editable=False,
                        max_digits=18,
                        null=True,
                        verbose_name="Low limit",
                    ),
                ),
                (
                    "interval_high",
                    results.models.ExactDecimalField(
                        blank=True,
                        decimal_places=6,
                        editable=False,
                        max_digits=18,
                        null=True,
                        verbose_name="High limit",
                    ),
                ),
                (
                    "interval_unit_symbol",
                    models.CharField(blank=True, editable=False, max_length=40),
                ),
                ("interval_is_demo", models.BooleanField(default=False, editable=False)),
                (
                    "flag",
                    models.CharField(
                        blank=True,
                        choices=[("", "Not flagged"), ("low", "Low"), ("high", "High")],
                        default="",
                        editable=False,
                        max_length=10,
                    ),
                ),
                (
                    "is_demo",
                    models.BooleanField(
                        default=False, editable=False, verbose_name="Demonstration value"
                    ),
                ),
                ("number", models.PositiveIntegerField(editable=False)),
                (
                    "kind",
                    models.CharField(
                        choices=[
                            ("numeric", "Numeric"),
                            ("choice", "Choice from a list"),
                            ("text", "Text"),
                        ],
                        editable=False,
                        max_length=20,
                    ),
                ),
                (
                    "reason",
                    models.TextField(
                        blank=True,
                        editable=False,
                        help_text="Required for every change after the first entry. Do not repeat a person's name or contact details here; it is kept in the order's history.",
                        verbose_name="Reason for the change",
                    ),
                ),
                (
                    "changed_at",
                    models.DateTimeField(default=django.utils.timezone.now, editable=False),
                ),
                (
                    "changed_by",
                    models.ForeignKey(
                        editable=False,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "choice",
                    models.ForeignKey(
                        blank=True,
                        editable=False,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to="catalog.choicevalue",
                    ),
                ),
                (
                    "result",
                    models.ForeignKey(
                        editable=False,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="revisions",
                        to="results.result",
                    ),
                ),
                (
                    "unit",
                    models.ForeignKey(
                        blank=True,
                        editable=False,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to="catalog.unit",
                    ),
                ),
            ],
            options={
                "verbose_name": "result revision",
                "ordering": ["result", "number"],
            },
        ),
        migrations.CreateModel(
            name="OrderComment",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                ("text", models.TextField(blank=True, editable=False)),
                ("revision", models.PositiveIntegerField(default=1, editable=False)),
                (
                    "written_at",
                    models.DateTimeField(default=django.utils.timezone.now, editable=False),
                ),
                (
                    "order",
                    models.OneToOneField(
                        editable=False,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="comment",
                        to="accessions.orderedtest",
                    ),
                ),
                (
                    "written_by",
                    models.ForeignKey(
                        editable=False,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
            options={
                "verbose_name": "order comment",
                "constraints": [
                    models.CheckConstraint(
                        condition=models.Q(("revision__gte", 1)),
                        name="ordercomment_revision_positive",
                    )
                ],
            },
        ),
        migrations.AddConstraint(
            model_name="result",
            constraint=models.UniqueConstraint(
                fields=("order", "component"),
                name="result_one_per_component",
                violation_error_message="This line of the order already has a result.",
            ),
        ),
        migrations.AddConstraint(
            model_name="result",
            constraint=models.CheckConstraint(
                condition=models.Q(("revision__gte", 1)), name="result_revision_positive"
            ),
        ),
        migrations.AddConstraint(
            model_name="result",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(
                        (
                            "not_done_reason__regex",
                            "[^\\u0009\\u000a\\u000b\\u000c\\u000d\\u001c\\u001d\\u001e\\u001f\\u0020\\u0085\\u00a0\\u1680\\u2000\\u2001\\u2002\\u2003\\u2004\\u2005\\u2006\\u2007\\u2008\\u2009\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000]",
                        ),
                        ("choice__isnull", True),
                        ("qualifier", ""),
                        ("value_decimal__isnull", True),
                        ("value_text", ""),
                    ),
                    models.Q(
                        ("not_done_reason", ""),
                        (
                            "value_text__regex",
                            "[^\\u0009\\u000a\\u000b\\u000c\\u000d\\u001c\\u001d\\u001e\\u001f\\u0020\\u0085\\u00a0\\u1680\\u2000\\u2001\\u2002\\u2003\\u2004\\u2005\\u2006\\u2007\\u2008\\u2009\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000]",
                        ),
                    ),
                    _connector="OR",
                ),
                name="result_value_or_not_done",
                violation_error_message="A line holds a value or the reason it was not done.",
            ),
        ),
        migrations.AddConstraint(
            model_name="result",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(
                        ("choice__isnull", True),
                        ("kind", "numeric"),
                        models.Q(
                            ("value_decimal__isnull", False),
                            (
                                "not_done_reason__regex",
                                "[^\\u0009\\u000a\\u000b\\u000c\\u000d\\u001c\\u001d\\u001e\\u001f\\u0020\\u0085\\u00a0\\u1680\\u2000\\u2001\\u2002\\u2003\\u2004\\u2005\\u2006\\u2007\\u2008\\u2009\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000]",
                            ),
                            _connector="OR",
                        ),
                    ),
                    models.Q(
                        ("kind", "choice"),
                        ("qualifier", ""),
                        ("value_decimal__isnull", True),
                        models.Q(
                            ("choice__isnull", False),
                            (
                                "not_done_reason__regex",
                                "[^\\u0009\\u000a\\u000b\\u000c\\u000d\\u001c\\u001d\\u001e\\u001f\\u0020\\u0085\\u00a0\\u1680\\u2000\\u2001\\u2002\\u2003\\u2004\\u2005\\u2006\\u2007\\u2008\\u2009\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000]",
                            ),
                            _connector="OR",
                        ),
                    ),
                    models.Q(
                        ("choice__isnull", True),
                        ("kind", "text"),
                        ("qualifier", ""),
                        ("value_decimal__isnull", True),
                    ),
                    _connector="OR",
                ),
                name="result_value_of_its_kind",
                violation_error_message="A numeric line holds a number, a choice line a value of its list and a text line text.",
            ),
        ),
        migrations.AddConstraint(
            model_name="result",
            constraint=models.CheckConstraint(
                condition=models.Q(("qualifier__in", ["", "<", ">"])),
                name="result_qualifier_value",
                violation_error_message="A qualifier is < or >.",
            ),
        ),
        migrations.AddConstraint(
            model_name="result",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(("unit__isnull", True), ("unit_symbol", "")),
                    models.Q(
                        ("unit__isnull", False),
                        (
                            "unit_symbol__regex",
                            "[^\\u0009\\u000a\\u000b\\u000c\\u000d\\u001c\\u001d\\u001e\\u001f\\u0020\\u0085\\u00a0\\u1680\\u2000\\u2001\\u2002\\u2003\\u2004\\u2005\\u2006\\u2007\\u2008\\u2009\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000]",
                        ),
                        ("value_decimal__isnull", False),
                    ),
                    _connector="OR",
                ),
                name="result_unit_with_number",
                violation_error_message="A unit is kept with a number, with its symbol.",
            ),
        ),
        migrations.AddConstraint(
            model_name="result",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(
                        ("judgement", "not_judged"),
                        ("value_decimal__isnull", True),
                        ("interval_high__isnull", True),
                        ("interval_is_demo", False),
                        ("interval_low__isnull", True),
                        ("interval_revision__isnull", True),
                        ("interval_unit_symbol", ""),
                        ("age_days__isnull", True),
                        ("collected_on__isnull", True),
                    ),
                    models.Q(
                        ("judgement", "no_interval"),
                        ("value_decimal__isnull", False),
                        ("interval_high__isnull", True),
                        ("interval_is_demo", False),
                        ("interval_low__isnull", True),
                        ("interval_revision__isnull", True),
                        ("interval_unit_symbol", ""),
                        ("collected_on__isnull", False),
                    ),
                    models.Q(
                        ("collected_on__isnull", False),
                        ("interval_revision__isnull", False),
                        ("judgement__in", ("judged", "other_unit")),
                        ("value_decimal__isnull", False),
                        models.Q(
                            ("interval_low__isnull", False),
                            ("interval_high__isnull", False),
                            _connector="OR",
                        ),
                    ),
                    _connector="OR",
                ),
                name="result_judged_with_interval",
                violation_error_message="A number is judged against the interval kept with it, or says that none matched; any other line is not judged.",
            ),
        ),
        migrations.AddConstraint(
            model_name="result",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    ("flag", ""),
                    models.Q(("flag__in", ("low", "high")), ("judgement", "judged")),
                    _connector="OR",
                ),
                name="result_flag_when_judged",
                violation_error_message="Only a number compared with a reference interval is flagged.",
            ),
        ),
        migrations.AddConstraint(
            model_name="result",
            constraint=models.CheckConstraint(
                condition=models.Q(("kind__in", ["numeric", "choice", "text"])),
                name="result_kind_value",
                violation_error_message="A line is numeric, a choice or text.",
            ),
        ),
        migrations.AddConstraint(
            model_name="resultrevision",
            constraint=models.UniqueConstraint(
                fields=("result", "number"), name="resultrevision_result_number"
            ),
        ),
        migrations.AddConstraint(
            model_name="resultrevision",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(("number", 1), ("reason", "")),
                    models.Q(
                        ("number__gt", 1),
                        (
                            "reason__regex",
                            "[^\\u0009\\u000a\\u000b\\u000c\\u000d\\u001c\\u001d\\u001e\\u001f\\u0020\\u0085\\u00a0\\u1680\\u2000\\u2001\\u2002\\u2003\\u2004\\u2005\\u2006\\u2007\\u2008\\u2009\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000]",
                        ),
                    ),
                    _connector="OR",
                ),
                name="resultrevision_reason_for_change",
                violation_error_message="The first entry gives no reason; every change gives one.",
            ),
        ),
        migrations.AddConstraint(
            model_name="resultrevision",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(
                        (
                            "not_done_reason__regex",
                            "[^\\u0009\\u000a\\u000b\\u000c\\u000d\\u001c\\u001d\\u001e\\u001f\\u0020\\u0085\\u00a0\\u1680\\u2000\\u2001\\u2002\\u2003\\u2004\\u2005\\u2006\\u2007\\u2008\\u2009\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000]",
                        ),
                        ("choice__isnull", True),
                        ("qualifier", ""),
                        ("value_decimal__isnull", True),
                        ("value_text", ""),
                    ),
                    models.Q(
                        ("not_done_reason", ""),
                        (
                            "value_text__regex",
                            "[^\\u0009\\u000a\\u000b\\u000c\\u000d\\u001c\\u001d\\u001e\\u001f\\u0020\\u0085\\u00a0\\u1680\\u2000\\u2001\\u2002\\u2003\\u2004\\u2005\\u2006\\u2007\\u2008\\u2009\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000]",
                        ),
                    ),
                    _connector="OR",
                ),
                name="resultrevision_value_or_not_done",
                violation_error_message="A line holds a value or the reason it was not done.",
            ),
        ),
        migrations.AddConstraint(
            model_name="resultrevision",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(
                        ("choice__isnull", True),
                        ("kind", "numeric"),
                        models.Q(
                            ("value_decimal__isnull", False),
                            (
                                "not_done_reason__regex",
                                "[^\\u0009\\u000a\\u000b\\u000c\\u000d\\u001c\\u001d\\u001e\\u001f\\u0020\\u0085\\u00a0\\u1680\\u2000\\u2001\\u2002\\u2003\\u2004\\u2005\\u2006\\u2007\\u2008\\u2009\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000]",
                            ),
                            _connector="OR",
                        ),
                    ),
                    models.Q(
                        ("kind", "choice"),
                        ("qualifier", ""),
                        ("value_decimal__isnull", True),
                        models.Q(
                            ("choice__isnull", False),
                            (
                                "not_done_reason__regex",
                                "[^\\u0009\\u000a\\u000b\\u000c\\u000d\\u001c\\u001d\\u001e\\u001f\\u0020\\u0085\\u00a0\\u1680\\u2000\\u2001\\u2002\\u2003\\u2004\\u2005\\u2006\\u2007\\u2008\\u2009\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000]",
                            ),
                            _connector="OR",
                        ),
                    ),
                    models.Q(
                        ("choice__isnull", True),
                        ("kind", "text"),
                        ("qualifier", ""),
                        ("value_decimal__isnull", True),
                    ),
                    _connector="OR",
                ),
                name="resultrevision_value_of_its_kind",
                violation_error_message="A numeric line holds a number, a choice line a value of its list and a text line text.",
            ),
        ),
        migrations.AddConstraint(
            model_name="resultrevision",
            constraint=models.CheckConstraint(
                condition=models.Q(("qualifier__in", ["", "<", ">"])),
                name="resultrevision_qualifier_value",
                violation_error_message="A qualifier is < or >.",
            ),
        ),
        migrations.AddConstraint(
            model_name="resultrevision",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(("unit__isnull", True), ("unit_symbol", "")),
                    models.Q(
                        ("unit__isnull", False),
                        (
                            "unit_symbol__regex",
                            "[^\\u0009\\u000a\\u000b\\u000c\\u000d\\u001c\\u001d\\u001e\\u001f\\u0020\\u0085\\u00a0\\u1680\\u2000\\u2001\\u2002\\u2003\\u2004\\u2005\\u2006\\u2007\\u2008\\u2009\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000]",
                        ),
                        ("value_decimal__isnull", False),
                    ),
                    _connector="OR",
                ),
                name="resultrevision_unit_with_number",
                violation_error_message="A unit is kept with a number, with its symbol.",
            ),
        ),
        migrations.AddConstraint(
            model_name="resultrevision",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(
                        ("judgement", "not_judged"),
                        ("value_decimal__isnull", True),
                        ("interval_high__isnull", True),
                        ("interval_is_demo", False),
                        ("interval_low__isnull", True),
                        ("interval_revision__isnull", True),
                        ("interval_unit_symbol", ""),
                        ("age_days__isnull", True),
                        ("collected_on__isnull", True),
                    ),
                    models.Q(
                        ("judgement", "no_interval"),
                        ("value_decimal__isnull", False),
                        ("interval_high__isnull", True),
                        ("interval_is_demo", False),
                        ("interval_low__isnull", True),
                        ("interval_revision__isnull", True),
                        ("interval_unit_symbol", ""),
                        ("collected_on__isnull", False),
                    ),
                    models.Q(
                        ("collected_on__isnull", False),
                        ("interval_revision__isnull", False),
                        ("judgement__in", ("judged", "other_unit")),
                        ("value_decimal__isnull", False),
                        models.Q(
                            ("interval_low__isnull", False),
                            ("interval_high__isnull", False),
                            _connector="OR",
                        ),
                    ),
                    _connector="OR",
                ),
                name="resultrevision_judged_with_interval",
                violation_error_message="A number is judged against the interval kept with it, or says that none matched; any other line is not judged.",
            ),
        ),
        migrations.AddConstraint(
            model_name="resultrevision",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    ("flag", ""),
                    models.Q(("flag__in", ("low", "high")), ("judgement", "judged")),
                    _connector="OR",
                ),
                name="resultrevision_flag_when_judged",
                violation_error_message="Only a number compared with a reference interval is flagged.",
            ),
        ),
        migrations.AddConstraint(
            model_name="resultrevision",
            constraint=models.CheckConstraint(
                condition=models.Q(("kind__in", ["numeric", "choice", "text"])),
                name="resultrevision_kind_value",
                violation_error_message="A line is numeric, a choice or text.",
            ),
        ),
        migrations.AddField(
            model_name="result",
            name="interval",
            field=models.ForeignKey(
                blank=True,
                editable=False,
                help_text="The reference interval the number was judged against (its copy follows).",
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="+",
                to="catalog.referenceinterval",
            ),
        ),
        migrations.AddField(
            model_name="resultrevision",
            name="interval",
            field=models.ForeignKey(
                blank=True,
                editable=False,
                help_text="The reference interval the number was judged against (its copy follows).",
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="+",
                to="catalog.referenceinterval",
            ),
        ),
        migrations.AddConstraint(
            model_name="result",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(("interval__isnull", True), ("interval_revision__isnull", True)),
                    models.Q(("interval__isnull", False), ("interval_revision__isnull", False)),
                    _connector="OR",
                ),
                name="result_interval_with_its_copy",
                violation_error_message="The interval a number was judged against is kept with its "
                "copy, and a copy only with its interval.",
            ),
        ),
        migrations.AddConstraint(
            model_name="resultrevision",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(("interval__isnull", True), ("interval_revision__isnull", True)),
                    models.Q(("interval__isnull", False), ("interval_revision__isnull", False)),
                    _connector="OR",
                ),
                name="resultrevision_interval_with_its_copy",
                violation_error_message="The interval a number was judged against is kept with its "
                "copy, and a copy only with its interval.",
            ),
        ),
        migrations.RunSQL(migrations.RunSQL.noop, GUARD),
    ]
