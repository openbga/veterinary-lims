"""The mapping list's filter, the mapping form and the two steps of importing a file."""

import base64
import binascii

from django import forms
from django.core.exceptions import ValidationError

from core.forms import REASON_HELP, SearchFilter, StyledForm

from .models import (
    COLUMN_MAX,
    HEADER_ROW_MAX,
    REASON_MAX,
    DecimalMark,
    Identifies,
    Separator,
    Shape,
)
from .reading import MAX_BYTES, MAX_ROWS

RESELECT = "Choose the file and preview it again."


class MappingFilter(SearchFilter):
    pass


class MappingForm(StyledForm, forms.Form):
    """A test's mapping: how to read its files, and each line's name in them."""

    expected_version = forms.IntegerField(widget=forms.HiddenInput, min_value=0)
    kept_revision = "expected_version"
    separator = forms.ChoiceField(
        choices=Separator.choices,
        help_text="Between the cells of a text file. A workbook (XLSX) is read without it.",
    )
    decimal_mark = forms.ChoiceField(
        choices=DecimalMark.choices,
        help_text="In the numbers of a text file. A workbook's numbers are read as stored.",
    )
    header_row = forms.IntegerField(
        label="Row naming the columns",
        min_value=1,
        max_value=HEADER_ROW_MAX,
        initial=1,
        help_text="Rows above it are ignored. Rows below it hold results.",
    )
    identifier_column = forms.CharField(
        label="Identifier column",
        max_length=COLUMN_MAX,
        help_text="The heading of the column naming the specimen or the well.",
    )
    identifies = forms.ChoiceField(
        label="The identifier column holds",
        choices=Identifies.choices,
        help_text="A well such as B3 on a plate, or a position number on a run without one.",
    )
    shape = forms.ChoiceField(label="Layout", choices=Shape.choices)
    line_column = forms.CharField(
        label="Line column",
        max_length=COLUMN_MAX,
        required=False,
        help_text="Long layout only: the heading of the column naming the line.",
    )
    value_column = forms.CharField(
        label="Value column",
        max_length=COLUMN_MAX,
        required=False,
        help_text="Long layout only: the heading of the column holding the value.",
    )
    reason = forms.CharField(
        label="Reason for the change",
        max_length=REASON_MAX,
        widget=forms.Textarea(attrs={"rows": 2}),
        help_text=REASON_HELP,
    )

    def __init__(self, *args, components, mapping=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.components = components
        names = {}
        if mapping is not None:
            names = {line.component_id: line.name for line in mapping.lines.all()}
            for name in (
                "separator",
                "decimal_mark",
                "header_row",
                "identifier_column",
                "identifies",
                "shape",
                "line_column",
                "value_column",
            ):
                self.initial.setdefault(name, getattr(mapping, name))
        else:
            del self.fields["reason"]
        self.initial.setdefault("expected_version", mapping.version if mapping else 0)
        for component in components:
            unit = f" ({component.unit_symbol})" if component.unit_symbol else ""
            self.fields[self.line_field(component)] = forms.CharField(
                label=f"{component.name}{unit}",
                max_length=COLUMN_MAX,
                required=False,
                help_text=f"{component.code}. Its name in the file: the column's heading in a "
                "wide file, the line column's text in a long one. Leave empty not to read it.",
            )
            self.initial.setdefault(
                self.line_field(component), names.get(component.component_id, "")
            )

    @staticmethod
    def line_field(component):
        return f"line_{component.component_id}"

    def grouped(self):
        """The form's sections (includes/form_sections.html)."""
        reading = [
            self[name]
            for name in (
                "separator",
                "decimal_mark",
                "header_row",
                "identifier_column",
                "identifies",
                "shape",
                "line_column",
                "value_column",
            )
        ]
        lines = [self[self.line_field(component)] for component in self.components]
        groups = [("How to read the file", reading), ("Lines read and their names", lines)]
        if "reason" in self.fields:
            groups.append(("Reason", [self["reason"]]))
        return groups

    def values(self):
        data = self.cleaned_data
        return {
            "expected_version": data["expected_version"],
            "separator": data["separator"],
            "decimal_mark": data["decimal_mark"],
            "header_row": data["header_row"],
            "identifier_column": data["identifier_column"],
            "identifies": data["identifies"],
            "shape": data["shape"],
            "line_column": data["line_column"],
            "value_column": data["value_column"],
            "lines": {c.component_id: data.get(self.line_field(c), "") for c in self.components},
            "reason": data.get("reason", ""),
        }


class UploadForm(StyledForm, forms.Form):
    file = forms.FileField(
        label="Result file",
        widget=forms.FileInput(attrs={"accept": ".csv,.tsv,.txt,.xlsx"}),
        help_text=f"Delimited text (UTF-8) or an Excel workbook (XLSX). Up to "
        f"{MAX_BYTES // 1024} KiB and {MAX_ROWS:,} rows.",
    )

    def clean_file(self):
        upload = self.cleaned_data["file"]
        data = upload.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            raise ValidationError(f"Choose a file of at most {MAX_BYTES // 1024} KiB.")
        return upload.name or "", data


class ConfirmForm(StyledForm, forms.Form):
    payload = forms.CharField(widget=forms.HiddenInput, max_length=4 * ((MAX_BYTES + 2) // 3))
    # Not stripped: the preview binds the name exactly as uploaded, spaces included.
    name = forms.CharField(widget=forms.HiddenInput, max_length=400, strip=False)
    token = forms.CharField(widget=forms.HiddenInput, max_length=1024)

    def clean_payload(self):
        try:
            return base64.b64decode(self.cleaned_data["payload"], validate=True)
        except ValueError, binascii.Error:
            raise ValidationError(RESELECT) from None
