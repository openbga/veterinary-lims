import datetime
from copy import copy
from urllib.parse import urlencode

from django import forms
from django.contrib.auth import get_user_model
from django.core import signing
from django.db.models import Q
from django.forms.models import ModelChoiceIterator
from django.forms.utils import ErrorDict, ErrorList
from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from django.utils.translation import pgettext_lazy

from animals.forms import AnimalForm, offer_confirmation
from clients.models import Client, ClientContact, ClientSite
from core.forms import (
    REASON_HELP,
    GroupedForm,
    SearchFilter,
    StaffChoiceField,
    StyledForm,
    in_english,
)
from core.lists import ScopedFilters
from core.lookups import RemoteSelect, RemoteSelectMultiple, role_holders

from .add_ons import final_released
from .group_forms import GROUP_FIELDS, add_counts, add_group_choice, clean_group, extract_group
from .models import PERSON_NOTE, Accession, AccessionSettings
from .registry import Registry
from .selectors import animal_option, offered_animals
from .services import PREMISES_NOT_OFFERED, PREMISES_SHOWN_MISSING
from .wording import PRIORITY_NAMES, STATUS_NAMES

DATE = forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")
DATETIME = forms.DateTimeInput(attrs={"type": "datetime-local"}, format="%Y-%m-%dT%H:%M")


# The help of a reason, whose wording the history keeps as written.
REASON_KEPT = f"{REASON_HELP} {PERSON_NOTE}"


class ReceiveStartForm(StyledForm, forms.Form):
    """The first step of receiving: whose submission it is. The next step offers that
    organization's sites, contacts and animals, and the owner organization's animals.

    `any_status`: read the organizations whatever their status, for the second step's post, so
    that one deactivated meanwhile is refused there with everything typed kept."""

    def __init__(self, *args, any_status=False, **kwargs):
        super().__init__(*args, **kwargs)
        if any_status:
            for name in ("submitter", "owner"):
                self.fields[name].queryset = Client.objects.all()

    submitter = forms.ModelChoiceField(
        queryset=Client.objects.filter(is_active=True),
        widget=RemoteSelect("active-clients"),
        label="Submitting organization",
        help_text="The practice, farm, agency or owner that sent the submission. It never "
        "changes once received.",
    )
    owner = forms.ModelChoiceField(
        queryset=Client.objects.filter(is_active=True),
        widget=RemoteSelect("active-clients"),
        required=False,
        label="Owner or producer organization",
        help_text="When the animals belong to another organization the laboratory keeps, for "
        "example a farm its veterinarian submits for. Leave blank when the submitter owns them "
        "or the owner is a person; their name is asked next.",
    )

    def clean(self):
        data = super().clean()
        if data.get("owner") and data.get("owner") == data.get("submitter"):
            data["owner"] = None  # the submitter owns its animals
        return data


class AnimalSelect(RemoteSelectMultiple):
    """The accession's animals, chosen from those of the submitter and the owner organization
    (the accession-animals lookup, given those organizations)."""

    def __init__(self, clients=(), attrs=None):
        super().__init__("accession-animals", attrs)
        self.clients = [client for client in clients if client is not None]

    def build_attrs(self, base_attrs, extra_attrs=None):
        attrs = super().build_attrs(base_attrs, extra_attrs)
        query = urlencode([("client", client.pk) for client in self.clients])
        attrs["data-vr-lookup"] = f"{attrs['data-vr-lookup']}?{query}"
        return attrs


class AnimalChoiceField(forms.ModelMultipleChoiceField):
    def label_from_instance(self, animal):
        return animal_option(animal)


def site_choices(field, client, current=None):
    field.queryset = ClientSite.objects.filter(client=client).filter(
        is_active=True
    ) | ClientSite.objects.filter(pk=getattr(current, "pk", current), client=client)
    field.empty_label = "No site named"


class DrawnOnce(ModelChoiceIterator):
    """A choice field's options from one reading of its queryset (drawn_rows): the rows are read
    the first time the options or the form's claim need them, and both are worked out from those
    very rows, so a change committed while the page is drawn never pairs an option's label with
    a claim of another state of the site."""

    def __iter__(self):
        if self.field.empty_label is not None:
            yield ("", self.field.empty_label)
        for row in drawn_rows(self.field):
            yield self.choice(row)

    def __len__(self):
        return len(drawn_rows(self.field)) + (self.field.empty_label is not None)

    def __bool__(self):
        return self.field.empty_label is not None or bool(drawn_rows(self.field))


def drawn_rows(field):
    """The rows a DrawnOnce field draws, read once per form."""
    if field.drawn is None:
        field.drawn = list(field.queryset)
    return field.drawn


def premises_choices(field, clients, current=None):
    """Sites of kind premises of the submitting and the owner organization offered as the
    collection premises: the active ones, and the one already chosen whatever has changed since
    (accessions.services checks the choice again under lock). Drawn once (DrawnOnce) with the
    claim of what they show."""
    ids = [client.pk for client in clients if client is not None]
    field.iterator, field.drawn = DrawnOnce, None  # before the queryset, which sets the widget's
    field.queryset = (
        ClientSite.objects.filter(client_id__in=ids, kind=ClientSite.Kind.PREMISES, is_active=True)
        | ClientSite.objects.filter(pk=getattr(current, "pk", current), client_id__in=ids)
    ).select_related("client")
    field.empty_label = "No collection premises named"
    several = len(ids) > 1
    field.label_from_instance = lambda site: (
        f"{site.premises_label} — {site.client.name}" if several else site.premises_label
    )
    field.error_messages["invalid_choice"] = PREMISES_NOT_OFFERED


def contact_choices(field, client, current=None):
    field.queryset = ClientContact.objects.filter(client=client, is_active=True) | (
        ClientContact.objects.filter(pk=getattr(current, "pk", current), client=client)
    )
    field.empty_label = "No veterinarian named"
    field.label_from_instance = lambda contact: (
        f"{contact.name} ({contact.role})" if contact.role else contact.name
    )


def _instant(text):
    """An aware instant written in ISO 8601, or None."""
    try:
        moment = datetime.datetime.fromisoformat(str(text or ""))
    except ValueError:
        return None
    return moment if timezone.is_aware(moment) else None


class ReceivedAtField(forms.DateTimeField):
    """The receipt time, typed to the minute in the laboratory's time zone. A time left as the
    form drew it (`stored`: the stored instant of a correction, or the default a new receipt
    showed) gives back that instant: its seconds, and which of two repeated clock hours it is
    when clocks turn back. A typed time that names a repeated hour takes the occurrence nearer to
    now among those that have come; a time that does not exist (the hour skipped when clocks go
    forward) is refused."""

    stored = None

    def to_python(self, value):
        if self.stored is not None and isinstance(value, str):
            shown = timezone.localtime(self.stored).strftime("%Y-%m-%dT%H:%M")
            if value.strip() in (shown, f"{shown}:{timezone.localtime(self.stored):%S}"):
                return self.stored
        try:
            return super().to_python(value)
        except forms.ValidationError:
            moment = self._repeated(value)
            if moment is None:
                raise
            return moment

    def _repeated(self, value):
        """The occurrence nearer to now of a typed time that names a repeated clock hour, or None
        when it does not name one."""
        naive = None
        for format in self.input_formats:
            try:
                naive = datetime.datetime.strptime(str(value).strip(), format)
                break
            except ValueError, TypeError:
                continue
        if naive is None:
            return None
        zone = timezone.get_current_timezone()
        occurrences = [naive.replace(tzinfo=zone, fold=fold) for fold in (0, 1)]
        real = {
            moment.astimezone(datetime.UTC)
            for moment in occurrences
            if moment.astimezone(datetime.UTC).astimezone(zone).replace(tzinfo=None) == naive
        }
        if len(real) != 2:
            return None
        now = timezone.now()
        # A receipt time is not in the future: of the occurrences that have come, the nearer.
        come = [moment for moment in real if moment <= now] or list(real)
        return min(come, key=lambda moment: abs(moment - now))


def receiver_choices(field, current=None):
    """People who may be named as having received it (active staff with a role, as
    accessions.services accepts), and the one already named, whatever has changed since."""
    field.queryset = get_user_model().objects.filter(
        Q(pk__in=role_holders().values("pk")) | Q(pk=getattr(current, "pk", current))
    )


PREMISES_SALT = "accessions.details-form.premises"


class ShownInput(forms.HiddenInput):
    """The signed claim of what the form shows, worked out when it is drawn, whatever was
    posted."""

    def __init__(self, token, attrs=None):
        super().__init__(attrs)
        self.token = token

    def format_value(self, value):
        return self.token()


class AccessionDetailsForm(GroupedForm, StyledForm, forms.ModelForm):
    """The accession's details, for a submitter (and owner organization) already chosen.

    The form carries a signed claim of the collection premises it offered (`premises_claim`): each
    site's name, premises identification number and location identifier as drawn, worked out when
    the page is drawn whatever was posted. On a post it gives the service those of the premises
    chosen (`premises_shown`), which accessions.services compares under lock, since the report
    prints them."""

    premises_claim = forms.CharField(required=False, widget=forms.HiddenInput)
    # Typing given back after a session limit (accounts.kept) comes back without the collection
    # premises: its claim of what the page showed is not kept with the copy, so it is chosen again
    # (the field's help says why).
    never_kept_fields = ("collection_premises",)

    received_by = StaffChoiceField(
        empty_label="Choose who received it",
        label="Received by",
        help_text="The laboratory account that received the submission.",
        widget=RemoteSelect("role-holders"),
    )
    received_at = ReceivedAtField(
        label="Received",
        help_text="When the submission arrived, in the laboratory's time zone.",
        widget=DATETIME,
        input_formats=["%Y-%m-%dT%H:%M", "%Y-%m-%dT%H:%M:%S"],
    )

    groups = (
        (
            "Submitter",
            (
                ("submitter_site", "col-md-6"),
                ("client_reference", "col-md-6"),
                ("veterinarian", "col-md-6"),
                ("veterinarian_licence", "col-md-6"),
            ),
        ),
        (
            "Owner and billing",
            (
                ("owner", "col-md-6"),
                ("owner_name", "col-md-6"),
                ("bill_to", "col-md-6"),
                ("collection_premises", "col-md-6"),
            ),
        ),
        (
            "Receipt",
            (
                ("collected_on", "col-md-4"),
                ("received_at", "col-md-4"),
                ("received_by", "col-md-4"),
                ("route", "col-md-4"),
                ("priority", "col-md-4"),
                ("purpose", "col-md-4"),
            ),
        ),
        ("Clinical history", (("history", "col-12"),)),
        ("Group at collection", GROUP_FIELDS),
        ("Animals", (("animals", "col-12"),)),
        ("Change record", (("reason", "col-12"),)),
    )

    class Meta:
        model = Accession
        fields = [
            "submitter_site",
            "client_reference",
            "veterinarian",
            "veterinarian_licence",
            "owner_name",
            "bill_to",
            "collection_premises",
            "collected_on",
            "received_at",
            "received_by",
            "route",
            "priority",
            "purpose",
            "history",
        ]
        widgets = {
            "collected_on": DATE,
            "history": forms.Textarea(attrs={"rows": 3}),
            "bill_to": RemoteSelect("active-clients"),
        }
        labels = {
            "submitter_site": "Site",
            "veterinarian": "Submitting veterinarian",
            "bill_to": "Bill to",
            "collection_premises": "Collection premises",
            "priority": "Priority",
        }
        help_texts = {
            "submitter_site": "The submitting organization's site it came from, when named.",
            "owner_name": "Enter the owner's name when there is no separate owner organization. "
            "If the submitter owns the animal and the form needs an owner, enter the submitter's "
            "name as printed on the form. This name stays out of the change history.",
            "veterinarian": "A contact of the submitting organization.",
            "bill_to": "The submitting organization unless changed.",
            "collection_premises": "The farm, ranch or premises where the specimens were "
            "collected: a site of kind premises of the submitting or the owner organization, "
            "shown with its premises identification number and location identifier. Not kept "
            "if a session limit signs you out: choose it again, as the site may have changed.",
            "collected_on": "The day the specimens were collected.",
            "priority": "STAT asks for the work before routine work.",
        }

    def __init__(self, *args, submitter, owner=None, **kwargs):
        super().__init__(*args, **kwargs)
        stored = self.instance if self.instance.pk else None
        self.submitter, self.owner = submitter, owner
        site_choices(self.fields["submitter_site"], submitter, stored and stored.submitter_site_id)
        contact_choices(self.fields["veterinarian"], submitter, stored and stored.veterinarian_id)
        # The submitter's and the owner organization's premises: on a correction, the owner
        # stored now (a newly chosen owner's premises are offered once the owner is saved).
        premises_choices(
            self.fields["collection_premises"],
            [submitter, owner if owner is not None else (stored and stored.owner)],
            stored and stored.collection_premises_id,
        )
        bill_to = self.fields["bill_to"]
        bill_to.queryset = Client.objects.filter(is_active=True) | Client.objects.filter(
            pk=stored.bill_to_id if stored else None
        )
        bill_to.empty_label = "Choose who pays"
        self.fields["route"].choices = [
            ("", "Choose how it came"),
            *Accession._meta.get_field("route").choices,
        ]
        receiver_choices(self.fields["received_by"], stored and stored.received_by_id)
        if stored is not None:
            self.fields["received_at"].stored = stored.received_at
        self.fields["premises_claim"].widget = ShownInput(self.premises_token)
        self.premises_shown = None
        if owner is not None:
            self.fields.pop("owner_name")  # the owner organization is named instead
        self.order_fields([name for _legend, layout in self.groups for name, _css in layout])

    # --- The claim of the premises the form shows ---

    def _claim_key(self):
        """What the claim belongs to: this accession, or a receipt of these organizations."""
        if self.instance.pk:
            return ["c", self.instance.pk]
        return ["r", self.submitter.pk, self.owner.pk if self.owner is not None else None]

    reselect_premises = False

    def premises_token(self):
        offered = drawn_rows(self.fields["collection_premises"])  # the rows the options show
        return signing.dumps(
            {
                "k": self._claim_key(),
                "reselect": self.reselect_premises,
                "p": {
                    str(site.pk): [site.name, site.premises_number, site.location_identifier]
                    for site in offered
                },
            },
            salt=PREMISES_SALT,
            compress=True,
        )

    def _posted_claim(self):
        try:
            claim = signing.loads(self.data.get("premises_claim") or "", salt=PREMISES_SALT)
        except signing.BadSignature:
            return None
        if not isinstance(claim, dict) or claim.get("k") != self._claim_key():
            return None
        return claim if isinstance(claim.get("p"), dict) else None

    def clean(self):
        data = super().clean()
        data.pop("premises_claim", None)
        if self["collection_premises"].field.widget.value_omitted_from_data(
            self.data, self.files, self.add_prefix("collection_premises")
        ):
            # Drawn by the previous release (during a deployment), the form did not carry the
            # choice: absent is not empty, so the accession keeps its collection premises.
            data.pop("collection_premises", None)
            return data
        chosen = data.get("collection_premises")
        stored = self.instance.collection_premises_id if self.instance.pk else None
        if chosen is not None and chosen.pk != stored:
            claim = self._posted_claim()
            if claim is None:
                self.add_error("collection_premises", PREMISES_SHOWN_MISSING)
            elif str(chosen.pk) not in claim["p"]:
                self.add_error("collection_premises", PREMISES_NOT_OFFERED)
            else:
                self.premises_shown = claim["p"][str(chosen.pk)]
        return data

    def _with_claim(self, data):
        data.pop("premises_claim", None)
        if self.premises_shown is not None:
            data["premises_shown"] = self.premises_shown
        return data


class ReceiveForm(AccessionDetailsForm):
    """Receive an accession: its details and its animals, chosen from the submitter's and the
    owner organization's, besides any recorded in the new-animal rows."""

    animals = AnimalChoiceField(
        queryset=None,
        required=False,
        label="Animals",
        help_text="Search the submitter's and the owner organization's animals by name, number or "
        "identifier. Record an animal the laboratory does not have yet with Add new animal.",
    )
    confirm_duplicates = forms.BooleanField(
        required=False,
        label="These are different animals: save anyway",
        help_text="Another active animal of the same organization holds an identifier of a new "
        "animal.",
    )

    def __init__(self, *args, duplicates=False, **kwargs):
        super().__init__(*args, **kwargs)
        # The exact instant the page showed as the receipt time: a time posted as shown keeps it
        # (ReceivedAtField), also when it is in an hour clocks repeat.
        self.fields["received_default"] = forms.CharField(
            widget=forms.HiddenInput, required=False, max_length=40
        )
        if self.is_bound:
            shown = _instant(self.data.get("received_default"))
            if shown is not None:
                self.fields["received_at"].stored = shown
        # The organizations of the first step, as hidden facts of this one: taken from the
        # address, never from the post, and refused here when deactivated since (what was typed
        # is kept).
        for name, client, label in (
            ("submitter", self.submitter, "Submitting organization"),
            ("owner", self.owner, "Owner or producer organization"),
        ):
            self.fields[name] = forms.ModelChoiceField(
                queryset=Client.objects.all(),
                widget=forms.HiddenInput,
                disabled=True,
                required=False,
                initial=client.pk if client is not None else None,
                label=label,
            )
        clients = [self.submitter, self.owner]
        add_group_choice(self, clients)
        field = self.fields["animals"]
        field.queryset = offered_animals(clients).select_related("species", "breed")
        field.widget = AnimalSelect(clients)
        field.widget.choices = field.choices
        field.widget.attrs["class"] = "form-select"
        offer_confirmation(self, duplicates)

    def redraw(self):
        """Keep unfinished fields quiet on a row change, but flag a lost group selection."""
        quiet(self)
        if "group" in self.fields:
            try:
                self.fields["group"].clean(self["group"].data)
            except forms.ValidationError as exc:
                self.add_error("group", exc)
        return self

    def grouped(self):
        """The visible sections; the organizations are hidden facts drawn with the hidden
        fields."""
        return [
            (legend, [(field, css) for field, css in fields if not field.is_hidden])
            for legend, fields in super().grouped()
            if any(not field.is_hidden for field, _css in fields)
        ]

    def clean(self):
        data = super().clean()
        clean_group(self, data)
        return data

    def clean_submitter(self):
        client = self.cleaned_data.get("submitter")
        if client is not None and not client.is_active:
            raise forms.ValidationError(
                "This organization is inactive. Reactivate it before receiving its submissions."
            )
        return client

    def clean_owner(self):
        client = self.cleaned_data.get("owner")
        if client is not None and not client.is_active:
            raise forms.ValidationError("Choose an active organization.")
        return client

    def details(self):
        data = dict(self.cleaned_data)
        for name in (
            "animals",
            "confirm_duplicates",
            "confirm_duplicates_offered",
            "submitter",
            "received_default",
        ):
            data.pop(name, None)
        data["owner"] = self.owner
        return self._with_claim(extract_group(self, data))


class CorrectForm(AccessionDetailsForm):
    """Correct an accession's details with a reason. The number, the submitting organization and
    the animals never change; the owner organization may, while every animal stays the
    submitter's or the owner's."""

    owner = forms.ModelChoiceField(
        queryset=Client.objects.filter(is_active=True),
        widget=RemoteSelect("active-clients"),
        required=False,
        label="Owner or producer organization",
        help_text="Leave blank when the submitter owns the animals or the owner is a person.",
    )
    expected_revision = forms.IntegerField(widget=forms.HiddenInput)
    # Typing given back after a session limit is saved against the accession as it stood when it
    # was typed (accounts.kept).
    kept_revision = "expected_revision"
    kept_fetched = ("owner", "bill_to", "received_by")
    reason = forms.CharField(
        label="Reason for correction",
        help_text=REASON_KEPT,
        widget=forms.Textarea(attrs={"rows": 2}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, submitter=kwargs["instance"].submitter, **kwargs)
        stored = self.instance
        self.group_subject = stored.subjects.filter(kind="group").first()
        if self.group_subject:
            add_counts(self, self.group_subject, locked=final_released(stored))
            # Show the same name and numbers as the group receipt even after a site rename.
            saved = self.group_subject.group_snapshot["premises"]
            site = copy(stored.collection_premises)
            site.name = saved["name"]
            site.premises_number = saved["premises_number"]
            site.location_identifier = saved["location_identifier"]
            site.premises_demo = saved["demonstration"]
            field = self.fields["collection_premises"]
            field.drawn = [site]
            field.empty_label = None
            field.disabled = True
            field.help_text = "The group keeps the premises named at receipt."
        owner = self.fields["owner"]
        owner.queryset = Client.objects.filter(is_active=True) | Client.objects.filter(
            pk=stored.owner_id
        )
        owner.empty_label = "No owner organization"
        self.initial.setdefault("owner", stored.owner_id)
        if self.is_bound and (self._posted_claim() or {}).get("reselect"):
            self.ask_for_premises_again()
        self.order_fields([name for _legend, layout in self.groups for name, _css in layout])

    def ask_for_premises_again(self):
        """The recovered typing has no premises claim. Require a fresh choice, including a
        deliberate choice to clear the association, before saving the recovered form."""
        if self.group_subject:
            return
        self.reselect_premises = True
        field = self.fields["collection_premises"]
        self.initial["collection_premises"] = None
        # A placeholder and an explicit opt-out must submit different values.
        field.empty_values = (*field.empty_values, "none")
        clear_label = field.empty_label
        field.empty_label = None
        field.widget.choices = [
            ("", "Choose a collection premises"),
            ("none", clear_label),
            *field.choices,
        ]
        field.help_text = (
            "Your earlier premises choice could not be restored because the site may have "
            "changed. Please choose it again or select No collection premises named."
        )

    def clean(self):
        data = super().clean()  # the premises claim (AccessionDetailsForm.clean)
        clean_group(self, data, correction=True)
        if self.reselect_premises and not self.data.get(self.add_prefix("collection_premises")):
            self.add_error(
                "collection_premises",
                "Choose a collection premises or select No collection premises named.",
            )
        if data.get("owner") and data.get("owner_name"):
            self.add_error(
                "owner_name", "Choose an owner organization or write the owner's name, not both."
            )
        return data

    def changes(self):
        data = dict(self.cleaned_data)
        for name in ("expected_revision", "reason"):
            data.pop(name, None)
        return self._with_claim(extract_group(self, data, correction=True))


class CancelForm(GroupedForm, StyledForm, forms.Form):
    expected_revision = forms.IntegerField(widget=forms.HiddenInput)
    reason = forms.CharField(
        label="Reason for cancelling",
        help_text="Kept on the accession and in its history. The number is never given again. "
        f"{PERSON_NOTE}",
        widget=forms.Textarea(attrs={"rows": 3}),
    )

    groups = (("Cancel accession", (("reason", "col-12"),)),)


class NumberingForm(GroupedForm, StyledForm, forms.ModelForm):
    expected_revision = forms.IntegerField(widget=forms.HiddenInput)
    reason = forms.CharField(
        label="Reason for change", help_text=REASON_KEPT, widget=forms.Textarea(attrs={"rows": 2})
    )

    groups = (
        ("Accession numbers", (("number_prefix", "col-md-6"),)),
        ("Change record", (("reason", "col-12"),)),
    )

    class Meta:
        model = AccessionSettings
        fields = ["number_prefix"]

    def clean_number_prefix(self):
        return (self.cleaned_data.get("number_prefix") or "").strip().upper()

    def _post_clean(self):
        pass  # accessions.services.update_numbering checks the prefix under its lock


class NewAnimalForm(AnimalForm):
    """One animal recorded on the receipt, under the submitter or the owner organization. Its
    owner's name comes from the accession; an estimated age is the age on the collection
    date."""

    guided = False  # the receipt's rows keep the plain age and scheme fields
    worded = False  # and the receipt's page is still in English

    def __init__(self, *args, organizations=(), **kwargs):
        super().__init__(*args, **kwargs)
        in_english(self)
        choices = [(str(client.pk), client.name) for client in organizations]
        self.fields["client"] = forms.TypedChoiceField(
            choices=choices,
            coerce=int,
            label="Organization",
            help_text="Whose patient or stock it is.",
            initial=choices[0][0] if choices else None,
        )
        if len(choices) == 1:
            # The one organization: not asked, and taken from here whatever is posted.
            self.fields["client"].widget = forms.HiddenInput()
            self.fields["client"].disabled = True
        for name in ("owner_name", "estimated_age_given_on", "markings"):
            self.fields.pop(name, None)
        self.fields["estimated_age_value"].help_text = "On the collection date."
        self.fields[
            "birth_date"
        ].help_text = "Give a date of birth, or an estimated age on the collection date."
        self.fields["client"].widget.attrs.setdefault("class", "form-select")
        # The signed token of the duplicate notice the server issued for this animal
        # (animals.services.DuplicateIdentifier.confirmation), sent back with "save anyway".
        self.fields["confirmation"] = forms.CharField(
            widget=forms.HiddenInput, required=False, max_length=4000
        )

    def clean(self):
        data = super().clean()
        data.pop("estimated_age_given_on", None)  # the service gives the collection date
        return data

    def has_changed(self):
        """Whether anything was typed: choosing the row's organization alone leaves it blank."""
        return any(name not in ("client", "confirmation") for name in self.changed_data)

    def row(self):
        """This row as accessions.services.receive_accession takes a new animal."""
        details = self.details()
        for name in ("estimated_age_given_on", "confirmation"):
            details.pop(name, None)
        return {
            **details,
            "client_id": self.cleaned_data["client"],
            "identifiers": self.identifiers(),
            "confirmation": self.cleaned_data.get("confirmation") or "",
        }


class BaseNewAnimals(forms.BaseFormSet):
    def __init__(self, *args, organizations=(), **kwargs):
        self.organizations = organizations
        super().__init__(*args, **kwargs)

    def get_form_kwargs(self, index):
        return {**super().get_form_kwargs(index), "organizations": self.organizations}


NewAnimals = forms.formset_factory(NewAnimalForm, formset=BaseNewAnimals, extra=0)
NEW_ANIMALS_PREFIX = "animal"


def quiet(form):
    """A bound form shown again without its checks (rows added or removed): what was typed, no
    messages yet."""
    form._errors = ErrorDict()
    form.cleaned_data = {}
    return form


def quiet_formset(formset):
    formset._errors = [ErrorDict() for _form in formset.forms]
    formset._non_form_errors = ErrorList()
    for form in formset.forms:
        quiet(form)
    return formset


SCOPED_LIST_FILTERS = ScopedFilters()


class AccessionFilter(SearchFilter):
    """The Accessions list's filters, in the person's language like the page (core.language). A
    filter another app adds marks its own words too."""

    date_ranges = ("received",)

    status = forms.ChoiceField(
        required=False, choices=[("", _("Any status")), *STATUS_NAMES.items()], label=_("Status")
    )
    priority = forms.ChoiceField(
        required=False,
        choices=[("", _("Routine or STAT")), *PRIORITY_NAMES.items()],
        label=_("Priority"),
    )
    client = forms.ModelChoiceField(
        queryset=Client.objects.all(),
        widget=RemoteSelect("clients"),
        required=False,
        empty_label=_("Any organization"),
        label=_("Client organization"),
        help_text=_("The submitter or the owner organization."),
    )
    cancelled = forms.ChoiceField(
        required=False,
        choices=[
            ("", _("Open or cancelled")),
            ("no", _("Not cancelled")),
            ("yes", pgettext_lazy("accession status", "Cancelled")),
        ],
        label=pgettext_lazy("accession status", "Cancelled"),
    )
    specimens = forms.ChoiceField(
        required=False,
        choices=[("", _("With or without specimens")), ("none", _("No specimen recorded"))],
        label=_("Specimens"),
    )
    received_from = forms.DateField(required=False, label=_("Received from"), widget=DATE)
    received_to = forms.DateField(required=False, label=_("Received to"), widget=DATE)

    def __init__(self, *args, actor=None, requested=None, **kwargs):
        # The later apps' installed filters, before the form copies and styles its fields.
        installed = LIST_FILTERS.form_fields(type(self).base_fields)
        self.base_fields = SCOPED_LIST_FILTERS.form_fields(actor, installed, requested)
        super().__init__(*args, **kwargs)


# Filters of the Accessions list that apps below this one add (reports: Reviewed, not yet
# released), by name: (form field, apply), each with its app (accessions.registry: used only
# while that app is installed). The field joins AccessionFilter (so a record's link back to the
# list keeps it, core.lists.return_list_params) and a form leaves it out while its app is off;
# the list runs apply(queryset, value) for a value given (accessions.views._refine).
LIST_FILTERS = Registry()


def register_list_filter(name, field, apply, *, app):
    """Add the filter `name` to the Accessions list for the app named `app` (once; registering
    it again replaces it)."""
    LIST_FILTERS.register(name, (field, apply), app=app)
    AccessionFilter.base_fields[name] = field
