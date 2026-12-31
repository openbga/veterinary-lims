"""Staff group list and forms. The forms that add or change a group are in the person's language
(core.language), like the organization's page they open from; the list's filters are in English."""

from django import forms
from django.db.models.fields import BLANK_CHOICE_DASH
from django.utils.translation import gettext_lazy as _
from django.utils.translation import pgettext_lazy

from clients.forms import WordedRefusals
from clients.models import Client, ClientSite
from core.forms import ActiveFilter, GroupedForm, StyledForm
from core.lookups import RemoteSelect

from .forms import offer_confirmation
from .group_selectors import group_premises, premises_option
from .groups import GROUP_CHANGED
from .models import AnimalGroup, GroupKind, Species
from .selectors import offered_species
from .wording import GROUP_ACTIVE, GROUP_KIND_NAMES


class GroupFilter(ActiveFilter):
    kind = forms.ChoiceField(required=False, choices=[("", "Any kind"), *GroupKind.choices])
    species = forms.ModelChoiceField(
        queryset=Species.objects.all(), required=False, empty_label="Any species"
    )
    client = forms.ModelChoiceField(
        queryset=Client.objects.all(),
        widget=RemoteSelect("clients"),
        required=False,
        empty_label="Any organization",
        label="Client organization",
    )


class PremisesSelect(RemoteSelect):
    def __init__(self):
        super().__init__("group-premises")

    def build_attrs(self, base_attrs, extra_attrs=None):
        attrs = super().build_attrs(base_attrs, extra_attrs)
        if self.client_id is not None:
            attrs["data-vr-lookup"] += f"?client={self.client_id}"
        return attrs


class PremisesChoice(forms.ModelChoiceField):
    def label_from_instance(self, site):
        return premises_option(site)


class GroupForm(WordedRefusals, GroupedForm, StyledForm, forms.ModelForm):
    """A group's, in the person's language. The model keeps its English names, which the
    Groups list and the audit trail show."""

    premises = PremisesChoice(
        queryset=ClientSite.objects.none(),
        label=_("Client organization and premises"),
        empty_label=_("Choose a premises"),
        widget=PremisesSelect(),
        help_text=_("Search by client, site, code, PIN or LID. The client stays with the group."),
    )
    confirm_duplicates = forms.BooleanField(
        required=False,
        label=_("This is a different group: save anyway"),
        help_text=_("Another active group of this organization has this name at this premises."),
    )
    groups = (
        (
            pgettext_lazy("animal group", "Group"),
            (
                ("premises", "col-12"),
                ("name", "col-12"),
                ("kind", "col-md-6"),
                ("species", "col-md-6"),
                ("production_class", "col-12"),
                ("is_active", "col-12"),
            ),
        ),
        (_("Change record"), (("reason", "col-12"),)),
        (pgettext_lazy("form section", "Confirm"), (("confirm_duplicates", "col-12"),)),
    )

    class Meta:
        model = AnimalGroup
        fields = ["premises", "name", "kind", "species", "production_class"]
        labels = {
            "name": _("Group name"),
            "kind": _("Group kind"),
            "species": pgettext_lazy("one animal", "Species"),
            "production_class": _("Production class"),
        }
        help_texts = {
            "name": _(
                "Use the client's name or identifier for this group. Leave out personal details."
            ),
            "production_class": _("As the client describes it, if known."),
        }

    def __init__(self, *args, client=None, duplicates=False, **kwargs):
        super().__init__(*args, **kwargs)
        # The "save anyway" box, only once the service has found a same-named group here.
        offer_confirmation(self, duplicates)
        client_id = self.instance.client_id or getattr(client, "pk", None)
        site = self.fields["premises"]
        site.widget.client_id = client_id
        site.queryset = group_premises(client_id, self.instance.premises_id)
        if client_id is not None:
            site.label = _("Premises")
            site.help_text = _("Choose a premises of this organization.")
        self.fields["kind"].choices = [*BLANK_CHOICE_DASH, *GROUP_KIND_NAMES.items()]
        self.fields["species"].queryset = offered_species(self.instance.species_id)
        self.fields["species"].empty_label = _("Choose a species")

    def details(self):
        data = dict(self.cleaned_data)
        for name in ("confirm_duplicates", "confirm_duplicates_offered"):
            data.pop(name, None)
        data["species_id"] = data.pop("species").pk
        data["premises_id"] = data.pop("premises").pk
        return data


class GroupEditForm(GroupForm):
    changed = GROUP_CHANGED
    expected_revision = forms.IntegerField(widget=forms.HiddenInput)
    reason = forms.CharField(
        label=_("Reason for change"),
        help_text=_("Kept with the change in the record's history. Leave out personal details."),
        widget=forms.Textarea(attrs={"rows": 2}),
    )

    class Meta(GroupForm.Meta):
        fields = [*GroupForm.Meta.fields, "is_active"]
        labels = {**GroupForm.Meta.labels, "is_active": GROUP_ACTIVE}
        help_texts = {
            **GroupForm.Meta.help_texts,
            "is_active": _("Clear to stop offering this group. Earlier records stay."),
        }
