"""Signed choices on an accession. Omitted, stale or foreign choices never select a new value."""

from django import forms
from django.core.signing import Signer
from django.utils import timezone

from accessions.forms import DATETIME, ReceivedAtField
from core.forms import Described, GroupedForm, StyledForm, describe_options

from . import display
from .call_selectors import component_of, offered_revisions
from .calls import RECIPIENT_MAX, STALE, can_correct
from .models import TEXT_MAX, CallMethod, ResultCall
from .permissions import can_enter


def posted_fields(request, pk, call_id=None):
    """Count offered checkboxes only for a usable form, before CSRF parses a POST.

    Each checked revision adds one field. The other fields are the CSRF token,
    the _vr_kept marker, recipient, method, time and read-back, plus withdrawal
    and reason on a correction.
    The shared request middleware still enforces its cap and body limits.
    """
    if not can_enter(request.user):
        return None
    previous = None
    if call_id is not None:
        previous = (
            ResultCall.objects.filter(
                pk=call_id, accession_id=pk, line_count__gt=0, replacement__isnull=True
            )
            .only("caller_id")
            .first()
        )
        if previous is None or not can_correct(request.user, previous):
            return None
    count = offered_revisions(pk, previous).count()
    if not count:
        return None
    return count + (8 if previous else 6)


def _choice_label(revision):
    result = revision.result
    order = result.order
    component = component_of(result)
    title = (
        f"{order.specimen.display_code} · {order.test_code} · {component.name} "
        f"({component.code}) · revision {revision.number}"
    )
    if revision.corrected_at is not None:
        title += f" (corrected at {timezone.localtime(revision.corrected_at):%Y-%m-%d %H:%M})"
    note = " · ".join(
        label
        for label in (display.critical_label(revision), display.judgement_note(revision))
        if label
    )
    return Described(title, [{"text": display.value_label(revision), "note": note}])


class CallForm(GroupedForm, StyledForm, forms.Form):
    groups = (
        (
            "Conversation",
            (
                ("recipient", "col-12"),
                ("method", "col-md-6"),
                ("called_at", "col-md-6"),
                ("read_back", "col-12"),
            ),
        ),
        ("Results given", (("revisions", "col-12"),)),
        ("Correction", (("withdraw", "col-12"), ("reason", "col-12"))),
    )
    recipient = forms.CharField(label="Spoke to", max_length=RECIPIENT_MAX)
    method = forms.ChoiceField(
        label="Method", choices=[("", "Choose a method"), *CallMethod.choices]
    )
    called_at = ReceivedAtField(
        label="Call time",
        widget=DATETIME,
        input_formats=["%Y-%m-%dT%H:%M", "%Y-%m-%dT%H:%M:%S"],
        help_text="When you gave the results, in the laboratory time zone.",
    )
    read_back = forms.TypedChoiceField(
        label="Did the recipient read the results back?",
        choices=[("", "Choose yes or no"), ("yes", "Yes"), ("no", "No")],
        coerce=lambda value: value == "yes",
    )
    revisions = forms.MultipleChoiceField(
        label="Select the results you gave",
        widget=forms.CheckboxSelectMultiple,
        error_messages={"invalid_choice": STALE, "required": "Select at least one result."},
    )
    withdraw = forms.BooleanField(
        label="Withdraw this call",
        required=False,
        help_text=(
            "Select only if this whole call was recorded in error. The original stays in "
            "history. The results may appear again in the critical queue."
        ),
    )
    reason = forms.CharField(
        label="Reason for correction",
        max_length=TEXT_MAX,
        help_text="The call log keeps this reason. Leave names and contact details out.",
        widget=forms.Textarea(attrs={"rows": 2}),
    )

    def __init__(self, data, *, reader, accession, revisions, previous):
        super().__init__(data)
        signer = Signer(salt="results.call.revision")
        prefix = f"{reader.pk}:{accession.pk}:{previous.pk if previous else 0}:"
        self.offered = {signer.sign(f"{prefix}{revision.pk}"): revision for revision in revisions}
        field = self.fields["revisions"]
        field.choices = [(key, _choice_label(revision)) for key, revision in self.offered.items()]
        field.widget.attrs.pop("class", None)
        describe_options(field.widget)
        if previous is None:
            del self.fields["withdraw"], self.fields["reason"]
            self.initial["called_at"] = timezone.now()
        else:
            given = set(previous.lines.values_list("revision_id", flat=True))
            self.fields["called_at"].stored = previous.called_at
            self.initial.update(
                recipient=previous.recipient,
                method=previous.method,
                called_at=previous.called_at,
                read_back="yes" if previous.read_back else "no",
                revisions=[key for key, row in self.offered.items() if row.pk in given],
            )
            # A withdrawal deliberately has no result links.
            if data and data.get("withdraw"):
                field.required = False

    def clean_revisions(self):
        return [self.offered[key].pk for key in self.cleaned_data["revisions"]]

    def values(self):
        fields = self.cleaned_data.copy()
        fields["revision_ids"] = fields.pop("revisions")
        return fields
