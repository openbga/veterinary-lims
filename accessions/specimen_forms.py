"""Forms of the specimen pages: record a specimen, decide one on receipt, correct one, and keep the
laboratory's rejection reasons.

A specimen form carries a signed claim of what it showed (`shown`): the name of each specimen type
and the wording of each rejection reason it offered, and the accession's collection date shown
beside the specimen's. On a post it gives the service the name and wording of the ones chosen and
that date (`type_shown`, `reason_shown`, `collected_shown`), which accessions.specimens compares
under lock; drawn again, it carries what it shows then. On a post the type and reason fields
accept any record, retired or not, so that a choice retired since the page was drawn is refused
by the service with what was typed kept; a page drawn afresh offers only active ones and the
specimen's own.

The specimen forms are in the person's language (core.language): animals, specimen types, rejection
reasons and what staff wrote stay as recorded, each set apart where markup cannot do it. The form
that records a pool (accessions.pool_forms) and those of the rejection reasons are in English.
"""

import datetime

from django import forms
from django.core import signing
from django.core.exceptions import ValidationError
from django.utils.text import format_lazy
from django.utils.translation import gettext, gettext_noop, pgettext, pgettext_lazy
from django.utils.translation import gettext_lazy as _

from animals.forms import CodeField
from catalog.models import SpecimenType
from catalog.selectors import offered_specimen_types
from clients.forms import WordedRefusals
from core.forms import REASON_HELP, ActiveFilter, GroupedForm, StyledForm
from core.ids import whole_number
from core.widgets import ChoiceButtons, ChoiceButtonsMultiple
from runs.wording import isolated, specimen_text

from .models import Subject
from .specimen_models import (
    MAX_CONTAINERS,
    PERSON_NOTE,
    TESTABLE,
    CoolantState,
    Decision,
    RejectionReason,
)
from .specimen_selectors import offered_rejection_reasons
from .specimen_wording import COOLANT_NAMES, PROBLEM_NAMES
from .specimens import DECISION_FIELDS, DEVIATION_FIELDS, REJECTION_FIELDS
from .wording import DECISION_NAMES

DATE = forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")
SHOWN_SALT = "accessions.specimen-form.shown"
SHOWN_STALE = gettext_noop(
    "This page is out of date. Reload it, check your choices and save again."
)
TYPE_NOT_LISTED = gettext_noop("Choose a specimen type from the list.")
REASON_NOT_LISTED = gettext_noop("Choose a reason from the list.")
SENTENCES = pgettext_lazy("two sentences", "{first} {second}")
# What the services' refusals name (the params of accessions.specimens, derived and orders).
NAMED = ("name", "names", "label", "animal", "day", "specimen")


def _with_note(text):
    """A field's help, then the note on a text that the history keeps as written."""
    return format_lazy(SENTENCES, first=text, second=_(PERSON_NOTE))


class NamedRefusals(WordedRefusals):
    """A specimen form whose refusals are in the person's language with the records they name."""

    # Without a readable claim or revision the form cannot show that it is current.
    changed = SHOWN_STALE
    current_fields = ("shown", "expected_revision")

    def add_error(self, field, error):
        """What a service's refusal names, each set apart so that it keeps its order right to
        left. Django's own refusals name numbers and the value posted, which stay as they are."""
        if not isinstance(error, ValidationError):
            error = ValidationError(error)
        for refusal in getattr(error, "error_list", ()) if self.worded else ():
            params = dict(refusal.params or {})
            for name in NAMED:
                if name in params:
                    params[name] = isolated(params[name])
            if "child" in params:
                params["specimen"] = specimen_text(params.pop("child"))
            refusal.params = params or None
        super().add_error(field, error)


class ShownField(forms.CharField):
    """Always render the offer drawn for this response, including on an invalid POST."""

    def bound_data(self, data, initial):
        return initial


class SubjectChoiceField(forms.ModelChoiceField):
    def label_from_instance(self, subject):
        parts = [subject.number, subject.name, subject.species_name]
        return " · ".join(isolated(part) for part in parts if part)


class TypeChoiceField(forms.ModelChoiceField):
    def label_from_instance(self, specimen_type):
        name = isolated(specimen_type.name)
        if specimen_type.is_active:
            return name
        return f"{name} {pgettext('specimen type', '(retired)')}"


class ReasonChoiceField(forms.ModelChoiceField):
    def label_from_instance(self, reason):
        label = isolated(reason.label)
        if reason.is_active:
            return label
        return f"{label} {pgettext('rejection reason', '(retired)')}"


def _textarea(rows=2):
    return forms.Textarea(attrs={"rows": rows})


class SpecimenForm(NamedRefusals, GroupedForm, StyledForm, forms.Form):
    """Every field a specimen has; the add, decide and correct forms take the ones they need.
    `accession` is the accession, `specimen` the specimen being decided or corrected."""

    subject = SubjectChoiceField(
        queryset=Subject.objects.none(),
        label=_("Animal"),
        empty_label=_("Choose the animal"),
        widget=forms.Select,
        help_text=_("One of the accession's animals."),
    )
    specimen_type = TypeChoiceField(
        queryset=SpecimenType.objects.none(),
        label=_("Specimen type"),
        empty_label=_("Choose the specimen type"),
        widget=forms.Select,
    )
    containers = forms.IntegerField(
        label=_("Containers"),
        min_value=1,
        max_value=MAX_CONTAINERS,
        initial=1,
        help_text=_("How many tubes, cups, jars or bags it came in."),
    )
    collected_on = forms.DateField(
        label=_("Collection date"),
        widget=DATE,
        help_text=_(
            "Shows the accession's collection date. Change it only when this specimen was "
            "collected on another day."
        ),
    )
    coolant_state = forms.ChoiceField(
        label=_("Coolant on arrival"),
        choices=[("", _("Choose what was found")), *COOLANT_NAMES.items()],
        widget=forms.Select,
        help_text=_("The coolant as it was found when the package was opened."),
    )
    container_problems = forms.MultipleChoiceField(
        label=_("Container problems"),
        required=False,
        choices=list(PROBLEM_NAMES.items()),
        widget=forms.CheckboxSelectMultiple(attrs={"class": "form-check-input"}),
        help_text=_("Leave all clear when the containers arrived intact and labelled."),
    )
    decision = forms.ChoiceField(
        label=_("Decision"),
        choices=list(DECISION_NAMES.items()),
        widget=forms.RadioSelect(attrs={"class": "form-check-input"}),
        help_text=_("A specimen not decided yet, or rejected, takes no tests."),
    )
    deviation = forms.CharField(
        label=pgettext_lazy("specimen", "Deviation"),
        required=False,
        max_length=2000,
        widget=_textarea(),
        help_text=_with_note(
            _(
                "How it departs from what the laboratory specifies, for example haemolysed or "
                "warm on arrival."
            )
        ),
    )
    client_consulted = forms.BooleanField(label=_("Client consulted"), required=False)
    client_asked = forms.BooleanField(
        label=_("Client asked for testing to go ahead"),
        required=False,
        help_text=_(
            "Tick when the client, consulted, asked the laboratory to test it all the same."
        ),
    )
    report_statement = forms.CharField(
        label=_("Statement for the report"),
        required=False,
        max_length=2000,
        widget=_textarea(),
        help_text=_with_note(_("Printed on the report: which results the deviation may affect.")),
    )
    rejection_reason = ReasonChoiceField(
        queryset=RejectionReason.objects.none(),
        label=_("Reason for rejecting"),
        required=False,
        empty_label=_("Choose a reason"),
        widget=forms.Select,
        help_text=_("From the laboratory's list of rejection reasons."),
    )
    rejection_note = forms.CharField(
        label=_("Note on the rejection"),
        required=False,
        max_length=2000,
        widget=_textarea(),
        help_text=_with_note(_("What was found, and what the client was told.")),
    )
    kept_claim = "shown"
    shown = ShownField(required=False, widget=forms.HiddenInput)

    groups = (
        (
            _("Specimen"),
            (
                ("subject", "col-md-6"),
                ("specimen_type", "col-md-6"),
                ("containers", "col-md-3"),
                ("collected_on", "col-md-4"),
            ),
        ),
        (_("On arrival"), (("coolant_state", "col-md-6"), ("container_problems", "col-md-6"))),
        (_("Receipt decision"), (("decision", "col-12"),)),
        (
            DECISION_NAMES[Decision.DEVIATION],
            (
                ("deviation", "col-12"),
                ("client_consulted", "col-md-6"),
                ("client_asked", "col-md-6"),
                ("report_statement", "col-12"),
            ),
        ),
        (
            DECISION_NAMES[Decision.REJECTED],
            (("rejection_reason", "col-md-6"), ("rejection_note", "col-12")),
        ),
        (_("Change record"), (("reason", "col-12"),)),
    )
    # The fields of this form; the others are removed.
    fields_used = ()

    def __init__(self, *args, accession, specimen=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.accession, self.specimen = accession, specimen
        for name in list(self.fields):
            if name not in self.fields_used and name != "shown":
                del self.fields[name]
        if "subject" in self.fields:
            subjects = Subject.objects.filter(accession_id=accession.pk)
            if specimen and specimen.subject.is_pool:
                subjects = subjects.filter(pk=specimen.subject_id)
                self.fields["subject"].label = pgettext_lazy("specimen", "Pool")
                self.fields["subject"].disabled = True
                self.fields["subject"].help_text = _("The external pool identifier stays fixed.")
            else:
                subjects = subjects.exclude(kind="pool")
            self.fields["subject"].queryset = subjects.select_related("animal", "species")
            field = self.fields["subject"]
            choices = list(field.queryset)
            if any(subject.is_group for subject in choices):
                field.label = _("Animal or group")
                field.empty_label = _("Choose the animal or group")
                field.help_text = _("One animal or group on this accession.")
            if len(choices) == 1 and not self.is_bound:
                self.initial.setdefault("subject", choices[0].pk)
        if self.is_bound:
            # A retirement since drawing gets the service's specific refusal under lock.
            if "specimen_type" in self.fields:
                self.fields["specimen_type"].queryset = SpecimenType.objects.all()
            if "rejection_reason" in self.fields:
                self.fields["rejection_reason"].queryset = RejectionReason.objects.all()
        else:
            self.draw_offer()
        self.order_fields([name for _legend, layout in self.groups for name, _css in layout])

    # --- The claim of what the form shows ---

    def draw_offer(self):
        """Build each list of labels and its signed wording from the very same rows."""

        def choices(name, queryset, wording):
            field = self.fields[name]
            if not self.is_bound:
                field.queryset = queryset
            rows = list(queryset)
            field.choices = [
                ("", str(field.empty_label)),
                *((row.pk, field.label_from_instance(row)) for row in rows),
            ]
            return {str(row.pk): getattr(row, wording) for row in rows}

        stored_reason = self.specimen.rejection_reason_id if self.specimen else None
        self.offer = {
            "a": self.accession.pk,
            "c": self.accession.collected_on.isoformat() if "collected_on" in self.fields else None,
            "t": {},
            "r": choices("rejection_reason", offered_rejection_reasons(stored_reason), "label")
            if "rejection_reason" in self.fields
            else {},
        }
        if "specimen_type" in self.fields:
            stored_type = self.specimen.specimen_type_id if self.specimen else None
            self.offer["t"] = choices("specimen_type", offered_specimen_types(stored_type), "name")
        self.initial["shown"] = signing.dumps(self.offer, salt=SHOWN_SALT, compress=True)

    def _read_claim(self, value):
        try:
            claim = signing.loads(value or "", salt=SHOWN_SALT)
        except signing.BadSignature:
            return None
        if not isinstance(claim, dict) or claim.get("a") != self.accession.pk:
            return None
        return claim

    def restore_kept_claim(self, value, given):
        """Keep a selection only when it still means what it did on the original page."""
        old = self._read_claim(value) or {}
        for name, key in (("collected_on", "c"), ("specimen_type", "t"), ("rejection_reason", "r")):
            selected = given.get(name)
            if not selected:
                continue
            if key == "c":
                matches = old.get(key) == self.offer[key]
                message = gettext(
                    "Enter the date again. The accession collection date you saw before sign-in "
                    "could not be confirmed."
                )
            else:
                current = self.offer[key].get(selected)
                matches = current is not None and old.get(key, {}).get(selected) == current
                message = gettext(
                    "Choose again. The original wording could not be confirmed after sign-in."
                )
            if not matches:
                given[name] = self.initial[name] = ""
                bound = self[name]
                if bound.help_text:
                    message = SENTENCES.format(first=bound.help_text, second=message)
                bound.field.help_text = bound.help_text = message

    def clean(self):
        data = super().clean()
        decision = data.get("decision")
        if decision is not None:
            # The fields of another decision are left out, whatever was typed in them.
            if decision != Decision.DEVIATION:
                for name in DEVIATION_FIELDS:
                    data.pop(name, None)
            if decision != Decision.REJECTED:
                for name in REJECTION_FIELDS:
                    data.pop(name, None)
        claim = self._read_claim(self.data.get("shown"))
        chosen_type = data.get("specimen_type")
        chosen_reason = data.get("rejection_reason")
        if (chosen_type is not None or chosen_reason is not None) and claim is None:
            return self._not_current(data)
        self.type_shown = self.reason_shown = self.collected_shown = None
        if data.get("collected_on") is not None:
            shown = claim.get("c") if claim is not None else None
            try:
                self.collected_shown = datetime.date.fromisoformat(shown)
            except TypeError, ValueError:
                return self._not_current(data)
        if chosen_type is not None:
            self.type_shown = claim["t"].get(str(chosen_type.pk))
            if self.type_shown is None:
                self.add_error("specimen_type", TYPE_NOT_LISTED)
        if chosen_reason is not None:
            self.reason_shown = claim["r"].get(str(chosen_reason.pk))
            if self.reason_shown is None:
                self.add_error("rejection_reason", REASON_NOT_LISTED)
        return data

    def _not_current(self, data):
        """Refuse a form that cannot show it is current, once however many of its marks are gone."""
        self.add_error("shown", SHOWN_STALE)
        return data

    def values(self):
        """What the service takes: the fields given, records by id, and the claims."""
        out = {}
        for name in self.fields_used:
            if name in ("reason", "expected_revision") or name not in self.cleaned_data:
                continue
            value = self.cleaned_data[name]
            out[name] = getattr(value, "pk", value)
        if "decision" in out:
            for name in DECISION_FIELDS:
                out.setdefault(name, {"client_consulted": False, "client_asked": False}.get(name))
            for name in ("deviation", "report_statement", "rejection_note"):
                if out.get(name) is None:
                    out[name] = ""
        if "specimen_type" in out:
            out["type_shown"] = self.type_shown
        if out.get("rejection_reason") is not None:
            out["reason_shown"] = self.reason_shown
        if out.get("collected_on") is not None:
            out["collected_shown"] = self.collected_shown
        return out


ADD_FIELDS = (
    "subject",
    "specimen_type",
    "containers",
    "collected_on",
    "coolant_state",
    "container_problems",
    *DECISION_FIELDS,
)


class AddSpecimenForm(SpecimenForm):
    fields_used = ADD_FIELDS

    def __init__(self, *args, accession, **kwargs):
        super().__init__(*args, accession=accession, **kwargs)
        self.initial.setdefault("collected_on", accession.collected_on)
        self.initial.setdefault("decision", Decision.ACCEPTED)
        self.initial.setdefault("containers", 1)


def _decisions(*, but):
    return [(decision, name) for decision, name in DECISION_NAMES.items() if decision != but]


class DecideForm(SpecimenForm):
    kept_revision = "expected_revision"
    fields_used = (*DECISION_FIELDS, "expected_revision")

    expected_revision = forms.IntegerField(widget=forms.HiddenInput)

    def __init__(self, *args, accession, specimen, **kwargs):
        super().__init__(*args, accession=accession, specimen=specimen, **kwargs)
        self.fields["decision"].choices = _decisions(but=Decision.PENDING)
        self.initial.setdefault("expected_revision", specimen.revision)


class CorrectSpecimenForm(SpecimenForm):
    kept_revision = "expected_revision"
    fields_used = (*ADD_FIELDS, "reason", "expected_revision")

    expected_revision = forms.IntegerField(widget=forms.HiddenInput)
    reason = forms.CharField(
        label=_("Reason for correction"), help_text=_with_note(_(REASON_HELP)), widget=_textarea()
    )

    def __init__(self, *args, accession, specimen, **kwargs):
        super().__init__(*args, accession=accession, specimen=specimen, **kwargs)
        if specimen.subject.is_pool:
            self.fields["decision"].choices = [
                (decision, DECISION_NAMES[decision]) for decision in TESTABLE
            ]
            del self.fields["rejection_reason"], self.fields["rejection_note"]
        elif not specimen.is_pending:
            self.fields["decision"].choices = _decisions(but=Decision.PENDING)
        initial = {
            "subject": specimen.subject_id,
            "specimen_type": specimen.specimen_type_id,
            "containers": specimen.containers,
            "collected_on": specimen.collected_on or accession.collected_on,
            "coolant_state": specimen.coolant_state,
            "container_problems": list(specimen.container_problems),
            "decision": specimen.decision,
            "deviation": specimen.deviation,
            "client_consulted": specimen.client_consulted,
            "client_asked": specimen.client_asked,
            "report_statement": specimen.report_statement,
            "rejection_reason": specimen.rejection_reason_id,
            "rejection_note": specimen.rejection_note,
            "expected_revision": specimen.revision,
        }
        for name, value in initial.items():
            self.initial.setdefault(name, value)


# --- At the bench: every specimen of one accession on one page ----------------------------------

# The most animals offered as buttons on the bench's Add a specimen card; more are a searchable
# select, as on the Receive form.
BENCH_BUTTON_ANIMALS = 6


def _as_buttons(field, multiple=False):
    """Draw a short choice as large buttons (core.widgets.ChoiceButtons), without the empty
    choice a select needs."""
    field.widget = (ChoiceButtonsMultiple if multiple else ChoiceButtons)()
    if isinstance(field, forms.ModelChoiceField):
        field.empty_label = None
        field.queryset = field.queryset  # sets the widget's choices again, without the blank
    else:
        field.choices = [choice for choice in field.choices if choice[0] != ""]


class BenchDecideForm(DecideForm):
    """DecideForm on the bench's receipt page: the decision as buttons. Each card carries its
    specimen's ids (`auto_id`), so several cards share one page; the field names, the claim and
    the decide service are DecideForm's."""

    def __init__(self, *args, specimen, **kwargs):
        kwargs.setdefault("auto_id", f"s{specimen.pk}_%s")
        super().__init__(*args, specimen=specimen, **kwargs)
        _as_buttons(self.fields["decision"])


class BenchAddForm(AddSpecimenForm):
    """AddSpecimenForm on the bench's receipt page: the animal (up to BENCH_BUTTON_ANIMALS), the
    coolant, the container problems and the decision as buttons; the specimen type stays the
    laboratory's own list. `keep` gives the animal and coolant of the specimen saved before it
    (Save and add another): kept only while still one of the choices."""

    def __init__(self, *args, accession, keep=None, **kwargs):
        kwargs.setdefault("auto_id", "add_%s")
        super().__init__(*args, accession=accession, **kwargs)
        subject = self.fields["subject"]
        if 1 < len(subject.queryset) <= BENCH_BUTTON_ANIMALS:
            _as_buttons(subject)
        _as_buttons(self.fields["coolant_state"])
        _as_buttons(self.fields["container_problems"], multiple=True)
        _as_buttons(self.fields["decision"])
        # − and + beside the count (static/js/app.js); typing stays possible.
        self.fields["containers"].widget.attrs.update(
            {
                "data-vr-stepper": True,
                "data-vr-min": 1,
                "data-vr-max": MAX_CONTAINERS,
                "data-vr-label-fewer": _("One fewer container"),
                "data-vr-label-more": _("One more container"),
            }
        )
        if keep and not self.is_bound:
            kept = whole_number(keep.get("subject"))
            if kept is not None and subject.queryset.filter(pk=kept).exists():
                self.initial["subject"] = kept
            if keep.get("coolant_state") in CoolantState.values:
                self.initial["coolant_state"] = keep["coolant_state"]


# --- Rejection reasons --------------------------------------------------------------------------


class RejectionReasonForm(GroupedForm, StyledForm, forms.ModelForm):
    groups = (
        ("Rejection reason", (("label", "col-md-8"), ("code", "col-md-4"))),
        ("Status", (("is_active", "col-12"),)),
        ("Change record", (("reason", "col-12"),)),
    )

    class Meta:
        model = RejectionReason
        fields = ["label", "code"]
        field_classes = {"code": CodeField}

    def _post_clean(self):
        pass  # accessions.specimens checks the record under its lock


class RejectionReasonEditForm(RejectionReasonForm):
    kept_revision = "expected_revision"
    expected_revision = forms.IntegerField(widget=forms.HiddenInput)
    reason = forms.CharField(label="Reason for change", help_text=REASON_HELP, widget=_textarea())

    class Meta(RejectionReasonForm.Meta):
        fields = ["label", "is_active"]
        help_texts = {
            "is_active": "Clear to retire the reason. Specimens rejected with it keep it; it is "
            "no longer offered."
        }


class ReasonFilter(ActiveFilter):
    active = forms.ChoiceField(
        required=False,
        choices=[("", "All statuses"), ("all", "All"), ("yes", "Active"), ("no", "Retired")],
        label="Status",
    )
