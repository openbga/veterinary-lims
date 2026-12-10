"""Forms of the panel pages: a panel, and the filter of the Panels list. The service
(catalog.panels) decides again on what it locks; these say what is wrong field by field before
anything is saved."""

from django import forms

from animals.forms import CodeField
from animals.models import Species
from core.forms import GroupedForm, StyledForm

from .forms import StatusFilter
from .lab_test_forms import _offered_with, _reason_field, _retire_help, _several
from .models import Test
from .panel_models import Panel


class TestChoices(forms.ModelMultipleChoiceField):
    def label_from_instance(self, test):
        return f"{test.name} ({test.code})"


class PanelForm(GroupedForm, StyledForm, forms.ModelForm):
    groups = (
        ("Panel", (("name", "col-md-8"), ("code", "col-md-4"))),
        ("Tests it orders", (("tests", "col-12"),)),
        ("Offered for species", (("species", "col-12"),)),
        ("Status", (("is_active", "col-12"),)),
        ("Change record", (("reason", "col-12"),)),
    )

    tests = TestChoices(
        queryset=Test.objects.none(),
        label="Tests it orders",
        help_text="Each test is ordered on the specimen when the panel is. Choose at least one.",
        widget=forms.SelectMultiple,
    )
    species = _several(
        Species,
        "Offered for species",
        "Leave every box clear to offer the panel for every species.",
        required=False,
    )

    class Meta:
        model = Panel
        fields = ["name", "code", "tests", "species"]
        field_classes = {"code": CodeField}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        panel = self.instance
        named = panel.pk is not None
        self.fields["tests"].queryset = _offered_with(
            Test, panel.tests.values_list("pk", flat=True) if named else (), ("name", "pk")
        )
        self.fields["species"].queryset = _offered_with(
            Species,
            panel.species.values_list("pk", flat=True) if named else (),
            ("common_name", "pk"),
        )
        self.fields["tests"].error_messages["required"] = (
            "Choose at least one test the panel orders."
        )

    def values(self):
        """The service's arguments (catalog.panels) from the cleaned form: records as lists."""
        data = dict(self.cleaned_data)
        for name in ("tests", "species"):
            data[name] = list(data[name] or ())
        return data


class PanelEditForm(PanelForm):
    """Edit: the code is shown on the record page and never changes, so it is not a field."""

    expected_revision = forms.IntegerField(widget=forms.HiddenInput)
    reason = _reason_field()
    # accounts.kept: typing given back after a session limit is saved against the revision it was
    # typed against.
    kept_revision = "expected_revision"

    class Meta(PanelForm.Meta):
        fields = ["name", "tests", "species", "is_active"]
        help_texts = {
            "is_active": _retire_help(
                "panel",
                "Orders already made from it keep it, and it is no longer offered for new orders.",
            )
        }


class PanelFilter(StatusFilter):
    species = forms.ModelChoiceField(
        queryset=Species.objects.order_by("common_name", "pk"),
        required=False,
        empty_label="Any species",
        label="Species",
    )
