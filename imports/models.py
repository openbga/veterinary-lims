"""Result files read with a saved mapping: the mapping of each test, the files imported onto runs
and the value each row set.

A mapping (Mapping) says how to read a test's files: the separator and decimal mark of a text
file, the row that names the columns, the column that names the specimen or the place on the run,
and whether a row holds one value (long: a column names the line and another holds its value) or
one value per line (wide: a column per line). Each line read has a name in the file
(MappingLine): the line column's text in a long file, the column's heading in a wide one. A
mapping is never changed: saving it again adds the next version with a reason, and the newest
version of a test is the one used.

A file imported onto a run (ResultFile) keeps the original bytes (ResultFileBlob, a separate table
so no list query loads them), their SHA-256, the mapping version read and who imported it. Each
value it set (ImportedValue) keeps the row of the file, the order, the line and the result
revision it wrote. Nothing here is changed or deleted (migration 0001).
"""

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone

from core.blank_text import NOT_BLANK_PATTERN

COLUMN_MAX = 80
REASON_MAX = 2000
NAME_MAX = 200
HEADER_ROW_MAX = 50


class Separator(models.TextChoices):
    COMMA = "comma", "Comma (,)"
    SEMICOLON = "semicolon", "Semicolon (;)"
    TAB = "tab", "Tab"


SEPARATORS = {Separator.COMMA: ",", Separator.SEMICOLON: ";", Separator.TAB: "\t"}


class DecimalMark(models.TextChoices):
    POINT = "point", "Point (1.5)"
    COMMA = "comma", "Comma (1,5)"


class Identifies(models.TextChoices):
    SPECIMEN = "specimen", "Specimen identifier"
    PLACE = "place", "Well or position on the run"


class Shape(models.TextChoices):
    LONG = "long", "Long: one value per row, a column names the line"
    WIDE = "wide", "Wide: one row per specimen or well, a column for each line"


class Mapping(models.Model):
    test = models.ForeignKey("catalog.Test", on_delete=models.PROTECT, related_name="+")
    version = models.PositiveIntegerField()
    separator = models.CharField(max_length=10, choices=Separator.choices, default=Separator.COMMA)
    decimal_mark = models.CharField(
        max_length=10, choices=DecimalMark.choices, default=DecimalMark.POINT
    )
    header_row = models.PositiveSmallIntegerField(default=1)
    identifier_column = models.CharField(max_length=COLUMN_MAX)
    identifies = models.CharField(max_length=10, choices=Identifies.choices)
    shape = models.CharField(max_length=10, choices=Shape.choices)
    line_column = models.CharField(max_length=COLUMN_MAX, blank=True)
    value_column = models.CharField(max_length=COLUMN_MAX, blank=True)
    reason = models.TextField(max_length=REASON_MAX, blank=True)
    created_at = models.DateTimeField(default=timezone.now)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )

    class Meta:
        ordering = ["test", "-version"]
        constraints = [
            models.UniqueConstraint(fields=["test", "version"], name="imports_mapping_version"),
            models.CheckConstraint(
                condition=Q(version__gte=1), name="imports_mapping_version_positive"
            ),
            models.CheckConstraint(
                condition=Q(header_row__gte=1, header_row__lte=HEADER_ROW_MAX),
                name="imports_mapping_header_row",
            ),
            models.CheckConstraint(
                condition=Q(separator__in=Separator.values)
                & Q(decimal_mark__in=DecimalMark.values)
                & Q(identifies__in=Identifies.values)
                & Q(shape__in=Shape.values),
                name="imports_mapping_choices",
            ),
            models.CheckConstraint(
                condition=Q(identifier_column__regex=NOT_BLANK_PATTERN),
                name="imports_mapping_identifier_column",
            ),
            models.CheckConstraint(
                condition=Q(
                    shape=Shape.LONG,
                    line_column__regex=NOT_BLANK_PATTERN,
                    value_column__regex=NOT_BLANK_PATTERN,
                )
                | Q(shape=Shape.WIDE, line_column="", value_column=""),
                name="imports_mapping_shape_columns",
            ),
            models.CheckConstraint(
                condition=Q(version=1, reason="")
                | Q(version__gt=1, reason__regex=NOT_BLANK_PATTERN),
                name="imports_mapping_reason_for_change",
            ),
        ]

    def __str__(self):
        return f"{self.test_id} v{self.version}"

    @property
    def delimiter(self):
        return SEPARATORS[self.separator]


class MappingLine(models.Model):
    mapping = models.ForeignKey(Mapping, on_delete=models.PROTECT, related_name="lines")
    component = models.ForeignKey("catalog.Component", on_delete=models.PROTECT, related_name="+")
    name = models.CharField(max_length=COLUMN_MAX)

    class Meta:
        ordering = ["mapping", "pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["mapping", "component"], name="imports_mappingline_component"
            ),
            models.CheckConstraint(
                condition=Q(name__regex=NOT_BLANK_PATTERN), name="imports_mappingline_name"
            ),
        ]

    def __str__(self):
        return self.name


class FileKind(models.TextChoices):
    TEXT = "text", "Delimited text"
    XLSX = "xlsx", "Excel workbook (XLSX)"


class ResultFile(models.Model):
    run = models.ForeignKey("runs.Run", on_delete=models.PROTECT, related_name="+")
    mapping = models.ForeignKey(Mapping, on_delete=models.PROTECT, related_name="files")
    original_name = models.CharField(max_length=NAME_MAX)
    kind = models.CharField(max_length=10, choices=FileKind.choices)
    size = models.PositiveIntegerField()
    sha256 = models.CharField(max_length=64)
    row_count = models.PositiveIntegerField()
    imported_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    imported_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-imported_at", "-pk"]
        constraints = [
            models.CheckConstraint(condition=Q(size__gt=0), name="imports_resultfile_size"),
            models.CheckConstraint(
                condition=Q(sha256__regex="^[0-9a-f]{64}$"), name="imports_resultfile_sha256"
            ),
            models.CheckConstraint(
                condition=Q(kind__in=FileKind.values), name="imports_resultfile_kind"
            ),
            models.CheckConstraint(
                condition=Q(original_name__regex=NOT_BLANK_PATTERN),
                name="imports_resultfile_name",
            ),
        ]

    def __str__(self):
        return self.original_name


class ResultFileBlob(models.Model):
    file = models.OneToOneField(
        ResultFile, on_delete=models.PROTECT, primary_key=True, related_name="blob"
    )
    data = models.BinaryField()

    def __str__(self):
        return str(self.file_id)


class ImportedValue(models.Model):
    file = models.ForeignKey(ResultFile, on_delete=models.PROTECT, related_name="values")
    row = models.PositiveIntegerField()
    order = models.ForeignKey("accessions.OrderedTest", on_delete=models.PROTECT, related_name="+")
    component = models.ForeignKey("catalog.Component", on_delete=models.PROTECT, related_name="+")
    revision = models.OneToOneField(
        "results.ResultRevision", on_delete=models.PROTECT, related_name="+"
    )
    value_text = models.TextField(blank=True)

    class Meta:
        ordering = ["file", "row", "pk"]
        constraints = [
            models.CheckConstraint(condition=Q(row__gte=1), name="imports_importedvalue_row"),
            models.UniqueConstraint(
                fields=["file", "order", "component"], name="imports_importedvalue_once"
            ),
        ]

    def __str__(self):
        return f"{self.file_id}/{self.row}"
