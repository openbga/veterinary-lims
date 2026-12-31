"""Referral and shipment are administrative entries. Receipt requires one inspected file.

The filters and the forms are in the person's language (core.language).
"""

from django import forms
from django.core.exceptions import ValidationError
from django.utils.translation import gettext, pgettext_lazy
from django.utils.translation import gettext_lazy as _

from animals.models import CODE_MAX
from attachments.forms import AttachmentsField, FilesInput
from attachments.limits import max_entry_bytes, max_file_bytes, size_in_words, worded_size
from clients.forms import WordedRefusals
from core.forms import REASON_HELP, ActiveFilter, SearchFilter, StyledForm
from runs.wording import isolated

from .models import Laboratory
from .services import LAB_CHANGED, STALE, order_state


def reason_field(label):
    return forms.CharField(
        label=label,
        max_length=2000,
        help_text=_(REASON_HELP),
        widget=forms.Textarea(attrs={"rows": 2}),
    )


def day_field(label):
    return forms.DateField(
        label=label, widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")
    )


class LaboratoryFilter(ActiveFilter):
    """The Referral laboratories list's, in the person's language like the list."""

    active = forms.ChoiceField(
        required=False,
        label=_("Status"),
        choices=(
            ("", pgettext_lazy("referral laboratory", "All statuses")),
            ("yes", pgettext_lazy("referral laboratory", "Active")),
            ("no", pgettext_lazy("referral laboratory", "Retired")),
        ),
    )


class SendOutFilter(SearchFilter):
    """The Send-outs list's, in the person's language like the list."""

    state = forms.ChoiceField(
        required=False,
        label=_("Show"),
        choices=(
            ("", _("All except cancelled")),
            ("unshipped", _("Referred, not shipped")),
            ("waiting", _("Waiting for a report")),
            ("overdue", _("Referrals without results")),
            ("received", _("Report received")),
            ("cancelled", pgettext_lazy("send-out", "Cancelled")),
        ),
    )
    laboratory = forms.ModelChoiceField(
        required=False,
        label=_("Laboratory"),
        queryset=Laboratory.objects.all(),
        empty_label=_("All laboratories"),
    )


class LaboratoryForm(WordedRefusals, StyledForm, forms.Form):
    """A laboratory's, in the person's language like its page."""

    changed = LAB_CHANGED
    code = forms.CharField(
        label=pgettext_lazy("referral laboratory", "Code"),
        max_length=CODE_MAX,
        help_text=_("Letters, numbers, hyphens or underscores. The code stays fixed."),
    )
    name = forms.CharField(
        label=pgettext_lazy("referral laboratory", "Name"),
        max_length=160,
        help_text=_("Use the name to print on reports for this laboratory."),
    )
    deadline_days = forms.IntegerField(
        label=_("Calendar days after shipment"),
        min_value=0,
        max_value=32767,
        required=False,
        help_text=_("Leave blank for no deadline. Zero means due on the shipping day."),
    )
    is_active = forms.BooleanField(
        label=pgettext_lazy("referral laboratory", "Active"),
        required=False,
        help_text=_("Clear this to retire the laboratory. Earlier referrals keep their deadlines."),
    )
    reason = reason_field(_("Reason for change"))
    expected_revision = forms.IntegerField(widget=forms.HiddenInput)

    def __init__(self, *args, laboratory, **kwargs):
        super().__init__(*args, **kwargs)
        if laboratory:
            self.kept_revision = "expected_revision"
            self.fields.pop("code")
            self.initial.update(
                name=laboratory.name,
                deadline_days=laboratory.deadline_days,
                is_active=laboratory.is_active,
                expected_revision=laboratory.revision,
            )
        else:
            for key in ("is_active", "expected_revision", "reason"):
                self.fields.pop(key)


class OrderForm(WordedRefusals, StyledForm, forms.Form):
    """A referral's, in the person's language like its page."""

    changed = STALE
    current_fields = ("shown", "source_id")
    kept_claim = "shown"
    shown = forms.CharField(widget=forms.HiddenInput)

    def __init__(self, *args, order, previous, **kwargs):
        super().__init__(*args, **kwargs)
        self.initial["shown"] = self.data.get("shown", "") if self.is_bound else order_state(order)
        self.previous = previous

    def restore_kept_claim(self, value, given):
        # Keep the exact order and laboratory revisions the person saw, even if
        # an optional selection has since disappeared from the register.
        selected = given.get("laboratory")
        if selected and (
            "laboratory" not in self.fields or not self.fields["laboratory"].valid_value(selected)
        ):
            value = ""
        self.initial["shown"] = value

    def laboratory_field(self, *, optional=False):
        label = _("Keep the recorded laboratory") if optional else _("Choose a laboratory")
        labs = Laboratory.objects.filter(is_active=True)
        self.fields["laboratory"] = forms.ChoiceField(
            label=_("Referral laboratory"),
            required=not optional,
            choices=[
                ("", label),
                *((f"{lab.pk}.{lab.revision}", isolated(str(lab))) for lab in labs),
            ],
            error_messages={
                "invalid_choice": _("Choose an active laboratory from the current list.")
            },
        )
        self.fields["laboratory"].widget.attrs["class"] = "form-select"

    def values(self):
        data = dict(self.cleaned_data)
        if lab := data.pop("laboratory", ""):
            data["laboratory_id"], data["laboratory_revision"] = map(int, lab.split("."))
        return data


class ReferralForm(OrderForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.laboratory_field()
        if self.previous:
            self.fields["reason"] = reason_field(_("Reason for correction"))
            self.fields["reason"].widget.attrs["class"] = "form-control"


class ShipmentForm(OrderForm):
    shipped_on = day_field(_("Shipping date"))
    tracking_number = forms.CharField(label=_("Tracking number"), max_length=120)
    reason = reason_field(_("Reason for correction"))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.previous and self.previous.shipped_on:
            self.initial.update(
                shipped_on=self.previous.shipped_on, tracking_number=self.previous.tracking_number
            )
        else:
            self.fields.pop("reason")


class ReportInput(FilesInput):
    """Use the shared picker and inspection rules with one source per receipt."""

    def get_context(self, name, value, attrs):
        context = super().get_context(name, value, attrs)
        widget = context["widget"]
        widget["max_files"] = 1
        widget["max_total"] = size_in_words(min(max_entry_bytes(), max_file_bytes()))
        widget["attrs"].update(
            {
                "data-max-files": "1",
                "data-vr-clear-confirmation": "confirmed",
            }
        )
        return context


class ReportField(AttachmentsField):
    """The one returned report, inspected."""

    def clean(self, data, initial=None):
        if len(data.uploads) > 1:
            raise ValidationError(_("Choose exactly one report."))
        return super().clean(data, initial)


class Confirmation(forms.BooleanField):
    """Attest to this one file, never to a file chosen on a later attempt."""

    def bound_data(self, data, initial):
        return False


UPLOAD_VALUES = {
    "name": isolated,
    "names": isolated,
    "types": gettext,
    "limit": worded_size,
    "total": worded_size,
}


class ReceiptForm(ShipmentForm):
    never_kept_fields = ("files", "confirmed")
    received_on = day_field(_("Date report received"))
    outside_accession = forms.CharField(
        label=_("Referral laboratory’s accession number"), max_length=120
    )
    files = ReportField(
        widget=ReportInput,
        required=True,
        label=_("Returned report"),
        help_text=_("Choose one report. Only staff can read it."),
    )
    confirmed = Confirmation(label=_("I checked that this report belongs to this order."))
    field_order = (
        "laboratory",
        "shipped_on",
        "tracking_number",
        "received_on",
        "outside_accession",
        "files",
        "confirmed",
        "reason",
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.previous and self.previous.received_on:
            self.laboratory_field(optional=True)
            self.initial.update(
                outside_accession=self.previous.outside_accession,
                received_on=self.previous.received_on,
            )
            self.order_fields(self.field_order)
        else:
            for key in ("reason", "shipped_on", "tracking_number"):
                self.fields.pop(key, None)

    def clean_confirmed(self):
        name = self.add_prefix("confirmed")
        submitted = (
            self.data.getlist(name) if hasattr(self.data, "getlist") else [self.data.get(name)]
        )
        if submitted != ["on"]:
            raise ValidationError(_("Confirm that the selected file belongs to this order."))
        return True

    def add_error(self, field, error):
        """The values an upload's refusal names (attachments.inspection), in the person's language
        like the sentence around them. A file's name stays as it is."""
        if field == "files":
            if not isinstance(error, ValidationError):
                error = ValidationError(error)  # the service's, which views._save passes as a list
            for refusal in error.error_list:
                refusal.params = {
                    key: UPLOAD_VALUES.get(key, str)(value)
                    for key, value in (refusal.params or {}).items()
                } or None
        super().add_error(field, error)


class WithdrawalForm(OrderForm):
    source_id = forms.IntegerField(widget=forms.HiddenInput)
    reason = reason_field(_("Reason for withdrawal"))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.previous:
            self.initial["source_id"] = self.previous.pk
