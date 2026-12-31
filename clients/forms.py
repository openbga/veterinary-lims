"""Forms of client organizations, their sites, contacts and portal access.

The filters of the list and of a timeline, and these forms, are in the person's language
(core.language).
"""

from django import forms
from django.core.exceptions import NON_FIELD_ERRORS, ValidationError
from django.core.validators import MaxLengthValidator
from django.db import models
from django.db.models.fields import BLANK_CHOICE_DASH
from django.utils.html import format_html
from django.utils.translation import gettext, gettext_noop, pgettext, pgettext_lazy
from django.utils.translation import gettext_lazy as _

from core.forms import REASON_HELP, ActiveFilter, GroupedForm, StaffChoiceField, StyledForm
from core.lists import ScopedFilters
from core.lookups import RemoteSelect, role_holders
from core.templatetags.interface_language import in_order
from core.vocabulary import US_STATES
from core.widgets import ListOrOtherField, TelInput

from .models import Client, ClientContact, ClientSite, Responsibility
from .premises import clean_location_identifier, clean_premises_number
from .services import (
    ACCESS_CHANGED,
    CHANGED,
    CONTACT_CHANGED,
    NUMBERS_NEED_PREMISES,
    SITE_CHANGED,
)
from .wording import (
    ACTIVE,
    CONTACT_ACTIVE,
    INACTIVE,
    NUMBER_NAMES,
    RESPONSIBILITY_NAMES,
    ROLE_NAMES,
    SITE_ACTIVE,
    SITE_KINDS,
    TIMELINE_KINDS,
    TYPE_NAMES,
)

PREMISES_FIELDS = ("premises_number", "location_identifier")


class WordedRefusals:
    """A form in the person's language. The models and services keep their refusals in English,
    which other pages show; here each is in the person's words."""

    worded = True  # False for a form of a page that is still in English (accessions.forms)
    changed = None  # what a form that changes a record says when the record changed meanwhile
    # The hidden fields that show the form is current.
    current_fields = ("expected_revision", "shown_last_day")

    def add_error(self, field, error):
        """Every refusal passes here: the form's own, the model's and what clients.services
        answers. Django's own are lazy already, some with a plural that needs its number first."""
        if field in self.current_fields:
            # Without a readable revision (or last day shown) the form cannot show that it is
            # current. The field is hidden, so the refusal is the one a person can act on.
            if self.has_error(NON_FIELD_ERRORS, "changed"):
                return  # said once, however many are gone
            field, error = None, ValidationError(self.changed, code="changed")
        if not isinstance(error, ValidationError):
            error = ValidationError(error)
        by_field = getattr(error, "error_dict", None) or {field: error.error_list}
        for refusal in (refusal for refusals in by_field.values() for refusal in refusals):
            if self.worded and isinstance(refusal.message, str):
                refusal.message = gettext(refusal.message)
        super().add_error(field, error)


class ParentField(forms.ModelChoiceField):
    def __init__(self, **kwargs):
        super().__init__(
            queryset=Client.objects.all(),
            required=False,
            empty_label=_("No parent organization"),
            widget=RemoteSelect("clients"),
            label=_("Parent organization"),
            help_text=_(
                "The practice group, owner, cooperative or agency this organization belongs to, "
                "if any."
            ),
            **kwargs,
        )


class ClientForm(WordedRefusals, GroupedForm, StyledForm, forms.ModelForm):
    """An organization's, in the person's language like its page. The model keeps its English
    names, which other pages show."""

    parent = ParentField()
    account_owner = StaffChoiceField(
        queryset=role_holders().order_by("first_name", "last_name", "username"),
        widget=RemoteSelect("role-holders"),
        required=False,
        empty_label=_("No account owner"),
        label=_("Account owner"),
        help_text=_("The laboratory staff member who looks after the relationship."),
    )

    groups = (
        (
            _("Organization"),
            (
                ("name", "col-md-8"),
                ("account_number", "col-md-4"),
                ("organization_type", "col-md-6"),
                ("parent", "col-md-6"),
                ("account_owner", "col-md-6"),
            ),
        ),
        (_("Reaching the organization"), (("email", "col-md-7"), ("phone", "col-md-5"))),
        (
            _("Mailing address"),
            (
                ("address_line1", "col-md-7"),
                ("address_line2", "col-md-5"),
                ("city", "col-md-5"),
                ("state", "col-md-4"),
                ("postal_code", "col-md-3"),
            ),
        ),
        (pgettext_lazy("organization", "Notes"), (("notes", "col-12"),)),
        (_("Status"), (("is_active", "col-12"),)),
        (_("Change record"), (("reason", "col-12"),)),
    )

    class Meta:
        model = Client
        fields = [
            "name",
            "account_number",
            "organization_type",
            "parent",
            "account_owner",
            "email",
            "phone",
            "address_line1",
            "address_line2",
            "city",
            "state",
            "postal_code",
            "notes",
        ]
        labels = {
            "name": _("Organization name"),
            "account_number": _("Account code"),
            "organization_type": _("Organization type"),
            "email": _("General email"),
            "phone": _("Main phone"),
            "address_line1": _("Street address"),
            "address_line2": _("Suite, building or PO box"),
            "city": pgettext_lazy("address", "City"),
            "state": pgettext_lazy("address", "State"),
            "postal_code": _("ZIP code"),
            "notes": _("Internal notes"),
        }
        help_texts = {
            "account_number": _("The laboratory's short code for this client. Unique when given."),
            "email": _("The organization's shared address, if any."),
            "notes": _("Internal notes. Not shown to the client."),
        }
        widgets = {"notes": forms.Textarea(attrs={"rows": 3}), "phone": TelInput()}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["organization_type"].choices = [*BLANK_CHOICE_DASH, *TYPE_NAMES.items()]


class ClientEditForm(ClientForm):
    changed = CHANGED
    expected_revision = forms.IntegerField(widget=forms.HiddenInput)
    reason = forms.CharField(
        label=_("Reason for change"),
        help_text=_(REASON_HELP),
        widget=forms.Textarea(attrs={"rows": 2}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk:  # the service refuses deeper loops; this keeps itself off the list
            self.fields["parent"].queryset = Client.objects.exclude(pk=self.instance.pk)
        owner_id = self.instance.account_owner_id
        if owner_id is not None:
            # The current owner stays shown and chosen after leaving, so saving other details
            # keeps them; a new owner must still be active staff (the lookup offers no other,
            # and the service checks one that is set or changed).
            field = self.fields["account_owner"]
            field.queryset = field.queryset.model.objects.filter(
                models.Q(pk__in=role_holders().values("pk")) | models.Q(pk=owner_id)
            ).order_by("first_name", "last_name", "username")
            name = field.label_from_instance
            field.label_from_instance = lambda user: (
                name(user)
                if user.is_active
                else pgettext("account owner", "{name}, inactive").format(name=name(user))
            )

    class Meta(ClientForm.Meta):
        fields = [*ClientForm.Meta.fields, "is_active"]
        labels = {**ClientForm.Meta.labels, "is_active": ACTIVE}
        help_texts = {
            **ClientForm.Meta.help_texts,
            "is_active": _(
                "Clear to stop working with this organization. Its records and history stay "
                "readable, and its portal accounts keep their own Active setting."
            ),
        }


class SiteChoices(forms.ModelMultipleChoiceField):
    """Sites of one organization as checkboxes: its active sites plus any already chosen, an
    inactive one marked in the person's language."""

    def __init__(self, **kwargs):
        kwargs.setdefault("queryset", ClientSite.objects.none())
        kwargs.setdefault("required", False)
        kwargs.setdefault(
            "widget", forms.CheckboxSelectMultiple(attrs={"class": "form-check-input"})
        )
        super().__init__(**kwargs)

    def limit_to(self, client, chosen=()):
        self.queryset = ClientSite.objects.filter(
            models.Q(client=client) & (models.Q(is_active=True) | models.Q(pk__in=chosen))
        ).order_by("name", "pk")

    def label_from_instance(self, site):
        label = f"{site.name} ({site.code})" if site.code else site.name
        if site.is_active:
            return in_order(label)
        # One element, as a phone lays out a checkbox's label part by part.
        return format_html(
            "<span>{}</span>",
            format_html(pgettext("client site", "{name}, inactive"), name=in_order(label)),
        )


class ContactForm(WordedRefusals, StyledForm, forms.ModelForm):
    """A contact's, in the person's language like the organization's page."""

    role = ListOrOtherField(
        ROLE_NAMES,
        max_length=80,
        required=False,
        translated=True,
        label=_("Role"),
        help_text=_("What the laboratory contacts this person about."),
    )
    responsibilities = forms.MultipleChoiceField(
        choices=[(code, RESPONSIBILITY_NAMES[code]) for code in Responsibility.values],
        required=False,
        widget=forms.CheckboxSelectMultiple(attrs={"class": "form-check-input"}),
        label=_("Responsibilities"),
        help_text=_(
            "Choosing Billing lets linked portal accounts with whole-organization access "
            "download all invoices and credit notes while the contact and organization are active. "
            "Responsibilities do not record authority to receive results. A Results and reports "
            "contact with an email address is emailed a portal link when a report is released."
        ),
    )
    sites = SiteChoices(
        label=_("Sites served"),
        help_text=_("Leave all clear when the contact serves the whole organization."),
    )

    class Meta:
        model = ClientContact
        fields = ["name", "role", "email", "phone", "responsibilities"]
        labels = {"name": _("Name"), "email": _("Email"), "phone": _("Phone")}
        widgets = {"phone": TelInput()}

    def __init__(self, *args, client, **kwargs):
        super().__init__(*args, **kwargs)
        chosen = list(self.instance.sites.values_list("pk", flat=True)) if self.instance.pk else []
        self.fields["sites"].limit_to(client, chosen)
        if self.instance.pk and not self.is_bound:
            self.initial["sites"] = chosen
        # A choice posted from a form drawn while a site was still offered stays, so that it is
        # refused as no longer valid rather than dropped (which would mean the whole organization).
        if not self.fields["sites"].queryset.exists() and not self._posted("sites"):
            del self.fields["sites"]

    def _posted(self, name):
        if not self.is_bound:
            return False
        key = self.add_prefix(name)
        values = self.data.getlist(key) if hasattr(self.data, "getlist") else self.data.get(key)
        return bool(values)


class ContactEditForm(ContactForm):
    changed = CONTACT_CHANGED
    expected_revision = forms.IntegerField(widget=forms.HiddenInput)
    reason = forms.CharField(
        label=_("Reason for change"),
        help_text=_(REASON_HELP),
        widget=forms.Textarea(attrs={"rows": 2}),
    )

    class Meta(ContactForm.Meta):
        fields = [*ContactForm.Meta.fields, "is_active"]
        labels = {**ContactForm.Meta.labels, "is_active": CONTACT_ACTIVE}


class SiteForm(WordedRefusals, GroupedForm, StyledForm, forms.ModelForm):
    """A site's, in the person's language like the organization's page."""

    groups = (
        (
            _("Site"),
            (("name", "col-md-6"), ("code", "col-md-3"), ("kind", "col-md-3")),
        ),
        (
            _("Address and phone"),
            (
                ("address_line1", "col-md-7"),
                ("address_line2", "col-md-5"),
                ("city", "col-md-5"),
                ("state", "col-md-4"),
                ("postal_code", "col-md-3"),
                ("phone", "col-md-5"),
            ),
        ),
        (
            _("Premises numbers"),
            (("premises_number", "col-md-6"), ("location_identifier", "col-md-6")),
        ),
        (pgettext_lazy("client site", "Instructions"), (("instructions", "col-12"),)),
        (_("Status"), (("is_active", "col-12"),)),
        (_("Change record"), (("reason", "col-12"),)),
    )

    class Meta:
        model = ClientSite
        fields = [
            "name",
            "code",
            "kind",
            "address_line1",
            "address_line2",
            "city",
            "state",
            "postal_code",
            "phone",
            "premises_number",
            "location_identifier",
            "instructions",
        ]
        labels = {
            "name": _("Site name"),
            "code": _("Site code"),
            "kind": _("Kind"),
            "address_line1": _("Street address"),
            "address_line2": _("Suite, building or PO box"),
            "city": pgettext_lazy("address", "City"),
            "state": pgettext_lazy("address", "State"),
            "postal_code": _("ZIP code"),
            "phone": _("Phone"),
            **NUMBER_NAMES,
            "instructions": _("Internal instructions"),
        }
        widgets = {
            "phone": TelInput(),
            "instructions": forms.Textarea(attrs={"rows": 3}),
            "code": forms.TextInput(attrs={"autocomplete": "off", "spellcheck": "false"}),
            "premises_number": forms.TextInput(
                attrs={
                    "autocomplete": "off",
                    "spellcheck": "false",
                    "autocapitalize": "characters",
                }
            ),
            "location_identifier": forms.TextInput(
                attrs={
                    "autocomplete": "off",
                    "spellcheck": "false",
                    "autocapitalize": "characters",
                }
            ),
        }
        help_texts = {
            "code": _(
                "The laboratory's short code for this site. Unique within the organization when "
                "given."
            ),
            "instructions": _(
                "For laboratory staff: access, opening hours, where to leave kits. Not shown to "
                "the client."
            ),
            "premises_number": _(
                "For a site of kind Farm, ranch or premises: seven letters and digits, the last a "
                "check character, as the animal health authority assigned it. Checked for its "
                "form and check character, not looked up."
            ),
            "location_identifier": _(
                "For a site of kind Farm, ranch or premises: six or eight letters and digits "
                "starting with the State or Tribal code, where the State issues its own location "
                "numbers."
            ),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["kind"].choices = list(SITE_KINDS.items())
        # Send the whole paste to the domain classifier, including its surrounding whitespace.
        for name in PREMISES_FIELDS:
            field = self.fields[name]
            field.strip = False
            field.max_length = None
            field.validators = [
                validator
                for validator in field.validators
                if not isinstance(validator, MaxLengthValidator)
            ]
            field.widget.attrs.pop("maxlength", None)

    def clean_premises_number(self):
        return _classified(self.cleaned_data.get("premises_number"), clean_premises_number)

    def clean_location_identifier(self):
        return _classified(self.cleaned_data.get("location_identifier"), clean_location_identifier)

    def clean(self):
        data = super().clean()
        for name in PREMISES_FIELDS:
            # A form drawn by the previous release (during a deployment) does not carry the
            # numbers: absent is not empty, so the service keeps the stored ones.
            if self[name].field.widget.value_omitted_from_data(
                self.data, self.files, self.add_prefix(name)
            ):
                data.pop(name, None)
        if data.get("kind") and data["kind"] != ClientSite.Kind.PREMISES:
            for name in PREMISES_FIELDS:
                if data.get(name):
                    self.add_error(name, NUMBERS_NEED_PREMISES)
        return data


def _classified(value, clean):
    """A premises number as clients.premises stores it, or the form's error."""
    try:
        return clean(value)
    except ValidationError as exc:
        raise forms.ValidationError(exc.messages) from exc


class SiteEditForm(SiteForm):
    changed = SITE_CHANGED
    expected_revision = forms.IntegerField(widget=forms.HiddenInput)
    # Typing given back after a session limit is saved against the site as it stood when it was
    # typed (accounts.kept).
    kept_revision = "expected_revision"
    reason = forms.CharField(
        label=_("Reason for change"),
        help_text=_(REASON_HELP),
        widget=forms.Textarea(attrs={"rows": 2}),
    )

    class Meta(SiteForm.Meta):
        fields = [*SiteForm.Meta.fields, "is_active"]
        labels = {**SiteForm.Meta.labels, "is_active": SITE_ACTIVE}
        help_texts = {
            **SiteForm.Meta.help_texts,
            "is_active": _(
                "Clear when the organization no longer works from this site. Its records and "
                "history are kept; it is no longer offered for portal access."
            ),
        }


SCOPED_LIST_FILTERS = ScopedFilters()


class ClientFilter(ActiveFilter):
    """The Client organizations list's filters, in the person's language (core.language): so are
    those an app adds (billing.dashboard_filters). A state is a name and stays as it is."""

    def __init__(self, *args, actor=None, requested=None, **kwargs):
        self.base_fields = SCOPED_LIST_FILTERS.form_fields(actor, type(self).base_fields, requested)
        super().__init__(*args, **kwargs)

    active = forms.ChoiceField(
        required=False,
        choices=[
            ("", pgettext_lazy("organization status", "All statuses")),
            ("all", pgettext_lazy("organization status", "All")),
            ("yes", ACTIVE),
            ("no", INACTIVE),
        ],
        label=_("Status"),
    )
    organization_type = forms.ChoiceField(
        required=False,
        choices=[("", pgettext_lazy("organization type", "Any type")), *TYPE_NAMES.items()],
        label=_("Organization type"),
    )
    state = forms.ChoiceField(
        required=False,
        choices=[("", pgettext_lazy("address", "Any state")), *US_STATES],
        label=pgettext_lazy("address", "State"),
    )
    contacts = forms.ChoiceField(
        required=False,
        choices=[("", _("Any contacts")), ("none", _("No active contact"))],
        label=_("Contacts"),
    )


NO_SITE = gettext_noop("Choose at least one site, or the whole organization.")
SCOPE_CHOICES = (
    ("organization", _("The whole organization")),
    ("sites", _("Listed sites only")),
)


class PortalAccessForm(WordedRefusals, StyledForm, forms.Form):
    """Linked contact, scope and last day of one portal account
    (clients.services.set_portal_access, which refuses a new last day in the past), in the
    person's language like the organization's page."""

    changed = ACCESS_CHANGED
    contact = forms.ModelChoiceField(
        queryset=ClientContact.objects.none(),
        required=False,
        empty_label=_("No linked contact"),
        label=_("Linked contact"),
        help_text=_(
            "The contact this account belongs to. This link is required to read a shared "
            "report addressed to that contact. Linking an active Billing contact lets this account "
            "download all invoices and credit notes if it has whole-organization access and the "
            "organization is active."
        ),
    )
    scope = forms.ChoiceField(
        choices=SCOPE_CHOICES,
        widget=forms.RadioSelect(attrs={"class": "form-check-input"}),
        label=_("What this account sees"),
        help_text=_("Besides these, an account always sees what it sent itself."),
    )
    sites = SiteChoices(
        label=_("Listed sites"),
        help_text=_("With Listed sites only: the sites whose records this account sees."),
    )
    last_day = forms.DateField(
        required=False,
        label=_("Last day of this access (optional)"),
        widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
        help_text=_(
            "After this day ends, in the laboratory's time zone, the account sees only "
            "what it sent itself until its access is set again. Leave empty for no end."
        ),
    )
    # The last day as the page showed it (clients.services.set_portal_access: a day sent back
    # unchanged keeps the end as stored).
    shown_last_day = forms.DateField(widget=forms.HiddenInput, required=False)
    expected_revision = forms.IntegerField(widget=forms.HiddenInput, required=False)

    def __init__(self, *args, account, access=None, **kwargs):
        super().__init__(*args, **kwargs)
        contacts = ClientContact.objects.filter(client_id=account.client_id)
        current = access.contact_id if access and access.client_id == account.client_id else None
        self.fields["contact"].queryset = contacts.filter(
            models.Q(is_active=True) | models.Q(pk=current)
        ).order_by("name", "pk")
        self.fields["contact"].label_from_instance = lambda contact: contact.name
        chosen = (
            list(access.sites.filter(client_id=account.client_id).values_list("pk", flat=True))
            if access
            else []
        )
        self.fields["sites"].limit_to(account.client, chosen)
        if not self.is_bound:
            self.initial.setdefault("sites", chosen)
        if access is not None:
            self.fields["expected_revision"].required = True  # editing a grant: never blind
            self.fields["reason"] = forms.CharField(
                label=_("Reason for change"),
                help_text=_(REASON_HELP),
                widget=forms.Textarea(attrs={"rows": 2, "class": "form-control"}),
            )

    def clean(self):
        data = super().clean()
        data["whole_organization"] = data.get("scope") == "organization"
        if data["whole_organization"]:
            data["sites"] = []
        elif "scope" in data and not data.get("sites"):
            self.add_error("sites", NO_SITE)
        return data


class TimelineFilter(StyledForm, forms.Form):
    """Filters of the per-client timeline (clients.timeline), in the person's language."""

    kind = forms.ChoiceField(
        choices=[("", pgettext_lazy("kind of change", "All kinds")), *TIMELINE_KINDS.items()],
        required=False,
        label=_("Kind"),
    )
    site = forms.ModelChoiceField(
        queryset=ClientSite.objects.none(),
        required=False,
        empty_label=pgettext_lazy("client site", "All sites"),
        label=_("Site"),
    )

    def __init__(self, *args, client, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["site"].queryset = client.sites.order_by("-is_active", "name", "pk")
