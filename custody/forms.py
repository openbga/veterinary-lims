"""The signature password is always present, never redisplayed and never cached."""

import re

from django import forms
from django.conf import settings
from django.utils import timezone

from accessions.days import laboratory_zone
from accessions.forms import DATETIME, ReceivedAtField
from accounts.confirmation import password_field
from core.forms import StyledForm

from .chain import STALE
from .models import PARTY_MAX, REASON_MAX, SEAL_MAX


class CustodyForm(StyledForm, forms.Form):
    shown = forms.CharField(
        widget=forms.HiddenInput, max_length=64, error_messages={"required": STALE}
    )


class MarkForm(CustodyForm):
    confirm = forms.BooleanField(
        label="I confirm this accession is a legal case.",
        error_messages={"required": "Confirm the designation to mark the accession."},
    )


class TransferTime(ReceivedAtField):
    """As at receipt, accept a local date and time, to the minute. Never assume midnight."""

    input_formats = ("%Y-%m-%dT%H:%M",)

    def prepare_value(self, value):
        with timezone.override(laboratory_zone()):
            return super().prepare_value(value)

    def to_python(self, value):
        if value in self.empty_values:
            return None
        if not isinstance(value, str) or not re.fullmatch(
            r"[0-9]{4}-[0-9]{2}-[0-9]{2}[T ][0-9]{2}:[0-9]{2}", value
        ):
            raise forms.ValidationError("Enter a date and time in the form YYYY-MM-DD HH:MM.")
        # Compare the same spelling against the stored instant and the repeated-hour parser.
        with timezone.override(laboratory_zone()):
            return super().to_python(value.replace(" ", "T"))


def reason_field():
    return forms.CharField(
        label="Reason for correction",
        max_length=REASON_MAX,
        widget=forms.Textarea(attrs={"rows": 2}),
        help_text="The reason stays in the signed history. Leave out personal details.",
    )


class TransferForm(CustodyForm):
    handed_by = forms.CharField(label="Handed over by", max_length=PARTY_MAX)
    handed_to = forms.CharField(label="Handed to", max_length=PARTY_MAX)
    occurred_at = TransferTime(label="Transfer time", widget=DATETIME)
    seal = forms.CharField(label="Seal reference", max_length=SEAL_MAX)
    reason = reason_field()
    confirm_password = password_field()

    def __init__(self, *args, chain, target, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["occurred_at"].help_text = f"Laboratory time ({settings.TIME_ZONE})."
        self.fields[
            "confirm_password"
        ].help_text = "Your signature approves this entry. Enter your password each time."
        if target is None:
            self.fields.pop("reason")
            if chain.holder:
                self.initial["handed_by"] = chain.holder
                self.fields["handed_by"].help_text = "Must match the last recipient."
        else:
            self.fields["occurred_at"].stored = target.occurred_at
            for name in ("handed_by", "handed_to", "occurred_at", "seal"):
                self.initial[name] = getattr(target, name)


class HandoverForm(CustodyForm):
    """The one name two consecutive transfers share: the recipient of the first and the person
    handing over the second."""

    name = forms.CharField(
        label="Corrected name",
        max_length=PARTY_MAX,
        help_text="Replaces the recipient of this transfer and the person handing over the next.",
    )
    reason = reason_field()
    confirm_password = password_field()

    def __init__(self, *args, target, **kwargs):
        super().__init__(*args, **kwargs)
        self.initial["name"] = target.handed_to
        self.fields[
            "confirm_password"
        ].help_text = "Your signature approves both corrections. Enter your password each time."
