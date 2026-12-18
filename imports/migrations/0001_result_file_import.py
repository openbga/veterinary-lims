"""Result file import: mappings per test, files imported onto runs and the values they set
(imports.models). The database keeps them as recorded (_rules)."""

import django.db.models.deletion
import django.utils.timezone
from django.conf import settings
from django.db import migrations, models

from . import _rules


class Migration(migrations.Migration):
    initial = True

    dependencies = [
        ("results", "0001_results"),
        ("runs", "0001_runs_and_plate_layouts"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="ResultFile",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                ("original_name", models.CharField(max_length=200)),
                (
                    "kind",
                    models.CharField(
                        choices=[("text", "Delimited text"), ("xlsx", "Excel workbook (XLSX)")],
                        max_length=10,
                    ),
                ),
                ("size", models.PositiveIntegerField()),
                ("sha256", models.CharField(max_length=64)),
                ("row_count", models.PositiveIntegerField()),
                ("imported_at", models.DateTimeField(default=django.utils.timezone.now)),
                (
                    "imported_by",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
            options={
                "ordering": ["-imported_at", "-pk"],
            },
        ),
        migrations.CreateModel(
            name="Mapping",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                ("version", models.PositiveIntegerField()),
                (
                    "separator",
                    models.CharField(
                        choices=[
                            ("comma", "Comma (,)"),
                            ("semicolon", "Semicolon (;)"),
                            ("tab", "Tab"),
                        ],
                        default="comma",
                        max_length=10,
                    ),
                ),
                (
                    "decimal_mark",
                    models.CharField(
                        choices=[("point", "Point (1.5)"), ("comma", "Comma (1,5)")],
                        default="point",
                        max_length=10,
                    ),
                ),
                ("header_row", models.PositiveSmallIntegerField(default=1)),
                ("identifier_column", models.CharField(max_length=80)),
                (
                    "identifies",
                    models.CharField(
                        choices=[
                            ("specimen", "Specimen identifier"),
                            ("place", "Well or position on the run"),
                        ],
                        max_length=10,
                    ),
                ),
                (
                    "shape",
                    models.CharField(
                        choices=[
                            ("long", "Long: one value per row, a column names the line"),
                            ("wide", "Wide: one row per specimen or well, a column for each line"),
                        ],
                        max_length=10,
                    ),
                ),
                ("line_column", models.CharField(blank=True, max_length=80)),
                ("value_column", models.CharField(blank=True, max_length=80)),
                ("reason", models.TextField(blank=True, max_length=2000)),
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
                    "test",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to="catalog.test",
                    ),
                ),
            ],
            options={
                "ordering": ["test", "-version"],
            },
        ),
        migrations.CreateModel(
            name="MappingLine",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                ("name", models.CharField(max_length=80)),
                (
                    "component",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to="catalog.component",
                    ),
                ),
                (
                    "mapping",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="lines",
                        to="imports.mapping",
                    ),
                ),
            ],
            options={
                "ordering": ["mapping", "pk"],
            },
        ),
        migrations.CreateModel(
            name="ResultFileBlob",
            fields=[
                (
                    "file",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.PROTECT,
                        primary_key=True,
                        related_name="blob",
                        serialize=False,
                        to="imports.resultfile",
                    ),
                ),
                ("data", models.BinaryField()),
            ],
        ),
        migrations.AddField(
            model_name="resultfile",
            name="mapping",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.PROTECT,
                related_name="files",
                to="imports.mapping",
            ),
        ),
        migrations.AddField(
            model_name="resultfile",
            name="run",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.PROTECT, related_name="+", to="runs.run"
            ),
        ),
        migrations.CreateModel(
            name="ImportedValue",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                ("row", models.PositiveIntegerField()),
                ("value_text", models.TextField(blank=True)),
                (
                    "component",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to="catalog.component",
                    ),
                ),
                (
                    "order",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to="accessions.orderedtest",
                    ),
                ),
                (
                    "revision",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to="results.resultrevision",
                    ),
                ),
                (
                    "file",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="values",
                        to="imports.resultfile",
                    ),
                ),
            ],
            options={
                "ordering": ["file", "row", "pk"],
            },
        ),
        migrations.AddConstraint(
            model_name="mapping",
            constraint=models.UniqueConstraint(
                fields=("test", "version"), name="imports_mapping_version"
            ),
        ),
        migrations.AddConstraint(
            model_name="mapping",
            constraint=models.CheckConstraint(
                condition=models.Q(("version__gte", 1)), name="imports_mapping_version_positive"
            ),
        ),
        migrations.AddConstraint(
            model_name="mapping",
            constraint=models.CheckConstraint(
                condition=models.Q(("header_row__gte", 1), ("header_row__lte", 50)),
                name="imports_mapping_header_row",
            ),
        ),
        migrations.AddConstraint(
            model_name="mapping",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    ("separator__in", ["comma", "semicolon", "tab"]),
                    ("decimal_mark__in", ["point", "comma"]),
                    ("identifies__in", ["specimen", "place"]),
                    ("shape__in", ["long", "wide"]),
                ),
                name="imports_mapping_choices",
            ),
        ),
        migrations.AddConstraint(
            model_name="mapping",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    (
                        "identifier_column__regex",
                        "[^\\u0009\\u000a\\u000b\\u000c\\u000d\\u001c\\u001d\\u001e\\u001f\\u0020\\u0085\\u00a0\\u1680\\u2000\\u2001\\u2002\\u2003\\u2004\\u2005\\u2006\\u2007\\u2008\\u2009\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000]",
                    )
                ),
                name="imports_mapping_identifier_column",
            ),
        ),
        migrations.AddConstraint(
            model_name="mapping",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(
                        (
                            "line_column__regex",
                            "[^\\u0009\\u000a\\u000b\\u000c\\u000d\\u001c\\u001d\\u001e\\u001f\\u0020\\u0085\\u00a0\\u1680\\u2000\\u2001\\u2002\\u2003\\u2004\\u2005\\u2006\\u2007\\u2008\\u2009\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000]",
                        ),
                        ("shape", "long"),
                        (
                            "value_column__regex",
                            "[^\\u0009\\u000a\\u000b\\u000c\\u000d\\u001c\\u001d\\u001e\\u001f\\u0020\\u0085\\u00a0\\u1680\\u2000\\u2001\\u2002\\u2003\\u2004\\u2005\\u2006\\u2007\\u2008\\u2009\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000]",
                        ),
                    ),
                    models.Q(("line_column", ""), ("shape", "wide"), ("value_column", "")),
                    _connector="OR",
                ),
                name="imports_mapping_shape_columns",
            ),
        ),
        migrations.AddConstraint(
            model_name="mapping",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(("reason", ""), ("version", 1)),
                    models.Q(
                        (
                            "reason__regex",
                            "[^\\u0009\\u000a\\u000b\\u000c\\u000d\\u001c\\u001d\\u001e\\u001f\\u0020\\u0085\\u00a0\\u1680\\u2000\\u2001\\u2002\\u2003\\u2004\\u2005\\u2006\\u2007\\u2008\\u2009\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000]",
                        ),
                        ("version__gt", 1),
                    ),
                    _connector="OR",
                ),
                name="imports_mapping_reason_for_change",
            ),
        ),
        migrations.AddConstraint(
            model_name="mappingline",
            constraint=models.UniqueConstraint(
                fields=("mapping", "component"), name="imports_mappingline_component"
            ),
        ),
        migrations.AddConstraint(
            model_name="mappingline",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    (
                        "name__regex",
                        "[^\\u0009\\u000a\\u000b\\u000c\\u000d\\u001c\\u001d\\u001e\\u001f\\u0020\\u0085\\u00a0\\u1680\\u2000\\u2001\\u2002\\u2003\\u2004\\u2005\\u2006\\u2007\\u2008\\u2009\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000]",
                    )
                ),
                name="imports_mappingline_name",
            ),
        ),
        migrations.AddConstraint(
            model_name="resultfile",
            constraint=models.CheckConstraint(
                condition=models.Q(("size__gt", 0)), name="imports_resultfile_size"
            ),
        ),
        migrations.AddConstraint(
            model_name="resultfile",
            constraint=models.CheckConstraint(
                condition=models.Q(("sha256__regex", "^[0-9a-f]{64}$")),
                name="imports_resultfile_sha256",
            ),
        ),
        migrations.AddConstraint(
            model_name="resultfile",
            constraint=models.CheckConstraint(
                condition=models.Q(("kind__in", ["text", "xlsx"])), name="imports_resultfile_kind"
            ),
        ),
        migrations.AddConstraint(
            model_name="resultfile",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    (
                        "original_name__regex",
                        "[^\\u0009\\u000a\\u000b\\u000c\\u000d\\u001c\\u001d\\u001e\\u001f\\u0020\\u0085\\u00a0\\u1680\\u2000\\u2001\\u2002\\u2003\\u2004\\u2005\\u2006\\u2007\\u2008\\u2009\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000]",
                    )
                ),
                name="imports_resultfile_name",
            ),
        ),
        migrations.AddConstraint(
            model_name="importedvalue",
            constraint=models.CheckConstraint(
                condition=models.Q(("row__gte", 1)), name="imports_importedvalue_row"
            ),
        ),
        migrations.AddConstraint(
            model_name="importedvalue",
            constraint=models.UniqueConstraint(
                fields=("file", "order", "component"), name="imports_importedvalue_once"
            ),
        ),
        migrations.RunSQL(_rules.CREATE, _rules.DROP),
    ]
