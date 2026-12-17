"""Shared paperwork controls for receiving and for later requests.

Each test choice carries the exact revision displayed. Existing animals use their IDs;
new animals use the original row on screen until validation removes blank rows.
"""

from django import forms

from catalog.official_forms import requirements
from core.forms import Described, GroupedForm, StyledForm, describe_options
from core.ids import whole_number

from .forms import DATE, REASON_KEPT, quiet_formset
from .official import DETAIL_FIELDS, eligible_tests
from .selectors import animal_option

MAX_FORMS = 40


def choice(test):
    return f"{test.pk}.{test.current_revision.number}"


class DeclarationForm(GroupedForm, StyledForm, forms.Form):
    groups = (
        (
            "Official paperwork",
            (
                ("subject", "col-12"),
                ("test", "col-12"),
                ("serial", "col-md-6"),
                ("drawn_on", "col-md-6"),
            ),
        ),
        (
            "Animal on the form",
            (
                ("animal_identifier", "col-md-6"),
                ("description", "col-md-6"),
                ("markings", "col-md-6"),
                ("no_markings", "col-md-6"),
                ("home_premises", "col-md-6"),
                ("accreditation", "col-md-6"),
            ),
        ),
        ("Change record", (("reason", "col-12"),)),
    )
    subject = forms.ChoiceField(label="Animal on the form")
    test = forms.ChoiceField(
        label="Intended official test",
        widget=forms.RadioSelect(attrs={"class": "form-check-input"}),
        error_messages={
            "invalid_choice": "This test or its requirements changed. Check the current choices."
        },
    )
    serial = forms.CharField(
        label="Form serial",
        max_length=60,
        help_text="This copy's serial prints on reports. Leave out personal details.",
    )
    drawn_on = forms.DateField(
        label="Draw date",
        widget=DATE,
        help_text="This date must match the specimen's collection date when ordered.",
    )
    animal_identifier = forms.CharField(
        label="Animal identifier on the form", max_length=80, required=False
    )
    description = forms.CharField(label="Animal description", max_length=240, required=False)
    markings = forms.CharField(label="Markings", max_length=240, required=False)
    no_markings = forms.BooleanField(label="The form states there are no markings", required=False)
    home_premises = forms.CharField(
        label="Home premises",
        max_length=160,
        required=False,
        help_text="Record the animal's home separately from the collection premises.",
    )
    accreditation = forms.CharField(
        label="Veterinarian accreditation number",
        max_length=60,
        required=False,
        help_text="Record accreditation separately from the veterinarian's general licence.",
    )

    def __init__(self, *args, subjects, tests, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["subject"].choices = [("", "Choose an animal"), *subjects]
        describe_options(self.fields["test"].widget)
        self.fields["test"].choices = [
            (
                choice(test),
                Described(
                    f"{test.name} ({test.code}), revision {test.current_revision.number}",
                    [{"text": requirements(test.official_form)}],
                ),
            )
            for test in tests
        ]

    def values(self):
        test_id, revision = map(int, self.cleaned_data["test"].split("."))
        return {
            "test_id": test_id,
            "revision": revision,
            **{name: self.cleaned_data[name] for name in DETAIL_FIELDS},
        }


class LaterForm(DeclarationForm):
    expected_revision = forms.IntegerField(widget=forms.HiddenInput)
    kept_revision = "expected_revision"
    reason = forms.CharField(
        label="Reason for recording or correcting the form",
        max_length=2000,
        help_text=REASON_KEPT,
        widget=forms.Textarea(attrs={"rows": 2}),
    )

    def values(self):
        data = self.cleaned_data
        return {
            **super().values(),
            "expected_revision": data["expected_revision"],
            "reason": data["reason"],
            "subject_id": int(data["subject"]),
        }


class RequiredRows(forms.BaseFormSet):
    """An added form is an explicit intention, including a row still entirely blank."""

    def clean(self):
        super().clean()
        count = self.total_form_count()
        if (
            count < 0
            or self.initial_form_count()
            or any(
                key.startswith("official-")
                and key.rsplit("-", 1)[-1] in DeclarationForm.base_fields
                and key.split("-")[1] not in {str(i) for i in range(count)}
                for key in self.data
            )
        ):
            raise forms.ValidationError("Check the number of official forms and try again.")

    def get_form_kwargs(self, index):
        return {**super().get_form_kwargs(index), "empty_permitted": False}


DeclarationRows = forms.formset_factory(
    DeclarationForm,
    formset=RequiredRows,
    extra=0,
    max_num=MAX_FORMS,
    absolute_max=MAX_FORMS,
    validate_max=True,
)


def change_rows(data):
    """Add/remove a paperwork row, or follow new animal rows that moved on removal."""
    data = data.copy()
    count = min(MAX_FORMS, whole_number(data.get("official-TOTAL_FORMS")) or 0)
    animal = whole_number(data.get("remove_animal"))
    if animal is not None:
        for index in range(count):
            key = f"official-{index}-subject"
            selected = data.get(key, "")
            if selected.startswith("new-"):
                old = whole_number(selected[4:])
                if old is not None and old >= animal:
                    data[key] = "" if old == animal else f"new-{old - 1}"
    removed = whole_number(data.get("remove_official"))
    if removed is not None and removed < count:
        for index in range(removed, count - 1):
            for key in DeclarationForm.base_fields:
                data.setlist(f"official-{index}-{key}", data.getlist(f"official-{index + 1}-{key}"))
        for key in DeclarationForm.base_fields:
            data.pop(f"official-{count - 1}-{key}", None)
        count -= 1
    if "add_official" in data:
        count = min(count + 1, MAX_FORMS)
    data["official-TOTAL_FORMS"] = str(count)
    data["official-INITIAL_FORMS"] = "0"
    return data


def receipt_rows(form, animals, *, changing=False):
    """Only selected animals of the authorized submitter and owner may appear in a row."""
    data = form.data if form.is_bound else None
    subjects = []
    if data is not None:
        ids = [whole_number(pk) for pk in data.getlist("animals")]
        offered = form.fields["animals"].queryset.filter(pk__in=[pk for pk in ids if pk])
        subjects = [(f"animal-{animal.pk}", animal_option(animal)) for animal in offered]
        for i, row in enumerate(animals):
            name = row["name"].value() or ""
            subjects.append((f"new-{i}", f"New animal {i + 1} {name}".strip()))
        if not any(key.startswith("official-") for key in data):
            data = {"official-TOTAL_FORMS": "0", "official-INITIAL_FORMS": "0"}  # prior page
    tests = list(eligible_tests())
    rows = DeclarationRows(
        data, prefix="official", form_kwargs={"subjects": subjects, "tests": tests}
    )
    rows.available = bool(tests)
    rows.can_add = rows.available and rows.total_form_count() < MAX_FORMS
    if changing:
        return quiet_formset(rows)
    return rows


def receipt_values(rows, animals):
    positions = [i for i, row in enumerate(animals) if row.has_changed()]
    values = []
    for row in rows:
        kind, key = row.cleaned_data["subject"].split("-")
        index = int(key)
        if kind == "new":
            if index not in positions:
                row.add_error("subject", "Complete this new animal or choose another one.")
                continue
            target = {"new_animal": positions.index(index)}
        else:
            target = {"animal_id": index}
        values.append({**target, **row.values()})
    return values
