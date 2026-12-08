"""Forms of reference intervals: adding one, correcting its source or giving its end, the list's
filter and the preview. catalog.intervals decides again on what it locks; these say what is wrong
field by field before anything is saved."""

from django import forms
from django.db.models import Exists, OuterRef

from animals.models import Breed, Species
from animals.selectors import offered_species
from animals.vocabulary import AgeUnit, Sex
from core.forms import REASON_HELP, GroupedForm, SearchFilter, StyledForm

from .interval_models import AGE_DECIMALS, LIMIT_DECIMALS, LIMIT_WHOLE_DIGITS, IntervalSex
from .intervals import EVERY_BREED, EVERY_SEX, today
from .models import Component, ResultKind, Test

AGE_UNIT_CHOICES = [("", "Unit"), *AgeUnit.choices]
STATUS_CHOICES = [
    ("", "Any status"),
    ("in_use", "In use"),
    ("scheduled", "Not yet in use"),
    ("ended", "Ended"),
]


def numeric_components():
    """Active numeric components of active tests, by test and print order: what an interval is
    added for."""
    return (
        Component.objects.filter(kind=ResultKind.NUMERIC, is_active=True, test__is_active=True)
        .select_related("test", "unit")
        .order_by("test__name", "test__pk", "order", "code", "pk")
    )


def component_label(component):
    unit = component.unit.symbol if component.unit_id else "no unit"
    return f"{component.name} ({unit})"


def _component_choices():
    groups = {}
    for component in numeric_components():
        groups.setdefault(component.test.name, []).append(
            (component.pk, component_label(component))
        )
    return [("", "Choose a component")] + [(test, items) for test, items in groups.items()]


def _breed_choices(empty_label):
    groups = {}
    breeds = (
        Breed.objects.filter(is_active=True, species__is_active=True)
        .select_related("species")
        .order_by("species__common_name", "species__pk", "name", "pk")
    )
    for breed in breeds:
        groups.setdefault(breed.species.common_name, []).append((breed.pk, breed.name))
    return [("", empty_label)] + [(species, items) for species, items in groups.items()]


def _age_field(label, help_text):
    return forms.DecimalField(
        label=label,
        required=False,
        min_value=0,
        max_digits=8,
        decimal_places=AGE_DECIMALS,
        help_text=help_text,
        widget=forms.NumberInput(attrs={"inputmode": "decimal"}),
    )


def _limit_field(label, help_text):
    return forms.DecimalField(
        label=label,
        required=False,
        max_digits=LIMIT_WHOLE_DIGITS + LIMIT_DECIMALS,
        decimal_places=LIMIT_DECIMALS,
        help_text=help_text,
        widget=forms.NumberInput(attrs={"inputmode": "text"}),
    )


def _source_field():
    return forms.CharField(
        label="Source",
        max_length=200,
        help_text="Where the limits come from, as the laboratory writes it: its own study, a "
        "manufacturer's insert or a publication.",
    )


def _date_field(label, help_text, required=True):
    return forms.DateField(
        label=label,
        required=required,
        help_text=help_text,
        widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
    )


class _Chosen:
    """A choice field whose value is a record of `model`, from grouped choices (optgroups)."""

    @staticmethod
    def record(model, value, message):
        if value in (None, ""):
            return None
        record = model.objects.filter(pk=value).first()
        if record is None:
            raise forms.ValidationError(message)
        return record


class IntervalForm(GroupedForm, StyledForm, forms.Form):
    groups = (
        ("Result", (("component", "col-12"),)),
        (
            "Subject",
            (
                ("species", "col-md-6"),
                ("sex", "col-md-6"),
                ("age_from", "col-6 col-md-3"),
                ("age_from_unit", "col-6 col-md-3"),
                ("age_under", "col-6 col-md-3"),
                ("age_under_unit", "col-6 col-md-3"),
                ("breed", "col-md-6"),
            ),
        ),
        ("Limits", (("low", "col-6 col-md-4"), ("high", "col-6 col-md-4"))),
        (
            "Source and dates",
            (("source", "col-12"), ("valid_from", "col-md-6"), ("valid_to", "col-md-6")),
        ),
    )

    component = forms.ChoiceField(
        label="Component",
        help_text="A numeric component of an active test. The interval is in its unit.",
    )
    species = forms.ModelChoiceField(
        queryset=Species.objects.none(), empty_label="Choose a species", label="Species"
    )
    sex = forms.ChoiceField(
        label="Sex",
        required=False,
        choices=[("", EVERY_SEX), *IntervalSex.choices],
        help_text="Optional. Male and Female include castrated and spayed animals.",
    )
    age_from = _age_field("Age from", "Optional. The youngest age in the range, included.")
    age_from_unit = forms.ChoiceField(label="Unit", required=False, choices=AGE_UNIT_CHOICES)
    age_under = _age_field("Age under", "Optional. The range stops below this age.")
    age_under_unit = forms.ChoiceField(label="Unit", required=False, choices=AGE_UNIT_CHOICES)
    breed = forms.ChoiceField(
        label="Breed", required=False, help_text="Optional. A breed of the species chosen."
    )
    low = _limit_field("Low limit", "Optional when a high limit is given. Kept as typed.")
    high = _limit_field("High limit", "Optional when a low limit is given. Kept as typed.")
    source = _source_field()
    valid_from = _date_field(
        "In use from", "The first day results are compared with this interval."
    )
    valid_to = _date_field(
        "Ends on",
        "Optional. The first day the interval no longer applies.",
        required=False,
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["component"].choices = _component_choices()
        self.fields["species"].queryset = offered_species()
        self.fields["breed"].choices = _breed_choices(EVERY_BREED)
        self.fields["valid_from"].initial = today()

    def clean_component(self):
        component = _Chosen.record(
            Component, self.cleaned_data.get("component"), "Choose from the list."
        )
        if component is None:
            raise forms.ValidationError("Choose the component.")
        return component

    def clean_breed(self):
        return _Chosen.record(Breed, self.cleaned_data.get("breed"), "Choose from the list.")

    def clean(self):
        data = super().clean()
        for prefix in ("age_from", "age_under"):
            if data.get(prefix) is not None and not data.get(f"{prefix}_unit"):
                self.add_error(f"{prefix}_unit", "Choose the unit of this age.")
        if data.get("low") is None and data.get("high") is None and "low" not in self.errors:
            self.add_error("low", "Give a low limit, a high limit or both.")
        start, end = data.get("valid_from"), data.get("valid_to")
        if start and end and end <= start:
            self.add_error("valid_to", "The end must be after the first day in use.")
        return data


class IntervalEditForm(GroupedForm, StyledForm, forms.Form):
    """Correct the source, or give the end. What the interval applies to and its limits are
    shown on the page and never change."""

    groups = (
        ("Source", (("source", "col-12"),)),
        ("End", (("valid_to", "col-md-6"),)),
        ("Change record", (("reason", "col-12"),)),
    )

    source = _source_field()
    valid_to = _date_field(
        "Ends on",
        "The first day the interval no longer applies: today or later. Results already entered "
        "keep the limits they were compared with.",
        required=False,
    )
    reason = forms.CharField(
        label="Reason for change", help_text=REASON_HELP, widget=forms.Textarea(attrs={"rows": 2})
    )
    expected_revision = forms.IntegerField(widget=forms.HiddenInput)

    def __init__(self, *args, interval, **kwargs):
        kwargs.setdefault(
            "initial",
            {
                "source": interval.source,
                "valid_to": interval.valid_to,
                "expected_revision": interval.revision,
            },
        )
        super().__init__(*args, **kwargs)
        self.ended = interval.valid_to is not None and interval.valid_to <= today()
        if self.ended:
            field = self.fields["valid_to"]
            field.disabled = True
            field.help_text = "This interval has ended. Its end no longer changes."


class IntervalFilter(SearchFilter):
    test = forms.ModelChoiceField(
        queryset=Test.objects.none(), required=False, empty_label="Any test", label="Test"
    )
    species = forms.ModelChoiceField(
        queryset=Species.objects.order_by("common_name", "pk"),
        required=False,
        empty_label="Any species",
        label="Species",
    )
    status = forms.ChoiceField(required=False, choices=STATUS_CHOICES, label="Status")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["test"].queryset = Test.objects.filter(
            Exists(Component.objects.filter(test=OuterRef("pk"), kind=ResultKind.NUMERIC))
        ).order_by("name", "pk")


class IntervalPreviewForm(StyledForm, forms.Form):
    """Which interval applies to a subject: read by GET, so a preview is a link."""

    test = forms.ModelChoiceField(
        queryset=Test.objects.none(), empty_label="Choose a test", label="Test"
    )
    species = forms.ModelChoiceField(
        queryset=Species.objects.none(), empty_label="Choose a species", label="Species"
    )
    sex = forms.ChoiceField(
        label="Sex",
        required=False,
        choices=[("", "Unknown"), *[(v, label) for v, label in Sex.choices if v != Sex.UNKNOWN]],
    )
    age = _age_field("Age", "Optional. Leave empty when the age is not known.")
    age_unit = forms.ChoiceField(label="Age unit", required=False, choices=AgeUnit.choices)
    breed = forms.ChoiceField(label="Breed", required=False)
    on = _date_field("On", "The collection date. Today unless changed.", required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["test"].queryset = Test.objects.filter(
            Exists(
                Component.objects.filter(
                    test=OuterRef("pk"), kind=ResultKind.NUMERIC, is_active=True
                )
            )
        ).order_by("name", "pk")
        self.fields["species"].queryset = offered_species()
        self.fields["breed"].choices = _breed_choices("Unknown or not listed")
        self.fields["age_unit"].initial = AgeUnit.YEARS

    def clean_breed(self):
        return _Chosen.record(Breed, self.cleaned_data.get("breed"), "Choose from the list.")

    def clean(self):
        data = super().clean()
        breed, species = data.get("breed"), data.get("species")
        if breed and species and breed.species_id != species.pk:
            self.add_error("breed", f"Choose a breed of {species}, or Unknown.")
        if data.get("age") is not None and not data.get("age_unit"):
            self.add_error("age_unit", "Choose the unit of the age.")
        data["on"] = data.get("on") or today()
        return data
