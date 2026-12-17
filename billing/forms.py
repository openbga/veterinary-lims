"""Billing forms use exact amounts and an original-state claim, including recovered input."""

from decimal import Decimal

from django import forms
from django.core.exceptions import ValidationError

from accessions.days import laboratory_today
from accounts.roles import has_role
from catalog.models import Panel, Test
from core.forms import GroupedForm, SearchFilter, StyledForm

from .models import MANUAL, MAX_AMOUNT, Item
from .permissions import BILLING_ROLES
from .pricing import STALE, later_list, publication


def amount_field(label, *, required=False):
    return forms.DecimalField(
        label=label,
        required=required,
        max_digits=12,
        decimal_places=2,
        min_value=Decimal(0),
        max_value=MAX_AMOUNT,
        widget=forms.TextInput(attrs={"inputmode": "decimal", "class": "form-control"}),
    )


def reason_field():
    return forms.CharField(
        label="Reason",
        max_length=2000,
        widget=forms.Textarea(attrs={"rows": 2}),
        help_text="Kept in billing history. Leave out personal details.",
    )


class ClaimedForm(StyledForm, forms.Form):
    kept_claim = "shown"
    shown = forms.CharField(widget=forms.HiddenInput)

    def __init__(self, *args, shown, **kwargs):
        super().__init__(*args, **kwargs)
        self.initial["shown"] = self.data.get("shown", "") if self.is_bound else shown

    def restore_kept_claim(self, value, given):
        self.initial["shown"] = value


class PublishForm(GroupedForm, ClaimedForm):
    effective_on = forms.DateField(
        label="Effective date",
        initial=laboratory_today,
        widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
        help_text="Use the laboratory’s local date. Earlier orders keep their prices.",
    )
    currency = forms.RegexField(
        regex=r"^[A-Z]{3}$",
        max_length=3,
        label="Currency",
        help_text="Three capital letters. The first publication fixes the currency.",
    )
    accession = amount_field("Accession fee")
    stat = amount_field("STAT surcharge")
    fees = forms.CharField(
        required=False,
        label="Named fees",
        widget=forms.Textarea(attrs={"rows": 3}),
        help_text="Enter one fee per line as name = amount. Add these fees manually.",
    )
    reason = reason_field()

    def __init__(self, *args, actor, **kwargs):
        self.catalog, self.latest, shown = publication(actor)
        self.later = later_list(laboratory_today())
        super().__init__(*args, shown=shown, **kwargs)
        self.groups = [
            ("Publication", [("effective_on", "col-md-6"), ("currency", "col-md-6")]),
            ("Automatic fees", [("accession", "col-md-6"), ("stat", "col-md-6")]),
        ]
        self.items = {}
        for kind in (Item.TEST, Item.PANEL):
            layout = []
            self.items[kind] = {}
            for item in self.catalog[kind]:
                name = f"{kind}_{item.pk}"
                self.fields[name] = amount_field(f"{item.code} · {item.name}")
                self.items[kind][name] = item.pk
                layout.append((name, "col-md-6"))
            self.groups.append((f"{kind.label}s", layout))
        self.groups.append(("Other fees", [("fees", "col-12")]))
        if self.latest:
            self.initial["currency"] = self.latest.currency
            self.fields["currency"].widget.attrs["readonly"] = True
            self.fields["currency"].help_text = "Set by the first price list."
            names = []
            for price in self.latest.prices.order_by("pk"):
                if price.kind == Item.FEE:
                    names.append(f"{price.description} = {price.amount:.2f}")
                elif price.kind in self.items:
                    self.initial[f"{price.kind}_{price.test_id or price.panel_id}"] = price.amount
                else:
                    self.initial[price.kind] = price.amount
            self.initial["fees"] = "\n".join(names)
            self.groups.append(("Revision", [("reason", "col-12")]))
        else:
            del self.fields["reason"]

    def clean_fees(self):
        fees = {}
        for number, entry in enumerate(self.cleaned_data["fees"].splitlines(), 1):
            if not entry.strip():
                continue
            name, _, value = entry.partition("=")
            name = name.strip()
            if not name or name in fees:
                raise ValidationError(f"Line {number} needs a distinct fee name.")
            try:
                fees[name] = amount_field("Fee", required=True).clean(value.strip())
            except ValidationError as exc:
                raise ValidationError(f"Check the amount on line {number}.") from exc
        return fees

    def clean(self):
        data = super().clean()
        # An omitted field cannot silently remove a previously published price. A
        # deliberate removal submits exactly one empty value for that field.
        if any(
            key not in self.data
            or (hasattr(self.data, "getlist") and len(self.data.getlist(key)) != 1)
            for key in self.fields
        ):
            raise ValidationError(f"Submit the complete form once. {STALE}")
        return data

    def values(self):
        data = self.cleaned_data
        return {
            "shown": data["shown"],
            "effective_on": data["effective_on"],
            "currency": data["currency"],
            "accession_fee": data["accession"],
            "stat": data["stat"],
            "fees": data["fees"],
            "reason": data.get("reason", ""),
            **{
                f"{kind}s": {pk: data[key] for key, pk in items.items() if data[key] is not None}
                for kind, items in self.items.items()
            },
        }


def posted_fields(request):
    """The publisher's current form plus the CSRF and session-recovery tokens."""
    if not has_role(request.user, *BILLING_ROLES):
        return None
    return (
        len(PublishForm.base_fields)
        + 2
        + Test.objects.filter(is_active=True).count()
        + Panel.objects.filter(is_active=True).count()
    )


class AddForm(ClaimedForm):
    kind = forms.ChoiceField(
        label="Type", choices=[(item, item.label) for item in MANUAL], initial=Item.MANUAL
    )
    fee_id = forms.TypedChoiceField(
        label="Named fee",
        required=False,
        coerce=int,
        empty_value=None,
        help_text="For a named fee, leave Description and Amount blank.",
    )
    description = forms.CharField(
        label="Description",
        required=False,
        max_length=200,
        help_text="Required for manual charges and credits.",
    )
    amount = amount_field("Amount")
    reason = reason_field()

    def __init__(self, *args, price_list, **kwargs):
        super().__init__(*args, **kwargs)
        fees = (
            list(price_list.prices.filter(kind=Item.FEE).order_by("description"))
            if price_list
            else []
        )
        self.fields[
            "amount"
        ].help_text = (
            "Enter a credit as a positive amount. To credit an invoiced line, open its invoice."
        )
        if fees:
            self.fields["fee_id"].choices = [
                ("", "Select a fee"),
                *((row.pk, f"{row.description} · {row.amount:.2f}") for row in fees),
            ]
        else:
            self.fields["kind"].choices = [
                (kind, kind.label) for kind in MANUAL if kind != Item.FEE
            ]
            del self.fields["fee_id"]


class ResolveForm(ClaimedForm):
    amount = amount_field("Amount", required=True)
    reason = reason_field()


class ChargeFilter(SearchFilter):
    billing_contact = forms.ChoiceField(
        label="Billing contact",
        required=False,
        choices=[("", "Any billing contact"), ("missing", "Ready without a billing contact")],
    )

    state = forms.ChoiceField(
        label="Status",
        required=False,
        choices=[
            ("", "All statuses"),
            ("missing", "Missing price"),
            ("waiting", "Waiting for final"),
            ("ready", "Ready to invoice"),
            ("issued", "Invoiced"),
            ("reversed", "Reversed"),
        ],
    )
    kind = forms.ChoiceField(
        label="Type", required=False, choices=[("", "All types"), *Item.choices]
    )
