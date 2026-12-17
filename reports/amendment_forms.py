"""One signed supervisor decision, with optional changes to the accession and its animals,
and the reasoned withdrawal of an open amendment opened in error."""

from copy import copy

from django import forms
from django.core import signing
from django.core.exceptions import ValidationError

from accessions.forms import DATE, CorrectForm
from accessions.models import PERSON_NOTE, Subject
from accessions.services import REPORT_DETAILS
from accounts.roles import has_role
from animals.forms import BreedChoiceField
from animals.selectors import offered_species
from core.forms import StyledForm
from results.display import value_label
from results.models import TEXT_MAX, Result

from . import amendments
from .models import ReportedOrder, ReportedState, ReportVersion

SALT = "reports.amendment.shown"
ANIMAL_LAYOUT = (
    ("amended_name", "col-md-6"),
    ("species", "col-md-6"),
    ("breed", "col-md-6"),
    ("breed_text", "col-md-6"),
    ("sex", "col-md-6"),
    ("birth_date", "col-md-6"),
    ("estimated_age_value", "col-md-4"),
    ("estimated_age_unit", "col-md-4"),
    ("estimated_age_given_on", "col-md-4"),
)


def posted_fields(request, pk):
    """The form grows with subjects and released result checkboxes. Authorize first."""
    if not has_role(request.user, "supervisor"):
        return None
    latest = ReportVersion.objects.filter(accession_id=pk).order_by("-number").first()
    if not latest or amendments.open_instruction(pk):
        return None
    subjects = Subject.objects.filter(accession_id=pk).count()
    results = Result.objects.filter(
        order__reported_in__version=latest, order__reported_in__state=ReportedState.REVIEWED
    ).count()
    summaries = (
        ReportedOrder.objects.filter(order__accession_id=pk, case_approval__isnull=False)
        .order_by()
        .values("order_id")
        .distinct()
        .count()
    )
    return 20 + len(ANIMAL_LAYOUT) * subjects + results + summaries


def _label(candidate):
    order = candidate.reported.order
    line = candidate.component
    return (
        f"{order.specimen.display_code} · {order.test_code} / {line.code} · "
        f"{line.name} — {value_label(candidate.original)}"
    )


def _subject_fields(subject):
    fields = forms.fields_for_model(
        Subject,
        fields=amendments.SUBJECT_FIELDS[1:],
        widgets={
            "birth_date": DATE,
            "estimated_age_given_on": DATE,
            "estimated_age_value": forms.TextInput(attrs={"inputmode": "decimal"}),
        },
    )
    fields["amended_name"] = forms.CharField(label="Animal name", required=False, max_length=80)
    fields["species"].queryset = offered_species(subject.species_id)
    fields["species"].empty_label = "Choose a species"
    fields["breed"] = BreedChoiceField(current=subject.breed_id)
    fields[
        "birth_date"
    ].help_text = "Use a birth date or give an estimate with its unit and date below."
    for name, field in fields.items():
        css = "form-select" if isinstance(field.widget, forms.Select) else "form-control"
        field.widget.attrs.setdefault("class", css)
        if name == "amended_name":
            field.initial = subject.animal_name
        elif name == "breed":
            field.initial = str(subject.breed_id) if subject.breed_id else ""
        else:
            field.initial = getattr(subject, subject._meta.get_field(name).attname)
    return fields


class AmendmentForm(CorrectForm):
    """Use the receipt correction form's party choices, local clock and signed premises."""

    shown = forms.CharField(widget=forms.HiddenInput, required=False)
    reason = forms.CharField(
        label="Reason for amendment",
        max_length=TEXT_MAX,
        widget=forms.Textarea(attrs={"rows": 2}),
        help_text=(
            "Clients will read this reason in the report. "
            "Leave out personal details and result values."
        ),
    )
    results = forms.TypedMultipleChoiceField(
        label="Results to correct",
        coerce=int,
        required=False,
        widget=forms.CheckboxSelectMultiple,
        help_text=(
            "Select only the lines that need correction. Select an input to include every "
            "calculation that uses it. Every selected order needs a correction and a new "
            "independent review."
        ),
    )

    def __init__(self, *args, page, **kwargs):
        super().__init__(*args, instance=copy(page.accession), **kwargs)
        self.page = page
        self.initial["shown"] = signing.dumps(page.claim, salt=SALT)
        self.fields["results"].choices = [
            (str(pk), _label(c)) for pk, c in page.candidates.items() if not c.component.calculation
        ]
        self.fields["results"].widget.attrs.pop("class", None)
        for name in list(self.fields):
            if name not in (*REPORT_DETAILS, "reason", "results", "shown", "premises_claim"):
                del self.fields[name]
        if page.case_summaries:
            self.fields["case_summaries"] = forms.TypedMultipleChoiceField(
                label="Case summaries to correct",
                coerce=int,
                required=False,
                widget=forms.CheckboxSelectMultiple,
                help_text=(
                    "Select a released summary to change its wording. "
                    "The new wording needs a fresh signature."
                ),
                choices=[
                    (
                        str(pk),
                        f"{item.case.order.specimen.display_code} · "
                        f"{item.case.order.test_code} — {item.text}",
                    )
                    for pk, item in page.case_summaries.items()
                ],
            )
        self.sections = [fields for legend, fields in self.grouped() if legend != "Change record"]
        self.animals = []
        for subject in page.subjects:
            fields = _subject_fields(subject)
            row = []
            for key, css in ANIMAL_LAYOUT:
                name = f"animal-{subject.pk}-{key}"
                self.fields[name] = fields[key]
                row.append((self[name], css))
            self.animals.append((subject, row))

    @property
    def stale(self):
        if not self.is_bound:
            return False
        try:
            return signing.loads(self.data.get("shown") or "", salt=SALT) != self.page.claim
        except signing.BadSignature:
            return True

    def clean(self):
        data = super().clean()
        if self.stale:
            raise ValidationError(amendments.STALE)
        if "case_summaries" in self.data and "case_summaries" not in self.fields:
            raise ValidationError("Choose only a released summary from this accession.")
        for name in self.data:
            if (name.startswith("animal-") and name not in self.fields) or name in (
                "submitter",
                "submitter_site",
                "number",
                "animal",
            ):
                raise ValidationError(
                    "Keep the submitting organization, site and animal records unchanged."
                )
        return data

    def arguments(self):
        data = self.cleaned_data
        animals = {}
        for subject, _ in self.animals:
            changes = {}
            for key in amendments.SUBJECT_FIELDS:
                name = f"animal-{subject.pk}-{key}"
                if name not in self.data:
                    continue
                initial = (
                    subject.animal_name
                    if key == "amended_name"
                    else getattr(subject, subject._meta.get_field(key).attname)
                )
                if getattr(data[name], "pk", data[name]) != initial:
                    changes[key] = data[name]
            if changes:
                animals[subject.pk] = changes
        return {
            "shown": self.page.claim,
            "reason": data["reason"],
            "results": data["results"],
            "case_summaries": data.get("case_summaries", ()),
            # Omitted controls preserve the recorded value. An explicitly empty
            # optional control is a request to clear it.
            "details": {
                name: data[name] for name in REPORT_DETAILS if name in self.data and name in data
            },
            "animals": animals,
            "premises_shown": self.premises_shown,
        }


class WithdrawForm(StyledForm, forms.Form):
    """The reason for withdrawing the open amendment it names. A different amendment open
    by the time it is posted refuses it (reports.amendments.withdraw_amendment)."""

    amendment = forms.IntegerField(widget=forms.HiddenInput)
    reason = forms.CharField(
        label="Reason for withdrawing",
        max_length=TEXT_MAX,
        widget=forms.Textarea(attrs={"rows": 3}),
        help_text=(
            "Kept with the amendment and in the history of each reopened order. " + PERSON_NOTE
        ),
    )
