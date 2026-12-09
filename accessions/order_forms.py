"""Forms of the order pages: order tests on a specimen, cancel an order, and filter a section's
worklist.

The order form offers, as boxes to tick, the tests the catalog offers for the animal's species and
the specimen's type (accessions.order_selectors.offered_tests), and in a second list the other
active tests, which need a reason. Tests already ordered on the specimen are not offered again.

It carries a signed claim of what it showed (`shown`): the revision number of every test it
offered. On a post it gives the service the revision shown for each test chosen
(`revisions_shown`), which accessions.orders compares under lock, and the specimen's revision as
drawn (`expected_revision`); drawn again, it carries what it shows then. On a post the test fields
accept any test, so that a test retired or changed since the page was drawn is refused by the
service with what was typed kept.
"""

from django import forms
from django.core import signing
from django.db.models import Q

from catalog.models import Test
from core.forms import REASON_HELP, GroupedForm, SearchFilter, StyledForm
from core.ids import whole_number

from .models import PERSON_NOTE, Priority
from .order_models import NARRATIVE_MAX, OrderedTest, OrderStatus, RequestedBy
from .order_selectors import active_test_ids, offered_tests
from .specimen_models import Specimen

SHOWN_SALT = "accessions.order-form.shown"
SHOWN_STALE = "This page is out of date. Reload it, check your choices and save again."
NONE_OFFERED = (
    "The catalog offers no other test for this animal's species that accepts this specimen type. "
    "Choose from the other tests below, with a reason."
)


class ShownInput(forms.HiddenInput):
    """The signed claim of what the form shows, worked out when it is drawn, whatever was
    posted."""

    def __init__(self, token, attrs=None):
        super().__init__(attrs)
        self.token = token

    def format_value(self, value):
        return self.token()


class CurrentRevisionInput(forms.HiddenInput):
    """The specimen's revision as it stands when the form is drawn, whatever was posted: a page
    drawn again after a refusal carries what it shows then, as its `shown` claim does."""

    def __init__(self, revision, attrs=None):
        super().__init__(attrs)
        self.revision = revision

    def format_value(self, value):
        return self.revision()


class TestChoices(forms.ModelMultipleChoiceField):
    def label_from_instance(self, test):
        return f"{test.name} ({test.code}) · {test.section.name}"


class OrderTestsForm(GroupedForm, StyledForm, forms.Form):
    """Order tests on `specimen` (with its accession and subject read along)."""

    groups = (
        (
            "Tests",
            (("tests", "col-12"), ("other_tests", "col-12"), ("outside_reason", "col-12")),
        ),
        ("Order", (("priority", "col-md-6"), ("requested_by", "col-md-6"))),
    )

    tests = TestChoices(
        queryset=Test.objects.none(),
        label="Tests offered for this animal and specimen",
        required=False,
        widget=forms.CheckboxSelectMultiple(attrs={"class": "form-check-input"}),
        help_text="The active tests the catalog offers for the animal's species that accept this "
        "specimen type.",
    )
    other_tests = TestChoices(
        queryset=Test.objects.none(),
        label="Other tests, outside the catalog's rule",
        required=False,
        widget=forms.SelectMultiple,
        help_text="Active tests the catalog does not offer for this species or specimen type. "
        "Ordering one needs a reason.",
    )
    outside_reason = forms.CharField(
        label="Reason for ordering outside the catalog's rule",
        required=False,
        max_length=NARRATIVE_MAX,
        widget=forms.Textarea(attrs={"rows": 2}),
        help_text="Only with another test. Kept with the order for a supervisor to read. "
        f"{PERSON_NOTE}",
    )
    priority = forms.ChoiceField(
        label="Priority",
        choices=Priority.choices,
        widget=forms.RadioSelect(attrs={"class": "form-check-input"}),
        help_text="STAT orders come first on the section's worklist.",
    )
    requested_by = forms.ChoiceField(
        label="Asked for by",
        choices=RequestedBy.choices,
        initial=RequestedBy.SUBMITTER,
        widget=forms.RadioSelect(attrs={"class": "form-check-input"}),
    )
    expected_revision = forms.IntegerField(widget=forms.HiddenInput)

    def __init__(self, *args, specimen, **kwargs):
        super().__init__(*args, **kwargs)
        self.specimen = specimen
        self.initial.setdefault("priority", specimen.accession.priority)
        self.initial.setdefault("expected_revision", specimen.revision)
        self.fields["expected_revision"].widget = CurrentRevisionInput(self.current_revision)
        self.fields["shown"] = forms.CharField(required=False, widget=ShownInput(self.shown_token))
        inside, outside = self._offered()
        if not inside.exists():
            self.fields["tests"].help_text = NONE_OFFERED
        for name, drawn in (("tests", inside), ("other_tests", outside)):
            field = self.fields[name]
            if self.is_bound:
                # A post accepts any test: one retired or changed since the page was drawn is the
                # service's refusal. Drawn again, it shows what is offered now and what was chosen.
                field.queryset = Test.objects.select_related("section")
                chosen = [whole_number(value) for value in self.data.getlist(name)]
                drawn = (
                    Test.objects.filter(
                        Q(pk__in=drawn.values("pk")) | Q(pk__in=[pk for pk in chosen if pk])
                    )
                    .select_related("section")
                    .order_by("name", "pk")
                )
                field.widget.choices = TestChoices(queryset=drawn).choices
            else:
                field.queryset = drawn

    def current_revision(self):
        return (
            Specimen.objects.filter(pk=self.specimen.pk).values_list("revision", flat=True).first()
        )

    def ordered_codes(self):
        """Codes of the tests ordered on the specimen and not cancelled, which are not offered
        again."""
        return sorted(
            OrderedTest.objects.filter(specimen_id=self.specimen.pk)
            .exclude(status=OrderStatus.CANCELLED)
            .values_list("test__code", flat=True)
        )

    def _offered(self):
        """The tests offered now, leaving out those already ordered and not cancelled."""
        held = active_test_ids(self.specimen)
        inside, outside = offered_tests(self.specimen)
        return inside.exclude(pk__in=held), outside.exclude(pk__in=held)

    def shown_token(self):
        inside, outside = self._offered()
        revisions = {str(test.pk): test.current_revision.number for test in [*inside, *outside]}
        return signing.dumps(revisions, salt=SHOWN_SALT)

    def _posted_claim(self):
        try:
            claim = signing.loads(self.data.get("shown") or "", salt=SHOWN_SALT)
        except signing.BadSignature:
            return None
        if not isinstance(claim, dict):
            return None
        return claim

    def clean(self):
        data = super().clean()
        chosen = [*(data.get("tests") or ()), *(data.get("other_tests") or ())]
        self.revisions_shown = {}
        if not chosen:
            if not self.errors:
                self.add_error("tests", "Choose at least one test.")
            return data
        claim = self._posted_claim()
        if claim is None:
            raise forms.ValidationError(SHOWN_STALE)
        for test in chosen:
            number = claim.get(str(test.pk))
            if type(number) is not int:
                field = "tests" if test in (data.get("tests") or ()) else "other_tests"
                self.add_error(field, f"{test.name} was not offered on this page. {SHOWN_STALE}")
                continue
            self.revisions_shown[test.pk] = number
        return data

    def values(self):
        """The service's arguments (accessions.orders.order_tests) from the cleaned form."""
        data = self.cleaned_data
        chosen = {test.pk for test in [*data["tests"], *data["other_tests"]]}
        return {
            "expected_revision": data["expected_revision"],
            "tests": sorted(chosen),
            "revisions_shown": self.revisions_shown,
            "priority": data["priority"],
            "requested_by": data["requested_by"],
            "outside_reason": data["outside_reason"],
        }


class CancelOrderForm(StyledForm, forms.Form):
    expected_revision = forms.IntegerField(widget=forms.HiddenInput)
    reason = forms.CharField(
        label="Reason for cancelling",
        max_length=NARRATIVE_MAX,
        widget=forms.Textarea(attrs={"rows": 3}),
        help_text=f"{REASON_HELP} {PERSON_NOTE}",
    )

    def __init__(self, *args, order, **kwargs):
        super().__init__(*args, **kwargs)
        self.initial.setdefault("expected_revision", order.revision)


class WorklistFilter(SearchFilter):
    """A section's worklist: search by accession, specimen, animal or test; STAT only; ordered
    outside the catalog's rule only."""

    priority = forms.ChoiceField(
        label="Priority",
        required=False,
        choices=[("", "Any priority"), *Priority.choices],
        widget=forms.Select,
    )
    outside = forms.ChoiceField(
        label="Catalog's rule",
        required=False,
        choices=[("", "Any order"), ("yes", "Ordered outside the rule")],
        widget=forms.Select,
    )
