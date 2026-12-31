"""Forms of the identifier pages: add an identifier of another system to a record, correct one,
end one, find records by one, and keep the laboratory's list of systems, in the person's language
(core.language).

The add form carries a signed claim of what it showed (`shown`): the kind and id of the record,
and the name and scheme (str(system)) of each system it offered. On a post it gives the service
the name and scheme of the one chosen (`system_shown`), which external_ids.services compares under
the system's lock; drawn again, it carries what it shows then. On a post the system field accepts
any system, retired or not, so that a system retired since the page was drawn is refused by the
service with what was typed kept; a page drawn afresh offers only active systems.
"""

from django import forms
from django.core import signing
from django.core.exceptions import ValidationError
from django.utils.text import format_lazy
from django.utils.translation import gettext_lazy as _
from django.utils.translation import gettext_noop, pgettext, pgettext_lazy

from accessions.specimen_models import PERSON_NOTE
from animals.forms import CodeField
from clients.forms import WordedRefusals
from core.forms import REASON_HELP, ActiveFilter, GroupedForm, SearchFilter, StyledForm
from core.ids import whole_number
from runs.wording import isolated

from .identifiers import VALUE_MAX, clean_value
from .models import ExternalSystem, RecordKind
from .selectors import offered_systems
from .services import IDENTIFIER_CHANGED, SYSTEM_CHANGED
from .wording import RECORD_KINDS, SYSTEM_ACTIVE, SYSTEM_RETIRED, record_text

SHOWN_SALT = "external_ids.identifier-form.shown"
SHOWN_STALE = gettext_noop("This page is out of date. Reload it, check your choice and save again.")
NOT_OFFERED = gettext_noop("Choose a system from the list.")
SENTENCES = pgettext_lazy("two sentences", "{first} {second}")
REASON_KEPT = format_lazy(SENTENCES, first=_(REASON_HELP), second=_(PERSON_NOTE))
VALUE_HELP = _("Exactly as the other system writes it, with its letters, digits and punctuation.")


class ShownInput(forms.HiddenInput):
    """The signed claim of what the form shows, worked out when it is drawn, whatever was
    posted."""

    def __init__(self, token, attrs=None):
        super().__init__(attrs)
        self.token = token

    def format_value(self, value):
        return self.token()


class RevisionField(forms.IntegerField):
    """The hidden revision a change form was drawn with: ASCII digits only (core.ids), never
    another script's digits or a number too long for the database."""

    widget = forms.HiddenInput

    def to_python(self, value):
        if value in self.empty_values:
            return None
        number = whole_number(value)
        if number is None:
            raise forms.ValidationError(SHOWN_STALE, code="invalid")
        return number


class SystemChoiceField(forms.ModelChoiceField):
    def label_from_instance(self, system):
        if system.is_active:
            return str(system)
        return f"{isolated(str(system))} {pgettext('external system', '(retired)')}"


def _textarea(rows=2):
    return forms.Textarea(attrs={"rows": rows})


def _value_field(**extra):
    # strip=False: external_ids.identifiers refuses a control or line separator character at an
    # edge before it trims ordinary spaces; the field's own stripping would hide it. No
    # max_length here: the limit (VALUE_MAX) applies after the outer spaces are trimmed, in
    # clean_value, as the service applies it.
    return forms.CharField(label=_("Identifier"), help_text=VALUE_HELP, strip=False, **extra)


class IdentifierRefusals(WordedRefusals):
    """The refusals of an identifier's forms in the person's language, the one that names the record
    holding the same identifier with that record named in it too."""

    changed = IDENTIFIER_CHANGED

    def add_error(self, field, error):
        if not isinstance(error, ValidationError):
            error = ValidationError(error)
        for refusal in getattr(error, "error_list", ()):
            params = dict(refusal.params or {})
            if "label" in params:  # a system's name and scheme
                params["label"] = isolated(params["label"])
            if "holder" in params:
                holder = params.pop("holder")
                params["record"] = record_text(RecordKind(holder.kind), holder.record)
            refusal.params = params or None
        super().add_error(field, error)


class AddIdentifierForm(IdentifierRefusals, GroupedForm, StyledForm, forms.Form):
    """Add an identifier another system gives `record` (of `kind`, a RecordKind)."""

    system = SystemChoiceField(
        queryset=ExternalSystem.objects.none(),
        label=pgettext_lazy("external identifier", "System"),
        empty_label=_("Choose the system"),
        widget=forms.Select,
        help_text=_(
            "The system that gives this number, with which of its numbers it is. When typing is "
            "given back after a session ends, the number comes back but the system does not: "
            "choose it again from the list as it reads now."
        ),
    )
    value = _value_field()
    shown = forms.CharField(required=False, widget=forms.HiddenInput)

    groups = ((_("Identifier of another system"), (("system", "col-md-6"), ("value", "col-md-6"))),)
    # Typing given back after a session limit (accounts.kept) restores the number, never the
    # system: the claim of what the list showed is not kept with the copy, so the choice comes
    # back cleared and the system's help says why (rules-from-reviews 29).
    never_kept_fields = ("system",)

    def __init__(self, *args, kind, record, **kwargs):
        super().__init__(*args, **kwargs)
        self.kind, self.record = RecordKind(kind), record
        field = self.fields["system"]
        field.queryset = (
            ExternalSystem.objects.order_by("name", "scheme", "pk")
            if self.is_bound
            else offered_systems()
        )
        # One reading of the systems for what the list shows and what the claim vouches for
        # (rules-from-reviews 30), on a fresh page and on one drawn again after an error alike: a
        # system renamed while the page is drawn cannot pair an old label in the list with its
        # new one in the claim. A page drawn again lists every system (so a choice retired since
        # stays chosen and the service refuses it); its claim covers the active ones of the same
        # reading.
        shown_rows = list(field.queryset)
        self.offered_rows = [row for row in shown_rows if row.is_active]
        field.choices = [("", field.empty_label)] + [
            (row.pk, field.label_from_instance(row)) for row in shown_rows
        ]
        self.fields["shown"].widget = ShownInput(self.shown_token)
        self.system_shown = None

    def _offered(self):
        return {
            "k": self.kind.value,
            "r": self.record.pk,
            "s": {str(row.pk): str(row) for row in self.offered_rows},
        }

    def shown_token(self):
        return signing.dumps(self._offered(), salt=SHOWN_SALT, compress=True)

    def _posted_claim(self):
        try:
            claim = signing.loads(self.data.get("shown") or "", salt=SHOWN_SALT)
        except signing.BadSignature:
            return None
        if (
            not isinstance(claim, dict)
            or claim.get("k") != self.kind.value
            or claim.get("r") != self.record.pk
            or not isinstance(claim.get("s"), dict)
        ):
            return None
        return claim

    def clean_value(self):
        return clean_value(self.cleaned_data["value"])[0]

    def clean(self):
        data = super().clean()
        chosen = data.get("system")
        if chosen is not None:
            claim = self._posted_claim()
            if claim is None:
                raise forms.ValidationError(SHOWN_STALE)
            self.system_shown = claim["s"].get(str(chosen.pk))
            if self.system_shown is None:
                self.add_error("system", NOT_OFFERED)
        return data


class CorrectIdentifierForm(IdentifierRefusals, GroupedForm, StyledForm, forms.Form):
    """Correct an identifier. Its revision is the identifier's shown revision (its own and its
    system's), so a system renamed or reworded since the page was drawn refuses the save, and a
    copy given back after a session limit posts the one it was typed against (`kept_revision`)."""

    # A shown revision above accounts.kept.REVISION_MAX (2,147,483,647) gets no draft token, so a
    # copy could not be given back; reaching it takes about a billion changes of one identifier
    # and its system. The form itself still saves there (reviewer's ruling V-06).
    kept_revision = "expected_revision"
    value = _value_field()
    reason = forms.CharField(
        label=_("Reason for correction"), help_text=REASON_KEPT, widget=_textarea()
    )
    expected_revision = RevisionField()

    groups = (
        (_("Identifier of another system"), (("value", "col-md-8"),)),
        (_("Change record"), (("reason", "col-12"),)),
    )

    def __init__(self, *args, identifier, **kwargs):
        super().__init__(*args, **kwargs)
        self.initial.setdefault("value", identifier.value)
        self.initial.setdefault("expected_revision", identifier.shown_revision)

    def clean_value(self):
        return clean_value(self.cleaned_data["value"])[0]


class EndIdentifierForm(IdentifierRefusals, GroupedForm, StyledForm, forms.Form):
    """End an identifier; its revision as CorrectIdentifierForm's."""

    kept_revision = "expected_revision"
    reason = forms.CharField(
        label=_("Reason for ending"),
        help_text=format_lazy(
            SENTENCES,
            first=_(
                "For example, written on the wrong record, or no longer used by the other system."
            ),
            second=REASON_KEPT,
        ),
        widget=_textarea(),
    )
    expected_revision = RevisionField()

    groups = ((_("Change record"), (("reason", "col-12"),)),)

    def __init__(self, *args, identifier, **kwargs):
        super().__init__(*args, **kwargs)
        self.initial.setdefault("expected_revision", identifier.shown_revision)


class IdentifierFilter(SearchFilter):
    """The Find by identifier page: the text, and the system and kind of record when given."""

    q = forms.CharField(required=False, max_length=VALUE_MAX, label=_("Search"))
    system = SystemChoiceField(
        queryset=ExternalSystem.objects.order_by("name", "scheme", "pk"),
        required=False,
        empty_label=pgettext_lazy("external identifier", "Any system"),
        label=pgettext_lazy("external identifier", "System"),
    )
    kind = forms.ChoiceField(
        required=False,
        choices=[("", pgettext_lazy("external identifier", "Any record")), *RECORD_KINDS.items()],
        label=pgettext_lazy("external identifier", "Record"),
    )


# --- Systems ------------------------------------------------------------------------------------


class SystemForm(WordedRefusals, GroupedForm, StyledForm, forms.ModelForm):
    """A system's. The model keeps its English names, which the history stores."""

    groups = (
        (
            pgettext_lazy("external identifier", "System"),
            (("name", "col-md-8"), ("code", "col-md-4"), ("scheme", "col-md-8")),
        ),
        (_("Status"), (("is_active", "col-12"),)),
        (_("Change record"), (("reason", "col-12"),)),
    )

    class Meta:
        model = ExternalSystem
        fields = ["name", "code", "scheme"]
        field_classes = {"code": CodeField}
        labels = {
            "name": pgettext_lazy("external system", "Name"),
            "code": pgettext_lazy("external system", "Code"),
            "scheme": pgettext_lazy("external identifier", "Scheme"),
        }
        help_texts = {
            "name": _(
                "The system or organization that gives the numbers, for example Riverside "
                "Veterinary Clinic or State animal health records."
            ),
            "code": _(
                "The laboratory's short code, for example RVC-VISIT. Letters are saved as "
                "capitals. It never changes once saved."
            ),
            "scheme": _(
                "Which of its numbers these are, for example Visit number, Requisition number or "
                "Accession number."
            ),
        }

    def _post_clean(self):
        pass  # external_ids.services checks the record under its lock


class SystemEditForm(SystemForm):
    changed = SYSTEM_CHANGED
    kept_revision = "expected_revision"  # a copy given back posts the revision typed against
    expected_revision = RevisionField()
    reason = forms.CharField(
        label=_("Reason for change"), help_text=_(REASON_HELP), widget=_textarea()
    )

    class Meta(SystemForm.Meta):
        fields = ["name", "scheme", "is_active"]
        labels = {**SystemForm.Meta.labels, "is_active": SYSTEM_ACTIVE}
        help_texts = {
            **SystemForm.Meta.help_texts,
            "is_active": _(
                "Clear to retire the system. Identifiers it gave stay on their records; it is no "
                "longer offered for new ones."
            ),
        }


class SystemFilter(ActiveFilter):
    active = forms.ChoiceField(
        required=False,
        choices=[
            ("", pgettext_lazy("external system", "All statuses")),
            ("all", pgettext_lazy("external system", "All")),
            ("yes", SYSTEM_ACTIVE),
            ("no", SYSTEM_RETIRED),
        ],
        label=_("Status"),
    )
