"""Dashboards by role, and the figures the apps declare on them.

The dashboard is one page per role (DASHBOARDS), answering in this order what needs the person
now, what is at risk and, for the roles that manage it, how the laboratory is doing (GROUPS). A
person sees one role's dashboard at a time: the one chosen under the title (`?view=<key>`, kept in
the person's saved preferences as DASHBOARD_PREFERENCE), else the first of their roles in
DASHBOARDS' order.

Each figure is declared once, by the app that owns its list, in that app's `dashboard.py`:

    from core.dashboards import Figure, Part, register

    register(Figure(
        key="accessions.undecided",            # unique; app label first
        label="Specimens not decided yet",
        definition="One sentence, shown in Queue definitions.",
        group="now",                           # a key of GROUPS
        roles=("client_services",),            # the dashboards (DASHBOARDS keys) that show it
        url="accessions:specimen-list",        # the list the count opens
        query=SPECIMEN_LIST,                   # that list's core.lists.ListQuery
        params={"decision": "pending"},        # its filters; or a callable(today) -> dict
        parts=(Part("before_today", "Received before today",
                    lambda today: {"received_to": today - timedelta(days=1)}),),
        oldest="accession__received_at",       # the field whose earliest value is shown
    ))

The count, each part and the oldest date come from one aggregate query over the rows the list
builds for those filters (`query.filtered(user, params)`); a part is counted as the rows the list
builds for the figure's filters and the part's together. So each number is the number of rows its
link shows. A figure is counted only for a person who may open its list (`query.readable`), and
is absent when its app is not installed. A figure with `capability` set and no `roles` is shown on
every dashboard of a holder of that capability, whatever the role (with `roles` as well, on those
dashboards of its holders).

Figures are counted on each request, never cached, each in its own savepoint: one whose query
fails reads "Could not be counted" and the rest of the page shows.

Three kinds of declaration share those rules (key, label, definition, group, roles, capability,
`query` for who may open it, order):

- Figure: one count with its parts and oldest date, from the list's rows as above, or from
  `measure(user, today)` when the page it opens is not a list and works its counts out itself
  (returns {"count", "oldest", "parts": {part key: count}}: the page's own counts).
- RowSet: one row per member (a section), each a figure-like link with its parts, from
  `measure(user, today)` -> {"rows": [{"key", "label", "url", "count", "parts", "note"}],
  "folded": {"count", "label", "url"} or None}; members with nothing fold into one line.
- Statement: a state in words with its time (the scheduler's), from `measure(user, today)` ->
  {"text", "at", "alert", "url"}; it is "at risk" only when `alert`.
- Panel: the app's own `template` drawn from `measure(user, today)` -> {"count", ...} (the
  supervisor's receipt outcomes); every number in it links to its list.

A declaration marks its own words for translation where it is written (gettext_lazy; its status and
the words before its date with the contexts "dashboard status" and "dashboard date"), and `measure`
words what it returns with gettext, so the page follows the reader's language (core.language).
`unit` stays an English noun, which the page words with its plural (COUNTED_NOUNS in
core/templatetags/ui.py). Names of sections, and the roles that name each dashboard, stay as they
are.

`listed(response, part=None)`, when given, reads the number the linked page shows (a page with no
list of its own); otherwise that number is the list's row count.
"""

import logging
from collections.abc import Callable
from contextlib import nullcontext
from dataclasses import dataclass, field
from datetime import date, datetime
from urllib.parse import urlencode

from django.apps import apps
from django.db import connection, transaction
from django.db.models import Case, Count, Min, Q, When
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone
from django.utils.module_loading import autodiscover_modules
from django.utils.translation import gettext_lazy as _
from django.utils.translation import ngettext_lazy, pgettext_lazy

from accounts.roles import ROLE_LABELS

from .lists import ListQuery

logger = logging.getLogger(__name__)

DASHBOARD_PREFERENCE = "dashboard.view"  # core.preferences.DASHBOARD_KEY


@dataclass(frozen=True)
class Dashboard:
    key: str  # the role it belongs to, and its `?view=` value
    title: str
    # Recently added organizations: on the client services dashboard, and on every role's
    # dashboard until that role's own dashboard item is built (docs/roadmap.md).
    recent_organizations: bool = True
    # Turnaround by section, the panel the turnaround item put on the dashboard: on every staff
    # role's page until a role's own item moves its counts (the bench dashboard's section rows).
    turnaround_panel: bool = True


# The roles whose own dashboard item is built, and what it moved off their page.
_BUILT = {
    "admin": {"recent_organizations": False},
    "supervisor": {"recent_organizations": False, "turnaround_panel": False},
    "technologist": {"recent_organizations": False, "turnaround_panel": False},
    "pathologist": {"recent_organizations": False, "turnaround_panel": False},
    "billing": {"recent_organizations": False, "turnaround_panel": False},
}

# In the order that picks a person's dashboard when they have not chosen one.
DASHBOARDS = tuple(
    Dashboard(role, ROLE_LABELS[role], **_BUILT.get(role, {}))
    for role in ("admin", "supervisor", "pathologist", "technologist", "client_services", "billing")
)
DASHBOARD_KEYS = tuple(dashboard.key for dashboard in DASHBOARDS)


@dataclass(frozen=True)
class Group:
    key: str
    title: str
    empty: str  # said when every figure of the group is zero


GROUPS = (
    Group("now", _("Needs you now"), _("Nothing waiting")),
    Group("risk", _("At risk"), _("Nothing at risk")),
    Group("today", _("Received today"), _("Nothing received yet today")),
    Group("doing", _("How the laboratory is doing"), _("Nothing counted yet")),
)
GROUP_KEYS = tuple(group.key for group in GROUPS)

# How long the oldest record has waited is worded by Django (timesince), which has no Hindi, Bengali
# or Urdu for these: marked here, so every catalogue has them.
DURATIONS = (
    ngettext_lazy("%(num)d year", "%(num)d years", "num"),
    ngettext_lazy("%(num)d month", "%(num)d months", "num"),
    ngettext_lazy("%(num)d week", "%(num)d weeks", "num"),
    ngettext_lazy("%(num)d day", "%(num)d days", "num"),
    ngettext_lazy("%(num)d hour", "%(num)d hours", "num"),
    ngettext_lazy("%(num)d minute", "%(num)d minutes", "num"),
    _(", "),  # between two of them
)

# How a figure with work in it reads, beside its icon (never by colour alone).
STATUS = {
    "hold": pgettext_lazy("dashboard status", "Needs a decision"),
    "info": pgettext_lazy("dashboard status", "Waiting"),
    "progress": pgettext_lazy("dashboard status", "In progress"),
    "warning": pgettext_lazy("dashboard status", "Needs attention"),
    "danger": pgettext_lazy("dashboard status", "Overdue"),
}


def _fixed(value):
    return value if callable(value) else (lambda today: value)


@dataclass(frozen=True)
class Readers:
    """Who may open a page that is not a core.lists.ListQuery list (the Scheduled jobs page): any
    of `roles` and, when given, `capability` too."""

    roles: tuple
    capability: str = ""

    def readable(self, roles, capabilities):
        if not set(roles).intersection(self.roles):
            return False
        return not self.capability or self.capability in capabilities


@dataclass(frozen=True)
class Part:
    """A subset of a figure with its own count and link: the list's rows for the figure's
    filters together with `params` (a dict, or a callable(today) -> dict)."""

    key: str
    label: str
    params: dict | Callable


@dataclass(frozen=True)
class Figure:
    key: str
    label: str
    definition: str
    group: str
    url: str
    query: ListQuery
    params: dict | Callable = field(default_factory=dict)
    roles: tuple = ()
    capability: str = ""
    parts: tuple = ()
    oldest: str = ""
    icon: str = "inbox"
    unit: str = "record"  # what is counted, for screen readers (COUNTED_NOUNS)
    tone: str = "info"
    status: str = ""
    order: int = 100  # place within its group; lower first
    # How the date beside the count reads.
    oldest_label: str = pgettext_lazy("dashboard date", "Oldest")
    measure: Callable | None = None  # (user, today) -> the page's own counts; see above
    listed: Callable | None = None  # (response, part key or None) -> the number the page shows
    # () -> SQL predicate: whether the laboratory has enabled this list-backed figure, read in the
    # same statement as its count, which then shows even at zero.
    enabled: Callable | None = None
    kind = "figure"

    @property
    def app(self):
        return self.key.split(".", 1)[0]

    def filters(self, today):
        return dict(_fixed(self.params)(today))

    def part_filters(self, part, today):
        return {**self.filters(today), **_fixed(part.params)(today)}

    def link(self, params):
        path = reverse(self.url)
        return f"{path}?{urlencode(params)}" if params else path


@dataclass(frozen=True)
class RowSet:
    """One row per member (see the module's docstring)."""

    key: str
    label: str
    definition: str
    group: str
    query: object  # who may open the lists its rows link to: a ListQuery or Readers
    measure: Callable
    roles: tuple = ()
    capability: str = ""
    icon: str = "list-check"
    unit: str = "record"
    tone: str = "info"
    status: str = ""
    order: int = 100
    listed: Callable | None = None
    kind = "rows"

    @property
    def app(self):
        return self.key.split(".", 1)[0]


@dataclass(frozen=True)
class Statement:
    """A state in words with its time (see the module's docstring)."""

    key: str
    label: str
    definition: str
    group: str
    query: object  # who may open the page it links to: a ListQuery or Readers
    measure: Callable
    roles: tuple = ()
    capability: str = ""
    icon: str = "clock-history"
    tone: str = "warning"  # its tone when `alert`
    order: int = 100
    listed: Callable | None = None
    kind = "statement"

    @property
    def app(self):
        return self.key.split(".", 1)[0]


@dataclass(frozen=True)
class Panel:
    """A block of the laboratory's own figures drawn by its app's `template` from
    `measure(user, today)` -> a dict with at least "count" (zero when there is nothing to show);
    every number in it links to the list that shows those rows (the supervisor's receipt
    outcomes)."""

    key: str
    label: str
    definition: str
    group: str
    query: object  # who may open the lists it links to: a ListQuery or Readers
    measure: Callable
    template: str
    roles: tuple = ()
    capability: str = ""
    icon: str = "list-check"
    tone: str = "info"
    order: int = 100
    listed: Callable | None = None
    links: Callable | None = None  # (data) -> [(url, count)]: every number it shows, with its link
    linked_queries: tuple = ()  # additional lists that must also be readable
    kind = "panel"

    @property
    def app(self):
        return self.key.split(".", 1)[0]


_FIGURES = {}
_discovered = False


def register(figure):
    """Declare `figure`; its key must be new. Returns it."""
    if figure.tone not in STATUS:
        raise ValueError(f"Unknown dashboard tone {figure.tone!r}.")
    if figure.group not in GROUP_KEYS:
        raise ValueError(f"Unknown dashboard group {figure.group!r}.")
    unknown = set(figure.roles) - set(DASHBOARD_KEYS)
    if unknown:
        raise ValueError(f"Unknown dashboards {sorted(unknown)!r}.")
    if not figure.roles and not figure.capability:
        raise ValueError("A figure is shown on some role's dashboard or to a capability's holders.")
    if figure.key in _FIGURES and _FIGURES[figure.key] != figure:
        raise ValueError(f"Dashboard figure {figure.key!r} is declared twice.")
    parts = getattr(figure, "parts", ())
    if len({part.key for part in parts}) != len(parts):
        raise ValueError(f"Dashboard figure {figure.key!r} repeats a part.")
    _FIGURES[figure.key] = figure
    return figure


def figures():
    """Every declared figure of an installed app, in group and declared order."""
    global _discovered
    if not _discovered:
        autodiscover_modules("dashboard")
        _discovered = True
    return sorted(
        (figure for figure in _FIGURES.values() if figure.app in apps.app_configs),
        key=lambda figure: (GROUP_KEYS.index(figure.group), figure.order, figure.key),
    )


def available(roles):
    """The dashboards a person holding `roles` (accounts.roles.effective_roles) may open, in
    DASHBOARDS' order."""
    return [
        Dashboard(dashboard.key, dashboard.title)
        if dashboard.key == "billing" and not apps.is_installed("billing")
        else dashboard
        for dashboard in DASHBOARDS
        if dashboard.key in roles
    ]


def chosen(requested, saved, roles):
    """The dashboard to show: `requested` (the address's `?view=`) or else `saved` (the saved
    preference) when it is one of the person's, else their first. None for a person with no
    staff role."""
    mine = available(roles)
    by_key = {dashboard.key: dashboard for dashboard in mine}
    return by_key.get(requested) or by_key.get(saved) or (mine[0] if mine else None)


def shown_on(dashboard, roles, capabilities):
    """The figures `dashboard` shows a person holding `roles` and `capabilities`, each only when
    the person may open its list. A figure names the dashboards that show it (`roles`), needs
    the capability it names, or both: with a capability and no roles it is on every dashboard of
    the capability's holders."""
    return [
        figure
        for figure in figures()
        if (not figure.roles or dashboard.key in figure.roles)
        and (not figure.capability or figure.capability in capabilities)
        and figure.query.readable(roles, capabilities)
        and all(
            query.readable(roles, capabilities) for query in getattr(figure, "linked_queries", ())
        )
    ]


def _savepoint():
    return transaction.atomic() if connection.in_atomic_block else nullcontext()


def _plain_link(figure):
    """The list's own address, for a figure that could not be counted; None if even that fails."""
    try:
        return figure.link({})
    except Exception:
        return None


def count(figure, user, today):
    """The declaration as the page shows it (a Figure, RowSet or Statement), or with `failed`
    set when anything of it fails, each alone, in its own savepoint."""
    if figure.kind == "figure":
        return _count_figure(figure, user, today)
    shown = {
        "kind": figure.kind,
        "key": figure.key,
        "label": figure.label,
        "definition": figure.definition,
        "group": figure.group,
        "icon": figure.icon,
        "tone": figure.tone,
        "unit": getattr(figure, "unit", ""),
        "status": getattr(figure, "status", "") or STATUS[figure.tone],
        "count": None,
        "failed": False,
    }
    try:
        with _savepoint():
            measured = _resolved(figure.kind, figure.measure(user, today))
            if figure.kind == "panel":
                # Drawn here, inside the guard: a template or a link that fails while it is
                # drawn fails this panel alone (review round 3, S4).
                shown["html"] = render_to_string(figure.template, {"data": measured})
    except Exception as error:  # one declaration's failure must not take the page down
        logger.error(
            "Dashboard figure %s could not be counted (%s)", figure.key, type(error).__name__
        )
        shown["failed"] = True
        return shown
    if figure.kind == "rows":
        for row in measured["rows"]:
            for name in ("icon", "tone", "status", "unit"):
                row.setdefault(name, shown[name])
            row.setdefault("failed", False)
        shown["rows"] = measured["rows"]
        shown["folded"] = measured.get("folded")
        shown["notes"] = measured.get("notes", [])
        shown["notice"] = measured.get("notice", "")
        shown["count"] = sum(row["count"] for row in measured["rows"])
        # The largest row, which each row's bar is drawn against (the bar repeats the count).
        shown["max_count"] = max((row["count"] for row in measured["rows"]), default=0)
    elif figure.kind == "panel":
        shown["template"] = figure.template
        shown["data"] = measured
        shown["count"] = measured["count"]
        # Everything it shows (a table of earlier months too): the group's empty line reads it.
        shown["shows"] = measured.get("shows", measured["count"])
    else:
        shown.update(
            text=measured["text"],
            at=measured.get("at"),
            url=measured.get("url"),
            alert=bool(measured["alert"]),
        )
        shown["count"] = 1 if shown["alert"] else 0
    return shown


def _address(url):
    """`url` as text, resolved now (a reverse_lazy resolves when read): inside the declaration's
    guard, so an address that cannot be built fails that declaration alone, never the page."""
    return None if url is None else str(url)


def _resolved(kind, measured):
    """A copy of `measured` for this request with every address in it resolved to text: what the
    declaration keeps (a dictionary it reuses, a lazy address) is never changed, so the next
    request resolves it again (another script prefix, another reader)."""
    if kind == "rows":
        return {
            **measured,
            "rows": [
                {
                    **row,
                    "url": _address(row["url"]),
                    "parts": [
                        {**part, "url": _address(part["url"])} for part in row.get("parts", ())
                    ],
                }
                for row in measured["rows"]
            ],
            "folded": (
                {**measured["folded"], "url": _address(measured["folded"]["url"])}
                if measured.get("folded")
                else None
            ),
        }
    if kind == "statement":
        return {**measured, "url": _address(measured.get("url"))}
    return measured


def _all_zero(shown):
    """Whether everything `shown` counts is zero: its count, every part beside it, every row."""
    if shown["count"] != 0 or shown.get("shows"):
        return False
    if any(part["count"] for part in shown.get("parts", ())):
        return False
    return not any(
        row["count"] or any(part["count"] for part in row.get("parts", ()))
        for row in shown.get("rows", ())
    )


def _totals(figure, user, today):
    """(totals, parts) of a Figure: its count, each part's and its oldest date, with each part's
    link; from the list's rows in one aggregate query, or from its `measure`."""
    params = figure.filters(today)
    parts = []
    if figure.measure is not None:
        measured = figure.measure(user, today)
        totals = {"count": measured["count"], "oldest": measured.get("oldest")}
        for index, part in enumerate(figure.parts):
            totals[f"part_{index}"] = measured["parts"][part.key]
            parts.append((index, part, figure.link(figure.part_filters(part, today))))
        return totals, parts
    rows = figure.query.filtered(user, params)
    total = Count("pk", distinct=True)
    if figure.enabled is not None:
        # A missing rule gives NULL. A configured queue with no work gives zero.
        # Evaluate the predicate and the rows in the same statement.
        total = Case(When(figure.enabled(), then=total))
    totals = {"count": total}
    for index, part in enumerate(figure.parts):
        part_params = figure.part_filters(part, today)
        subset = figure.query.filtered(user, part_params)
        totals[f"part_{index}"] = Count(
            "pk", distinct=True, filter=Q(pk__in=subset.order_by().values("pk"))
        )
        parts.append((index, part, figure.link(part_params)))
    if figure.oldest:
        totals["oldest"] = Min(figure.oldest)
    return rows.order_by().aggregate(**totals), parts


def _count_figure(figure, user, today):
    shown = {
        "kind": "figure",
        "key": figure.key,
        "label": figure.label,
        "definition": figure.definition,
        "group": figure.group,
        "url": None,
        "icon": figure.icon,
        "unit": figure.unit,
        "tone": figure.tone,
        "status": figure.status or STATUS[figure.tone],
        "oldest_label": figure.oldest_label,
        "count": None,
        "oldest_at": None,
        "parts": [],
        "failed": False,
    }
    try:
        with _savepoint():
            url = figure.link(figure.filters(today))
            totals, parts = _totals(figure, user, today)
    except Exception as error:  # one figure's failure must not take the page down
        # The type only: a database error's text can carry the values of the query.
        logger.error(
            "Dashboard figure %s could not be counted (%s)", figure.key, type(error).__name__
        )
        shown["failed"] = True
        shown["url"] = _plain_link(figure)
        return shown
    if figure.enabled is not None and totals["count"] is None:
        return None
    shown["url"] = url
    shown["count"] = totals["count"]
    oldest = totals.get("oldest")
    shown["oldest_at"] = oldest
    shown["date_only"] = isinstance(oldest, date) and not isinstance(oldest, datetime)
    shown["parts"] = [
        {"key": part.key, "label": part.label, "count": totals[f"part_{index}"], "url": link}
        for index, part, link in parts
    ]
    return shown


def _blocks(members):
    """A group's figures as the page draws them, in their order: each RowSet as a table of its
    members ("rows"), each Panel full width on its own ("panel"), and each run of the other
    figures as one set of tiles ("tiles")."""
    blocks = []
    for row in members:
        kind = row["kind"] if row["kind"] in ("rows", "panel") else "tiles"
        if kind == "tiles" and blocks and blocks[-1]["kind"] == "tiles":
            blocks[-1]["figures"].append(row)
        else:
            blocks.append({"kind": kind, "figures": [row]})
    return blocks


def counted(dashboard, user, roles, capabilities, today):
    """The groups of `dashboard` for this person, each with its counted figures (also as the
    blocks the page draws, see _blocks) and whether all are zero, in GROUPS' order; groups with
    no figure are left out. With the time counted."""
    at = timezone.now()
    rows = [
        row
        for figure in shown_on(dashboard, roles, capabilities)
        if (row := count(figure, user, today)) is not None
    ]
    groups = []
    for group in GROUPS:
        members = [row for row in rows if row["group"] == group.key]
        if members:
            groups.append(
                {
                    "key": group.key,
                    "title": group.title,
                    "empty": group.empty,
                    "figures": members,
                    "blocks": _blocks(members),
                    "clear": all(_all_zero(row) for row in members),
                }
            )
    return {"counted_at": at, "groups": groups, "figures": rows}
