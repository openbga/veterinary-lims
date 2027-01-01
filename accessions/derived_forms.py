"""Fields and signed offers for recording and correcting a preparation, in the person's language
(core.language). Specimen types stay as the laboratory named them."""

from django import forms
from django.core import signing
from django.core.exceptions import ValidationError
from django.utils.text import format_lazy
from django.utils.translation import gettext, gettext_noop, pgettext, pgettext_lazy
from django.utils.translation import gettext_lazy as _

from catalog.models import SpecimenType
from catalog.selectors import offered_specimen_types
from clients.forms import WordedRefusals
from core.forms import REASON_HELP, GroupedForm, StyledForm
from core.ids import whole_number
from runs.wording import isolated, specimen_text

from .specimen_forms import DATE, SHOWN_STALE, ShownField
from .specimen_models import PERSON_NOTE
from .specimen_wording import KIND_NAMES

SHOWN_SALT = "accessions.derived-form.shown"
SENTENCES = pgettext_lazy("two sentences", "{first} {second}")
TYPE_NOT_SHOWN = gettext_noop("Choose a specimen type offered on this form.")
NAMED = ("name", "names", "day", "specimen")  # what the services' refusals name


class TypeField(forms.ModelChoiceField):
    def label_from_instance(self, specimen_type):
        name = isolated(specimen_type.name)
        if specimen_type.is_active:
            return name
        return f"{name} {pgettext('specimen type', '(retired)')}"


class DerivedSpecimenForm(WordedRefusals, GroupedForm, StyledForm, forms.Form):
    # Without a readable claim or revision the form cannot show that it is current.
    changed = SHOWN_STALE
    current_fields = ("shown", "expected_revision")
    kept_claim = "shown"
    kept_revision = "expected_revision"
    shown = ShownField(widget=forms.HiddenInput)
    expected_revision = forms.IntegerField(widget=forms.HiddenInput, min_value=1)
    kind = forms.ChoiceField(
        label=pgettext_lazy("derived specimen", "Kind"),
        choices=[("", _("Choose what was made")), *KIND_NAMES.items()],
    )
    specimen_type = TypeField(
        label=_("Specimen type"),
        empty_label=_("Choose the specimen type"),
        queryset=SpecimenType.objects.all(),
        help_text=_("Choose the type of the material made. Tests are offered for this type."),
    )
    made_on = forms.DateField(label=_("Date made"), widget=DATE)
    reason = forms.CharField(
        label=_("Reason for correction"),
        help_text=format_lazy(SENTENCES, first=_(REASON_HELP), second=_(PERSON_NOTE)),
        widget=forms.Textarea(attrs={"rows": 2}),
    )
    groups = (
        (
            _("Preparation"),
            (("kind", "col-md-6"), ("specimen_type", "col-md-6"), ("made_on", "col-md-6")),
        ),
        (_("Change record"), (("reason", "col-12"),)),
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
            message = gettext("Check the wording and choose the specimen type again after sign-in.")
        elif self.correcting and old["parent_revision"] != self.offer["parent_revision"]:
            message = gettext(
                "The parent changed. Check the parent and choose the specimen type again."
            )
        else:
            return
        given["specimen_type"] = self.initial["specimen_type"] = ""
        bound = self["specimen_type"]
        bound.field.help_text = bound.help_text = SENTENCES.format(
            first=bound.help_text, second=message
        )

    def add_error(self, field, error):
        """What a service's refusal names, each set apart so that it keeps its order right to
        left. Django's own refusals name numbers and the value posted, which stay as they are."""
        if not isinstance(error, ValidationError):
            error = ValidationError(error)
        for refusal in getattr(error, "error_list", ()):
            params = dict(refusal.params or {})
            for name in NAMED:
                if name in params:
                    params[name] = isolated(params[name])
            if "child" in params:
                params["specimen"] = specimen_text(params.pop("child"))
            refusal.params = params or None
        super().add_error(field, error)

    def clean(self):
        data = super().clean()
        claim = self.read_claim(data.get("shown"))
        if claim is None or claim["revision"] != data.get("expected_revision"):
            self.add_error("shown", SHOWN_STALE)  # said once, for the form as a whole
            return data
        specimen_type = data.get("specimen_type")
        if specimen_type:
            self.type_shown = claim["types"].get(str(specimen_type.pk))
            if self.type_shown is None:
                self.add_error("specimen_type", TYPE_NOT_SHOWN)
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
