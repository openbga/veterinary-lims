"""What a run's own page says of a run, in the person's language (core.language): its layout, the
range and outcome of a control value, why it cannot be accepted yet, why an order came off it and
its history. In English these are the words of runs.models, which the forms and the run sheet,
still in English, show. Names, codes, values, units and reasons stay as recorded, each set apart so
that it keeps its order right to left."""

from django.utils.html import format_html
from django.utils.translation import gettext, ngettext, pgettext, pgettext_lazy
from django.utils.translation import gettext_lazy as _

from core.templatetags.interface_language import in_order

from .models import SHAPES, Decision, Outcome, plain

OUTCOME_NAMES = {
    Outcome.WITHIN: pgettext_lazy("control value", "Within range"),
    Outcome.OUTSIDE: pgettext_lazy("control value", "Outside range"),
    Outcome.NOT_EVALUATED: pgettext_lazy("control value", "No range set"),
}
EVENT_NAMES = {
    "run.created": _("Run set up"),
    "run.orders_added": _("Orders added"),
    "run.control_added": _("Control added"),
    "run.position_removed": _("Removed from the run"),
    "run.controls_recorded": _("Control values recorded"),
    "run.accepted": _("Run accepted"),
    "run.rejected": _("Run rejected"),
}


def apart(text):
    """A recorded name or reason, set apart from the sentence around it."""
    return format_html("<bdi>{}</bdi>", text)


def layout_name(layout):
    """A Layout as its label words it; a plate's rows × columns keep their order."""
    if layout not in SHAPES:
        return gettext("No plate: numbered positions")
    rows, columns = SHAPES[layout]
    return format_html(
        gettext("{wells}-well plate ({size})"),
        wells=rows * columns,
        size=in_order(f"{rows} × {columns}"),
    )


def range_name(low, high, unit):
    """A range as runs.models.range_text words it, with the unit after its last value; "" without
    limits."""

    def value(limit, *, last=True):
        return in_order(f"{plain(limit)} {unit.symbol}" if unit and last else plain(limit))

    if low is not None and high is not None:
        text = pgettext("control range", "{low} to {high}")
        return format_html(text, low=value(low, last=False), high=value(high))
    if low is not None:
        return format_html(pgettext("control range", "at least {low}"), low=value(low))
    if high is not None:
        return format_html(pgettext("control range", "at most {high}"), high=value(high))
    return ""


def worded_removals(run, rows):
    """The positions `rows` taken off `run`, each with reason_shown, why: as the person wrote it
    or, for an order the rejection took off (acceptance.decide_run times both alike), that the run
    was rejected and why."""
    for row in rows:
        row.reason_shown = apart(row.removed_reason)
        if run.decision == Decision.REJECTED and row.order_id and row.removed_at == run.decided_at:
            row.reason_shown = format_html(
                gettext("Run {run} was rejected: {reason}"),
                run=in_order(run.number),
                reason=apart(run.decision_reason),
            )
    return rows


def event_detail(action, after):
    """The line under a history entry: how many orders or values, or what is at which position."""
    orders = len(after.get("orders") or [])
    if action == "run.created":
        text = ngettext("%(count)d order gathered", "%(count)d orders gathered", orders)
    elif action == "run.orders_added":
        text = ngettext("%(count)d order added", "%(count)d orders added", orders)
    elif action == "run.rejected":
        text = ngettext(
            "%(count)d order taken off the run", "%(count)d orders taken off the run", orders
        )
    elif action == "run.controls_recorded":
        values = len(after.get("readings") or [])
        return ngettext("%(count)d value", "%(count)d values", values) % {"count": values}
    elif action in ("run.control_added", "run.position_removed"):
        position = after.get("position")
        if not after.get("control"):
            return gettext("Order at position %(position)s") % {"position": position}
        text = gettext("{control} at position {position}")
        return format_html(text, control=apart(after["control"]), position=position)
    else:
        return ""
    return text % {"count": orders}
