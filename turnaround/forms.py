"""Staff report filters and the supervisor's calendar and target forms."""

import calendar

from django import forms

from accounts.kept import drawn_revision
from catalog.models import Section
from core.forms import REASON_HELP, GroupedForm, SearchFilter, StyledForm

from .models import MAX_BUSINESS_DAYS

WEEKDAYS = tuple(enumerate(calendar.day_name))

# The deadline filter of every list of open orders with a due day (turnaround.selectors.
# filter_deadline): the Turnaround page and the sections' result entry worklists.
DEADLINE_CHOICES = [
    ("", "All open orders"),
    ("overdue", "Overdue"),
    ("today", "Due today"),
    ("unscheduled", "No target"),
]


class WorkFilter(SearchFilter):
    section = forms.ModelChoiceField(
        queryset=Section.objects.order_by("name", "pk"), required=False, empty_label="All sections"
    )
    deadline = forms.ChoiceField(required=False, choices=DEADLINE_CHOICES)


class MonthFilter(StyledForm, forms.Form):
    month = forms.DateField(
        label="Receipt month",
        input_formats=["%Y-%m"],
        widget=forms.TextInput(attrs={"placeholder": "YYYY-MM", "maxlength": "7"}),
        help_text="Enter the year and month, for example 2026-12.",
    )


class ChangeForm(GroupedForm, StyledForm, forms.Form):
    """The hidden revision is one-based. Recovery reserves zero for an unknown reading."""

    kept_revision = "expected_revision"
    expected_revision = forms.IntegerField(widget=forms.HiddenInput, min_value=1)

    def clean_expected_revision(self):
        return self.cleaned_data["expected_revision"] - 1

    reason = forms.CharField(
        label="Reason for change",
        max_length=1000,
        help_text=REASON_HELP + " Leave out personal and contact details.",
        widget=forms.Textarea(attrs={"rows": 2}),
    )


class WeekdaysForm(ChangeForm):
    weekdays = forms.TypedMultipleChoiceField(
        label="Working days",
        choices=WEEKDAYS,
        coerce=int,
        help_text="Choose at least one weekday the laboratory works.",
    )
    groups = (("Laboratory week", (("weekdays", "col-12"), ("reason", "col-12"))),)


class HolidayForm(ChangeForm):
    day = forms.DateField(
        label="Date", widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")
    )
    name = forms.CharField(label="Holiday name", max_length=120)
    active = forms.BooleanField(
        label="Active holiday",
        required=False,
        initial=True,
        help_text="An active holiday is skipped when counting working days. Clear to retire it.",
    )
    groups = (
        (
            "Holiday",
            (("day", "col-md-6"), ("name", "col-md-6"), ("active", "col-12"), ("reason", "col-12")),
        ),
    )

    def __init__(self, *args, creating=False, **kwargs):
        super().__init__(*args, **kwargs)
        if creating:
            for name in ("active", "reason", "expected_revision"):
                del self.fields[name]
            self.kept_revision = None


class TargetForm(ChangeForm):
    business_days = forms.IntegerField(
        label="Business days",
        min_value=0,
        max_value=MAX_BUSINESS_DAYS,
        required=False,
        widget=forms.TextInput(attrs={"inputmode": "numeric"}),
        help_text=f"Use 0 to {MAX_BUSINESS_DAYS} business days. Leave empty for no due date.",
    )
    groups = (("Turnaround target", (("business_days", "col-md-6"), ("reason", "col-12"))),)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # The first numeric target is an addition. The service rechecks the revision
        # under lock and requires the reason on every correction, including removal.
        if drawn_revision(self) == 1:
            self.fields["reason"].required = False
