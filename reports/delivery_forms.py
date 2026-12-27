"""Django controls for an additional recipient, revocation and a manual dispatch."""

from django import forms
from django.utils.translation import gettext_lazy as _

from clients.models import Client, ClientContact, ClientSite
from clients.permissions import require_client_manager
from core.forms import SearchFilter, StyledForm
from core.lookups import CLIENT_SEARCH, Lookup, RemoteSelect, register

from .delivery_models import DeliveryMethod, party_label


def _choices(model):
    rows = model.objects.filter(is_active=True)
    if model is not Client:
        rows = rows.filter(client__is_active=True).select_related("client")
    return rows


def _lookup(model):
    def options(request):
        require_client_manager(request.user)
        return _choices(model)

    return options


def _active(record):
    return record.is_active and (isinstance(record, Client) or record.client.is_active)


def _label(record):
    label = party_label(record)
    if not isinstance(record, Client):
        label += f" · {party_label(record.client)}"
    return label if _active(record) else f"{label} · Unavailable"


class RecipientChoice(forms.ModelChoiceField):
    def label_from_instance(self, obj):
        return _label(obj)

    def validate(self, value):
        super().validate(value)
        if value is not None and not _active(value):
            raise forms.ValidationError("This record is unavailable. Choose an active record.")


def _field(key, model, search, **kwargs):
    name = f"report-recipient-{key}"
    register(Lookup(name, _lookup(model), search, ("name", "pk"), label=_label))
    # RemoteSelect draws only the selected option. Keep a retired site or contact visible
    # there so a replacement cannot silently change a named recipient into a wider one.
    rows = model.objects.all()
    if model is not Client:
        rows = rows.select_related("client")
    return RecipientChoice(queryset=rows, widget=RemoteSelect(name), **kwargs)


class ChangeForm(StyledForm, forms.Form):
    """Keep the claim the sender saw even if their session or the recipient has changed."""

    kept_claim = "shown"
    shown = forms.CharField(widget=forms.HiddenInput, max_length=64)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.is_bound:
            self.initial["shown"] = self.data.get("shown", "")

    def restore_kept_claim(self, value, given):
        # A disappeared site or contact must never silently broaden a recovered grant.
        for name in getattr(self, "kept_fetched", ()):
            if selected := given.get(name):
                try:
                    self.fields[name].clean(selected)
                except forms.ValidationError:
                    value = ""
                    self.initial[name] = None
        self.initial["shown"] = value


class RecipientForm(ChangeForm):
    kept_fetched = ("organization", "site", "contact")
    organization = _field(
        "organization",
        Client,
        CLIENT_SEARCH,
        label="Organization",
        help_text="Choose an active organization other than the submitter.",
    )
    site = _field(
        "site",
        ClientSite,
        ("name", "code", "client__name", "client__account_number"),
        required=False,
        label="Recipient site",
        empty_label="No site",
        help_text="Choose a site of this organization to include accounts limited to that site. "
        "Without a site, portal readers need access to the whole organization.",
    )
    contact = _field(
        "contact",
        ClientContact,
        ("name", "email", "client__name", "client__account_number"),
        required=False,
        label="Contact",
        empty_label="Organization",
        help_text="A named contact limits portal access to accounts linked to this contact. "
        "The contact must serve the selected site.",
    )
    method = forms.ChoiceField(
        choices=[("", "Choose a method"), *DeliveryMethod.choices], label="Delivery method"
    )
    destination = forms.CharField(
        required=False,
        max_length=500,
        label="Mailing address or fax number",
        widget=forms.Textarea(attrs={"rows": 3}),
        help_text="Required for Mail and Fax. Enter the full destination. Leave blank for Portal.",
    )
    note = forms.CharField(
        required=False,
        max_length=500,
        label="Note",
        widget=forms.Textarea(attrs={"rows": 2}),
        help_text="Optional, for example who asked for this recipient. Kept in the history. "
        "Leave out contact details.",
    )
    reason = forms.CharField(
        label="Reason for replacement",
        max_length=500,
        widget=forms.Textarea(attrs={"rows": 2}),
        help_text="Kept in the history. Leave out contact details.",
    )

    def __init__(self, *args, replacing=None, **kwargs):
        super().__init__(*args, **kwargs)
        if replacing is None:
            del self.fields["reason"]
        else:
            self.initial.update(
                organization=replacing.organization_id,
                contact=replacing.contact_id,
                site=replacing.site_id,
                method=replacing.method,
                destination=replacing.destination,
            )

    def clean(self):
        data = super().clean()
        for name in ("site", "contact"):
            if self.initial.get(name) and self.add_prefix(name) not in self.data:
                self.add_error(name, "Choose a record or explicitly clear this selection.")
        return data

    def arguments(self):
        data = self.cleaned_data
        return {
            "organization_id": data["organization"].pk,
            "contact_id": data["contact"].pk if data["contact"] else None,
            "site_id": data["site"].pk if data["site"] else None,
            "method": data["method"],
            "destination": data["destination"],
            "shown": data["shown"],
            "reason": data.get("reason", ""),
            "note": data.get("note", ""),
        }


class RevocationForm(ChangeForm):
    reason = forms.CharField(
        label="Reason for revocation",
        max_length=500,
        widget=forms.Textarea(attrs={"rows": 3}),
        help_text="Kept in the history. Leave out contact details.",
    )


class Confirmation(forms.BooleanField):
    def bound_data(self, data, initial):
        # An unsuccessful attempt or restored session needs a fresh confirmation.
        return False


class DispatchForm(ChangeForm):
    never_kept_fields = ("confirmed",)
    sent_at = forms.DateTimeField(
        required=False,
        label="Sent at",
        widget=forms.DateTimeInput(attrs={"type": "datetime-local"}, format="%Y-%m-%dT%H:%M"),
        help_text="Use laboratory time. Leave blank to record the current time.",
    )
    confirmed = Confirmation(
        label="I sent this report to the destination shown.",
        error_messages={"required": "Confirm only after you have sent this copy."},
    )

    def clean_confirmed(self):
        name = self.add_prefix("confirmed")
        values = self.data.getlist(name) if hasattr(self.data, "getlist") else [self.data.get(name)]
        if values != ["on"]:
            raise forms.ValidationError("Confirm only after you have sent this copy.")
        return True


class DeliveryFilter(SearchFilter):
    """The Report deliveries list's, in the person's language like the list."""

    show = forms.ChoiceField(
        required=False,
        label=_("Show"),
        choices=(("", _("All deliveries")), ("pending", _("Mail and fax not recorded"))),
    )
