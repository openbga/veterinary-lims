"""The approval a person gives an assistant, and an administrator's end of someone's connection.
Both ask the person to confirm it is them (accounts.confirmation), and both are worded in the
person's language like their pages (core.language)."""

from django import forms
from django.utils.translation import gettext_lazy as _

from accounts.confirmation import ConfirmIdentity
from core.forms import StyledForm
from core.lab_profile_forms import GroupedForm


class ConsentForm(ConfirmIdentity, GroupedForm, StyledForm, forms.Form):
    confirm_translated = True
    approval = forms.CharField(widget=forms.HiddenInput)


class EndConnectionForm(ConfirmIdentity, GroupedForm, StyledForm, forms.Form):
    confirm_translated = True
    reason = forms.CharField(
        label=_("Reason"),
        max_length=1000,
        widget=forms.Textarea(attrs={"rows": 3}),
        help_text=_("Kept with the ended connection."),
    )
    groups = ((_("End access"), ["reason"]),)
