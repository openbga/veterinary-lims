"""Forms of the test catalog: a test, a component, a choice list and its values, and the filter of
the Tests list. The services (catalog.lab_tests, catalog.choice_lists) decide again on what they
lock; these say what is wrong field by field before anything is saved."""

from django import forms
from django.db.models import Q

from animals.forms import CodeField
from animals.models import Species
from core.forms import REASON_HELP, GroupedForm, StyledForm

from . import calculations, titres
from .forms import StatusFilter
from .lab_tests import _check_kind
from .models import (
    SUSCEPTIBILITY_KINDS,
    ChoiceList,
    ChoiceValue,
    Component,
    ResultKind,
    Section,
    SpecimenType,
    Test,
)
from .official_forms import EDITION_MAX, FORM_NUMBER_MAX, MAX_DAYS, REQUIRED_FIELDS, policy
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
        (
            "Official paperwork",
            (
                ("official", "col-12"),
                ("form_number", "col-md-6"),
                ("edition", "col-md-6"),
                ("max_days", "col-md-6"),
                ("required_fields", "col-12"),
            ),
        ),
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

    official = forms.BooleanField(
        label="Official test",
        required=False,
        help_text="One form per animal. To stop, clear this box and the form details.",
    )
    form_number = forms.CharField(
        label="Form number",
        max_length=FORM_NUMBER_MAX,
        required=False,
        help_text="The form designation. Staff record each copy's serial separately.",
    )
    edition = forms.CharField(label="Form edition", max_length=EDITION_MAX, required=False)
    max_days = forms.IntegerField(
        label="Maximum time from draw to receipt",
        required=False,
        min_value=0,
        max_value=MAX_DAYS,
        widget=forms.NumberInput(attrs={"unit": "days"}),
        help_text="Whole calendar days in the laboratory's time zone. Zero means the same day.",
    )
    required_fields = forms.MultipleChoiceField(
        label="Required fields",
        required=False,
        choices=list(REQUIRED_FIELDS.items()),
        widget=forms.CheckboxSelectMultiple(attrs={"class": "form-check-input"}),
        help_text="Serial and draw date are always required. "
        "Accreditation also requires the submitting veterinarian.",
    )

    def clean(self):
        data = super().clean()
        official = data.pop("official", False)
        details = {
            "number": data.pop("form_number", ""),
            "edition": data.pop("edition", ""),
            "max_days": data.pop("max_days", None),
            "required_fields": data.pop("required_fields", []),
        }
        # A form drawn before this feature leaves the policy untouched on edit.
        if not any(
            self.add_prefix(key) in self.data
            for key in ("official", "form_number", "edition", "max_days", "required_fields")
        ):
            return data
        if not official:
            if (
                details["number"]
                or details["edition"]
                or details["max_days"] is not None
                or details["required_fields"]
            ):
                self.add_error("official", "Select Official test or clear the form details.")
            else:
                data["official_form"] = None
        else:
            for name, key in (
                ("form_number", "number"),
                ("edition", "edition"),
                ("max_days", "max_days"),
            ):
                if details[key] in (None, "") and name not in self.errors:
                    self.add_error(name, "This field is required for an official test.")
            if not self.errors:
                data["official_form"] = policy(details)
        return data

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
        if named and (settings := test.official_form):
            self.initial.update(
                official=True,
                form_number=settings["number"],
                edition=settings["edition"],
                max_days=settings["max_days"],
                required_fields=settings["required_fields"],
            )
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


class CalculationInput(forms.ModelChoiceField):
    def __init__(self):
        super().__init__(queryset=Component.objects.none(), required=False, empty_label="No input")

    def label_from_instance(self, obj):
        unit = f" ({obj.unit.symbol})" if obj.unit_id else ""
        status = "" if obj.is_active else " (retired)"
        return f"{obj.code} · {obj.name}{unit}{status}"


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
        (
            "Calculated numeric results",
            (
                ("operation", "col-md-6"),
                ("rounding", "col-md-6"),
                ("first_input", "col-md-6"),
                ("second_input", "col-md-6"),
            ),
        ),
        ("Choice and susceptibility results", (("choice_list", "col-md-8"),)),
        ("Titre results", (("titre_series", "col-12"), ("titre_cutoffs", "col-12"))),
        ("Culture results", (("amount_list", "col-md-6"), ("identification_list", "col-md-6"))),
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
    amount_list = forms.ModelChoiceField(
        queryset=offered_choice_lists(),
        required=False,
        help_text=Component._meta.get_field("amount_list").help_text,
    )
    identification_list = forms.ModelChoiceField(
        queryset=offered_choice_lists(),
        required=False,
        help_text=Component._meta.get_field("identification_list").help_text,
    )
    expected_test_revision = forms.IntegerField(required=False, widget=forms.HiddenInput)
    operation = forms.ChoiceField(
        required=False,
        choices=[("", "No calculation"), *calculations.Operation.choices],
        help_text="Leave this section blank for manual entry. Sums and differences need "
        "matching units. No units are converted.",
    )
    rounding = forms.ChoiceField(
        required=False,
        choices=[("", "No rounding"), *calculations.Rounding.choices],
        help_text="Round to the decimal places above. This choice decides exact ties.",
    )
    first_input = CalculationInput()
    second_input = CalculationInput()

    titre_series = forms.CharField(
        label="Dilution series",
        required=False,
        widget=forms.Textarea(attrs={"rows": 2, "spellcheck": "false"}),
        help_text=f"Required for titres. {titres.SERIES_HELP} {titres.FORMAT}",
    )
    titre_cutoffs = forms.CharField(
        label="Species cutoffs",
        required=False,
        widget=forms.Textarea(attrs={"rows": 3, "spellcheck": "false"}),
        help_text=titres.CUTOFF_HELP,
    )

    class Meta:
        model = Component
        fields = [
            "name",
            "code",
            "kind",
            "order",
            "unit",
            "decimals",
            "choice_list",
            "amount_list",
            "identification_list",
        ]
        field_classes = {"code": CodeField}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        component = self.instance
        if component.pk and component.kind != ResultKind.NUMERIC:
            for field in (
                "operation",
                "first_input",
                "second_input",
                "rounding",
                "expected_test_revision",
            ):
                del self.fields[field]
        elif component.test_id:
            self.initial["expected_test_revision"] = component.test.current_revision_id
            settings = calculations.form_settings(component.calculation)
            self.initial.update(settings)
            for field in ("first_input", "second_input"):
                self.fields[field].queryset = (
                    component.test.components.filter(
                        Q(is_active=True) | Q(pk=settings.get(field)), kind=ResultKind.NUMERIC
                    )
                    .exclude(pk=component.pk)
                    .select_related("unit")
                    .order_by("code")
                )
        self.fields["unit"].queryset = offered_units(component.unit_id)
        self.fields["choice_list"].queryset = offered_choice_lists(component.choice_list_id)
        for name in ("amount_list", "identification_list"):
            if component.pk and component.kind != ResultKind.CULTURE:
                del self.fields[name]
            else:
                field = self.fields[name]
                field.queryset = offered_choice_lists(getattr(component, f"{name}_id"))
                field.empty_label = "No list"
                field.disabled = bool(component.pk)
                if component.pk:
                    field.help_text = "This list is fixed once saved."
        if component.titre:
            self.initial.setdefault("titre_series", titres.series_text(component.titre))
            self.initial.setdefault("titre_cutoffs", titres.cutoff_text(component.titre))
        elif component.pk:
            del self.fields["titre_series"], self.fields["titre_cutoffs"]

    def clean(self):
        data = super().clean()
        kind = data.get("kind")
        if kind in ResultKind.values:
            probe = Component(
                kind=kind,
                unit=data.get("unit"),
                decimals=data.get("decimals"),
                choice_list=data.get("choice_list"),
                amount_list=data.get("amount_list"),
                identification_list=data.get("identification_list"),
            )
            try:
                _check_kind(probe)
                if (
                    kind == ResultKind.CULTURE
                    and not self.instance.pk
                    and not data.get("expected_test_revision")
                ):
                    raise forms.ValidationError(
                        {"kind": "Reload to check the current test revision."}
                    )
                # Removing a formula is a deliberate selection of the blank options.
                if self.instance.calculation and any(
                    field not in self.data
                    for field in ("operation", "first_input", "second_input", "rounding")
                ):
                    raise forms.ValidationError(
                        {"operation": "Reload and check all four calculation choices."}
                    )
                settings = calculations.settings_for(
                    kind=kind,
                    operation=data.get("operation", ""),
                    first_input=data.get("first_input"),
                    second_input=data.get("second_input"),
                    rounding=data.get("rounding", ""),
                )
                if (settings or self.instance.calculation) and not data.get(
                    "expected_test_revision"
                ):
                    raise forms.ValidationError(
                        {"operation": "Reload to check the current inputs."}
                    )
                titres.settings_for(
                    is_titre=kind == ResultKind.TITRE,
                    series=data.get("titre_series", ""),
                    cutoffs=data.get("titre_cutoffs", ""),
                )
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
        fields = [
            "name",
            "kind",
            "order",
            "unit",
            "decimals",
            "choice_list",
            "amount_list",
            "identification_list",
            "is_active",
        ]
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
        if self.instance.kind in (ResultKind.TITRE, ResultKind.CULTURE, ResultKind.NARRATIVE):
            del self.fields["unit"], self.fields["decimals"], self.fields["choice_list"]
        elif self.instance.kind in SUSCEPTIBILITY_KINDS:
            del self.fields["unit"], self.fields["decimals"]
            self.fields["choice_list"].help_text = "The panel's drug list never changes."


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
