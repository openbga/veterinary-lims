"""Indicator tables and charts. Live and saved columns have exactly the same shape."""

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from itertools import groupby
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from django.urls import reverse

from accessions.dashboard.outcomes import share
from accessions.days import laboratory_zone
from accessions.specimen_models import Decision

from .charts import line_chart
from .counting import MEASURES, empty_totals, live_totals
from .models import MonthlyRevision
from .months import following, month_key, window


@dataclass(frozen=True)
class Period:
    first: date
    last: date
    totals: dict
    revision: MonthlyRevision | None = None

    @classmethod
    def saved(cls, revision):
        first = revision.month
        return cls(first, following(first) - timedelta(days=1), revision.totals, revision)

    def link(self, measure, *, section="", reason=""):
        path = reverse("indicators:records", args=[month_key(self.first), measure])
        query = {"revision": self.revision.number} if self.revision else {"through": self.last}
        if section:
            query["section"] = section
        if reason:
            query["reason"] = reason
        return f"{path}?{urlencode(query)}"

    def reasons(self):
        ordered = sorted(
            self.totals["reasons"].items(),
            key=lambda item: (-item[1]["count"], item[1]["label"], item[0]),
        )
        return [
            {**reason, "code": code, "url": self.link("rejected", reason=code)}
            for code, reason in ordered[:5]
        ]


def periods(today):
    """Read only the newest revision of each closed month. Count contiguous gaps
    together while waiting for the scheduler, without rereading any closed month.
    """
    months = window(today)
    closed = {
        row.month: row
        for row in MonthlyRevision.objects.filter(month__in=months[:-1])
        .order_by("month", "-number")
        .distinct("month")
    }
    columns = []
    for saved, group in groupby(months, key=closed.__contains__):
        if saved:
            columns.extend(Period.saved(closed[first]) for first in group)
            continue
        dates = list(group)
        end = min(following(dates[-1]), today + timedelta(days=1))
        live = live_totals(dates[0], end, today)
        for first in dates:
            last = min(following(first) - timedelta(days=1), today)
            columns.append(Period(first, last, live.get(first, empty_totals())))
    return columns


# Each entry defines a series, its clock and the rows behind a share.
SERIES = (
    ("received", "Accessions received", "By receipt date, excluding cancelled accessions.", ""),
    ("decided", "Specimens decided", "By decision date, excluding cancelled accessions.", ""),
    ("reviewed", "Orders reviewed", "One order per month of accepted review.", ""),
    (
        "rejected",
        "Rejected share",
        "All receipt decisions, even on cancelled accessions.",
        "decisions",
    ),
    (
        "deviation",
        "Deviation share",
        "All receipt decisions, even on cancelled accessions.",
        "decisions",
    ),
    (
        "on-time",
        "Orders finished on time",
        "By receipt month, using the first completion and the test’s business-day target. "
        "Open orders past their due day count as late. Those not yet due wait outside the share.",
        "counted",
    ),
    ("amended", "Amended reports", "By release month, including replaced versions.", "released"),
)


ROW_LABELS = {
    "received": "Received",
    "decided": "Decided",
    "reviewed": "Reviewed",
    "decisions": "Decisions",
    "deviation": "Deviations",
    "rejected": "Rejected",
    "on-time": "On time",
    "counted": "Counted",
    "finished": "Finished",
    "overdue": "Open past due (counted late)",
    "not-yet-due": "Open, not yet due",
    "amended": "Amended",
    "released": "Released",
}

# Rows between a denominator and its share, each with its own records. Together with
# the share's numerator and denominator they account for every order the series reads.
PARTS = {"on-time": ("finished", "overdue", "not-yet-due")}


def _series(columns, key, title, detail, denominator, *, section="", anchor=""):
    def row(measure):
        cells = []
        for column in columns:
            counts = column.totals
            if section:
                counts = counts["sections"].get(section, {})
            cells.append(
                {
                    "value": counts.get(measure, 0),
                    "url": column.link(measure, section=section),
                    "month": column.first,
                }
            )
        return {
            "label": ROW_LABELS[measure],
            "full": MEASURES[measure].label,
            "cells": cells,
            "key": measure,
        }

    numerator = row(key)
    rows = [numerator]
    if denominator:
        total = row(denominator)
        percentages = [
            {**part, "value": share(part["value"], whole["value"])}
            for part, whole in zip(numerator["cells"], total["cells"], strict=True)
        ]
        rows.extend(
            [
                total,
                *(row(part) for part in PARTS.get(key, ())),
                {"label": "Share", "cells": percentages, "percent": True},
            ]
        )
    values = [cell["value"] for cell in rows[-1]["cells"]]
    chart = line_chart([col.first for col in columns], values, percent=bool(denominator))
    caption = ""
    if chart:
        caption = (
            f"Line from {columns[0].first:%b %Y} to {columns[-1].first:%b %Y} · "
            f"0{chart['unit']} to {chart['top']}{chart['unit']}. Table starts with this month."
        )
        if denominator:
            caption += " A gap means there was no denominator."
    return {
        "caption": caption,
        "anchor": anchor or key,
        "title": title,
        "detail": detail,
        "rows": rows,
        "chart": chart,
        "section": section,
        "key": key,
        "percent": bool(denominator),
    }


def tables(columns):
    """Show the whole laboratory, with a breakdown under each order measure.
    Keep sections with counted work even if they have since been retired.
    """
    sections = {}
    for column in columns:
        for code, counts in column.totals["sections"].items():
            sections[code] = counts["name"]
    panels = []
    for key, title, detail, denominator in SERIES:
        panel = _series(columns, key, title, detail, denominator)
        panels.append(panel)
        if key not in ("reviewed", "on-time"):
            continue
        panel["sections"] = [
            _series(
                columns,
                key,
                f"{title} · {name} ({code})",
                detail,
                denominator,
                section=code,
                anchor=f"{key}-section-{i}",
            )
            for i, (code, name) in enumerate(sorted(sections.items()))
        ]
    return panels


TARGETS = {
    "accessions": "accessions:detail",
    "specimens": "accessions:specimen-detail",
    "reviewed": "accessions:order-detail",
    "turnaround": "accessions:order-detail",
    "versions": "reports:version",
}
OUTCOMES = {
    **dict(Decision.choices),
    "on-time": "On time",
    "late": "Late",
    "overdue": "Open past due (counted late)",
    "not-yet-due": "Open, not yet due",
    "preliminary": "Preliminary",
    "final": "Final",
    "amended": "Amended",
}


def record(row, revision):
    """The heading and times are taken from the same count as the record link."""
    facts = row["evidence"]
    zone = ZoneInfo(revision.zone) if revision else laboratory_zone()
    for name in ("at", "completed"):
        if facts.get(name):  # An open order has no completion.
            facts[name] = datetime.fromisoformat(facts[name]).astimezone(zone)
    return {
        **row,
        "url": reverse(TARGETS[row["family"]], args=[row["record_id"]]),
        "label": OUTCOMES.get(row["outcome"], ""),
    }
