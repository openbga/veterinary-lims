"""Forms of the code map pages. They check the shape of what is typed; terminology.services decides
everything else again under its locks, and terminology.importing reads the file."""

from django import forms

from core.forms import REASON_HELP, GroupedForm, SearchFilter, StyledForm
from core.widgets import SuggestInput

from .local_codes import LISTED_KINDS
from .models import CodeMap, LocalKind
from .selectors import systems_in_use
from .services import KNOWN_SYSTEMS

STATUS_CHOICES = [
    ("", "Any status"),
    ("in_use", "In use today"),
    ("scheduled", "Not yet in use"),
    ("ended", "Ended"),
]


def _system_suggestions():
    seen = {name.casefold(): name for name in KNOWN_SYSTEMS}
    for name in systems_in_use():
        seen.setdefault(name.casefold(), name)
    return list(seen.values())


def _date_field(label, help_text, required):
    return forms.DateField(
        label=label,
        required=required,
        help_text=help_text,
        widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
    )


def _system_field(required=True, help_text=None):
    return forms.CharField(
        label="Code system",
        max_length=CodeMap._meta.get_field("system").max_length,
        required=required,
        help_text=help_text or CodeMap._meta.get_field("system").help_text,
        widget=SuggestInput(suggestions=_system_suggestions),
    )


class MapFilter(SearchFilter):
    kind = forms.ChoiceField(
        required=False, choices=[("", "Any kind"), *LocalKind.choices], label="Kind of record"
    )
    system = forms.CharField(
        required=False,
        max_length=CodeMap._meta.get_field("system").max_length,
        label="Code system",
        widget=SuggestInput(suggestions=_system_suggestions),
    )
    status = forms.ChoiceField(required=False, choices=STATUS_CHOICES, label="Status")


class MapForm(GroupedForm, StyledForm, forms.Form):
    """A new map. The local record is named by its kind and local code
    (terminology.local_codes), so a map can be added before the record exists."""

    groups = (
        ("Laboratory record", (("local_kind", "col-md-6"), ("local_code", "col-md-6"))),
        (
            "External code",
            (
                ("system", "col-md-6"),
                ("code", "col-md-6"),
                ("display", "col-12"),
                ("system_release", "col-md-6"),
            ),
        ),
        ("Days in use", (("valid_from", "col-md-6"), ("valid_to", "col-md-6"))),
        ("Note", (("note", "col-12"),)),
    )

    local_kind = forms.ChoiceField(
        label="Kind of record",
        choices=[("", "Select…"), *LocalKind.choices],
        help_text=CodeMap._meta.get_field("local_kind").help_text,
    )
    local_code = forms.CharField(
        label="Local code",
        max_length=CodeMap._meta.get_field("local_code").max_length,
        help_text=CodeMap._meta.get_field("local_code").help_text,
    )
    system = _system_field()
    code = forms.CharField(
        max_length=CodeMap._meta.get_field("code").max_length,
        help_text=CodeMap._meta.get_field("code").help_text,
        strip=True,
    )
    display = forms.CharField(
        label="Display text",
        required=False,
        max_length=CodeMap._meta.get_field("display").max_length,
        help_text=CodeMap._meta.get_field("display").help_text,
    )
    system_release = forms.CharField(
        label="Release",
        required=False,
        max_length=CodeMap._meta.get_field("system_release").max_length,
        help_text=CodeMap._meta.get_field("system_release").help_text,
    )
    valid_from = _date_field(
        "In use from", CodeMap._meta.get_field("valid_from").help_text, required=True
    )
    valid_to = _date_field("Ends on", CodeMap._meta.get_field("valid_to").help_text, False)
    note = forms.CharField(
        required=False,
        max_length=CodeMap._meta.get_field("note").max_length,
        help_text=CodeMap._meta.get_field("note").help_text,
        widget=forms.Textarea(attrs={"rows": 2}),
    )

    def clean(self):
        data = super().clean()
        start, end = data.get("valid_from"), data.get("valid_to")
        if start and end and end <= start:
            self.add_error("valid_to", "The end must be after the first day in use.")
        return data


class MapEditForm(GroupedForm, StyledForm, forms.Form):
    """Correct a map's code, display text, release or note, or give or move its end."""

    kept_revision = "expected_revision"  # accounts.kept: typing given back is checked as drawn

    groups = (
        (
            "External code",
            (("code", "col-md-6"), ("system_release", "col-md-6"), ("display", "col-12")),
        ),
        ("Days in use", (("valid_to", "col-md-6"),)),
        ("Note", (("note", "col-12"),)),
        ("Change record", (("reason", "col-12"),)),
    )

    code = MapForm.base_fields["code"]
    display = MapForm.base_fields["display"]
    system_release = MapForm.base_fields["system_release"]
    valid_to = _date_field(
        "Ends on",
        "The first day the map no longer applies: today or later. Once reached it no longer "
        "moves, and an end is never removed.",
        False,
    )
    note = MapForm.base_fields["note"]
    expected_revision = forms.IntegerField(widget=forms.HiddenInput, min_value=1)
    reason = forms.CharField(
        label="Reason for change",
        max_length=1000,
        help_text=REASON_HELP + " Do not put a person's contact details here.",
        widget=forms.Textarea(attrs={"rows": 2}),
    )


class UnmappedFilter(StyledForm, forms.Form):
    kind = forms.ChoiceField(
        choices=[(kind.value, kind.label) for kind in LISTED_KINDS], label="Kind of record"
    )
    system = _system_field(
        help_text="The code system to check, for example the one a message needs."
    )
    retired = forms.BooleanField(required=False, label="Include retired records")


class UploadForm(StyledForm, forms.Form):
    file = forms.FileField(
        label="CSV file",
        help_text="A CSV file with a header row, saved as CSV UTF-8. The file is read, not kept.",
        widget=forms.FileInput(attrs={"accept": ".csv,text/csv"}),
    )


class CommitForm(forms.Form):
    payload = forms.CharField(widget=forms.HiddenInput)
    token = forms.CharField(widget=forms.HiddenInput, max_length=2000)
