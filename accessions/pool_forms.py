"""Signed, ordered selections scoped to one accession, in the person's language (core.language).
Identifiers, species and what staff wrote stay as recorded, each set apart where markup cannot do
it."""

from django import forms
from django.core import signing
from django.core.exceptions import NON_FIELD_ERRORS
from django.utils.translation import gettext
from django.utils.translation import gettext_lazy as _

from core.forms import REASON_HELP, GroupedForm, StyledForm

from .pools import STALE
from .specimen_forms import (
    ADD_FIELDS,
    SENTENCES,
    SHOWN_SALT,
    NamedRefusals,
    ShownField,
    SpecimenForm,
)
from .specimen_models import TESTABLE
from .specimen_wording import member_text
from .wording import DECISION_NAMES


def _members():
    return forms.TypedMultipleChoiceField(
        label=_("Member specimens"),
        coerce=int,
        help_text=_(
            "Choose the specimen identifiers in the order on the external record. Each must "
            "belong to a different animal of the same species."
        ),
        error_messages={"invalid_choice": _("Choose a listed specimen from this accession.")},
    )


def _ordered_choices(form, members):
    # On a redraw Tom Select reads the selected native options in document order.
    labels = {str(key): member_text(row) for key, row in form.options.specimens.items()}
    ordered = dict.fromkeys([*map(str, members), *labels])
    form.fields["members"].choices = [(pk, labels[pk]) for pk in ordered if pk in labels]


def _offer(form, options):
    form.initial["members"] = options.current
    _ordered_choices(form, form.data.getlist("members") if form.is_bound else options.current)


def _restore(form, original, given):
    members = given.get("members")
    if not members:
        return
    if original == form.options.claim:
        _ordered_choices(form, [members] if isinstance(members, str) else members)
    else:
        given["members"] = form.initial["members"] = []
        bound = form["members"]
        message = SENTENCES.format(first=bound.help_text, second=gettext(STALE))
        bound.field.help_text = bound.help_text = message


class RecordPoolForm(SpecimenForm):
    groups = (
        (_("Existing pool"), (("reference", "col-12"), ("members", "col-12"))),
        *SpecimenForm.groups,
    )
    fields_used = (
        "reference",
        "members",
        *(
            name
            for name in ADD_FIELDS
            if name not in ("subject", "rejection_reason", "rejection_note")
        ),
    )
    reference = forms.CharField(
        max_length=60,
        label=_("External pool identifier"),
        help_text=_("Copy the identifier from the record. It stays fixed on this accession."),
    )
    members = _members()

    def __init__(self, *args, options, **kwargs):
        self.options = options
        super().__init__(*args, **kwargs)
        self.fields["containers"].initial = None
        self.fields["decision"].choices = [(d, DECISION_NAMES[d]) for d in TESTABLE]
        self.fields["decision"].help_text = _("Copy the recorded receipt decision.")
        self.initial["collected_on"] = self.accession.collected_on
        _offer(self, options)

    def draw_offer(self):
        super().draw_offer()
        self.offer["pool"] = self.options.claim
        self.initial["shown"] = signing.dumps(self.offer, salt=SHOWN_SALT, compress=True)

    def restore_kept_claim(self, value, given):
        super().restore_kept_claim(value, given)
        _restore(self, (self._read_claim(value) or {}).get("pool"), given)

    def clean(self):
        data = super().clean()
        if self.has_error(NON_FIELD_ERRORS, "changed"):
            return data
        if (self._read_claim(data.get("shown")) or {}).get("pool") != self.options.claim:
            raise forms.ValidationError(STALE)
        return data

    def values(self):
        return {**super().values(), "pool_shown": self.options.claim}


class CorrectPoolForm(NamedRefusals, GroupedForm, StyledForm, forms.Form):
    kept_claim = "pool_shown"
    groups = ((_("Pool membership"), (("members", "col-12"), ("reason", "col-12"))),)
    members = _members()
    reason = forms.CharField(
        label=_("Reason for correction"),
        help_text=_(REASON_HELP),
        widget=forms.Textarea(attrs={"rows": 2}),
    )
    pool_shown = ShownField(required=False, widget=forms.HiddenInput)

    def __init__(self, *args, options, **kwargs):
        self.options = options
        super().__init__(*args, **kwargs)
        self.initial["pool_shown"] = options.claim
        _offer(self, options)

    def restore_kept_claim(self, value, given):
        _restore(self, value, given)

    def clean(self):
        data = super().clean()
        if data.get("pool_shown") != self.options.claim:
            raise forms.ValidationError(STALE)
        return data

    def values(self):
        return self.cleaned_data
