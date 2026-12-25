"""The Specimens list: received specimens with their receipt decisions, read by every staff role.

One row per received specimen (accessions.specimen_selectors.received_specimens): a derived
specimen made from one has no receipt decision and is not a row here; it is reached from its
parent. The list's rows and filters are SPECIMEN_LIST, which the receipt figures on the dashboard
count (accessions.dashboard), so a figure's count is the number of rows its link shows.

Dates are the laboratory's days (accessions.days): received is the accession's time of receipt,
which every specimen on it shares; decided is when the current decision was made. Later apps add
filters of their own (register_list_filter), as on the Accessions list (accessions.forms), so this
app imports none of them.

The page is in the person's language (core.language, accessions.wording); records stay as entered.
"""

from django import forms
from django.contrib.auth.decorators import login_required
from django.db.models import CharField, Q
from django.db.models.fields.json import KeyTextTransform
from django.db.models.functions import Coalesce
from django.utils.translation import gettext, pgettext_lazy
from django.utils.translation import gettext_lazy as _

from animals.models import Animal
from animals.selectors import search_animals
from core.forms import SearchFilter
from core.lists import ListQuery, list_response

from .days import within_days
from .models import Status
from .registry import Registry
from .specimen_models import TESTABLE, RejectionReason
from .specimen_selectors import received_specimens, with_details
from .wording import DECISION_NAMES, worded_specimens

DATE = forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")
TESTABLE_CHOICE = "testable"
YES_NO = [("yes", _("Yes")), ("no", _("No"))]

SPECIMEN_COLUMNS = {
    "specimen": "code",
    "accession": "accession__number",
    "animal": "subject_number",
    "type": "specimen_type__name",
    "received": "accession__received_at",
    "decision": "decision",
    "decided": "decided_at",
    "reason": "rejection_reason__label",
}


class SpecimenFilter(SearchFilter):
    """The Specimens list's filters, in the person's language like the page (core.language). A
    filter another app adds marks its own words too."""

    date_ranges = ("received", "decided")

    decision = forms.ChoiceField(
        required=False,
        choices=[
            ("", _("Any decision")),
            *DECISION_NAMES.items(),
            (TESTABLE_CHOICE, _("May take tests")),
        ],
        label=_("Decision"),
        help_text=_("May take tests: accepted, or accepted with a deviation."),
    )
    cancelled = forms.ChoiceField(
        required=False,
        choices=[
            ("", _("Open or cancelled")),
            ("no", _("Not cancelled")),
            ("yes", pgettext_lazy("accession status", "Cancelled")),
        ],
        label=_("Accession"),
    )
    consulted = forms.ChoiceField(
        required=False,
        choices=[("", _("Consulted or not")), *YES_NO],
        label=_("Client consulted"),
    )
    reason = forms.ModelChoiceField(
        queryset=RejectionReason.objects.order_by("label", "pk"),
        required=False,
        empty_label=_("Any reason"),
        label=_("Reason for rejecting"),
    )
    received_from = forms.DateField(required=False, label=_("Received from"), widget=DATE)
    received_to = forms.DateField(required=False, label=_("Received to"), widget=DATE)
    decided_from = forms.DateField(required=False, label=_("Decided from"), widget=DATE)
    decided_to = forms.DateField(required=False, label=_("Decided to"), widget=DATE)

    def __init__(self, *args, **kwargs):
        # The later apps' filters as the installed ones registered them (accessions.registry),
        # before the form copies and styles its fields.
        self.base_fields = LIST_FILTERS.form_fields(type(self).base_fields)
        super().__init__(*args, **kwargs)


# Filters later apps add to the list (register_list_filter): {name: (form field, apply)}, each
# with its app (accessions.registry: used only while that app is installed).
LIST_FILTERS = Registry()


def register_list_filter(name, field, apply, *, app):
    """Add the filter `name` to the Specimens list for the app named `app` (once; registering it
    again replaces it): `field` is its form field and `apply(queryset, value)` narrows the
    specimens to a value. A form leaves the field out while its app is off."""
    LIST_FILTERS.register(name, (field, apply), app=app)
    SpecimenFilter.base_fields[name] = field


def search_specimens(queryset, text):
    """Specimens of `queryset` whose identifier or accession number contains `text`, ignoring
    capitals, or whose animal the Animals list's search finds (name, number or identifier)."""
    text = (text or "").strip()
    if not text:
        return queryset
    animals = search_animals(Animal.objects.all(), text).values("pk")
    return queryset.filter(
        Q(code__icontains=text)
        | Q(accession__number__icontains=text)
        | Q(subject__amended_name__icontains=text)
        | Q(subject__animal__in=animals)
        | Q(subject__group_snapshot__name__icontains=text)
        | Q(subject__group_snapshot__number__icontains=text)
        | Q(subject__pool__reference__icontains=text)
    )


def _refine(queryset, cleaned):
    decision = cleaned.get("decision")
    if decision == TESTABLE_CHOICE:
        queryset = queryset.filter(decision__in=TESTABLE)
    elif decision:
        queryset = queryset.filter(decision=decision)
    if cleaned.get("cancelled") == "yes":
        queryset = queryset.filter(accession__status=Status.CANCELLED)
    elif cleaned.get("cancelled") == "no":
        queryset = queryset.exclude(accession__status=Status.CANCELLED)
    if cleaned.get("consulted") in {"yes", "no"}:
        queryset = queryset.filter(client_consulted=cleaned["consulted"] == "yes")
    if cleaned.get("reason"):
        queryset = queryset.filter(rejection_reason=cleaned["reason"])
    queryset = within_days(
        queryset, "accession__received_at", cleaned.get("received_from"), cleaned.get("received_to")
    )
    queryset = within_days(
        queryset, "decided_at", cleaned.get("decided_from"), cleaned.get("decided_to")
    )
    for name, (_field, apply) in LIST_FILTERS.items():  # filters later apps add, while installed
        if cleaned.get(name):
            queryset = apply(queryset, cleaned[name])
    return search_specimens(queryset, cleaned.get("q"))


SPECIMEN_LIST = ListQuery(
    rows=lambda user: (
        with_details(received_specimens())
        .select_related("subject__pool")
        .alias(
            subject_number=Coalesce(
                "subject__animal__number",
                "subject__pool__reference",
                KeyTextTransform("number", "subject__group_snapshot"),
                output_field=CharField(),
            )
        )
    ),
    form_class=SpecimenFilter,
    refine=_refine,  # every filter, in the laboratory's days, and the search
)


@login_required
def specimen_list(request):
    SPECIMEN_LIST.require_reader(request.user)
    return list_response(
        request,
        **SPECIMEN_LIST.list_kwargs(request.user),
        columns=SPECIMEN_COLUMNS,
        default_sort="-received",
        template="accessions/specimen_list.html",
        title=gettext("Specimens"),
        placeholder=gettext("Specimen, accession, animal, group or pool"),
        inline=("decision", "cancelled"),
        more=(
            "consulted",
            "reason",
            "received_from",
            "received_to",
            "decided_from",
            "decided_to",
            *LIST_FILTERS.keys(),
        ),
        page_rows=worded_specimens,
    )
