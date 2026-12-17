"""Staff group list and forms."""

from django import forms

from clients.models import Client, ClientSite
from core.forms import REASON_HELP, ActiveFilter, GroupedForm, StyledForm
from core.lookups import RemoteSelect

from .forms import offer_confirmation
from .group_selectors import group_premises, premises_option
from .models import AnimalGroup, GroupKind, Species
from .selectors import offered_species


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


class GroupForm(GroupedForm, StyledForm, forms.ModelForm):
    premises = PremisesChoice(
        queryset=ClientSite.objects.none(),
        label="Client organization and premises",
        empty_label="Choose a premises",
        widget=PremisesSelect(),
        help_text="Search by client, site, code, PIN or LID. The client stays with the group.",
    )
    confirm_duplicates = forms.BooleanField(
        required=False,
        label="This is a different group: save anyway",
        help_text="Another active group of this organization has this name at this premises.",
    )
    groups = (
        (
            "Group",
            (
                ("premises", "col-12"),
                ("name", "col-12"),
                ("kind", "col-md-6"),
                ("species", "col-md-6"),
                ("production_class", "col-12"),
                ("is_active", "col-12"),
            ),
        ),
        ("Change record", (("reason", "col-12"),)),
        ("Confirm", (("confirm_duplicates", "col-12"),)),
    )

    class Meta:
        model = AnimalGroup
        fields = ["premises", "name", "kind", "species", "production_class"]

    def __init__(self, *args, client=None, duplicates=False, **kwargs):
        super().__init__(*args, **kwargs)
        # The "save anyway" box, only once the service has found a same-named group here.
        offer_confirmation(self, duplicates)
        client_id = self.instance.client_id or getattr(client, "pk", None)
        site = self.fields["premises"]
        site.widget.client_id = client_id
        site.queryset = group_premises(client_id, self.instance.premises_id)
        if client_id is not None:
            site.label = "Premises"
            site.help_text = "Choose a premises of this organization."
        self.fields["species"].queryset = offered_species(self.instance.species_id)
        self.fields["species"].empty_label = "Choose a species"

    def details(self):
        data = dict(self.cleaned_data)
        for name in ("confirm_duplicates", "confirm_duplicates_offered"):
            data.pop(name, None)
        data["species_id"] = data.pop("species").pk
        data["premises_id"] = data.pop("premises").pk
        return data


class GroupEditForm(GroupForm):
    expected_revision = forms.IntegerField(widget=forms.HiddenInput)
    reason = forms.CharField(
        label="Reason for change",
        help_text=f"{REASON_HELP} Leave out personal details.",
        widget=forms.Textarea(attrs={"rows": 2}),
    )

    class Meta(GroupForm.Meta):
        fields = [*GroupForm.Meta.fields, "is_active"]
        help_texts = {"is_active": "Clear to stop offering this group. Earlier records stay."}
