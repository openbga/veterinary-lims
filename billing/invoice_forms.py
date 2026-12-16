"""Select an invoice period and enter credits against stable, numbered invoice lines."""

from django import forms
from django.core.exceptions import ValidationError

from accessions.days import laboratory_today
from accounts import kept
from clients.models import Client
from core.forms import SearchFilter, StyledForm
from core.lookups import RemoteSelect

from .forms import ClaimedForm, amount_field, reason_field
from .lookups import payer_label
from .models import InvoiceKind

FUTURE = "Choose an end date no later than the laboratory’s today, {today}."


def _day(label, **options):
    return forms.DateField(
        label=label, widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"), **options
    )


def _complete(form):
    """Never let duplicate fields or foreign line IDs silently change the decision."""
    posted = form.data
    if set(posted) - {"csrfmiddlewaretoken", kept.FIELD} != set(form.fields) or (
        hasattr(posted, "getlist") and any(len(posted.getlist(name)) != 1 for name in form.fields)
    ):
        raise ValidationError(
            "Submit the complete form once. Reopen it to check the current details."
        )


class InvoiceFilter(SearchFilter):
    kind = forms.ChoiceField(
        label="Type", required=False, choices=[("", "All types"), *InvoiceKind.choices]
    )
    date_ranges = ("issued",)
    issued_from = _day("Issued from", required=False)
    issued_to = _day("Issued through", required=False)


class PayerField(forms.ModelChoiceField):
    def label_from_instance(self, obj):
        return payer_label(obj)


class PeriodForm(StyledForm, forms.Form):
    kept_fetched = ("payer",)
    payer = PayerField(
        label="Bill to",
        queryset=Client.objects.all(),
        widget=RemoteSelect("billing-payers"),
        empty_label="Choose an organization",
        help_text="Check the account code or client ID if organizations share a name.",
    )
    ready_from = _day("Ready from")
    ready_to = _day("Ready through")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.today = today = laboratory_today()
        self.initial.setdefault("ready_from", today.replace(day=1))
        self.initial.setdefault("ready_to", today)
        for name in ("ready_from", "ready_to"):
            self.fields[name].widget.attrs["max"] = today.isoformat()

    def clean(self):
        data = super().clean()
        _complete(self)
        start, end = data.get("ready_from"), data.get("ready_to")
        if start and end and end < start:
            self.add_error("ready_to", "End date must be on or after the start date.")
        elif end and end > self.today:
            self.add_error("ready_to", FUTURE.format(today=self.today.isoformat()))
        return data


class IssueForm(ClaimedForm):
    def clean(self):
        data = super().clean()
        _complete(self)
        return data


class CreditForm(ClaimedForm):
    reason = reason_field()

    def __init__(self, *args, preview, **kwargs):
        super().__init__(*args, shown=preview.shown, **kwargs)
        self.fields["reason"].help_text = "Printed on the credit note. Leave out personal details."
        self.items = {line.position: line for line in preview.lines if line.amount > 0}
        # Keep a stable form even if a competing note consumes a line in the meantime.
        # Larger documents still fit the session recovery and request field budgets.
        self.by_number = len(self.items) + 1 > kept.MAX_FIELDS
        if self.by_number:
            self.fields["amounts"] = forms.CharField(
                label="Credit amounts",
                max_length=kept.MAX_VALUE,
                widget=forms.Textarea(attrs={"class": "form-control", "rows": 5}),
                help_text="One line number and positive amount per row, for example 3 = 2.50.",
            )
        else:
            for line in self.items.values():
                field = amount_field(f"Line {line.position} · {line.description}")
                field.help_text = (
                    f"{line.accession_number} · {preview.document.currency} "
                    f"{line.remaining:.2f} left on this line."
                )
                if not line.remaining or not preview.remaining:
                    field.widget.attrs["readonly"] = True
                self.fields[f"line_{line.pk}"] = field
        self.order_fields([key for key in self.fields if key != "reason"])

    def clean_amounts(self):
        amounts = {}
        for index, row in enumerate(self.cleaned_data["amounts"].splitlines(), 1):
            if not row.strip():
                continue
            position, _, value = row.partition("=")
            position = position.strip()
            if not (position.isascii() and position.isdecimal() and len(position) <= 10):
                raise ValidationError(f"Row {index} needs an invoice line number.")
            line = self.items.get(int(position))
            if not line or line.pk in amounts:
                raise ValidationError(f"Row {index} needs a distinct positive invoice line.")
            try:
                amounts[line.pk] = amount_field("Credit", required=True).clean(value.strip())
            except ValidationError as exc:
                raise ValidationError(f"Check the amount on row {index}.") from exc
        return amounts

    def clean(self):
        data = super().clean()
        _complete(self)
        if not self.by_number:
            data["amounts"] = {
                row.pk: value
                for row in self.items.values()
                if (value := data.get(f"line_{row.pk}")) is not None
            }
        if not self.errors and not data.get("amounts"):
            raise ValidationError("Enter a credit amount for at least one line.")
        return data

    def values(self):
        return {key: self.cleaned_data[key] for key in ("shown", "reason", "amounts")}
