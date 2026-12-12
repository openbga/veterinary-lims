from django import forms

from accounts.confirmation import ConfirmIdentity
from catalog.models import Section, Test
from core.lab_profile_forms import DATE, GroupedForm
from core.lookups import RemoteSelect, role_holders, staff_label

from .lookups import scope_label
from .models import MAX_NOTICE, Action


class RegisterFilter(forms.Form):
    q = forms.CharField(required=False, label="Search")
    status = forms.ChoiceField(
        required=False,
        choices=[
            ("", "All records"),
            ("current", "Current"),
            ("ending", "Ending soon"),
            ("future", "Upcoming"),
            ("expired", "Expired"),
            ("withdrawn", "Withdrawn"),
        ],
    )
    action = forms.ChoiceField(
        required=False, label="Work", choices=[("", "All work"), *Action.choices]
    )


class StaffChoice(forms.ModelChoiceField):
    label_from_instance = staticmethod(staff_label)


class ScopeChoice(forms.ModelChoiceField):
    label_from_instance = staticmethod(scope_label)


class GrantForm(ConfirmIdentity, GroupedForm, forms.Form):
    user = StaffChoice(
        label="Staff member", queryset=role_holders(), widget=RemoteSelect("authorization-staff")
    )
    action = forms.ChoiceField(
        label="Work",
        choices=[("", "Choose work"), *Action.choices],
        help_text="A certification is a separate record for one official test. "
        "Entry and review still need a personal grant.",
    )
    section = ScopeChoice(
        required=False,
        queryset=Section.objects.order_by("name", "pk"),
        help_text="Choose a section or a test. Section grants follow the section on the order.",
    )
    test = ScopeChoice(
        required=False,
        queryset=Test.objects.all(),
        widget=RemoteSelect("authorization-tests"),
        help_text="A test grant follows the test if it moves to a different section.",
    )
    starts_on = forms.DateField(label="First day", widget=DATE)
    ends_on = forms.DateField(
        label="Last day",
        widget=DATE,
        required=False,
        help_text="Include this day. Required for a certification. Leave blank for no end.",
    )
    reference = forms.CharField(
        label="Evidence reference",
        max_length=200,
        help_text="Use the laboratory's record number or reference. Leave personal details out.",
    )
    groups = (
        ("Person and work", ("user", "action")),
        ("Scope", ("section", "test")),
        ("Validity and evidence", ("starts_on", "ends_on", "reference")),
    )


class WithdrawForm(ConfirmIdentity, GroupedForm, forms.Form):
    reason = forms.CharField(
        label="Reason",
        max_length=2000,
        widget=forms.Textarea(attrs={"rows": 3}),
        help_text="The reason stays in the history. Leave personal details out.",
    )
    groups = ((None, ("reason",)),)


class NoticeForm(GroupedForm, forms.Form):
    groups = ((None, ("days",)),)
    days = forms.IntegerField(
        label="Notice period",
        min_value=0,
        max_value=MAX_NOTICE,
        widget=forms.NumberInput(attrs={"unit": "days"}),
        help_text="Count calendar days from today. Use 0 for records ending today only.",
    )
    expected_revision = forms.IntegerField(widget=forms.HiddenInput, min_value=0)
