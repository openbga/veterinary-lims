"""Forms of the breakpoint pages: the list's filter, a new breakpoint, its end, and an organism
group. The services check everything again under lock (catalog.breakpoints)."""

from django import forms
from django.db.models import Q

from animals.models import Species
from core.forms import ActiveFilter, GroupedForm, SearchFilter, StyledForm

from .breakpoint_models import DOCUMENT_MAX, EDITION_MAX, Breakpoint, Measure, Middle, OrganismGroup
from .forms import CodeField
from .interval_models import LIMIT_DECIMALS, LIMIT_WHOLE_DIGITS
from .lab_test_forms import _reason_field
from .models import SUSCEPTIBILITY_KINDS, ChoiceValue, Component, SpecimenType

STATUS_CHOICES = [("", "In use"), ("ended", "Ended"), ("all", "All")]


class BreakpointFilter(SearchFilter):
    status = forms.ChoiceField(required=False, choices=STATUS_CHOICES, label="Status")
    species = forms.ModelChoiceField(
        queryset=Species.objects.order_by("common_name", "pk"),
        required=False,
        empty_label="Any species",
        label="Species",
    )
    measure = forms.ChoiceField(
        required=False, choices=[("", "Any measure"), *Measure.choices], label="Measure"
    )


class GroupFilter(ActiveFilter):
    active = forms.ChoiceField(
        required=False,
        choices=[("", "All statuses"), ("all", "All"), ("yes", "Active"), ("no", "Retired")],
        label="Status",
    )


class _Drug(forms.ModelChoiceField):
    def label_from_instance(self, obj):
        return f"{obj.label} ({obj.code}) · {obj.choice_list.name}"


class _Member(forms.ModelMultipleChoiceField):
    def label_from_instance(self, obj):
        mark = "" if obj.is_active else " · retired"
        return f"{obj.label} ({obj.code}) · {obj.choice_list.name}{mark}"


def drug_values():
    """Active values of the lists that susceptibility components use as their panel."""
    lists = Component.objects.filter(kind__in=SUSCEPTIBILITY_KINDS).values("choice_list")
    return (
        ChoiceValue.objects.filter(is_active=True, choice_list__in=lists)
        .select_related("choice_list")
        .order_by("choice_list__name", "order", "code", "pk")
    )


def identification_values(current=()):
    """Active values of the lists that culture components use for identifications, and the
    members a group holds already."""
    lists = Component.objects.filter(identification_list__isnull=False).values(
        "identification_list"
    )
    return (
        ChoiceValue.objects.filter(
            Q(is_active=True, choice_list__in=lists) | Q(pk__in=list(current))
        )
        .select_related("choice_list")
        .order_by("choice_list__name", "order", "code", "pk")
    )


def _limit(label, required, help_text):
    return forms.DecimalField(
        label=label,
        required=required,
        min_value=0,
        max_digits=LIMIT_WHOLE_DIGITS + LIMIT_DECIMALS,
        decimal_places=LIMIT_DECIMALS,
        help_text=help_text,
        widget=forms.TextInput(attrs={"inputmode": "decimal", "autocomplete": "off"}),
    )


class BreakpointForm(GroupedForm, StyledForm, forms.Form):
    groups = (
        (
            "Applies to",
            (
                ("measure", "col-md-6"),
                ("species", "col-md-6"),
                ("organism_group", "col-md-6"),
                ("drug", "col-md-6"),
                ("body_site", "col-md-6"),
            ),
        ),
        (
            "Limits",
            (("susceptible", "col-md-4"), ("resistant", "col-md-4"), ("middle", "col-md-4")),
        ),
        ("Source", (("document", "col-md-8"), ("edition", "col-md-4"))),
        ("Change record", (("reason", "col-12"),)),
    )

    measure = forms.ChoiceField(choices=Measure.choices, label="Measure")
    species = forms.ModelChoiceField(
        queryset=Species.objects.filter(is_active=True).order_by("common_name", "pk"),
        label="Species",
    )
    organism_group = forms.ModelChoiceField(
        queryset=OrganismGroup.objects.filter(is_active=True).order_by("name", "pk"),
        label="Organism group",
    )
    drug = _Drug(queryset=ChoiceValue.objects.none(), label="Drug")
    body_site = forms.ModelChoiceField(
        queryset=SpecimenType.objects.filter(is_active=True).order_by("name", "pk"),
        required=False,
        empty_label="Every site",
        label="Body site",
        help_text=Breakpoint._meta.get_field("body_site").help_text,
    )
    susceptible = _limit(
        "Susceptible limit", True, Breakpoint._meta.get_field("susceptible").help_text
    )
    resistant = _limit("Resistant limit", False, Breakpoint._meta.get_field("resistant").help_text)
    middle = forms.ChoiceField(
        choices=Middle.choices,
        required=False,
        label="Between the limits",
        help_text=Breakpoint._meta.get_field("middle").help_text,
    )
    document = forms.CharField(
        max_length=DOCUMENT_MAX, help_text=Breakpoint._meta.get_field("document").help_text
    )
    edition = forms.CharField(
        max_length=EDITION_MAX, help_text=Breakpoint._meta.get_field("edition").help_text
    )
    reason = forms.CharField(
        label="Note",
        required=False,
        widget=forms.Textarea(attrs={"rows": 2}),
        help_text="Optional. Kept with the breakpoint's history.",
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["drug"].queryset = drug_values()
        self.fields[
            "drug"
        ].help_text = "A value of a list that a susceptibility component uses as its panel."


class EndBreakpointForm(StyledForm, forms.Form):
    expected_revision = forms.IntegerField(widget=forms.HiddenInput)
    reason = _reason_field()
    reason.label = "Reason for ending"
    reason.help_text = (
        "Required. Results already saved keep their copy of this breakpoint; it applies to "
        "no result saved after."
    )


class OrganismGroupForm(GroupedForm, StyledForm, forms.ModelForm):
    groups = (
        ("Organism group", (("name", "col-md-8"), ("code", "col-md-4"), ("members", "col-12"))),
        ("Change record", (("reason", "col-12"),)),
    )

    members = _Member(
        queryset=ChoiceValue.objects.none(),
        required=False,
        widget=forms.SelectMultiple(attrs={"size": 10}),
        help_text=OrganismGroup._meta.get_field("members").help_text,
    )
    reason = forms.CharField(
        label="Note",
        required=False,
        widget=forms.Textarea(attrs={"rows": 2}),
        help_text="Optional. Kept with the group's history.",
    )

    class Meta:
        model = OrganismGroup
        fields = ["name", "code", "members"]
        field_classes = {"code": CodeField}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        current = self.instance.members.values_list("pk", flat=True) if self.instance.pk else ()
        self.fields["members"].queryset = identification_values(current)


class OrganismGroupEditForm(OrganismGroupForm):
    groups = (
        ("Organism group", (("name", "col-md-8"), ("members", "col-12"))),
        ("Status", (("is_active", "col-12"),)),
        ("Change record", (("reason", "col-12"),)),
    )
    expected_revision = forms.IntegerField(widget=forms.HiddenInput)
    reason = _reason_field()

    class Meta(OrganismGroupForm.Meta):
        fields = ["name", "members", "is_active"]
        help_texts = {
            "is_active": "Clear to retire the group. Its breakpoints then apply to no new result."
        }
