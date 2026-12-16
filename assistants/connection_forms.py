"""The approval a person gives an assistant, and an administrator's end of someone's connection.
Both ask the person to confirm it is them (accounts.confirmation)."""

from django import forms

from accounts.confirmation import ConfirmIdentity
from core.forms import StyledForm
from core.lab_profile_forms import GroupedForm


class ConsentForm(ConfirmIdentity, GroupedForm, StyledForm, forms.Form):
    approval = forms.CharField(widget=forms.HiddenInput)


class EndConnectionForm(ConfirmIdentity, GroupedForm, StyledForm, forms.Form):
    reason = forms.CharField(
        label="Reason",
        max_length=1000,
        widget=forms.Textarea(attrs={"rows": 3}),
        help_text="Kept with the ended connection.",
    )
    groups = (("End access", ["reason"]),)
