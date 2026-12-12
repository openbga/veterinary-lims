"""Forms of the test catalog: a test, a component, a choice list and its values, and the filter of
the Tests list. The services (catalog.lab_tests, catalog.choice_lists) decide again on what they
lock; these say what is wrong field by field before anything is saved."""

from django import forms
from django.db.models import Q

from animals.forms import CodeField
from animals.models import Species
from core.forms import REASON_HELP, GroupedForm, StyledForm

from .forms import StatusFilter
from .lab_tests import _check_kind
from .models import ChoiceList, ChoiceValue, Component, ResultKind, Section, SpecimenType, Test
from .selectors import offered_choice_lists, offered_sections, offered_units


def _reason_field():
    return forms.CharField(
        label="Reason for change", help_text=REASON_HELP, widget=forms.Textarea(attrs={"rows": 2})
    )


def _retire_help(
    noun, rest="It stays on the records that use it and is no longer offered for new ones."
):
    return f"Clear to retire the {noun}. {rest}"


def _offered_with(model, chosen, ordering):
    """Active records of `model`, plus those in `chosen` (ids a record names already), so that
    saving the record's other details keeps a retired one."""
    return model.objects.filter(Q(is_active=True) | Q(pk__in=list(chosen))).order_by(*ordering)


def _several(model, label, help_text, required):
    return forms.ModelMultipleChoiceField(
        queryset=model.objects.none(),
        required=required,
        label=label,
        help_text=help_text,
        widget=forms.CheckboxSelectMultiple(attrs={"class": "form-check-input"}),
    )


class TestForm(GroupedForm, StyledForm, forms.ModelForm):
    __test__ = False

    groups = (
        (
            "Test",
            (
                ("name", "col-md-8"),
                ("code", "col-md-4"),
                ("section", "col-md-6"),
                ("turnaround", "col-md-6"),
            ),
        ),
        (
            "Specimen types accepted",
            (("specimen_types", "col-12"), ("pool_member_limit", "col-12")),
        ),
        ("Offered for species", (("species", "col-12"),)),
        ("For submitters", (("submitter_note", "col-12"),)),
        ("Status", (("is_active", "col-12"),)),
        ("Change record", (("reason", "col-12"),)),
    )

    section = forms.ModelChoiceField(
        queryset=Section.objects.none(),
        empty_label="Choose a section",
        help_text=Test._meta.get_field("section").help_text,
    )
    specimen_types = _several(
        SpecimenType,
        "Specimen types accepted",
        "Choose every specimen type the test can be run on.",
        required=True,
    )
    pool_member_limit = forms.IntegerField(
        label="Pool member limit",
        required=False,
        min_value=2,
        max_value=2**31 - 1,
        widget=forms.TextInput(attrs={"inputmode": "numeric"}),
        help_text="The laboratory's maximum number of member records for an existing pool. "
        "Leave blank to exclude this test from new pool orders.",
    )
    species = _several(
        Species,
        "Offered for species",
        "Leave every box clear to offer the test for every species.",
        required=False,
    )

    class Meta:
        model = Test
        fields = [
            "name",
            "code",
            "section",
            "turnaround",
            "pool_member_limit",
            "specimen_types",
            "species",
            "submitter_note",
        ]
        field_classes = {"code": CodeField}
        widgets = {"submitter_note": forms.Textarea(attrs={"rows": 3})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        test = self.instance
        named = test.pk is not None
        self.initial.setdefault("pool_member_limit", test.pool_member_limit)
        self.fields["section"].queryset = offered_sections(test.section_id if named else None)
        self.fields["specimen_types"].queryset = _offered_with(
            SpecimenType,
            test.specimen_types.values_list("pk", flat=True) if named else (),
            ("name", "pk"),
        )
        self.fields["species"].queryset = _offered_with(
            Species,
            test.species.values_list("pk", flat=True) if named else (),
            ("common_name", "pk"),
        )
        self.fields["specimen_types"].error_messages["required"] = (
            "Choose at least one specimen type the test accepts."
        )


class TestEditForm(TestForm):
    """Edit: the code is shown on the record page and never changes, so it is not a field."""

    def clean_pool_member_limit(self):
        # A form loaded before this field shipped must not clear a later recorded limit.
        if "pool_member_limit" not in self.data:
            return self.initial["pool_member_limit"]
        return self.cleaned_data["pool_member_limit"]

    expected_revision = forms.IntegerField(widget=forms.HiddenInput)
    reason = _reason_field()

    class Meta(TestForm.Meta):
        fields = [
            "name",
            "section",
            "turnaround",
            "pool_member_limit",
            "specimen_types",
            "species",
            "submitter_note",
            "is_active",
        ]
        help_texts = {
            "is_active": _retire_help(
                "test",
                "It stays on the orders and results that use it and is no longer offered "
                "for new orders.",
            )
        }


class ComponentForm(GroupedForm, StyledForm, forms.ModelForm):
    groups = (
        (
            "Component",
            (
                ("name", "col-md-8"),
                ("code", "col-md-4"),
                ("kind", "col-md-8"),
                ("order", "col-md-4"),
            ),
        ),
        ("Numeric results", (("unit", "col-md-8"), ("decimals", "col-md-4"))),
        ("Choice results", (("choice_list", "col-md-8"),)),
        ("Status", (("is_active", "col-12"),)),
        ("Change record", (("reason", "col-12"),)),
    )

    unit = forms.ModelChoiceField(
        queryset=offered_units(),
        required=False,
        empty_label="No unit",
        help_text=Component._meta.get_field("unit").help_text,
    )
    choice_list = forms.ModelChoiceField(
        queryset=offered_choice_lists(),
        required=False,
        empty_label="No list",
        help_text=Component._meta.get_field("choice_list").help_text,
    )

    class Meta:
        model = Component
        fields = ["name", "code", "kind", "order", "unit", "decimals", "choice_list"]
        field_classes = {"code": CodeField}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        component = self.instance
        self.fields["unit"].queryset = offered_units(component.unit_id)
        self.fields["choice_list"].queryset = offered_choice_lists(component.choice_list_id)

    def clean(self):
        data = super().clean()
        kind = data.get("kind")
        if kind in ResultKind.values:
            probe = Component(
                kind=kind,
                unit=data.get("unit"),
                decimals=data.get("decimals"),
                choice_list=data.get("choice_list"),
            )
            try:
                _check_kind(probe)
            except forms.ValidationError as exc:
                for name, errors in exc.message_dict.items():
                    if name in self.fields:
                        self.add_error(name, errors)
        return data


class ComponentEditForm(ComponentForm):
    """Edit: the code is shown on the page and never changes; nor do the kind and the list,
    shown and not read from the post."""

    expected_revision = forms.IntegerField(widget=forms.HiddenInput)
    reason = _reason_field()

    class Meta(ComponentForm.Meta):
        fields = ["name", "kind", "order", "unit", "decimals", "choice_list", "is_active"]
        help_texts = {
            "is_active": "Clear to retire the component. Results entered against it keep it; "
            "orders made from now on do not report it."
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name in ("kind", "choice_list"):
            field = self.fields[name]
            field.disabled = True
        self.fields["kind"].help_text = "A component's result kind never changes."
        self.fields["choice_list"].help_text = "A component's choice list never changes."


class ChoiceListForm(GroupedForm, StyledForm, forms.ModelForm):
    groups = (
        ("Choice list", (("name", "col-md-8"), ("code", "col-md-4"))),
        ("Status", (("is_active", "col-12"),)),
        ("Change record", (("reason", "col-12"),)),
    )

    class Meta:
        model = ChoiceList
        fields = ["name", "code"]
        field_classes = {"code": CodeField}


class ChoiceListEditForm(ChoiceListForm):
    expected_revision = forms.IntegerField(widget=forms.HiddenInput)
    reason = _reason_field()

    class Meta(ChoiceListForm.Meta):
        fields = ["name", "is_active"]
        help_texts = {
            "is_active": _retire_help(
                "choice list",
                "It stays on the components that read from it and is no longer "
                "offered for new ones.",
            )
        }


class ChoiceValueForm(GroupedForm, StyledForm, forms.ModelForm):
    groups = (
        (
            "Value",
            (("label", "col-md-8"), ("code", "col-md-4"), ("order", "col-md-4")),
        ),
        ("Finding", (("abnormal", "col-12"),)),
        ("Status", (("is_active", "col-12"),)),
        ("Change record", (("reason", "col-12"),)),
    )

    class Meta:
        model = ChoiceValue
        fields = ["label", "code", "order", "abnormal"]
        field_classes = {"code": CodeField}


class ChoiceValueEditForm(ChoiceValueForm):
    expected_revision = forms.IntegerField(widget=forms.HiddenInput)
    reason = _reason_field()

    class Meta(ChoiceValueForm.Meta):
        fields = ["label", "code", "order", "abnormal", "is_active"]
        help_texts = {
            "is_active": "Clear to retire the value. Results that chose it keep it; it is no "
            "longer offered for new results."
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        field = self.fields["code"]
        field.disabled = True
        field.help_text = "A value's code never changes."


class TestFilter(StatusFilter):
    __test__ = False

    section = forms.ModelChoiceField(
        queryset=Section.objects.order_by("name", "pk"),
        required=False,
        empty_label="Any section",
        label="Section",
    )
    species = forms.ModelChoiceField(
        queryset=Species.objects.order_by("common_name", "pk"),
        required=False,
        empty_label="Any species",
        label="Species",
    )
    specimen_type = forms.ModelChoiceField(
        queryset=SpecimenType.objects.order_by("name", "pk"),
        required=False,
        empty_label="Any specimen type",
        label="Specimen type",
    )
