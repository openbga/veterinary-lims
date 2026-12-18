"""The shared receipt fields plus a single set of choices for every animal."""

import uuid

from django import forms
from django.core import signing
from django.core.validators import FileExtensionValidator
from django.db.models import Exists, OuterRef

from animals.selectors import offered_species
from catalog.methods import method_refusals
from catalog.models import Component
from catalog.selectors import offered_specimen_types, offered_tests

from . import bulk
from .bulk_rows import MAX_BYTES, MAX_ROWS, MAX_TESTS, TOO_LARGE, normalize
from .forms import AccessionDetailsForm, ShownInput, _instant
from .order_models import RequestedBy
from .services import DETAIL_FIELDS
from .specimen_models import CoolantState, Decision

CHOICES_SALT = "accessions.many-animals.choices"


class BulkForm(AccessionDetailsForm):
    never_kept_fields = (*AccessionDetailsForm.never_kept_fields, "decision")
    groups = (
        *AccessionDetailsForm.groups,
        (
            "All animals",
            (
                ("species", "col-md-6"),
                ("specimen_type", "col-md-6"),
                ("coolant_state", "col-md-6"),
                ("requested_by", "col-md-6"),
                ("tests", "col-12"),
                ("decision", "col-12"),
            ),
        ),
        ("Animal list", (("rows", "col-12"), ("upload", "col-12"))),
    )
    species = forms.ChoiceField(label="Species")
    specimen_type = forms.ChoiceField(label="Specimen type")
    coolant_state = forms.ChoiceField(
        label="Coolant on arrival", choices=[("", "Choose the condition"), *CoolantState.choices]
    )
    tests = forms.MultipleChoiceField(
        label="Tests",
        help_text=f"Choose up to {MAX_TESTS} tests offered for this species "
        "and specimen type. Each test needs an approved method or the entire receipt is refused. "
        "All orders use the priority above.",
    )
    requested_by = forms.ChoiceField(
        label="Asked for by", choices=RequestedBy.choices, initial=RequestedBy.SUBMITTER
    )
    decision = forms.ChoiceField(
        label="Decision on receipt",
        choices=[("", "Choose a decision"), (Decision.ACCEPTED, "Accepted for every specimen")],
        help_text="One container per animal, no container problems or deviations. "
        "For any other decision, use the ordinary receipt.",
        error_messages={"required": bulk.ACCEPT},
    )
    rows = forms.CharField(
        label="Animal rows",
        required=False,
        strip=False,
        widget=forms.Textarea(attrs={"rows": 6, "spellcheck": "false"}),
        help_text=f"Paste up to {MAX_ROWS} rows with column names, separated by commas or tabs. "
        "Give identifier for an existing animal or tube for a new one. "
        "Include name, sex and age only when known.",
    )
    upload = forms.FileField(
        label="CSV file",
        required=False,
        validators=[FileExtensionValidator(["csv"])],
        widget=forms.FileInput(attrs={"accept": ".csv,text/csv"}),
        help_text="Or choose one UTF-8 CSV file, up to 128 KiB. Preview copies its contents "
        "into Animal rows so you can edit them. The file is not stored.",
    )
    received_default = forms.CharField(widget=forms.HiddenInput, required=False, max_length=40)
    catalog = forms.CharField(widget=forms.HiddenInput, required=False)
    preview = forms.CharField(widget=forms.HiddenInput, required=False)

    def __init__(self, *args, actor, **kwargs):
        super().__init__(*args, **kwargs)
        if self.is_bound:
            self.fields["received_at"].stored = _instant(self.data.get("received_default"))
        self.preview_token = ""
        self.fields["preview"].widget = ShownInput(lambda: self.preview_token)
        self.fields["catalog"].widget = ShownInput(self._catalog_token)
        self.parties = [actor.pk, self.submitter.pk, self.owner.pk if self.owner else None]
        self.nonce = uuid.uuid4()
        species = list(offered_species())
        types = list(offered_specimen_types())
        tests = list(
            offered_tests()
            .filter(
                Exists(Component.objects.filter(test_id=OuterRef("pk"), is_active=True)),
                current_revision__isnull=False,
                section__is_active=True,
            )
            .select_related("current_revision", "section")
        )
        self.fields["species"].choices = [
            ("", "Choose a species"),
            *((s.pk, s.common_name) for s in species),
        ]
        self.fields["specimen_type"].choices = [
            ("", "Choose a specimen type"),
            *((t.pk, t.name) for t in types),
        ]
        blocked = method_refusals(tests)
        self.fields["tests"].choices = [
            (
                t.pk,
                f"{t.name} ({t.code}) · {t.section.name}"
                + (" · Needs an approved method" if t.pk in blocked else ""),
            )
            for t in tests
        ]
        self.catalog = {
            "species": {str(s.pk): s.revision for s in species},
            "specimen_type": {str(t.pk): [t.revision, t.name] for t in types},
            "tests": {str(t.pk): t.current_revision.number for t in tests},
        }

    def _catalog_token(self):
        return signing.dumps(
            [self.parties, str(self.nonce), self.catalog], salt=CHOICES_SALT, compress=True
        )

    def clean_upload(self):
        upload = self.cleaned_data.get("upload")
        if not upload:
            return ""
        if len(self.files.getlist("upload")) != 1:
            raise forms.ValidationError("Choose a single CSV file.")
        if upload.size > MAX_BYTES:
            raise forms.ValidationError(TOO_LARGE)
        try:
            text = upload.read(MAX_BYTES + 1).decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise forms.ValidationError("Save the CSV file as UTF-8 and try again.") from exc
        if "\x00" in text:
            raise forms.ValidationError("Use UTF-8 text without null characters.")
        return text

    def clean_tests(self):
        tests = self.cleaned_data["tests"]
        if len(tests) > MAX_TESTS or len(set(tests)) != len(tests):
            raise forms.ValidationError(f"Choose up to {MAX_TESTS} distinct tests.")
        return tests

    def clean(self):
        data = super().clean()
        if data.get("upload"):
            if self.data.get("rows", "").strip():
                self.add_error("upload", "Paste rows or upload a file. Use one source at a time.")
            else:
                self.data = self.data.copy()
                self.data["rows"] = data["rows"] = data["upload"]
        if not self.has_error("rows") and not self.has_error("upload"):
            if not data.get("rows", "").strip():
                self.add_error("rows", "Paste rows or choose a CSV file.")
            else:
                data["rows"] = normalize(data["rows"])
        try:
            parties, nonce, shown = signing.loads(data.get("catalog") or "", salt=CHOICES_SALT)
        except signing.BadSignature as exc:
            raise forms.ValidationError(bulk.STALE) from exc
        if parties != self.parties:
            raise forms.ValidationError(bulk.STALE)
        self.nonce = uuid.UUID(nonce)
        for field, choices in self.catalog.items():
            if field in data:
                selected = data[field] if field == "tests" else [data[field]]
                if any(shown[field].get(pk) != choices[pk] for pk in selected):
                    self.add_error(field, bulk.STALE)
        return data

    def submission(self):
        data = self.cleaned_data
        details = {key: getattr(data[key], "pk", data[key]) for key in DETAIL_FIELDS if key in data}
        details["owner"] = self.owner.pk if self.owner else None
        species, kind = data["species"], data["specimen_type"]
        revision, label = self.catalog["specimen_type"][kind]
        return bulk.Submission(
            submitter=self.submitter.pk,
            details=self._with_claim(details),
            species=int(species),
            species_revision=self.catalog["species"][species],
            specimen_type=int(kind),
            type_revision=revision,
            type_shown=label,
            tests={int(pk): self.catalog["tests"][pk] for pk in data["tests"]},
            decision=data["decision"],
            coolant_state=data["coolant_state"],
            requested_by=data["requested_by"],
            text=data["rows"],
            nonce=self.nonce,
        )
