"""Staff filters and audited changes for pathology case work."""

from dataclasses import replace
from functools import partial

from django import forms
from django.utils.translation import gettext_lazy as _
from django.utils.translation import pgettext_lazy

from accessions.days import laboratory_today
from accessions.wording import PRIORITY_NAMES
from accounts.roles import require_role
from core.forms import REASON_HELP, GroupedForm, SearchFilter, StaffChoiceField, StyledForm
from core.lists import ListQuery
from core.lookups import Lookup, RemoteSelect, register, staff_label
from turnaround.selectors import filter_deadline

from .pathology_assignments import ASSIGNMENT_CLAIM_MAX, DEADLINE_CHANGED, STALE
from .pathology_models import MAX_PRELIMINARY_HOURS, REASON_MAX
from .pathology_selectors import (
    ASSIGNMENT_ROLES,
    eligible_pathologists,
    late_preliminary_reports,
    open_cases,
    worklist_rows,
)


def _authorized_assignees(request):
    require_role(request.user, "supervisor")
    return eligible_pathologists()


register(
    Lookup(
        "pathology-assignees",
        _authorized_assignees,
        ("username", "first_name", "last_name"),
        ("first_name", "last_name", "username"),
        label=staff_label,
    )
)


class PathologyFilter(SearchFilter):
    """The Pathology cases list's filters, in the person's language like the page."""

    queue = forms.ChoiceField(
        required=False,
        label=pgettext_lazy("pathology", "Cases"),
        choices=(
            ("", _("All open cases")),
            ("mine", _("Your cases")),
            ("unassigned", _("Cases nobody has taken")),
            ("outside", _("Your cases waiting on other sections")),
            ("preliminary", _("Necropsies without a preliminary report")),
        ),
    )
    priority = forms.ChoiceField(
        label=_("Priority"),
        required=False,
        choices=(("", _("Any priority")), *PRIORITY_NAMES.items()),
    )
    deadline = forms.ChoiceField(
        label=pgettext_lazy("turnaround", "Deadline"),
        required=False,
        choices=(("", _("Any due date")), ("overdue", _("Overdue")), ("today", _("Due today"))),
    )
    other_orders = forms.ChoiceField(
        required=False,
        label=_("Other-section orders"),
        choices=(("", pgettext_lazy("order count", "Any number")), ("one", _("Only one open"))),
    )


def _refine(rows, cleaned, *, today=None):
    queue = cleaned["queue"]
    if queue == "preliminary":
        rows = late_preliminary_reports(rows)
    else:
        rows = open_cases(rows)
    if queue in ("mine", "outside"):
        rows = rows.filter(mine=True)
    if queue == "unassigned":
        rows = rows.filter(current_pathologist_id__isnull=True)
    if queue == "outside":
        rows = rows.filter(outside_section_count__gt=0)
    if cleaned["other_orders"] == "one":
        rows = rows.filter(outside_section_count=1)
    if cleaned["deadline"]:
        return filter_deadline(rows, cleaned["deadline"], today or laboratory_today())
    return rows


PATHOLOGY_CASES = ListQuery(
    rows=worklist_rows,
    form_class=PathologyFilter,
    search_fields=(
        "accession__number",
        "specimen__code",
        "frozen_code",
        "frozen_name",
        # The submitting organization, and the specimen's own subject: an animal's name (as its
        # record has it or as the accession corrected it) or number, a group's or pool's.
        "accession__submitter__name",
        "specimen__subject__animal__name",
        "specimen__subject__amended_name",
        "specimen__subject__animal__number",
        "specimen__subject__group_snapshot__name",
        "specimen__subject__group_snapshot__number",
        "specimen__subject__pool__reference",
    ),
    filter_fields={"priority": "priority"},
    refine=_refine,
    roles=ASSIGNMENT_ROLES,
)


def pathology_case_query(today):
    return replace(PATHOLOGY_CASES, refine=partial(_refine, today=today))


class _ChangeForm(GroupedForm, StyledForm, forms.Form):
    reason = forms.CharField(
        label="Reason for change",
        max_length=REASON_MAX,
        help_text=REASON_HELP + " Leave out personal details.",
        widget=forms.Textarea(attrs={"rows": 2}),
    )

    def __init__(self, *args, previous, **kwargs):
        super().__init__(*args, **kwargs)
        if previous is None:
            del self.fields["reason"]


class AssignmentForm(_ChangeForm):
    kept_claim = "shown"
    kept_fetched = ("pathologist",)
    recovered_state = ""

    shown = forms.CharField(widget=forms.HiddenInput, max_length=ASSIGNMENT_CLAIM_MAX)
    pathologist = StaffChoiceField(
        required=False,
        widget=RemoteSelect("pathology-assignees"),
        error_messages={"invalid_choice": "Choose an active pathologist."},
    )
    clear_assignment = forms.BooleanField(
        label="Clear assignment",
        required=False,
        help_text="Check this box to make the case unassigned.",
    )
    groups = (
        (
            "Case assignment",
            (
                ("pathologist", "col-md-8"),
                ("clear_assignment", "col-12"),
                ("reason", "col-12"),
            ),
        ),
    )

    def __init__(self, *args, previous, claim, current_shown, **kwargs):
        super().__init__(*args, previous=previous, **kwargs)
        self.claim = claim
        self.current_shown = current_shown
        self.current_id = previous.pathologist_id if previous else None
        if claim or previous is None or previous.pathologist_id is None:
            del self.fields["clear_assignment"]
        if claim:
            del self.fields["pathologist"]
        else:
            self.fields["pathologist"].queryset = eligible_pathologists().order_by(
                "first_name", "last_name", "username"
            )

    def clean(self):
        data = super().clean()
        if "shown" not in data or data["shown"] != self.current_shown:
            self.add_error(None, STALE)
        if self.claim:
            return data
        chosen = data.get("pathologist")
        if data.get("clear_assignment"):
            if chosen and chosen.pk != self.current_id:
                self.add_error("clear_assignment", "Choose one action for this case.")
            data["pathologist"] = None
        elif "pathologist" in data and chosen is None:
            self.add_error(
                "pathologist",
                "Choose an active pathologist."
                if "clear_assignment" not in self.fields
                else "Choose an active pathologist or select Clear assignment.",
            )
        return data

    def restore_kept_claim(self, value, given):
        """Restore the exact proof; a missing proof cannot authorize a change."""
        if not value:
            self.recovered_state = "unknown"
        elif value != self.initial["shown"]:
            self.recovered_state = "changed"
        self.initial["shown"] = value


class PreliminaryDeadlineForm(_ChangeForm):
    expected_number = forms.IntegerField(widget=forms.HiddenInput, min_value=1)
    kept_revision = "expected_number"
    hours = forms.IntegerField(
        label="Hours after first gross findings",
        widget=forms.TextInput(attrs={"inputmode": "numeric"}),
        min_value=1,
        max_value=MAX_PRELIMINARY_HOURS,
        required=False,
        help_text="Use elapsed hours. Leave empty to hide the alert.",
    )
    groups = (("Preliminary report deadline", (("hours", "col-md-6"), ("reason", "col-12"))),)

    def clean_expected_number(self):
        # Zero in a kept draft means that the original revision was unavailable.
        return self.cleaned_data["expected_number"] - 1

    def clean(self):
        data = super().clean()
        if (
            "expected_number" in data
            and data["expected_number"] + 1 != self.initial["expected_number"]
        ):
            self.add_error(None, DEADLINE_CHANGED)
        return data
