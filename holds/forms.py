"""Supervisor-only choices, including retired tests that still have results."""

from django import forms
from django.utils.translation import gettext_lazy as _
from django.utils.translation import pgettext, pgettext_lazy

from accessions.days import laboratory_today
from accessions.models import Status
from accessions.order_models import OrderedTest
from accessions.order_selectors import with_frozen_test
from catalog.models import Test
from core.forms import SearchFilter, StyledForm
from core.lookups import Lookup, RemoteSelect, RemoteSelectMultiple, register
from reports.permissions import require_supervisor
from runs.models import Run

from . import rules, services
from .models import REASON_MAX, REFERENCE_MAX


def _tests(request):
    require_supervisor(request.user)
    return Test.objects.all()


def _orders(request):
    require_supervisor(request.user)
    return with_frozen_test(rules.live_orders()).select_related("specimen", "test_revision")


def _runs(request):
    require_supervisor(request.user)
    return Run.objects.select_related("test")


def _test_label(test, retired="Retired"):
    return f"{test.code} · {test.name}" + ("" if test.is_active else f" · {retired}")


def _worded_test_label(test):
    """The option in the filter of Affected reports, which is in the person's language."""
    return _test_label(test, pgettext("test", "Retired"))


def _order_label(order):
    return f"{order.specimen.code} · {order.test_code} · {order.test_name}"


def _run_label(run):
    return f"{run.number} · {run.test.code} · {run.set_up_on:%Y-%m-%d} · {run.instrument}"


register(Lookup("hold-tests", _tests, ("code", "name"), ("code", "pk"), label=_test_label))
register(
    Lookup("affected-tests", _tests, ("code", "name"), ("code", "pk"), label=_worded_test_label)
)
register(
    Lookup(
        "hold-orders",
        _orders,
        ("accession__number", "specimen__code", "frozen_code", "frozen_name"),
        ("-accession_id", "specimen__code", "pk"),
        label=_order_label,
    )
)


register(
    Lookup(
        "hold-runs",
        _runs,
        ("number", "test__code", "test__name", "instrument"),
        ("-set_up_on", "-pk"),
        label=_run_label,
    )
)


class TestField(forms.ModelChoiceField):
    def __init__(self, *, lookup="hold-tests", label="Test", **kwargs):
        super().__init__(
            queryset=Test.objects.all(), widget=RemoteSelect(lookup), label=label, **kwargs
        )

    def label_from_instance(self, obj):
        return _test_label(obj)


class WordedTestField(TestField):
    def label_from_instance(self, obj):
        return _worded_test_label(obj)


class RunField(forms.ModelChoiceField):
    def __init__(self, *, label="Run", **kwargs):
        super().__init__(
            queryset=Run.objects.select_related("test"),
            widget=RemoteSelect("hold-runs"),
            label=label,
            **kwargs,
        )

    def label_from_instance(self, obj):
        return _run_label(obj)


class OrdersField(forms.ModelMultipleChoiceField):
    def label_from_instance(self, obj):
        # Keep previously chosen orders visible if a cancellation raced the form.
        cancelled = obj.is_cancelled or obj.accession.status == Status.CANCELLED
        return _order_label(obj) + (" · Cancelled" if cancelled else "")


DATE = forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")


def _reason():
    return forms.CharField(
        label="Reason",
        max_length=REASON_MAX,
        help_text="Kept in the hold history. Leave out personal information.",
        widget=forms.Textarea(attrs={"rows": 3}),
    )


class PeriodForm(StyledForm, forms.Form):
    starts_on = forms.DateField(label="First day", widget=DATE, initial=laboratory_today)
    ends_on = forms.DateField(
        label="Last day", widget=DATE, help_text="Both days count in the laboratory’s time zone."
    )
    reason = _reason()
    reference = forms.CharField(
        label="External reference",
        required=False,
        max_length=REFERENCE_MAX,
        help_text="Optional reference to a nonconformance record kept elsewhere.",
    )

    def clean(self):
        data = super().clean()
        first, last = data.get("starts_on"), data.get("ends_on")
        if first and last and first > last:
            self.add_error("ends_on", services.INVALID_PERIOD)
        return data


class TestHoldForm(PeriodForm):
    field_order = ["test"]
    kept_fetched = ("test",)
    test = TestField(
        help_text="Covers every revision, including orders placed later. Search by code or name."
    )

    def arguments(self):
        args = self.cleaned_data.copy()
        args["test_id"] = args.pop("test").pk
        return args


class OrderHoldForm(PeriodForm):
    field_order = ["orders"]
    orders = OrdersField(
        label="Orders",
        queryset=OrderedTest.objects.select_related("specimen", "test_revision", "accession"),
        widget=RemoteSelectMultiple("hold-orders"),
        help_text="Search by accession number, specimen or test. Select orders of one accession.",
    )

    def clean_orders(self):
        orders = self.cleaned_data["orders"]
        if any(o.is_cancelled or o.accession.status == Status.CANCELLED for o in orders):
            raise forms.ValidationError(services.ORDERS)
        return orders

    def arguments(self):
        args = self.cleaned_data.copy()
        args["order_ids"] = [order.pk for order in args.pop("orders")]
        return args


class RunHoldForm(PeriodForm):
    field_order = ["run"]
    kept_fetched = ("run",)
    run = RunField(
        help_text="Covers each order while it stays on the run. Search by run number, test or "
        "instrument."
    )

    def arguments(self):
        args = self.cleaned_data.copy()
        args["run_id"] = args.pop("run").pk
        return args


class LiftForm(StyledForm, forms.Form):
    reason = _reason()


class RegisterFilter(SearchFilter):
    """The hold register's, in the person's language like the list."""

    state = forms.ChoiceField(
        label=_("Status"),
        required=False,
        choices=[
            ("", pgettext_lazy("hold", "All statuses")),
            ("active", pgettext_lazy("hold", "In force")),
            ("scheduled", pgettext_lazy("hold", "Scheduled")),
            ("expired", pgettext_lazy("hold", "Expired")),
            ("lifted", pgettext_lazy("hold", "Lifted")),
        ],
    )


class ReportFilter(SearchFilter):
    """The Affected reports list's, in the person's language like the list."""

    date_ranges = ("released",)
    test = WordedTestField(
        lookup="affected-tests", label=_("Test"), required=False, empty_label=_("All tests")
    )
    run = RunField(
        label=pgettext_lazy("laboratory run", "Run"), required=False, empty_label=_("All runs")
    )
    released_from = forms.DateField(label=_("Released from"), widget=DATE, required=False)
    released_to = forms.DateField(label=_("Released to"), widget=DATE, required=False)
