import json

from django import forms
from django.db.models import Q
from django.urls import reverse
from django.utils import timezone

from clients.models import Client
from core.forms import REASON_HELP, ActiveFilter, GroupedForm, StyledForm
from core.lookups import RemoteSelect

from .models import (
    DIGIT_COUNTS,
    FORMAT_ERRORS,
    KEY_MAX,
    Animal,
    Breed,
    IdentifierScheme,
    Species,
    TaxonomicGroup,
)
from .selectors import offered_species
from .services import normalise_code
from .vocabulary import DAYS_PER_UNIT, AgeUnit, Sex, usual_schemes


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


# --- Animals -----------------------------------------------------------------------------------


class BreedChoiceField(forms.TypedChoiceField):
    """A breed from the list, grouped by species, given back as the Breed. Offers active breeds of
    active species, plus `current` (the record's own breed) when retired since. The service checks
    that the breed is one of the animal's species'."""

    def __init__(self, *, current=None, **kwargs):
        breeds = Breed.objects.filter(
            Q(is_active=True, species__is_active=True) | Q(pk=getattr(current, "pk", current))
        ).select_related("species")
        grouped = {}
        for breed in breeds.order_by("species__common_name", "species", "name", "pk"):
            grouped.setdefault(breed.species.common_name, []).append((str(breed.pk), breed.name))
        self.breeds = {str(breed.pk): breed for breed in breeds}
        kwargs.setdefault("required", False)
        kwargs.setdefault("label", "Breed")
        kwargs.setdefault(
            "help_text", "From the species' list. A breed of another species is refused."
        )
        super().__init__(
            choices=[("", "No breed from the list"), *grouped.items()],
            coerce=lambda value: self.breeds[value],
            empty_value=None,
            **kwargs,
        )


def offer_confirmation(form, duplicates):
    """Keep the form's "save anyway" box only once the service has found another active animal
    holding the identifier (`duplicates`), with a hidden field naming the animals the page shows
    holding it (their ids, set by the view), so the next post shows the box again and the service
    knows which animals the person confirmed."""
    if duplicates:
        form.fields["confirm_duplicates_offered"] = forms.CharField(
            widget=forms.HiddenInput, required=False
        )
    else:
        del form.fields["confirm_duplicates"]


def scheme_choices(species=None, *, empty="No identifier yet"):
    """The identifier scheme choices, those usual for `species` (a Species, or None) first under
    "Usual for <species>", then the others; all of them in their own order when there is no
    species or none is usual for it."""
    usual = usual_schemes(getattr(species, "group", ""))
    if not usual:
        return [("", empty), *IdentifierScheme.choices]
    labels = dict(IdentifierScheme.choices)
    return [
        ("", empty),
        (f"Usual for {species.common_name.lower()}", [(value, labels[value]) for value in usual]),
        ("Other schemes", [pair for pair in IdentifierScheme.choices if pair[0] not in usual]),
    ]


def identifier_preview(widget, *, check_url, animal=None):
    """Mark the identifier box `widget` for static/js/animal-form.js, which previews as it is
    typed: the digit counts of the schemes that have them (models.DIGIT_COUNTS, with their
    messages), and the address of the read-only check of which animals of the organization
    already hold it (animal_views.identifier_check). The save still decides."""
    formats = {
        scheme: {"fewest": fewest, "most": most, "message": str(FORMAT_ERRORS[scheme])}
        for scheme, (fewest, most) in DIGIT_COUNTS.items()
    }
    widget.attrs["data-identifier-formats"] = json.dumps(formats)
    widget.attrs["data-identifier-check"] = check_url
    if animal is not None:
        widget.attrs["data-animal"] = str(animal.pk)


IDENTIFIER_HELP = (
    "Exactly as written, apart from spaces before or after it. Compared by its letters and "
    "digits only. An AIN is 15 digits; a microchip number 9 to 15 digits."
)
AGE_HELP = (
    "Give a date of birth, or an estimated age and the day it was given (today when left blank)."
)
AGE_KNOWN = (
    ("birth", "Date of birth known"),
    ("estimate", "Estimated age only"),
    ("unknown", "Not known"),
)
AGE_NOT_CHOSEN = {
    "birth": "You chose Date of birth known: clear the estimated age, or choose Estimated age "
    "only.",
    "estimate": "You chose Estimated age only: clear the date of birth, or choose Date of birth "
    "known.",
    "unknown": "You chose Not known: clear the age given, or choose how it is known.",
}
ESTIMATE_FIELDS = ("estimated_age_value", "estimated_age_unit", "estimated_age_given_on")


class AnimalForm(GroupedForm, StyledForm, forms.ModelForm):
    """New animal: its organization, details and a first identifier (more are added on its
    page). The organization comes preset from its page (client_id) or is chosen here."""

    client = forms.ModelChoiceField(
        queryset=Client.objects.filter(is_active=True),
        widget=RemoteSelect("active-clients"),
        label="Client organization",
        help_text="The practice whose patient it is, or the producer or owner. It never changes.",
    )
    identifier_scheme = forms.ChoiceField(
        required=False,
        choices=[("", "No identifier yet"), *IdentifierScheme.choices],
        label="Identifier scheme",
    )
    age_known = forms.ChoiceField(
        required=False,
        choices=AGE_KNOWN,
        widget=forms.RadioSelect,
        label="How is the age known?",
        help_text="Only the fields of your choice are kept.",
    )
    identifier_value = forms.CharField(
        required=False,
        max_length=60,
        label="Identifier",
        help_text=IDENTIFIER_HELP,
    )
    confirm_duplicates = forms.BooleanField(
        required=False,
        label="This is a different animal: save anyway",
        help_text="Another active animal of this organization holds this identifier.",
    )
    confirm_namesakes = forms.BooleanField(
        required=False,
        label="Not the animal with the same name: save anyway",
        help_text="An active animal of this organization has the same name, species and owner, "
        "and no identifier tells them apart.",
    )

    groups = (
        ("Owner", (("client", "col-md-7"), ("owner_name", "col-md-5"))),
        (
            "Animal",
            (
                ("name", "col-md-6"),
                ("species", "col-md-6"),
                ("breed", "col-md-6"),
                ("breed_text", "col-md-6"),
                ("sex", "col-md-6"),
                ("markings", "col-12"),
            ),
        ),
        (
            "Age",
            (
                ("age_known", "col-12"),
                ("birth_date", "col-md-4"),
                ("estimated_age_value", "col-6 col-md-3"),
                ("estimated_age_unit", "col-6 col-md-2"),
                ("estimated_age_given_on", "col-md-3"),
            ),
        ),
        ("Identifier", (("identifier_scheme", "col-md-5"), ("identifier_value", "col-md-7"))),
        ("Status", (("is_active", "col-12"),)),
        ("Change record", (("reason", "col-12"),)),
        ("Confirm", (("confirm_namesakes", "col-12"), ("confirm_duplicates", "col-12"))),
    )

    class Meta:
        model = Animal
        fields = [
            "name",
            "species",
            "breed_text",
            "sex",
            "birth_date",
            "estimated_age_value",
            "estimated_age_unit",
            "estimated_age_given_on",
            "markings",
            "owner_name",
        ]
        widgets = {
            "birth_date": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
            "estimated_age_given_on": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
            "estimated_age_value": forms.TextInput(attrs={"inputmode": "decimal"}),
            "markings": forms.Textarea(attrs={"rows": 2}),
        }
        help_texts = {"birth_date": AGE_HELP}

    # The age choice, the schemes ordered by species and the as-typed identifier preview. The
    # receipt's new-animal rows (accessions.forms.NewAnimalForm) turn them off and keep the plain
    # fields.
    guided = True

    def __init__(self, *args, client=None, duplicates=False, namesakes=False, **kwargs):
        super().__init__(*args, **kwargs)
        if namesakes:
            # The signed list of the namesakes the page showed (animal_views._namesakes_token).
            self.fields["confirm_namesakes_offered"] = forms.CharField(
                widget=forms.HiddenInput, required=False
            )
        else:
            del self.fields["confirm_namesakes"]
        stored = self.instance if self.instance.pk else None
        self.fields["species"].queryset = offered_species(stored.species_id if stored else None)
        self.fields["species"].empty_label = "Choose a species"
        self.fields["breed"] = BreedChoiceField(current=stored.breed_id if stored else None)
        if stored and stored.breed_id:
            self.initial.setdefault("breed", str(stored.breed_id))
        self.fields["estimated_age_unit"].choices = [("", "Unit"), *AgeUnit.choices]
        if "client" in self.fields and client is not None:
            self.fields["client"].initial = client.pk
        offer_confirmation(self, duplicates)
        if self.guided:
            self._guide(stored)
        else:
            del self.fields["age_known"]
        self.order_fields([name for _legend, layout in self.groups for name, _css in layout])

    def _guide(self, stored):
        """Set up the age choice and the identifier scheme order for the chosen species, with
        what static/js/animal-form.js needs to show them as the person chooses."""
        if stored is not None:
            known = (
                "birth"
                if stored.birth_date
                else "estimate"
                if stored.estimated_age_value is not None
                else "unknown"
            )
        else:
            known = "birth"
        self.fields["age_known"].initial = known
        radios = self.fields["age_known"].widget
        radios.attrs["data-age-known"] = ""
        radios.attrs["data-days-per-unit"] = json.dumps(
            {unit: str(days) for unit, days in DAYS_PER_UNIT.items()}
        )
        if stored is not None:
            return  # the edit form has no identifier (AnimalEditForm)
        offered = self.fields["species"].queryset
        self.fields["species"].widget.attrs["data-usual-schemes"] = json.dumps(
            {
                str(species.pk): {
                    "label": f"Usual for {species.common_name.lower()}",
                    "schemes": list(usual_schemes(species.group)),
                }
                for species in offered
                if usual_schemes(species.group)
            }
        )
        self.fields["identifier_scheme"].choices = scheme_choices(self._chosen_species(offered))
        identifier_preview(
            self.fields["identifier_value"].widget, check_url=reverse("animal:identifier-check")
        )

    def _chosen_species(self, offered):
        """The species the posted form (or its initial values) chose, or None."""
        chosen = self.data.get(self.add_prefix("species")) if self.is_bound else None
        chosen = chosen or self.initial.get("species")
        try:
            return offered.filter(pk=int(getattr(chosen, "pk", chosen))).first()
        except TypeError, ValueError:
            return None

    def _clean_age_choice(self, data):
        """With the age choice (guided forms), a value given for the way not chosen is refused:
        the page shows only the chosen fields, so it was typed before the choice changed, or
        without JavaScript, where every field shows."""
        known = data.get("age_known")
        if not known:
            return
        given = {
            "birth": data.get("birth_date") is not None,
            "estimate": data.get("estimated_age_value") is not None
            or bool(data.get("estimated_age_unit"))
            or data.get("estimated_age_given_on") is not None,
        }
        for way, present in given.items():
            if present and known != way:
                field = "birth_date" if way == "birth" else "estimated_age_value"
                self.add_error(field, AGE_NOT_CHOSEN[known])

    def clean(self):
        data = super().clean()
        self._clean_age_choice(data)
        value, unit = data.get("estimated_age_value"), data.get("estimated_age_unit")
        if value is not None and not unit:
            self.add_error("estimated_age_unit", "Choose the unit of the estimated age.")
        if unit and value is None:
            self.add_error("estimated_age_value", "Give the estimated age, or clear its unit.")
        if value is not None and unit and not data.get("estimated_age_given_on"):
            data["estimated_age_given_on"] = timezone.localdate()
        if value is None and not unit and data.get("estimated_age_given_on"):
            self.add_error("estimated_age_given_on", "Give the estimated age this day is for.")
        if data.get("breed") and data.get("breed_text"):
            self.add_error("breed_text", "Choose a breed from the list or write one, not both.")
        scheme, ident = data.get("identifier_scheme"), data.get("identifier_value")
        if scheme and not ident:
            self.add_error("identifier_value", "Write the identifier, or clear its scheme.")
        if ident and not scheme:
            self.add_error("identifier_scheme", "Choose the identifier's scheme.")
        return data

    def details(self):
        """The cleaned details as animals.services takes them."""
        data = dict(self.cleaned_data)
        for name in (
            "client",
            "age_known",
            "identifier_scheme",
            "identifier_value",
            "confirm_duplicates",
            "confirm_duplicates_offered",
            "confirm_namesakes",
            "confirm_namesakes_offered",
        ):
            data.pop(name, None)
        return data

    def identifiers(self):
        scheme = self.cleaned_data.get("identifier_scheme")
        return [(scheme, self.cleaned_data["identifier_value"])] if scheme else []


class AnimalEditForm(AnimalForm):
    """Edit: the organization and the number never change, and identifiers are kept on the
    animal's page, so neither is a field here."""

    expected_revision = forms.IntegerField(widget=forms.HiddenInput)
    reason = forms.CharField(
        label="Reason for change", help_text=REASON_HELP, widget=forms.Textarea(attrs={"rows": 2})
    )

    class Meta(AnimalForm.Meta):
        fields = [*AnimalForm.Meta.fields, "is_active"]
        help_texts = {
            **AnimalForm.Meta.help_texts,
            "is_active": "Clear to deactivate the animal. It stays on the records that name it "
            "and is no longer offered for new ones.",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name in ("client", "identifier_scheme", "identifier_value"):
            del self.fields[name]
        if "confirm_duplicates" in self.fields:
            self.fields[
                "confirm_duplicates"
            ].help_text = (
                "Another active animal of this organization holds one of this animal's identifiers."
            )

    def details(self):
        data = super().details()
        data.pop("expected_revision", None)
        data.pop("reason", None)
        return data


class IdentifierForm(GroupedForm, StyledForm, forms.Form):
    """Add an identifier to an animal."""

    scheme = forms.ChoiceField(choices=[("", "Choose a scheme"), *IdentifierScheme.choices])
    value = forms.CharField(
        max_length=60,
        label="Identifier",
        help_text=IDENTIFIER_HELP,
    )
    confirm_duplicates = forms.BooleanField(
        required=False,
        label="This is a different animal: save anyway",
        help_text="Another active animal of this organization holds this identifier.",
    )

    groups = (
        ("Identifier", (("scheme", "col-md-5"), ("value", "col-md-7"))),
        ("Confirm", (("confirm_duplicates", "col-12"),)),
    )

    def __init__(self, *args, duplicates=False, animal=None, **kwargs):
        super().__init__(*args, **kwargs)
        offer_confirmation(self, duplicates)
        if animal is not None:
            # The schemes usual for the animal's species first, and the as-typed preview.
            self.fields["scheme"].choices = scheme_choices(animal.species, empty="Choose a scheme")
            identifier_preview(
                self.fields["value"].widget,
                check_url=reverse("animal:identifier-check"),
                animal=animal,
            )


class IdentifierStatusForm(GroupedForm, StyledForm, forms.Form):
    """Deactivate an identifier, or reactivate it, with a reason. Its value never changes."""

    is_active = forms.BooleanField(
        required=False,
        label="Active",
        help_text="Clear to deactivate an identifier written wrongly or no longer carried. Add "
        "the right one on the animal's page.",
    )
    expected_revision = forms.IntegerField(widget=forms.HiddenInput)
    reason = forms.CharField(
        label="Reason for change", help_text=REASON_HELP, widget=forms.Textarea(attrs={"rows": 2})
    )
    confirm_duplicates = forms.BooleanField(
        required=False,
        label="This is a different animal: save anyway",
        help_text="Another active animal of this organization holds this identifier.",
    )

    groups = (
        ("Status", (("is_active", "col-12"),)),
        ("Change record", (("reason", "col-12"),)),
        ("Confirm", (("confirm_duplicates", "col-12"),)),
    )

    def __init__(self, *args, duplicates=False, **kwargs):
        super().__init__(*args, **kwargs)
        offer_confirmation(self, duplicates)


class AnimalFilter(ActiveFilter):
    # As long as an identifier's longest matching spelling (its key may be KEY_MAX characters),
    # so the full spelling of any identifier that can be saved finds it.
    q = forms.CharField(required=False, max_length=KEY_MAX, label="Search")
    species = forms.ModelChoiceField(
        queryset=Species.objects.order_by("common_name", "pk"),
        required=False,
        empty_label="Any species",
    )
    client = forms.ModelChoiceField(
        queryset=Client.objects.all(),
        widget=RemoteSelect("clients"),
        required=False,
        empty_label="Any organization",
        label="Client organization",
    )
    sex = forms.ChoiceField(required=False, choices=[("", "Any sex"), *Sex.choices])
