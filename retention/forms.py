"""The shared dialogs always submit the exact reading the user saw."""

import re

from django import forms
from django.utils import timezone

from accessions.days import laboratory_zone
from core.forms import SearchFilter, StyledForm

from .models import Kind


class Filter(SearchFilter):
    state = forms.ChoiceField(
        label="Status",
        required=False,
        choices=[
            ("", "All specimens"),
            ("due", "Due for disposal"),
            ("scheduled", "Scheduled"),
            ("review", "Needs review"),
            ("recorded", "Disposal recorded"),
        ],
    )


class ClassFilter(SearchFilter):
    configured = forms.ChoiceField(
        label="Class",
        required=False,
        choices=[
            ("", "All tests"),
            ("yes", "Class assigned"),
            ("no", "No class"),
        ],
    )


class EntryForm(StyledForm, forms.Form):
    kept_claim = "claim"
    claim = forms.CharField(widget=forms.HiddenInput)

    def restore_kept_claim(self, value, given):
        self.initial["claim"] = value


def reason_field():
    return forms.CharField(
        label="Reason",
        max_length=1000,
        widget=forms.Textarea(attrs={"rows": 2}),
        help_text="Kept in history. Leave out personal and contact details.",
    )


def period_field(label, help_text, *, required=True):
    return forms.IntegerField(
        label=label,
        min_value=1,
        required=required,
        help_text=help_text,
        widget=forms.TextInput(attrs={"inputmode": "numeric", "unit": "days"}),
    )


class ClassForm(EntryForm):
    name = forms.CharField(label="Class name", max_length=80)
    days = period_field(
        "Standard period", "Whole calendar days after final release. Release is day zero."
    )
    positive_days = period_field(
        "Positive period",
        "Optional. Enter a longer period only if the laboratory uses a positive classification.",
        required=False,
    )
    reason = reason_field()


class ReviewForm(EntryForm):
    def __init__(self, *args, reading, **kwargs):
        super().__init__(*args, **kwargs)
        self.questions = {}
        for row in reading.orders:
            if row.policy and row.policy.positive_days:
                key = f"classification_{row.order.pk}"
                self.questions[key] = row.order.pk
                self.fields[key] = forms.ChoiceField(
                    label=f"{row.order.code} classification",
                    choices=[
                        ("", "Choose a classification"),
                        ("standard", f"Standard ({row.policy.days} days)"),
                        ("positive", f"Positive ({row.policy.positive_days} days)"),
                    ],
                    widget=forms.Select(attrs={"class": "form-select"}),
                )
        self.fields["reason"] = reason_field()
        self.fields["reason"].widget.attrs["class"] = "form-control"

    def values(self):
        data = self.cleaned_data
        return {
            "claim": data["claim"],
            "reason": data["reason"],
            "classifications": {pk: data[key] == "positive" for key, pk in self.questions.items()},
        }


class LocalEventTime(forms.DateTimeField):
    """Require a local clock time, retaining seconds on a reference-only correction."""

    stored = None

    def prepare_value(self, value):
        with timezone.override(laboratory_zone()):
            return super().prepare_value(value)

    def to_python(self, value):
        if not value:
            return None
        if not isinstance(value, str) or not re.fullmatch(
            r"[0-9]{4}-[0-9]{2}-[0-9]{2}[T ][0-9]{2}:[0-9]{2}(?::[0-9]{2})?", value
        ):
            raise forms.ValidationError("Enter a local date and time as YYYY-MM-DD HH:MM.")
        value = value.replace(" ", "T")
        with timezone.override(laboratory_zone()):
            if self.stored:
                local = timezone.localtime(self.stored)
                if value in (f"{local:%Y-%m-%dT%H:%M}", f"{local:%Y-%m-%dT%H:%M:%S}"):
                    return self.stored
            return super().to_python(value)


class EventForm(EntryForm):
    location = forms.CharField(
        label="Location reference",
        max_length=80,
        help_text="The laboratory’s local reference. Leave out personal and contact details.",
    )
    occurred_at = LocalEventTime(
        label="Event date and time",
        widget=forms.DateTimeInput(attrs={"type": "datetime-local"}, format="%Y-%m-%dT%H:%M"),
        input_formats=["%Y-%m-%dT%H:%M", "%Y-%m-%dT%H:%M:%S"],
    )
    reason = reason_field()

    def __init__(self, *args, kind, **kwargs):
        super().__init__(*args, **kwargs)
        when = self.fields["occurred_at"]
        when.stored = self.initial.get("occurred_at")
        when.help_text = (
            f"When this happened in {laboratory_zone().key}. The entry time is recorded separately."
        )
        if kind in (Kind.DISPOSAL, Kind.WITHDRAWAL):
            del self.fields["location"]
        if kind == Kind.WITHDRAWAL:
            del self.fields["occurred_at"]
        if kind not in (Kind.CORRECTION, Kind.WITHDRAWAL):
            del self.fields["reason"]

    def clean_occurred_at(self):
        moment = self.cleaned_data["occurred_at"]
        if moment > timezone.now():
            raise forms.ValidationError("This time is in the future.")
        return moment
