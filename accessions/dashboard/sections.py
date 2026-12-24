"""The open orders of each section, as dashboard rows (core.dashboards.RowSet): one row per
section with open orders, counted as its worklist counts them (accessions.order_selectors
.open_orders: ordered or in progress, on accessions that are not cancelled, by the section the
test belongs to now), with its STAT part and its oldest order as days since receipt. The count
opens the section's worklist, the STAT part the worklist filtered to STAT. On the bench,
sections with work the reader can enter come first. Then STAT and the oldest receipt decide
the order. Sections with no open orders fold into one line that opens Worklists.

Apps below this one add parts to every row (turnaround: overdue and due today) through
SECTION_ROW_PROVIDERS, as the Accessions list's searches are added (ACCESSION_SEARCHES): each
provider annotates the open orders once (`prepare(rows, today)`) and gives its parts, so a row's
count and every part come from one grouped query.
"""

from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import urlencode

from django.db.models import Count, Max, Min, Q
from django.urls import reverse
from django.utils.translation import gettext, ngettext
from django.utils.translation import gettext_lazy as _

from catalog.models import Section
from core.concurrency import one_reading

from ..models import Priority
from ..order_selectors import open_orders
from ..registry import Registry, installed


@dataclass(frozen=True)
class SectionPart:
    key: str
    label: str
    condition: Callable  # (today) -> Q over the prepared open orders
    link: Callable  # (section, today) -> the address of the list that shows those orders


@dataclass(frozen=True)
class SectionRowProvider:
    app: str  # the label of the app that registers it: used only while that app is installed
    prepare: Callable  # (open orders, today) -> the same rows, annotated for its parts
    parts: tuple  # SectionPart, in the order shown
    # (key, aggregate, text): a note shown under the rows when the aggregate is true for any
    # section shown (turnaround: deadlines counted with a demonstration target or calendar).
    notes: tuple = ()
    preferred: Callable | None = None  # (reader) -> Q on open orders, for bench priority


class _Providers(Registry):
    """The providers of installed apps, in the order registered, as a sequence."""

    def __iter__(self):
        return iter(self.values())


# Registered by later apps' dashboard modules (turnaround.dashboard), through the accessions
# app's Registry (accessions.registry): a provider of an app that is not installed adds nothing.
SECTION_ROW_PROVIDERS = _Providers()


def register_provider(provider):
    SECTION_ROW_PROVIDERS.register(provider, provider, app=provider.app)
    return provider


def _worklist(section, **params):
    path = reverse("accessions:worklist", args=[section.pk])
    return f"{path}?{urlencode(params)}" if params else path


STAT_PART = SectionPart(
    "stat",
    _("STAT"),
    lambda today: Q(priority=Priority.STAT),
    lambda section, today: _worklist(section, priority=Priority.STAT),
)


# The supervisor's rows add it: orders placed outside the catalog's rule, for the supervisor's
# review (the worklist's "Ordered outside the rule" filter).
OUTSIDE_PART = SectionPart(
    "outside",
    _("Ordered outside the rule"),
    lambda today: Q(outside_rule=True),
    lambda section, today: _worklist(section, outside="yes"),
)


def _days(days):
    if days is None:
        return ""
    if days == 0:
        return gettext("oldest received today")
    return ngettext(
        "oldest %(days)s day since receipt", "oldest %(days)s days since receipt", days
    ) % {"days": days}


def section_rows(user, today, sections=None, extra_parts=()):
    """{"rows", "folded"} for core.dashboards.RowSet: the sections of `sections` (a queryset of
    Section, every section by default) that are active or have open orders. A retired section
    that still has open orders keeps its row, marked retired, as the worklists list it.
    `extra_parts` (SectionPart) follow STAT."""
    rows = open_orders(today)
    parts = [STAT_PART, *extra_parts]
    notes = []
    # Decided when the page is counted: a provider of an app switched off adds nothing.
    providers = []
    for provider in SECTION_ROW_PROVIDERS:  # each provider once, while its app is installed
        if installed(provider.app) and not any(provider is known for known in providers):
            providers.append(provider)
    for provider in providers:
        rows = provider.prepare(rows, today)
        parts.extend(provider.parts)
        notes.extend(provider.notes)
    aggregates = {
        "open": Count("pk"),
        "oldest": Max("days_waiting"),
        "earliest": Min("accession__received_at"),
    }
    if not extra_parts:  # Only the bench. The supervisor's rows follow their own priorities.
        for provider in providers:
            if provider.preferred is not None:
                aggregates["preferred"] = Count("pk", filter=provider.preferred(user))
    for part in parts:
        aggregates[part.key] = Count("pk", filter=part.condition(today))
    for key, aggregate, _text in notes:
        aggregates[key] = aggregate
    if sections is not None:
        rows = rows.filter(test__section__in=sections)
    counts = {
        row["test__section_id"]: row
        for row in rows.order_by().values("test__section_id").annotate(**aggregates)
    }
    shown = Section.objects.filter(Q(is_active=True) | Q(pk__in=list(counts)))
    if sections is not None:
        shown = shown.filter(pk__in=sections.values("pk"))
    shown = list(shown.order_by("name", "pk"))
    listed, empty = [], 0
    for section in shown:
        counted = counts.get(section.pk)
        if not counted or not counted["open"]:
            empty += 1
            continue
        listed.append(
            {
                "pk": section.pk,
                "key": f"section-{section.pk}",
                "label": (
                    section.name
                    if section.is_active
                    else gettext("%(section)s (retired)") % {"section": section.name}
                ),
                # Part of every accessible name of the row, as on turnaround's panel: two
                # sections may share a name (a retired one and its replacement).
                "code": section.code,
                "preferred": bool(counted.get("preferred")),
                "earliest": counted["earliest"],
                "url": _worklist(section),
                "count": counted["open"],
                "oldest_days": counted["oldest"],
                "note": _days(counted["oldest"]),
                "stat": counted["stat"],
                "parts": [
                    {
                        "key": part.key,
                        "label": part.label,
                        "count": counted[part.key],
                        "url": part.link(section, today),
                    }
                    for part in parts
                ],
            }
        )
    listed.sort(
        key=lambda row: (
            not row["preferred"],
            not row["stat"],
            row["earliest"],
            row["label"],
            row["key"],
        )
    )
    # Each section shown, with or without a row, and the notes true for it: what a subset of
    # these sections (the ones a supervisor leads) shows is read from this same reading.
    by_section = {
        section.pk: {
            "row": section.pk in {row["pk"] for row in listed},
            "notes": {text for key, _a, text in notes if counts.get(section.pk, {}).get(key)},
        }
        for section in shown
    }
    order = [text for _key, _aggregate, text in notes]
    flagged = [text for text in order if any(text in s["notes"] for s in by_section.values())]
    return {
        "rows": listed,
        "folded": _folded(empty),
        "notes": flagged,
        "sections": by_section,
        "note_order": order,
    }


def _folded(empty):
    if not empty:
        return None
    return {
        "count": empty,
        "label": ngettext(
            "%(count)s section with no open orders",
            "%(count)s sections with no open orders",
            empty,
        )
        % {"count": empty},
        "url": reverse("accessions:worklists"),
    }


NO_LED_SECTION = _("You lead no section, so every section is shown.")


def led_section_rows(user, today):
    """The Laboratory supervisor's rows: the sections `user` leads (catalog.Section.lead), with
    the part ordered outside the catalog's rule. A person who leads no section that has a row
    to show (none led, or only retired ones with nothing open) is treated as leading none: every
    section is shown, and the rows say so (verification of round 1, V1)."""
    # One reading (rule 30): the sections led and every section's rows, their parts and the
    # sentence are read inside one snapshot (core.concurrency.one_reading: REPEATABLE READ when
    # the page is not in a transaction already), so what is shown is always one committed state,
    # however many changes commit between its statements (the train check). The page's one write,
    # the dashboard choice, is made after the page is built, outside it (core.views).
    with one_reading():
        return _led_rows(user, today)


def _led_rows(user, today):
    led = set(Section.objects.filter(lead_id=user.pk).values_list("pk", flat=True))
    everything = section_rows(user, today, extra_parts=(OUTSIDE_PART,))
    mine = [pk for pk in everything["sections"] if pk in led]
    if not mine:
        return {**everything, "notice": NO_LED_SECTION}
    shown = {pk: everything["sections"][pk] for pk in mine}
    return {
        **everything,
        "rows": [row for row in everything["rows"] if row["pk"] in led],
        "folded": _folded(sum(1 for found in shown.values() if not found["row"])),
        "notes": [
            text
            for text in everything["note_order"]
            if any(text in found["notes"] for found in shown.values())
        ],
        "sections": shown,
    }
