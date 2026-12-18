"""The run list's filter and the forms that set up a run and change what is on it."""

from django import forms

from accessions.days import laboratory_today
from catalog.models import Test
from core.forms import REASON_HELP, SearchFilter, StyledForm

from .models import CONTROL_MAX, INSTRUMENT_MAX, REASON_MAX, Layout


class RunFilter(SearchFilter):
    test = forms.ModelChoiceField(
        required=False,
        queryset=Test.objects.order_by("name", "pk"),
        empty_label="All tests",
    )


class OperatorField(forms.ModelChoiceField):
    def label_from_instance(self, user):
        return user.get_full_name() or user.get_username()


class RunForm(StyledForm, forms.Form):
    test = forms.ModelChoiceField(
        queryset=Test.objects.filter(is_active=True).order_by("name", "pk"),
        empty_label="Choose a test",
        help_text="A run holds the orders of one test.",
    )
    set_up_on = forms.DateField(
        label="Set-up day",
        widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
    )
    instrument = forms.CharField(
        max_length=INSTRUMENT_MAX,
        help_text="The instrument or bench as staff name it, such as its asset tag.",
    )
    operator = OperatorField(queryset=None, empty_label="Choose the operator")
    layout = forms.ChoiceField(
        choices=Layout.choices,
        initial=Layout.LIST,
        help_text="Plate wells are filled down each column: A1, B1, C1 and on.",
    )
    gather = forms.BooleanField(
        label="Gather the open orders of this test",
        required=False,
        initial=True,
        help_text="STAT first, then the oldest received, up to the layout's places. "
        "Orders already on a run or sent out are left out.",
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


def order_label(order):
    subject = order.specimen.subject
    parts = [
        order.specimen.display_code,
        f"{subject.label} ({subject.species_name})" if subject.label else subject.species_name,
        "STAT" if order.is_stat else "Routine",
        f"received {order.accession.received_at:%Y-%m-%d} ({order.days_waiting} d)",
    ]
    return " · ".join(str(part) for part in parts if part)


class AddOrdersForm(RunChangeForm):
    orders = forms.TypedMultipleChoiceField(
        coerce=int,
        widget=forms.CheckboxSelectMultiple(attrs={"class": "form-check-input"}),
        help_text="STAT first, then the oldest received. Each takes the next free place.",
        error_messages={"invalid_choice": "An order you chose is no longer available."},
    )

    def __init__(self, *args, run, orders, **kwargs):
        super().__init__(*args, run=run, **kwargs)
        self.fields["orders"].choices = [(order.pk, order_label(order)) for order in orders]

    def values(self):
        return {
            "expected_revision": self.cleaned_data["expected_revision"],
            "order_ids": self.cleaned_data["orders"],
        }


class ControlForm(RunChangeForm):
    label = forms.CharField(
        label="Control",
        max_length=CONTROL_MAX,
        help_text="As staff name it on the bench, such as Positive control or Blank.",
    )
    place = forms.CharField(
        required=False,
        max_length=4,
        help_text="Leave blank for the first free place.",
    )

    def __init__(self, *args, run, **kwargs):
        super().__init__(*args, run=run, **kwargs)
        self.fields["place"].label = "Well" if run.is_plate else "Position"
        if run.is_plate:
            self.fields["place"].help_text = "Such as H12. Leave blank for the first free well."

    def values(self):
        return dict(self.cleaned_data)


class RemoveForm(RunChangeForm):
    reason = forms.CharField(
        max_length=REASON_MAX, help_text=REASON_HELP, widget=forms.Textarea(attrs={"rows": 2})
    )

    def values(self):
        return dict(self.cleaned_data)
