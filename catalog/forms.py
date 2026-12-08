from django import forms

from animals.forms import CodeField
from core.forms import REASON_HELP, ActiveFilter, GroupedForm, StaffChoiceField, StyledForm

from .models import Coolant, Section, SpecimenType, Unit
from .selectors import lead_candidates


def _reason_field():
    return forms.CharField(
        label="Reason for change", help_text=REASON_HELP, widget=forms.Textarea(attrs={"rows": 2})
    )


def _retire_help(noun):
    return (
        f"Clear to retire the {noun}. It stays on the records that use it and is no longer "
        "offered for new ones."
    )


class StatusFilter(ActiveFilter):
    active = forms.ChoiceField(
        required=False,
        choices=[("", "All statuses"), ("all", "All"), ("yes", "Active"), ("no", "Retired")],
        label="Status",
    )


class SectionForm(GroupedForm, StyledForm, forms.ModelForm):
    groups = (
        ("Section", (("name", "col-md-8"), ("code", "col-md-4"), ("lead", "col-md-8"))),
        ("Status", (("is_active", "col-12"),)),
        ("Change record", (("reason", "col-12"),)),
    )

    # A short list (the laboratory's supervisors), so an inline choice. The section's current
    # lead stays offered whatever it holds now; catalog.services decides again for a new one.
    lead = StaffChoiceField(
        queryset=lead_candidates(),
        widget=forms.Select,
        required=False,
        empty_label="No lead",
        label="Lead supervisor",
        help_text=Section._meta.get_field("lead").help_text,
    )

    class Meta:
        model = Section
        fields = ["name", "code", "lead"]
        field_classes = {"code": CodeField}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["lead"].queryset = lead_candidates(self.instance.lead_id)


class SectionEditForm(SectionForm):
    """Edit: the code is shown on the record page and never changes, so it is not a field."""

    expected_revision = forms.IntegerField(widget=forms.HiddenInput)
    reason = _reason_field()

    class Meta(SectionForm.Meta):
        fields = ["name", "lead", "is_active"]
        help_texts = {"is_active": _retire_help("section")}


class SpecimenTypeForm(GroupedForm, StyledForm, forms.ModelForm):
    groups = (
        (
            "Specimen type",
            (
                ("name", "col-md-8"),
                ("code", "col-md-4"),
                ("container", "col-md-8"),
                ("coolant", "col-md-4"),
            ),
        ),
        ("Handling", (("divisible", "col-12"),)),
        ("Status", (("is_active", "col-12"),)),
        ("Change record", (("reason", "col-12"),)),
    )

    class Meta:
        model = SpecimenType
        fields = ["name", "code", "container", "coolant", "divisible"]
        field_classes = {"code": CodeField}


class SpecimenTypeEditForm(SpecimenTypeForm):
    expected_revision = forms.IntegerField(widget=forms.HiddenInput)
    reason = _reason_field()

    class Meta(SpecimenTypeForm.Meta):
        fields = ["name", "container", "coolant", "divisible", "is_active"]
        help_texts = {"is_active": _retire_help("specimen type")}


class UnitForm(GroupedForm, StyledForm, forms.ModelForm):
    groups = (
        (
            "Unit",
            (
                ("symbol", "col-md-8"),
                ("code", "col-md-4"),
                ("ucum_code", "col-md-6"),
                ("description", "col-md-6"),
            ),
        ),
        ("Status", (("is_active", "col-12"),)),
        ("Change record", (("reason", "col-12"),)),
    )

    class Meta:
        model = Unit
        fields = ["symbol", "code", "ucum_code", "description"]
        field_classes = {"code": CodeField}
        labels = {"symbol": "Symbol"}


class UnitEditForm(UnitForm):
    expected_revision = forms.IntegerField(widget=forms.HiddenInput)
    reason = _reason_field()

    class Meta(UnitForm.Meta):
        fields = ["symbol", "ucum_code", "description", "is_active"]
        help_texts = {"is_active": _retire_help("unit")}


class SpecimenTypeFilter(StatusFilter):
    coolant = forms.ChoiceField(
        required=False, choices=[("", "Any coolant"), *Coolant.choices], label="Coolant"
    )
