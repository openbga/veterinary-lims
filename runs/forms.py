"""The filters of the lists, the forms that set up a run and change what is on it, and those of a
control material, all in the person's language (core.language): names, codes, values and units stay
as recorded."""

from django import forms
from django.utils.html import format_html
from django.utils.translation import gettext, pgettext_lazy
from django.utils.translation import gettext_lazy as _

from accessions.days import laboratory_today
from catalog.models import Test
from core.forms import REASON_HELP, SearchFilter, StyledForm

from . import wording
from .models import (
    CONTROL_MAX,
    INSTRUMENT_MAX,
    REASON_MAX,
    ControlMaterial,
    Decision,
    Layout,
    plain,
)

# The run list's decision filter. "awaiting": runs not decided yet holding a result or a control
# value whose operator is not the reader (the Technologist dashboard's Runs waiting for
# acceptance); "undecided" every run not decided yet.
AWAITING = "awaiting"
UNDECIDED = "undecided"


class RunFilter(SearchFilter):
    """The Runs list's, in the person's language like the list (core.language). Accepted and
    Rejected are worded as in runs/_decision.html: in English, Decision's labels."""

    test = forms.ModelChoiceField(
        required=False,
        label=_("Test"),
        queryset=Test.objects.order_by("name", "pk"),
        empty_label=_("All tests"),
    )
    decision = forms.ChoiceField(
        required=False,
        label=_("Decision"),
        choices=[
            ("", _("All decisions")),
            (AWAITING, _("Waiting for your acceptance")),
            (UNDECIDED, pgettext_lazy("run decision", "Not decided")),
            (Decision.ACCEPTED, pgettext_lazy("run decision", "Accepted")),
            (Decision.REJECTED, pgettext_lazy("run decision", "Rejected")),
        ],
    )


class MaterialFilter(SearchFilter):
    """The Control materials list's, in the person's language like the list (core.language)."""

    test = forms.ModelChoiceField(
        required=False,
        label=_("Test"),
        queryset=Test.objects.order_by("name", "pk"),
        empty_label=_("All tests"),
    )
    active = forms.ChoiceField(
        required=False,
        choices=[
            ("", pgettext_lazy("control material", "All statuses")),
            ("all", pgettext_lazy("control material", "All")),
            ("yes", pgettext_lazy("control material", "Active")),
            ("no", pgettext_lazy("control material", "Inactive")),
        ],
        label=_("Status"),
    )


class OperatorField(forms.ModelChoiceField):
    def label_from_instance(self, user):
        return user.get_full_name() or user.get_username()


class RunForm(StyledForm, forms.Form):
    test = forms.ModelChoiceField(
        label=_("Test"),
        queryset=Test.objects.filter(is_active=True).order_by("name", "pk"),
        empty_label=_("Choose a test"),
        help_text=_("A run holds the orders of one test."),
    )
    set_up_on = forms.DateField(
        label=_("Set-up day"),
        widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
    )
    instrument = forms.CharField(
        label=_("Instrument"),
        max_length=INSTRUMENT_MAX,
        help_text=_("The instrument or bench as staff name it, such as its asset tag."),
    )
    operator = OperatorField(
        label=pgettext_lazy("laboratory run", "Operator"),
        queryset=None,
        empty_label=_("Choose the operator"),
    )
    layout = forms.ChoiceField(
        label=pgettext_lazy("laboratory run", "Layout"),
        choices=wording.layout_choices,
        initial=Layout.LIST,
        help_text=_("Plate wells are filled down each column: A1, B1, C1 and on."),
    )
    gather = forms.BooleanField(
        label=_("Gather the open orders of this test"),
        required=False,
        initial=True,
        help_text=_(
            "STAT first, then the oldest received, up to the layout's places. Orders already on a "
            "run or sent out are left out."
        ),
    )

    def __init__(self, *args, actor, **kwargs):
        from .services import eligible_operators

        super().__init__(*args, **kwargs)
        self.fields["operator"].queryset = eligible_operators()
        self.initial.setdefault("set_up_on", laboratory_today())
        if eligible_operators().filter(pk=actor.pk).exists():
            self.initial.setdefault("operator", actor.pk)

    def values(self):
        data = self.cleaned_data
        return {
            "test_id": data["test"].pk,
            "set_up_on": data["set_up_on"],
            "instrument": data["instrument"],
            "operator_id": data["operator"].pk,
            "layout": data["layout"],
            "gather": data["gather"],
        }


class RunChangeForm(StyledForm, forms.Form):
    """A change to a run drawn at one revision."""

    expected_revision = forms.IntegerField(widget=forms.HiddenInput)
    kept_revision = "expected_revision"

    def __init__(self, *args, run, **kwargs):
        super().__init__(*args, **kwargs)
        self.run = run
        self.initial["expected_revision"] = run.revision


class AddOrdersForm(RunChangeForm):
    orders = forms.TypedMultipleChoiceField(
        label=_("Orders"),
        coerce=int,
        widget=forms.CheckboxSelectMultiple(attrs={"class": "form-check-input"}),
        help_text=_("STAT first, then the oldest received. Each takes the next free place."),
        error_messages={"invalid_choice": _("An order you chose is no longer available.")},
    )

    def __init__(self, *args, run, orders, **kwargs):
        super().__init__(*args, run=run, **kwargs)
        self.fields["orders"].choices = [(order.pk, wording.order_name(order)) for order in orders]

    def values(self):
        return {
            "expected_revision": self.cleaned_data["expected_revision"],
            "order_ids": self.cleaned_data["orders"],
        }


class MaterialChoice(forms.ModelChoiceField):
    def label_from_instance(self, material):
        return material.name


class ControlForm(RunChangeForm):
    material = MaterialChoice(
        label=_("Control material"),
        required=False,
        queryset=ControlMaterial.objects.none(),
        empty_label=_("None: a named control without values"),
        help_text=_("Its values are recorded on the run and judged against the material's ranges."),
    )
    label = forms.CharField(
        label=pgettext_lazy("laboratory run", "Control"),
        required=False,
        max_length=CONTROL_MAX,
        help_text=_(
            "As staff name it on the bench, such as Positive control or Blank. Leave blank to use "
            "the material's name."
        ),
    )
    place = forms.CharField(
        label=pgettext_lazy("laboratory run", "Position"),
        required=False,
        max_length=4,
        help_text=_("Leave blank for the first free place."),
    )

    def __init__(self, *args, run, **kwargs):
        super().__init__(*args, run=run, **kwargs)
        self.fields["material"].queryset = ControlMaterial.objects.filter(
            test_id=run.test_id, is_active=True
        ).order_by("name", "pk")
        if run.is_plate:
            self.fields["place"].label = pgettext_lazy("plate", "Well")
            self.fields["place"].help_text = _("Such as H12. Leave blank for the first free well.")

    def clean(self):
        data = super().clean()
        if not data.get("material") and not (data.get("label") or "").strip():
            self.add_error("label", _("Name the control or choose a control material."))
        return data

    def values(self):
        data = dict(self.cleaned_data)
        material = data.pop("material")
        return {**data, "material_id": material.pk if material else None}


class RemoveForm(RunChangeForm):
    reason = forms.CharField(
        label=_("Reason"),
        max_length=REASON_MAX,
        help_text=_(REASON_HELP),
        widget=forms.Textarea(attrs={"rows": 2}),
    )

    def values(self):
        return dict(self.cleaned_data)


class ControlValuesForm(RunChangeForm):
    """A field per numeric line of each control naming a material: `value_<position>_<line>`. A
    field starts with the value recorded, unless the material's range for the line changed since
    (`stale`): that one starts empty, and typing the value again judges it against the range now.
    Each cell words the material's range now (`range`), the reading's outcome and the range it was
    judged against (`judged`)."""

    reason = forms.CharField(
        label=_("Reason"),
        required=False,
        max_length=REASON_MAX,
        help_text=_(
            "Needed only when a recorded value is changed, or recorded again after its range "
            "changed. Kept with the change in the record's history."
        ),
        widget=forms.Textarea(attrs={"rows": 2}),
    )

    def __init__(self, *args, run, controls, lines, ranges, readings, **kwargs):
        super().__init__(*args, run=run, **kwargs)
        self.rows = []
        spoken = gettext("{line} on {control}")
        for control in controls:
            cells = []
            for line in lines:
                name = f"value_{control.pk}_{line.pk}"
                reading = readings.get((control.pk, line.pk))
                if reading is None and not line.is_active:
                    continue  # a line retired since takes a correction, not a first value
                limit = ranges.get(control.material_id, {}).get(line.pk)
                self.fields[name] = forms.CharField(
                    required=False,
                    max_length=40,
                    label=pgettext_lazy("control value", "Value"),
                    widget=forms.TextInput(
                        attrs={
                            "inputmode": "decimal",
                            "autocomplete": "off",
                            "aria-label": spoken.format(
                                line=wording.isolated(line.name),
                                control=wording.isolated(control.control),
                            ),
                        }
                    ),
                )
                stale = reading is not None and not reading.judged_against(limit)
                if reading is not None and not stale:
                    self.initial.setdefault(name, reading.value_text)
                cells.append(
                    {
                        "field": self[name],
                        "line": line,
                        "range": wording.range_name(limit.low, limit.high, None) if limit else "",
                        "reading": reading,
                        "outcome": wording.OUTCOME_NAMES[reading.outcome] if reading else "",
                        "judged": (
                            wording.range_name(reading.low, reading.high, None) if stale else ""
                        ),
                        "stale": stale,
                    }
                )
            self.rows.append({"control": control, "cells": cells})
        # The reason box after the values.
        self.order_fields([name for name in self.fields if name != "reason"] + ["reason"])

    def values(self):
        data = self.cleaned_data
        given = {}
        for name, text in data.items():
            if name.startswith("value_"):
                _, position, line = name.split("_")
                given[int(position), int(line)] = text
        return {
            "expected_revision": data["expected_revision"],
            "values": given,
            "reason": data["reason"],
        }


class DecisionForm(RunChangeForm):
    decision = forms.ChoiceField(
        label=_("Decision"),
        choices=[
            (Decision.ACCEPTED, _("Accept the run: its results go on to review")),
            (Decision.REJECTED, _("Reject the run: its orders come off it to be run again")),
        ],
        widget=forms.RadioSelect,
    )
    reason = forms.CharField(
        label=_("Reason"),
        required=False,
        max_length=REASON_MAX,
        help_text=_("Needed to reject the run. Kept with the change in the record's history."),
        widget=forms.Textarea(attrs={"rows": 3}),
    )

    def values(self):
        return dict(self.cleaned_data)


class MaterialForm(StyledForm, forms.Form):
    """A control material: its name, whether it is active and a lowest and highest value for each
    numeric line of its test (`low_<line>`, `high_<line>`). Changing one needs a reason. In the
    person's language: names and units stay as recorded."""

    expected_revision = forms.IntegerField(widget=forms.HiddenInput, required=False)
    kept_revision = "expected_revision"
    name = forms.CharField(
        label=pgettext_lazy("control material", "Name"),
        max_length=CONTROL_MAX,
        help_text=_("As staff name it on the bench, such as Chemistry control level 1."),
    )
    is_active = forms.BooleanField(
        label=pgettext_lazy("control material", "Active"),
        required=False,
        initial=True,
        help_text=_("Only active materials can be added to a run."),
    )
    reason = forms.CharField(
        label=_("Reason"),
        max_length=REASON_MAX,
        help_text=_(REASON_HELP),
        widget=forms.Textarea(attrs={"rows": 2}),
    )

    def __init__(self, *args, test, lines, material=None, ranges=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.test, self.material, self.lines = test, material, []
        ranges = ranges or {}
        ends = (("low", gettext("Lowest {line}")), ("high", gettext("Highest {line}")))
        for line in lines:
            unit = f" ({line.unit.symbol})" if line.unit_id else ""
            named = format_html("<bdi>{}{}</bdi>", line.name, unit)
            limit = ranges.get(line.pk)
            for end, label in ends:
                name = f"{end}_{line.pk}"
                self.fields[name] = forms.CharField(
                    required=False,
                    max_length=40,
                    label=format_html(label, line=named),
                    widget=forms.TextInput(attrs={"inputmode": "decimal", "autocomplete": "off"}),
                )
                value = getattr(limit, end) if limit else None
                if value is not None:
                    self.initial.setdefault(name, plain(value))
            self.lines.append((line, self[f"low_{line.pk}"], self[f"high_{line.pk}"]))
        if material is None:
            del self.fields["reason"]
            del self.fields["is_active"]
        else:
            self.initial.setdefault("expected_revision", material.revision)
            self.initial.setdefault("name", material.name)
            self.initial.setdefault("is_active", material.is_active)
        self.order_fields(
            ["expected_revision", "name", "is_active"]
            + [name for name in self.fields if name.startswith(("low_", "high_"))]
            + ["reason"]
        )

    def values(self):
        data = self.cleaned_data
        ranges = {
            line.pk: (data[f"low_{line.pk}"], data[f"high_{line.pk}"]) for line, *_ in self.lines
        }
        if self.material is None:
            return {"test_id": self.test.pk, "name": data["name"], "ranges": ranges}
        return {
            "material_id": self.material.pk,
            "expected_revision": data["expected_revision"],
            "name": data["name"],
            "is_active": data["is_active"],
            "ranges": ranges,
            "reason": data["reason"],
        }


class MaterialTestForm(StyledForm, forms.Form):
    """The step before a new material's form, in the person's language like it."""

    test = forms.ModelChoiceField(
        label=_("Test"),
        queryset=Test.objects.filter(is_active=True).order_by("name", "pk"),
        empty_label=_("Choose a test"),
        help_text=_("The material's ranges are for this test's numeric lines."),
    )
