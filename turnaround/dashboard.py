"""Turnaround's parts of each section's row on the bench dashboard (accessions.dashboard.sections):
the open orders overdue and due today, counted as the Turnaround list counts them (the due day of
turnaround.selectors on the same open orders) and opening that list filtered to the section and
the deadline. These rows take the place of the Turnaround by section panel on the dashboards whose
item moved it (core.dashboards: the Technologist dashboard, and the Pathologist's until its own)."""

from urllib.parse import urlencode

from django.contrib.postgres.aggregates import BoolOr
from django.db.models import Q
from django.urls import reverse

from accessions.dashboard.sections import SectionPart, SectionRowProvider, register_provider

from .selectors import with_due_days


def _worklist(section, deadline):
    query = urlencode({"section": section.pk, "deadline": deadline})
    return f"{reverse('turnaround:worklist')}?{query}"


# As turnaround's own panel says them (turnaround/templates/turnaround/_dashboard.html), rule 24.
DEMO_TARGETS = "Some open orders use demonstration targets."
DEMO_CALENDAR = "The calendar includes demonstration holidays."

register_provider(
    SectionRowProvider(
        app="turnaround",
        prepare=lambda rows, today: with_due_days(rows),
        parts=(
            SectionPart(
                "overdue",
                "Overdue",
                lambda today: Q(due_day__lt=today),
                lambda section, today: _worklist(section, "overdue"),
            ),
            SectionPart(
                "due_today",
                "Due today",
                lambda today: Q(due_day=today),
                lambda section, today: _worklist(section, "today"),
            ),
        ),
        notes=(
            (
                "demo_targets",
                BoolOr("is_demo_target", filter=Q(target_days__isnull=False)),
                DEMO_TARGETS,
            ),
            # Only where the calendar set a counted order's due day (verification of round 2).
            (
                "demo_calendar",
                BoolOr("uses_demo_calendar", filter=Q(due_day__isnull=False)),
                DEMO_CALENDAR,
            ),
        ),
    )
)
