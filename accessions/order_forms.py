"""Forms of the order pages: order tests on a specimen, order a panel on one (OrderPanelForm,
whose claim works as this one's), cancel an order, and filter a section's worklist.

The order form offers, as boxes to tick, the tests the catalog offers for the animal's species and
the specimen's type (accessions.order_selectors.offered_tests), and in a second list the other
active tests, which need a reason. Tests already ordered on the specimen, and tests of a retired
section, are not offered.

What it shows and what it claims come from one reading (rule 30): the page calls `offer()` inside
the reading it draws in (core.concurrency.one_reading), with the specimen read in that reading,
and the claim is worked out from the very tests drawn. The claim (`shown`, signed) holds the
specimen's revision and the revision number of every test offered. `expected_revision` carries a
digest of that claim (claim_digest), which is what the form names as its `kept_revision`
(accounts.kept): typing given back after a session limit keeps the digest of the claim it was
typed against, while the page drawn again signs the claim of the records as they stand. If the
digests differ, the save is refused as out of date and the typing is kept (rule 29).
On a post the form gives the service the specimen's revision and the test revisions
from the claim, which accessions.orders compares under lock. On a post the test fields accept any
test, so that a test retired or changed since the page was drawn is refused by the service with
what was typed kept; drawn again, the page carries the claim of what it shows then.
"""

import json

from django import forms
from django.core import signing
from django.db.models import Exists, OuterRef
from django.utils.crypto import salted_hmac
from django.utils.html import format_html

from catalog.models import Component, Panel, Test
from catalog.official_forms import keep_spaces
from catalog.selectors import orderable_tests, panels_for_species
from core.forms import (
    REASON_HELP,
    Described,
    GroupedForm,
    SearchFilter,
    StyledForm,
    describe_options,
)
from core.ids import whole_number

from .models import PERSON_NOTE, Priority
from .official import current_forms
from .order_models import NARRATIVE_MAX, OrderedTest, OrderStatus, RequestedBy
from .order_selectors import active_test_ids, offered_tests

SHOWN_SALT = "accessions.order-form.shown"
SHOWN_STALE = (
    "This page is out of date: the specimen or a test changed since it was drawn. Check your "
    "choices as they are now and save again; nothing was saved."
)
NONE_OFFERED = (
    "The catalog offers no other test for this animal's species that accepts this specimen type. "
    "Choose from the other tests below, with a reason."
)
DIGEST_MAX = 2_147_483_647  # what a kept copy stores as a revision (accounts.kept.REVISION_MAX)


def claim_digest(claim):
    """A whole number from 1 to DIGEST_MAX that stands for `claim` (keyed: not worked out from the
    page), carried as the form's revision so that a kept copy keeps it."""
    text = json.dumps(claim, sort_keys=True, separators=(",", ":"))
    digest = salted_hmac(SHOWN_SALT, text).digest()
    # The kept-typing store holds one revision number. Different claims can share this 31-bit
    # digest. The service still checks the revisions from the submitted signed claim under lock.
    return int.from_bytes(digest[:4], "big") % DIGEST_MAX + 1


class ClaimInput(forms.HiddenInput):
    """The signed claim of what the form shows, as `offer()` worked it out from what is drawn,
    whatever was posted."""

    def __init__(self, form, attrs=None):
        super().__init__(attrs)
        self.form = form

    def format_value(self, value):
        return self.form.claim_token


def _official_labels(claim, specimen, tests):
    """Bind the forms shown on both order pages. No extra read for ordinary work."""
    official = [test for test in tests if test.official_form is not None]
    if not official:
        return {}
    available = current_forms(
        specimen.subject_id, [test.pk for test in official], identifiers_only=True
    )
    labels = {}
    claim["forms"] = {}
    for test in official:
        entry = available.get(test.pk)
        if entry and entry.test_revision_id == test.current_revision_id:
            claim["forms"][str(test.pk)] = entry.pk
            labels[test.pk] = f" · Official form {entry.label}"
        else:
            labels[test.pk] = " · Official form needed on the accession"
    return labels


def _choice_label(name, form, *, native=False):
    if not form:
        return name
    if native:
        return name + keep_spaces(form)
    return format_html('{}<span class="vr-verbatim">{}</span>', name, form)


class TestChoices(forms.ModelMultipleChoiceField):
    def label_from_instance(self, test):
        return f"{test.name} ({test.code}) · {test.section.name}"


class OrderTestsForm(GroupedForm, StyledForm, forms.Form):
    """Order tests on `specimen` (with its accession and subject read along). Call offer() with
    the specimen as read in the page's reading before drawing the form."""

    kept_revision = "expected_revision"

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
    # The digest of the claim drawn (claim_digest), not a record's own revision.
    expected_revision = forms.IntegerField(widget=forms.HiddenInput)

    def __init__(self, *args, specimen, **kwargs):
        super().__init__(*args, **kwargs)
        self.specimen = specimen
        self.claim_token = ""
        self.codes_ordered = []
        self.initial.setdefault("priority", specimen.accession.priority)
        self.fields["shown"] = forms.CharField(required=False, widget=ClaimInput(self))
        if self.is_bound:
            # A post accepts any test: one retired or changed since the page was drawn is the
            # service's refusal.
            for name in ("tests", "other_tests"):
                self.fields[name].queryset = Test.objects.select_related("section")

    def offer(self, specimen):
        """Work out what the page draws, from `specimen` as read in the page's reading and the
        tests read in it: the choices, the tests already ordered and the claim, from the very
        objects drawn. A form drawn again after a refusal also shows the tests chosen that are
        no longer offered (not claimed, so a save of them is refused as not offered)."""
        self.specimen = specimen
        held = active_test_ids(specimen)
        inside, outside = offered_tests(specimen)
        inside = [test for test in inside if test.pk not in held]
        outside = [test for test in outside if test.pk not in held]
        claim = {
            "s": specimen.revision,
            "t": {str(test.pk): test.current_revision.number for test in [*inside, *outside]},
        }
        labels = _official_labels(claim, specimen, [*inside, *outside])
        self.claim_token = signing.dumps(claim, salt=SHOWN_SALT)
        digest = claim_digest(claim)
        self.codes_ordered = sorted(
            OrderedTest.objects.filter(specimen_id=specimen.pk)
            .exclude(status=OrderStatus.CANCELLED)
            .values_list("test__code", flat=True)
        )
        if not inside:
            self.fields["tests"].help_text = NONE_OFFERED
        for name, drawn in (("tests", inside), ("other_tests", outside)):
            field = self.fields[name]
            if self.is_bound:
                listed = {test.pk for test in drawn}
                chosen = {whole_number(value) for value in self.data.getlist(name)} - {None}
                extra = Test.objects.filter(pk__in=chosen - listed).select_related("section")
                drawn = sorted([*drawn, *extra], key=lambda test: (test.name, test.pk))
            else:
                field.queryset = Test.objects.filter(pk__in=[test.pk for test in drawn])
            field.widget.choices = [
                (
                    test.pk,
                    _choice_label(
                        field.label_from_instance(test),
                        labels.get(test.pk),
                        native=name == "other_tests",
                    ),
                )
                for test in drawn
            ]
        if self.is_bound:
            # Drawn again, the page carries the claim of what it shows now.
            self.data = self.data.copy()
            self.data[self.add_prefix("expected_revision")] = str(digest)
            self._bound_fields_cache.clear()
        else:
            self.initial["expected_revision"] = digest

    def ordered_codes(self):
        """Codes of the tests ordered on the specimen and not cancelled (not offered again), as
        offer() read them."""
        return self.codes_ordered

    def _posted_claim(self):
        try:
            claim = signing.loads(self.data.get("shown") or "", salt=SHOWN_SALT)
        except signing.BadSignature:
            return None
        if not isinstance(claim, dict) or type(claim.get("s")) is not int:
            return None
        if not isinstance(claim.get("t"), dict):
            return None
        return claim

    def clean(self):
        data = super().clean()
        chosen = [*(data.get("tests") or ()), *(data.get("other_tests") or ())]
        self.revisions_shown = {}
        self.specimen_revision = None
        if not chosen:
            if not self.errors:
                self.add_error("tests", "Choose at least one test.")
            return data
        claim = self._posted_claim()
        if claim is None or data.get("expected_revision") != claim_digest(claim):
            # Not the claim this page was drawn with: a copy given back after a session limit,
            # typed against records that changed since, or a page that was not drawn here.
            raise forms.ValidationError(SHOWN_STALE)
        self.official_shown = {int(k): v for k, v in claim.get("forms", {}).items()}
        self.specimen_revision = claim["s"]
        for test in chosen:
            number = claim["t"].get(str(test.pk))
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
            "expected_revision": self.specimen_revision,
            "tests": sorted(chosen),
            "revisions_shown": self.revisions_shown,
            **({"official_shown": self.official_shown} if self.official_shown else {}),
            "priority": data["priority"],
            "requested_by": data["requested_by"],
            "outside_reason": data["outside_reason"],
        }


PANEL_SALT = "accessions.order-panel-form.shown"
NO_PANELS = "The catalog offers no panel for this animal's species."
HELD_NOTE = "Already ordered on this specimen and not cancelled: the panel is refused while it is."
OUTSIDE_NOTE = (
    "Outside the catalog's rule for this animal and specimen type: ordered only with the reason "
    "below."
)
NOT_ORDERABLE_NOTE = (
    "Not orderable ({why}): the panel is refused until it is removed or reactivated."
)


def _not_orderable(test):
    """Why `test` (with its section read along and `reporting` annotated) takes no new order, or
    ""."""
    if not test.is_active or test.current_revision is None:
        return "retired"
    if not test.reporting:
        return "reports nothing"
    if not test.section.is_active:
        return "its section is retired"
    return ""


class PanelChoice(forms.ModelChoiceField):
    def label_from_instance(self, panel):
        return f"{panel.name} ({panel.code})"


class OrderPanelForm(GroupedForm, StyledForm, forms.Form):
    """Order a panel on `specimen` (with its accession and subject read along). Call offer() with
    the specimen as read in the page's reading before drawing the form.

    The claim (`shown`, signed) holds the specimen's revision, the current revision number of each
    panel offered and that of every test those revisions list, worked out in offer() from the very
    objects drawn (rule 30); `expected_revision` carries its digest (claim_digest) and is the
    form's `kept_revision`, as OrderTestsForm's (rule 29). On a post the panel field accepts any
    panel, so that one retired or changed since the page was drawn is the service's refusal."""

    kept_revision = "expected_revision"

    groups = (
        ("Panel", (("panel", "col-12"), ("outside_reason", "col-12"))),
        ("Order", (("priority", "col-md-6"), ("requested_by", "col-md-6"))),
    )

    panel = PanelChoice(
        queryset=Panel.objects.none(),
        label="Panel",
        empty_label=None,
        widget=forms.RadioSelect(attrs={"class": "form-check-input"}),
        help_text="The active panels the catalog offers for the animal's species, each with the "
        "tests it orders. Every test of the panel is ordered, or none.",
        error_messages={"required": "Choose a panel."},
    )
    outside_reason = forms.CharField(
        label="Reason for ordering outside the catalog's rule",
        required=False,
        max_length=NARRATIVE_MAX,
        widget=forms.Textarea(attrs={"rows": 2}),
        help_text="Only when a test of the chosen panel is outside the catalog's rule for this "
        "animal and specimen type. Kept with each such order for a supervisor to read. "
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
    # The digest of the claim drawn (claim_digest), not a record's own revision.
    expected_revision = forms.IntegerField(widget=forms.HiddenInput)

    def __init__(self, *args, specimen, **kwargs):
        super().__init__(*args, **kwargs)
        self.specimen = specimen
        self.claim_token = ""
        self.initial.setdefault("priority", specimen.accession.priority)
        self.fields["shown"] = forms.CharField(required=False, widget=ClaimInput(self))
        widget = self.fields["panel"].widget
        describe_options(widget)
        if self.is_bound:
            # A post accepts any panel: one retired or changed since the page was drawn is the
            # service's refusal.
            self.fields["panel"].queryset = Panel.objects.all()

    def offer(self, specimen):
        """Work out what the page draws, from `specimen` as read in the page's reading and the
        panels and tests read in it: the choices, each panel's tests with their notes, and the
        claim, from the very objects drawn. A form drawn again after a refusal also shows the
        panel chosen when it is no longer offered (not claimed, so a save of it is refused)."""
        self.specimen = specimen
        drawn = [
            panel
            for panel in panels_for_species(specimen.subject.species_id)
            if panel.current_revision.test_ids
        ]
        ids = sorted({pk for panel in drawn for pk in panel.current_revision.test_ids})
        tests = (
            Test.objects.select_related("section", "current_revision")
            .annotate(
                reporting=Exists(Component.objects.filter(test_id=OuterRef("pk"), is_active=True))
            )
            .in_bulk(ids)
        )
        inside = set(
            orderable_tests(
                species=specimen.subject.species_id, specimen_type=specimen.specimen_type_id
            )
            .filter(pk__in=ids)
            .values_list("pk", flat=True)
        )
        held = active_test_ids(specimen)
        claim = {
            "s": specimen.revision,
            "p": {str(panel.pk): panel.current_revision.number for panel in drawn},
            "t": {
                str(test.pk): test.current_revision.number if test.current_revision else 0
                for test in tests.values()
            },
        }
        labels = _official_labels(claim, specimen, tests.values())
        self.claim_token = signing.dumps(claim, salt=PANEL_SALT)
        digest = claim_digest(claim)
        field = self.fields["panel"]
        if not drawn:
            field.help_text = NO_PANELS
        choices = []
        for panel in drawn:
            lines = []
            listed = [tests[pk] for pk in panel.current_revision.test_ids if pk in tests]
            for test in sorted(listed, key=lambda test: (test.name, test.pk)):
                why = _not_orderable(test)
                if why:
                    note = NOT_ORDERABLE_NOTE.format(why=why)
                elif test.pk in held:
                    note = HELD_NOTE
                elif test.pk not in inside:
                    note = OUTSIDE_NOTE
                else:
                    note = ""
                lines.append(
                    {
                        "text": _choice_label(f"{test.name} ({test.code})", labels.get(test.pk)),
                        "note": note,
                    }
                )
            choices.append((panel.pk, Described(field.label_from_instance(panel), lines)))
        if self.is_bound:
            listed = {panel.pk for panel in drawn}
            chosen = whole_number(self.data.get(self.add_prefix("panel")))
            extra = Panel.objects.filter(pk=chosen).exclude(pk__in=listed).first()
            if extra is not None:
                choices.append((extra.pk, field.label_from_instance(extra)))
            # Drawn again, the page carries the claim of what it shows now.
            self.data = self.data.copy()
            self.data[self.add_prefix("expected_revision")] = str(digest)
            self._bound_fields_cache.clear()
        else:
            field.queryset = Panel.objects.filter(pk__in=[panel.pk for panel in drawn])
            self.initial["expected_revision"] = digest
        field.widget.choices = choices

    def _posted_claim(self):
        try:
            claim = signing.loads(self.data.get("shown") or "", salt=PANEL_SALT)
        except signing.BadSignature:
            return None
        if not isinstance(claim, dict) or type(claim.get("s")) is not int:
            return None
        if not isinstance(claim.get("p"), dict) or not isinstance(claim.get("t"), dict):
            return None
        return claim

    def clean(self):
        data = super().clean()
        self.specimen_revision = None
        self.panel_revision_shown = None
        self.revisions_shown = {}
        panel = data.get("panel")
        if panel is None:
            return data
        claim = self._posted_claim()
        if claim is None or data.get("expected_revision") != claim_digest(claim):
            # Not the claim this page was drawn with: a copy given back after a session limit,
            # typed against records that changed since, or a page that was not drawn here.
            raise forms.ValidationError(SHOWN_STALE)
        number = claim["p"].get(str(panel.pk))
        if type(number) is not int:
            self.add_error("panel", f"{panel.name} was not offered on this page. {SHOWN_STALE}")
            return data
        for key, shown in claim["t"].items():
            pk = whole_number(key)
            if pk is None or type(shown) is not int:
                raise forms.ValidationError(SHOWN_STALE)
            self.revisions_shown[pk] = shown
        self.official_shown = {int(k): v for k, v in claim.get("forms", {}).items()}
        self.specimen_revision = claim["s"]
        self.panel_revision_shown = number
        return data

    def values(self):
        """The service's arguments (accessions.orders.order_panel) from the cleaned form."""
        data = self.cleaned_data
        return {
            "expected_revision": self.specimen_revision,
            "panel": data["panel"].pk,
            "panel_revision_shown": self.panel_revision_shown,
            "revisions_shown": self.revisions_shown,
            **({"official_shown": self.official_shown} if self.official_shown else {}),
            "priority": data["priority"],
            "requested_by": data["requested_by"],
            "outside_reason": data["outside_reason"],
        }


class CancelOrderForm(StyledForm, forms.Form):
    kept_revision = "expected_revision"  # accounts.kept: a copy is saved against this revision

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
