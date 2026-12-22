"""Forms of reference intervals: adding one, correcting its source or giving its end, the list's
filter and the preview. catalog.intervals decides again on what it locks; these say what is wrong
field by field before anything is saved."""

from django import forms
from django.db.models import Exists, OuterRef

from animals.models import Breed, Species
from animals.selectors import offered_species
from animals.vocabulary import AgeUnit, Sex, sex_choices
from core.forms import REASON_HELP, GroupedForm, SearchFilter, StyledForm
from core.ids import whole_number

from .interval_models import AGE_DECIMALS, LIMIT_DECIMALS, LIMIT_WHOLE_DIGITS, IntervalSex
from .intervals import (
    AGE_WITHOUT_AMOUNT,
    EVERY_BREED,
    EVERY_SEX,
    UnitShown,
    claim_matches,
    today,
    unit_changed_error,
)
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


# Whole numbers from queries and posts: the frame's bounded parser (ASCII digits, at most 19).
__all__ = ["whole_number"]


def units_shown_value(units):
    """The hidden field that says which wording of each unit a form showed: "id:revision ..."."""
    return " ".join(f"{unit.pk}:{unit.revision}" for unit in units)


def parse_units_shown(value):
    """{unit id: revision} from units_shown_value's text; parts it cannot read are left out. A
    unit given two different revisions is no claim of either: it is left out too."""
    shown, contradicted = {}, set()
    for part in str(value or "").split():
        unit, _sep, revision = part.partition(":")
        unit, revision = whole_number(unit), whole_number(revision)
        if unit is None or revision is None:
            continue
        if shown.get(unit, revision) != revision:
            contradicted.add(unit)
        shown[unit] = revision
    return {unit: revision for unit, revision in shown.items() if unit not in contradicted}


def component_label(component):
    unit = component.unit.symbol if component.unit_id else "no unit"
    return f"{component.name} ({unit})"


def component_value(component):
    """A component's choice value: its id and the id of the unit its label shows ("12:5", or
    "12:" for no unit), so a post says which unit the person saw beside the limits."""
    return f"{component.pk}:{component.unit_id or ''}"


def _component_choices(components):
    groups = {}
    for component in components:
        groups.setdefault(component.test.name, []).append(
            (component_value(component), component_label(component))
        )
    return [("", "Choose a component")] + [(test, items) for test, items in groups.items()]


def _retired(name, record):
    return name if record.is_active else f"{name} (retired)"


def _breed_choices(empty_label, *, retired=False):
    """Breeds grouped by species, active ones of active species; with `retired`, every breed,
    retired ones (or those of a retired species) marked."""
    groups = {}
    breeds = Breed.objects.select_related("species").order_by(
        "species__common_name", "species__pk", "name", "pk"
    )
    if not retired:
        breeds = breeds.filter(is_active=True, species__is_active=True)
    for breed in breeds:
        name = breed.name if breed.is_active else f"{breed.name} (retired)"
        species = _retired(breed.species.common_name, breed.species)
        groups.setdefault(species, []).append((breed.pk, name))
    return [("", empty_label)] + [(species, items) for species, items in groups.items()]


class ComponentChoiceField(forms.ChoiceField):
    """The add form's component: a choice of `component_value`s. A post naming the component by
    its id alone (a client that does not say which unit it showed) is accepted too, and then
    takes the component's unit as it stands."""

    def valid_value(self, value):
        pk, _sep, _unit = str(value).partition(":")
        return any(
            str(option).partition(":")[0] == pk
            for _group, options in self.choices
            if isinstance(options, list | tuple)
            for option, _label in options
        )

    def to_python(self, value):
        value = super().to_python(value)
        pk, sep, unit = value.partition(":")
        if value and (whole_number(pk) is None or (unit and whole_number(unit) is None)):
            raise forms.ValidationError("Choose from the list.")
        return value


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
            "Critical limits",
            (("critical_low", "col-md-6"), ("critical_high", "col-md-6")),
        ),
        (
            "Source and dates",
            (("source", "col-12"), ("valid_from", "col-md-6"), ("valid_to", "col-md-6")),
        ),
    )

    units_shown = forms.CharField(required=False, widget=forms.HiddenInput)
    # Set when the post's claim is not the unit as it now is: the page then draws the current one.
    claim_outdated = False
    component = ComponentChoiceField(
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
    critical_low = _limit_field(
        "Critical low limit", "Optional. Mark a result critical when it is below this number."
    )
    critical_high = _limit_field(
        "Critical high limit", "Optional. Mark a result critical when it is above this number."
    )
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
        self.draw_offer()
        self.fields["species"].queryset = offered_species()
        self.fields["breed"].choices = _breed_choices(EVERY_BREED)
        self.fields["valid_from"].initial = today()

    def draw_offer(self):
        """Draw the component options and the claim of their units' wording from one reading of
        the components, so each label shows the very wording the claim names (a change committed
        between two readings would pair an old label with a new claim). Returns the claim."""
        components = list(numeric_components())
        self.fields["component"].choices = _component_choices(components)
        self.offered_units = sorted(
            {component.unit for component in components if component.unit_id},
            key=lambda unit: unit.pk,
        )
        self.fields["units_shown"].initial = units_shown_value(self.offered_units)
        return self.fields["units_shown"].initial

    def clean_component(self):
        """The component, and the claim of the unit wording its option showed: the unit from the
        option ("12:5"; "12:" for no unit, which is its own claim) and, for a unit, the revision
        of its wording from the post's units_shown, which the page draws.

        Every post compares the claim with the component's unit as it now is (an ordinary read;
        catalog.intervals compares again under the lock), whatever else is wrong with the post:
        a post that names the component alone, a unit without its wording, or another wording,
        is refused here with "unit is now X", and the page draws the form again with the current
        claim (claim_outdated), so the person, now told, can save the same numbers. Nothing
        about what a form showed is kept anywhere but in the post."""
        pk, sep, unit = (self.cleaned_data.get("component") or "").partition(":")
        component = _Chosen.record(Component, pk, "Choose from the list.")
        if component is None:
            raise forms.ValidationError("Choose the component.")
        unit_id = whole_number(unit) if unit else None
        posted = parse_units_shown(self.data.get("units_shown")) if self.is_bound else {}
        revision = posted.get(unit_id) if unit_id is not None else None
        current = component.unit
        claimed = sep and (unit_id is None or revision is not None)
        if not claimed or not claim_matches(UnitShown(unit_id, revision), current):
            self.claim_outdated = True
            raise unit_changed_error(current)
        self.unit_shown = UnitShown(unit_id, revision)
        return component

    def clean_breed(self):
        return _Chosen.record(Breed, self.cleaned_data.get("breed"), "Choose from the list.")

    def clean(self):
        data = super().clean()
        data.pop("units_shown", None)
        if "component" in data:
            data["unit_shown"] = self.unit_shown
        for prefix in ("age_from", "age_under"):
            if data.get(prefix) is not None and not data.get(f"{prefix}_unit"):
                self.add_error(f"{prefix}_unit", "Choose the unit of this age.")
            if (
                data.get(f"{prefix}_unit")
                and data.get(prefix) is None
                and prefix not in self.errors
            ):
                self.add_error(prefix, AGE_WITHOUT_AMOUNT)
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


STALE_COMPONENT = (
    "The component this link names is not a numeric component of the catalog. Select Clear "
    "filters to list every component's intervals."
)


class _ComponentId(int):
    """A component's id that reads as its name, marked when retired: what the list filters by,
    and what its chip says."""

    def __new__(cls, component):
        value = super().__new__(cls, component.pk)
        value.label = _retired(component.name, component)
        return value

    def __str__(self):
        return self.label


class _LinkedComponent(forms.Field):
    """A numeric component chosen by a link (its id), never by a control on the page."""

    widget = forms.HiddenInput
    default_error_messages = {"invalid": STALE_COMPONENT}

    def to_python(self, value):
        if value in self.empty_values:
            return None
        pk = whole_number(str(value))
        component = Component.objects.filter(pk=pk, kind=ResultKind.NUMERIC).first() if pk else None
        if component is None:
            raise forms.ValidationError(self.error_messages["invalid"], code="invalid")
        return _ComponentId(component)


class IntervalFilter(SearchFilter):
    # Every test, so that a test's page can link to its intervals whatever it reports.
    test = forms.ModelChoiceField(
        queryset=Test.objects.order_by("name", "pk"),
        required=False,
        empty_label="Any test",
        label="Test",
    )
    species = forms.ModelChoiceField(
        queryset=Species.objects.order_by("common_name", "pk"),
        required=False,
        empty_label="Any species",
        label="Species",
    )
    status = forms.ChoiceField(required=False, choices=STATUS_CHOICES, label="Status")
    # One component exactly, retired ones included, where a search for its name would also find
    # others ("Calcium" and "Ionized calcium"). Set by links only (a test's page links each of its
    # lines here): the list shows no control for it, only its chip, and Apply carries it.
    component = _LinkedComponent(required=False, label="Component")


class _MarkedChoiceField(forms.ModelChoiceField):
    """A choice of records, retired ones offered and marked as such."""

    def label_from_instance(self, obj):
        return _retired(str(obj), obj)


class IntervalPreviewForm(StyledForm, forms.Form):
    """Which interval applies to a subject: read by GET, so a preview is a link. Retired tests,
    species and breeds are offered too, marked, so that the preview answers for a past day as
    the selector does."""

    test = _MarkedChoiceField(
        queryset=Test.objects.none(), empty_label="Choose a test", label="Test"
    )
    species = _MarkedChoiceField(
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
            Exists(Component.objects.filter(test=OuterRef("pk"), kind=ResultKind.NUMERIC))
        ).order_by("-is_active", "name", "pk")
        self.fields["species"].queryset = Species.objects.order_by(
            "-is_active", "common_name", "pk"
        )
        self.fields["breed"].choices = _breed_choices("Unknown or not listed", retired=True)
        self.fields["age_unit"].initial = AgeUnit.YEARS

    def clean_breed(self):
        return _Chosen.record(Breed, self.cleaned_data.get("breed"), "Choose from the list.")

    def clean(self):
        data = super().clean()
        breed, species = data.get("breed"), data.get("species")
        if breed and species and breed.species_id != species.pk:
            self.add_error("breed", f"Choose a breed of {species}, or Unknown.")
        sex = data.get("sex")
        if species and sex and sex not in {value for value, _label in sex_choices(species)}:
            offered = ", ".join(
                label.lower() for value, label in sex_choices(species) if value != Sex.UNKNOWN
            )
            self.add_error(
                "sex", f"{species.common_name} does not use castrated and spayed: choose {offered}."
            )
        if data.get("age") is not None and not data.get("age_unit"):
            self.add_error("age_unit", "Choose the unit of the age.")
        data["on"] = data.get("on") or today()
        return data
