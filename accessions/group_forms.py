"""Receipt's signed group choice and the counts also used on a correction."""

from urllib.parse import urlencode

from django import forms
from django.utils.crypto import constant_time_compare

from animals.group_selectors import offered_groups
from animals.models import AnimalGroup
from core.ids import whole_number
from core.lookups import RemoteSelect

from .group_subjects import (
    COUNT_LABELS,
    GROUP_CHANGED,
    GROUP_NOT_OFFERED,
    GROUP_PREMISES,
    GROUP_REQUIRED,
    MAX_DIGITS,
    counts_of,
    group_counts,
    group_option,
    group_token,
)
from .services import GROUP_COUNTS_RELEASED

GROUP_FIELDS = (
    ("group", "col-12"),
    ("group_total", "col-md-4"),
    ("group_affected", "col-md-4"),
    ("group_dead", "col-md-4"),
)


def _selected(token):
    return whole_number(str(token).partition(":")[0])


class GroupSelect(RemoteSelect):
    def __init__(self, clients):
        super().__init__("accession-groups", attrs={"class": "form-select"})
        self.query = urlencode([("client", pk) for pk in clients])

    def build_attrs(self, base_attrs, extra_attrs=None):
        attrs = super().build_attrs(base_attrs, extra_attrs)
        attrs["data-vr-lookup"] += f"?{self.query}"
        return attrs

    def optgroups(self, name, value, attrs=None):
        # Never show a changed or out-of-scope record. Keep an invalid selection until the
        # operator replaces or clears it, even on a post which only adds an animal row.
        field = self.choices.field
        options = []
        for token in value or ():
            if token in field.empty_values:
                continue
            try:
                group = field.clean(token)
            except forms.ValidationError:
                token, label = "unavailable", "Group unavailable. Choose again or clear this field."
            else:
                label = field.label_from_instance(group)
            options.append(self.create_option(name, token, label, True, 1))
        options.insert(0, self.create_option(name, "", field.empty_label, not options, 0))
        return [(None, options, 0)]


class GroupChoice(forms.ModelChoiceField):
    def prepare_value(self, value):
        if isinstance(value, AnimalGroup):
            return group_token(value)
        return super().prepare_value(value)

    def label_from_instance(self, obj):
        return group_option(obj)

    def to_python(self, value):
        if value in self.empty_values:
            return None
        pk = _selected(value)
        if pk is None:
            raise forms.ValidationError(GROUP_NOT_OFFERED)
        group = super().to_python(pk)
        if not constant_time_compare(str(value), group_token(group)):
            raise forms.ValidationError(GROUP_CHANGED)
        return group


def add_group_choice(form, clients):
    ids = [client.pk for client in clients if client is not None]
    groups = offered_groups(ids)
    if (
        not any(form.add_prefix(name) in form.data for name, _ in GROUP_FIELDS)
        and not groups.exists()
    ):
        return
    form.fields["group"] = GroupChoice(
        queryset=groups,
        required=False,
        label="Group",
        error_messages={"invalid_choice": GROUP_NOT_OFFERED},
        empty_label="No group selected",
        help_text="Search by group number, name or premises. Choose its collection premises above. "
        "Leave any unknown count blank. Enter 0 for a known count of none.",
        widget=GroupSelect(ids),
    )
    add_counts(form)


class WholeCount(forms.DecimalField):
    def to_python(self, value):
        if isinstance(value, str) and value.strip():
            if not value.strip().isascii() or not value.strip().isdigit():
                raise forms.ValidationError("Give a whole number in digits.")
        return super().to_python(value)


def add_counts(form, subject=None, *, locked=False):
    if subject:
        form.initial.update(counts_of(subject))
    for field, label in COUNT_LABELS.items():
        form.fields[field] = WholeCount(
            label=label,
            required=False,
            disabled=locked,
            help_text=GROUP_COUNTS_RELEASED if locked and field == "group_total" else "",
            decimal_places=0,
            max_digits=MAX_DIGITS,
            min_value=1 if field == "group_total" else 0,
            widget=forms.TextInput(attrs={"class": "form-control", "inputmode": "numeric"}),
        )


def clean_group(form, data, *, correction=False):
    if correction and form.add_prefix("group") in form.data:
        raise forms.ValidationError("A correction cannot change the group recorded at receipt.")
    if "group_total" not in form.fields:
        if correction and any(form.add_prefix(key) in form.data for key in COUNT_LABELS):
            raise forms.ValidationError("This accession has no group to correct.")
        return
    if hasattr(form.data, "getlist") and any(
        len(form.data.getlist(form.add_prefix(key))) > 1 for key, _ in GROUP_FIELDS
    ):
        raise forms.ValidationError("Choose one group and give each count only once.")
    given = [name for name in COUNT_LABELS if form.add_prefix(name) in form.data]
    if correction and given and len(given) != len(COUNT_LABELS):
        raise forms.ValidationError("Check all three counts before saving.")
    if correction and not given:
        return
    group = data.get("group")
    values = {name: data.get(name) for name in COUNT_LABELS}
    if correction and form.fields["group_total"].disabled:
        # A page open at first release can still send all three counts. Disabled Django
        # fields display the saved values, so validate any submission against them explicitly.
        try:
            submitted = {name: form.fields[name].clean(form[name].data) for name in given}
        except forms.ValidationError:
            raise forms.ValidationError(GROUP_COUNTS_RELEASED) from None
        if submitted != values:
            raise forms.ValidationError(GROUP_COUNTS_RELEASED)
        return
    if not correction and group is None:
        if "group" in data and any(value is not None for value in values.values()):
            form.add_error("group", GROUP_REQUIRED)
        return
    if group and group.premises != data.get("collection_premises"):
        form.add_error("collection_premises", GROUP_PREMISES)
    try:
        group_counts(values)
    except forms.ValidationError as exc:
        form.add_error(None, exc)


def extract_group(form, data, *, correction=False):
    counts = {name: data.pop(name, None) for name in COUNT_LABELS}
    if correction:
        if "group_total" in form.fields and form.add_prefix("group_total") in form.data:
            data["group_counts"] = counts
    elif data.get("group"):
        data["group_shown"] = form.data[form.add_prefix("group")]
        data["group_counts"] = counts
    return data
