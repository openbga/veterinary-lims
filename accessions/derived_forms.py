"""Fields and signed offers for recording and correcting a preparation."""

from django import forms
from django.core import signing

from catalog.models import SpecimenType
from catalog.selectors import offered_specimen_types
from core.forms import GroupedForm, StyledForm
from core.ids import whole_number

from .specimen_forms import DATE, REASON_KEPT, SHOWN_STALE, ShownField, TypeChoiceField
from .specimen_models import DerivedKind

SHOWN_SALT = "accessions.derived-form.shown"


class DerivedSpecimenForm(GroupedForm, StyledForm, forms.Form):
    kept_claim = "shown"
    kept_revision = "expected_revision"
    shown = ShownField(widget=forms.HiddenInput)
    expected_revision = forms.IntegerField(widget=forms.HiddenInput, min_value=1)
    kind = forms.ChoiceField(
        label="Kind", choices=[("", "Choose what was made"), *DerivedKind.choices]
    )
    specimen_type = TypeChoiceField(
        label="Specimen type",
        empty_label="Choose the specimen type",
        queryset=SpecimenType.objects.all(),
        help_text="Choose the type of the material made. Tests are offered for this type.",
    )
    made_on = forms.DateField(label="Date made", widget=DATE)
    reason = forms.CharField(
        label="Reason for correction",
        help_text=REASON_KEPT,
        widget=forms.Textarea(attrs={"rows": 2}),
    )
    groups = (
        (
            "Preparation",
            (("kind", "col-md-6"), ("specimen_type", "col-md-6"), ("made_on", "col-md-6")),
        ),
        ("Change record", (("reason", "col-12"),)),
    )

    def __init__(self, *args, pk, correcting, **kwargs):
        super().__init__(*args, **kwargs)
        self.pk = pk
        self.correcting = correcting
        if not correcting:
            del self.fields["reason"]

    def draw_offer(self, record):
        """Read the labels once in the page's snapshot. A refused POST also shows a retired
        choice so staff can see what was refused and change it."""
        field = self.fields["specimen_type"]
        rows = list(offered_specimen_types(record.specimen_type_id if self.correcting else None))
        parent = record.parent if self.correcting else record
        self.offer = {
            "parent": parent.pk,
            "parent_revision": parent.revision,
            "child": record.pk if self.correcting else None,
            "revision": record.revision,
            "types": {str(row.pk): row.name for row in rows},
        }
        self.initial["shown"] = signing.dumps(self.offer, salt=SHOWN_SALT, compress=True)
        self.initial["expected_revision"] = record.revision
        if self.is_bound:
            posted = self.data.get("specimen_type")
            if whole_number(posted) is not None and posted not in self.offer["types"]:
                rows.extend(SpecimenType.objects.filter(pk=posted))
            self.data = self.data.copy()
            self.data["expected_revision"] = record.revision
            self._bound_fields_cache.clear()
        elif self.correcting:
            self.initial.update(
                kind=record.kind, specimen_type=record.specimen_type_id, made_on=record.made_on
            )
        field.choices = [
            ("", field.empty_label),
            *((row.pk, field.label_from_instance(row)) for row in rows),
        ]

    def read_claim(self, value):
        try:
            claim = signing.loads(value or "", salt=SHOWN_SALT)
        except signing.BadSignature:
            return None
        if self.correcting:
            return claim if claim["child"] == self.pk else None
        return claim if claim["child"] is None and claim["parent"] == self.pk else None

    def restore_kept_claim(self, value, given):
        """A recovered revision stays with the typing. Confirm the selected type's wording
        and the parent the operator saw before restoring the selection."""
        old = self.read_claim(value)
        selected = given.get("specimen_type")
        if not selected:
            return
        if old is None or old["types"].get(selected) != self.offer["types"].get(selected):
            message = "Check the wording and choose the specimen type again after sign-in."
        elif self.correcting and old["parent_revision"] != self.offer["parent_revision"]:
            message = "The parent changed. Check the parent and choose the specimen type again."
        else:
            return
        given["specimen_type"] = self.initial["specimen_type"] = ""
        bound = self["specimen_type"]
        bound.field.help_text = bound.help_text = f"{bound.help_text} {message}"

    def clean(self):
        data = super().clean()
        claim = self.read_claim(data.get("shown"))
        if claim is None or claim["revision"] != data.get("expected_revision"):
            raise forms.ValidationError(SHOWN_STALE)
        specimen_type = data.get("specimen_type")
        if specimen_type:
            self.type_shown = claim["types"].get(str(specimen_type.pk))
            if self.type_shown is None:
                self.add_error("specimen_type", "Choose a specimen type offered on this form.")
        self.parent_revision = claim["parent_revision"]
        return data

    def values(self):
        data = self.cleaned_data
        values = {
            "kind": data["kind"],
            "specimen_type": data["specimen_type"].pk,
            "type_shown": self.type_shown,
            "made_on": data["made_on"],
            "expected_revision": data["expected_revision"],
        }
        if self.correcting:
            values.update(
                specimen_id=self.pk, parent_revision=self.parent_revision, reason=data["reason"]
            )
        else:
            values["parent_id"] = self.pk
        return values
