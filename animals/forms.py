from django import forms

from core.forms import REASON_HELP, ActiveFilter, GroupedForm, StyledForm

from .models import Breed, Species, TaxonomicGroup
from .services import normalise_code


class CodeField(forms.CharField):
    """A code as it is stored: spaces removed and letters as capitals before the model's checks,
    so `dog` is checked, and saved, as DOG."""

    def to_python(self, value):
        return normalise_code(super().to_python(value))


class SpeciesForm(GroupedForm, StyledForm, forms.ModelForm):
    groups = (
        (
            "Species",
            (
                ("common_name", "col-md-8"),
                ("code", "col-md-4"),
                ("scientific_name", "col-md-8"),
                ("group", "col-md-4"),
            ),
        ),
        ("Sex values", (("neutered_sex_values", "col-12"),)),
        ("Status", (("is_active", "col-12"),)),
        ("Change record", (("reason", "col-12"),)),
    )

    class Meta:
        model = Species
        fields = ["common_name", "code", "scientific_name", "group", "neutered_sex_values"]
        field_classes = {"code": CodeField}
        labels = {"common_name": "Common name", "scientific_name": "Scientific name"}


class SpeciesEditForm(SpeciesForm):
    """Edit: the code is shown on the record page and never changes, so it is not a field."""

    expected_revision = forms.IntegerField(widget=forms.HiddenInput)
    reason = forms.CharField(
        label="Reason for change", help_text=REASON_HELP, widget=forms.Textarea(attrs={"rows": 2})
    )

    class Meta(SpeciesForm.Meta):
        fields = ["common_name", "scientific_name", "group", "neutered_sex_values", "is_active"]
        help_texts = {
            "is_active": "Clear to retire the species. It stays on the records that use it and "
            "is no longer offered for new ones."
        }


class BreedForm(GroupedForm, StyledForm, forms.ModelForm):
    groups = (
        ("Breed", (("name", "col-md-8"), ("code", "col-md-4"))),
        ("Status", (("is_active", "col-12"),)),
        ("Change record", (("reason", "col-12"),)),
    )

    class Meta:
        model = Breed
        fields = ["name", "code"]
        field_classes = {"code": CodeField}


class BreedEditForm(BreedForm):
    expected_revision = forms.IntegerField(widget=forms.HiddenInput)
    reason = forms.CharField(
        label="Reason for change", help_text=REASON_HELP, widget=forms.Textarea(attrs={"rows": 2})
    )

    class Meta(BreedForm.Meta):
        fields = ["name", "code", "is_active"]
        help_texts = {
            "is_active": "Clear to retire the breed. It stays on the records that use it and is "
            "no longer offered for new ones."
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.code:
            # Given once, a code never changes: shown, and not read from the post.
            field = self.fields["code"]
            field.disabled = True
            field.help_text = "Given once, a breed's code never changes."


class SpeciesFilter(ActiveFilter):
    active = forms.ChoiceField(
        required=False,
        choices=[("", "All statuses"), ("all", "All"), ("yes", "Active"), ("no", "Retired")],
        label="Status",
    )
    group = forms.ChoiceField(
        required=False,
        choices=[("", "Any group"), *TaxonomicGroup.choices],
        label="Taxonomic group",
    )
