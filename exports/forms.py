"""Fields for administering local report handoffs."""

from django import forms

from animals.models import CODE_MAX
from core.concurrency import protect_form
from core.forms import REASON_HELP, SearchFilter, StyledForm
from core.widgets import SuggestInput
from terminology.models import SYSTEM_MAX
from terminology.selectors import systems_in_use

from .models import State


class DispatchFilter(SearchFilter):
    status = forms.ChoiceField(
        required=False, choices=[("", "All statuses"), *State.choices], label="Status"
    )


class TargetForm(StyledForm, forms.Form):
    code = forms.CharField(
        label="Target code",
        max_length=CODE_MAX,
        help_text="Permanent code, such as WEST. Use letters, digits, hyphens or underscores.",
    )
    system = forms.CharField(
        label="Code system",
        max_length=SYSTEM_MAX,
        widget=SuggestInput(suggestions=systems_in_use),
        help_text="Use the name from Code maps. Leave out addresses, passwords and keys.",
    )
    enabled = forms.BooleanField(
        required=False,
        label="Enable local handoff",
        help_text="Queue new report versions for this target. Earlier releases stay as they are.",
    )
    reason = forms.CharField(
        label="Reason", help_text=REASON_HELP, widget=forms.Textarea(attrs={"rows": 3})
    )

    def __init__(self, *args, target=None, **kwargs):
        super().__init__(*args, **kwargs)
        if target:
            self.initial.update(code=target.code, system=target.system, enabled=target.enabled)
            self.fields["code"].disabled = True
            protect_form(self, target)
        else:
            self.fields.pop("reason")


class ResendForm(StyledForm, forms.Form):
    shown = forms.CharField(widget=forms.HiddenInput)
    reason = forms.CharField(
        label="Reason",
        help_text="Explain why you need another local copy. Leave out personal details.",
        widget=forms.Textarea(attrs={"rows": 3}),
    )
