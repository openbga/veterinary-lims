"""Pathologist figures and the exact filters of their worklist links."""

from django.db.models import Count, Min, Q
from django.utils.translation import gettext_lazy as _
from django.utils.translation import pgettext_lazy

from core.dashboards import Figure, Part, register

from .pathology_forms import PATHOLOGY_CASES, pathology_case_query
from .pathology_selectors import preliminary_enabled

CASES = "results:pathology-cases"
PATHOLOGIST = ("pathologist",)
MINE = {"queue": "mine"}
MY_PARTS = (
    Part("stat", _("STAT"), {"priority": "stat"}),
    Part("overdue", _("Overdue"), {"deadline": "overdue"}),
    Part("due_today", _("Due today"), {"deadline": "today"}),
)


def _your_cases(user, today):
    query = pathology_case_query(today)
    rows = query.filtered(user, MINE)
    parts = {}
    for part in MY_PARTS:
        subset = query.filtered(user, {**MINE, **part.params})
        parts[part.key] = Count("pk", filter=Q(pk__in=subset.order_by().values("pk")))
    totals = rows.order_by().aggregate(
        count=Count("pk"), oldest=Min("accession__received_at"), **parts
    )
    return {
        "count": totals["count"],
        "oldest": totals["oldest"],
        "parts": {part.key: totals[part.key] for part in MY_PARTS},
    }


register(
    Figure(
        key="results.your_cases",
        label=_("Your cases"),
        definition=_("Open narrative and necropsy orders assigned to you and awaiting sign-out."),
        group="now",
        url=CASES,
        query=PATHOLOGY_CASES,
        params=MINE,
        roles=PATHOLOGIST,
        parts=MY_PARTS,
        measure=_your_cases,
        oldest_label=pgettext_lazy("dashboard date", "Oldest receipt"),
        icon="clipboard2-pulse",
        unit="order",
        status=pgettext_lazy("dashboard status", "Awaiting sign-out"),
        order=30,
    )
)

register(
    Figure(
        key="results.unassigned_cases",
        label=_("Cases nobody has taken"),
        definition=_("Open narrative and necropsy orders with no assigned pathologist."),
        group="now",
        url=CASES,
        query=PATHOLOGY_CASES,
        params={"queue": "unassigned"},
        roles=PATHOLOGIST,
        icon="person-circle",
        unit="order",
        tone="hold",
        status=pgettext_lazy("dashboard status", "Unassigned"),
        order=40,
    )
)

register(
    Figure(
        key="results.cases_waiting_on_sections",
        label=_("Your cases waiting on other sections"),
        definition=_(
            "Your cases on accessions with ordered or in-progress work in another section."
        ),
        group="risk",
        url=CASES,
        query=PATHOLOGY_CASES,
        params={"queue": "outside"},
        roles=PATHOLOGIST,
        parts=(Part("only_one", _("Only one open"), {"other_orders": "one"}),),
        icon="clock-history",
        unit="order",
        tone="warning",
        status=pgettext_lazy("dashboard status", "Waiting on another section"),
        order=30,
    )
)

register(
    Figure(
        key="results.late_preliminary_reports",
        label=_("Necropsies without a preliminary report"),
        definition=_(
            "Cases with gross findings recorded longer ago than the laboratory's deadline "
            "and no released report of their reviewed findings."
        ),
        group="risk",
        url=CASES,
        query=PATHOLOGY_CASES,
        params={"queue": "preliminary"},
        roles=PATHOLOGIST,
        enabled=preliminary_enabled,
        icon="file-earmark-text",
        unit="order",
        tone="danger",
        status=pgettext_lazy("dashboard status", "No report released"),
        order=40,
    )
)
