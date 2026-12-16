"""Administrative forms. Validation of the catalog, current revision and prior entry is repeated
by the service under lock. An unchanged notification time keeps its exact stored instant."""

from django import forms
from django.utils import timezone

from catalog.models import CODE_HELP, CODE_MAX, ResultKind
from core.forms import GroupedForm, SearchFilter, StyledForm
from results.models import TEXT_MAX

from .models import DETAILS, Action

PERSON_NOTE = "Leave names and contact details out of this field."


class MatchFilter(SearchFilter):
    status = forms.ChoiceField(
        required=False,
        choices=(
            ("", "All matches"),
            ("pending", "Pending"),
            ("overdue", "Overdue"),
            ("recorded", "Recorded"),
            ("earlier", "Earlier review"),
        ),
    )


def _text(label, help_text=""):
    return forms.CharField(
        label=label,
        max_length=TEXT_MAX,
        help_text=help_text,
        widget=forms.Textarea(attrs={"rows": 3}),
    )


class RevisionForm(StyledForm, GroupedForm, forms.Form):
    def clean_expected_revision(self):
        revision = self.cleaned_data["expected_revision"]
        if revision != self.initial["expected_revision"]:
            raise forms.ValidationError("This record changed. Reload the current revision.")
        return revision


class PolicyForm(RevisionForm):
    code = forms.CharField(label="Condition code", max_length=CODE_MAX, help_text=CODE_HELP)
    name = forms.CharField(label="Condition name", max_length=120)
    list_version = forms.CharField(label="List version", max_length=80)
    category = forms.CharField(max_length=80)
    authority = forms.CharField(label="Authority to notify", max_length=160)
    target_minutes = forms.IntegerField(
        label="Target time",
        min_value=1,
        max_value=2**31 - 1,
        widget=forms.NumberInput(attrs={"unit": "min"}),
        help_text="Whole minutes since review, including nights and weekends.",
    )
    source = _text("Source", "Cite the source, jurisdiction and date for this list.")
    values = _text(
        "Matching value", "Enter the exact text, including capitalization and line breaks."
    )
    choices = forms.TypedMultipleChoiceField(
        label="Matching values",
        coerce=int,
        help_text="Select one or more values. A single selected value is enough for a match.",
    )
    reason = _text("Reason for the revision", PERSON_NOTE)
    expected_revision = forms.IntegerField(min_value=0, widget=forms.HiddenInput)
    shown = forms.CharField(widget=forms.HiddenInput)
    groups = (
        (
            "Condition",
            (
                ("code", "col-md-4"),
                ("name", "col-md-8"),
                ("list_version", "col-md-6"),
                ("category", "col-md-6"),
            ),
        ),
        (
            "Local policy",
            (("authority", "col-md-8"), ("target_minutes", "col-md-4"), ("source", "col-12")),
        ),
        ("Exact match", (("values", "col-12"), ("choices", "col-12"), ("reason", "col-12"))),
    )

    def __init__(self, data, *, line, policy):
        super().__init__(data)
        self.kind = line.component.kind
        self.initial.update(shown=line.claim, expected_revision=policy.revision if policy else 0)
        if self.kind == ResultKind.CHOICE:
            del self.fields["values"]
            self.fields["choices"].choices = [(v.pk, f"{v.code} · {v.label}") for v in line.choices]
        else:
            del self.fields["choices"]
            if self.kind == ResultKind.NUMERIC:
                self.fields["values"].label = "Matching values"
                self.fields["values"].help_text = (
                    "One number per line. Include < or > for a qualified value. "
                    "The number and qualifier must both match."
                )
        if policy is None:
            del self.fields["reason"]
            return
        del self.fields["code"]
        for field in ("name", "list_version", "category", "authority", "target_minutes", "source"):
            self.initial[field] = getattr(policy, field)
        if self.kind == ResultKind.CHOICE:
            self.initial["choices"] = [rule.choice_id for rule in policy.rules.all()]
        elif line.component.unit_id == policy.line.unit_id:
            self.initial["values"] = "\n".join(rule.value for rule in policy.rules.all())

    def clean(self):
        cleaned = super().clean()
        if self.kind == ResultKind.CHOICE and "choices" in cleaned:
            cleaned["values"] = cleaned.pop("choices")
        elif "values" in cleaned:
            value = cleaned["values"]
            cleaned["values"] = value.splitlines() if self.kind == ResultKind.NUMERIC else [value]
        return cleaned


class RetireForm(RevisionForm):
    expected_revision = forms.IntegerField(min_value=1, widget=forms.HiddenInput)
    reason = _text("Reason for retirement", PERSON_NOTE)
    groups = (("Retire condition", (("reason", "col-12"),)),)


class NotificationTime(forms.DateTimeField):
    stored = None

    def to_python(self, value):
        if self.stored and value == timezone.localtime(self.stored).strftime("%Y-%m-%dT%H:%M"):
            return self.stored
        return super().to_python(value)


class NotificationForm(StyledForm, GroupedForm, forms.Form):
    expected_entry = forms.IntegerField(min_value=0, widget=forms.HiddenInput)
    authority = forms.CharField(label="Authority notified", max_length=160)
    person = forms.CharField(label="Person reached", max_length=120)
    notified_by = forms.CharField(label="Notified by", max_length=120)
    channel = forms.CharField(max_length=80)
    notified_at = NotificationTime(
        label="Time notified",
        widget=forms.DateTimeInput(attrs={"type": "datetime-local"}, format="%Y-%m-%dT%H:%M"),
        help_text="When the notification was made, in laboratory time.",
    )
    case_class = forms.CharField(label="Case class", max_length=80)
    follow_up = _text("Follow-up", "Describe the next step or state that none is planned.")
    reason = _text("Reason for the change", PERSON_NOTE)
    groups = (
        (
            "Prior notification",
            (
                ("authority", "col-md-6"),
                ("person", "col-md-6"),
                ("notified_by", "col-md-6"),
                ("channel", "col-md-6"),
                ("notified_at", "col-md-6"),
                ("case_class", "col-md-6"),
            ),
        ),
        ("Record", (("follow_up", "col-12"), ("reason", "col-12"))),
    )

    def __init__(self, data, *, match, latest, action):
        super().__init__(data)
        self.initial["expected_entry"] = latest.pk if latest else 0
        if action == Action.WITHDRAW:
            for name in (*DETAILS, "notified_at"):
                del self.fields[name]
        elif action == Action.RECORD:
            del self.fields["reason"]
            self.initial["authority"] = match.condition.authority
        elif latest:
            for name in (*DETAILS, "notified_at"):
                self.initial[name] = getattr(latest, name)
            self.fields["notified_at"].stored = latest.notified_at
