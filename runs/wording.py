"""What a run's own page and its forms say of a run, in the person's language (core.language): its
layout, the range and outcome of a control value, an order that can be added, a result line and the
value saved on it, why it cannot be accepted yet, why an order came off it and its history. In
English these are the words of runs.models, which the run sheet, still in English, shows, and of
results.forms and results.display. Names, codes, values, units and reasons stay as recorded, each
set apart so that it keeps its order right to left."""

from django.utils.html import format_html, format_html_join
from django.utils.translation import get_language_bidi, gettext, ngettext, pgettext, pgettext_lazy
from django.utils.translation import gettext_lazy as _

from accessions.days import laboratory_date
from accessions.wording import PRIORITY_NAMES
from core.templatetags.interface_language import in_order

from .models import SHAPES, Decision, Layout, Outcome, plain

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


def isolated(text):
    """`text` set apart where markup cannot do it: an option of a list, a tab's title or a field's
    spoken name. Left to right it needs nothing."""
    return f"\u2066{text}\u2069" if get_language_bidi() else text


def layout_name(layout, *, mark=in_order):
    """A Layout as its label words it; a plate's rows × columns keep their order."""
    if layout not in SHAPES:
        return gettext("No plate: numbered positions")
    rows, columns = SHAPES[layout]
    return format_html(
        gettext("{wells}-well plate ({size})"),
        wells=rows * columns,
        size=mark(f"{rows} × {columns}"),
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


def layout_choices():
    return [(layout, layout_name(layout, mark=isolated)) for layout in Layout]


def specimen_name(specimen):
    """A specimen's code as Specimen.display_code words it."""
    code = in_order(specimen.code)
    if not specimen.is_demonstration:
        return code
    return format_html("{} {}", code, gettext("(demonstration)"))


def specimen_text(specimen):
    """The same as plain text, set apart where markup cannot do it."""
    code = isolated(specimen.code)
    return f"{code} {gettext('(demonstration)')}" if specimen.is_demonstration else code


def line_help(component):
    """What a numeric result line takes, as results.forms.places_help words it: its unit and how
    many decimal places it reports; and that the reading's own signs belong to it."""
    places = component.decimals or 0
    if places:
        text = ngettext("up to %(count)d decimal place", "up to %(count)d decimal places", places)
        reported = text % {"count": places}
    else:
        reported = gettext("whole number")
    if component.unit_symbol:
        text = gettext("{unit}, {number}")
        reported = format_html(text, unit=in_order(component.unit_symbol), number=reported)
    signs = gettext("Include a minus sign, {below} or {above} when shown on the reading.")
    signs = format_html(signs, below=in_order("<"), above=in_order(">"))
    return format_html(gettext("{help}. {signs}"), help=reported, signs=signs)


def cell_name(line, cell):
    """The spoken name of a cell of runs.entry.Column: its line, place and specimen."""
    return gettext("{line} for {place}, {specimen}").format(
        line=isolated(line.name),
        place=isolated(cell.reference),
        specimen=specimen_text(cell.order.specimen),
    )


def value_name(result):
    """A saved result as results.display.value_label words it."""
    if result.not_done_reason:
        text = format_html(gettext("Not done: {reason}"), reason=apart(result.not_done_reason))
    elif result.unit_symbol:
        text = in_order(f"{result.value_text} {result.unit_symbol}")
    else:
        text = apart(result.value_text)
    if not result.is_demo:
        return text
    return format_html("{} {}", text, gettext("(demonstration value)"))


def removal_titles(row):
    """The title of the form that takes the Position `row` off its run, as plain text for the tab,
    and the same as a heading, each with the records in it set apart."""
    if row.control:
        text = gettext("Remove {control}")
        plain_title = text.format(control=isolated(row.control))
        return plain_title, format_html(text, control=apart(row.control))
    text = gettext("Remove {test} on {specimen}")
    test, specimen = row.order.test_code, row.order.specimen
    return (
        text.format(test=isolated(test), specimen=specimen_text(specimen)),
        format_html(text, test=in_order(test), specimen=specimen_name(specimen)),
    )


def order_name(order):
    """An open order (accessions.order_selectors.open_orders) as the form that adds orders to a run
    lists it: its specimen, animal, group or pool with the species, priority and receipt. One
    element holds it all, because a checkbox's label is a flex box on a phone."""
    subject = order.specimen.subject
    species = apart(subject.species_name)
    if subject.is_pool:
        label = gettext("Pool %(number)s") % {"number": isolated(subject.number)}
    else:
        label = subject.label
    subject_name = format_html("{} ({})", apart(label), species) if label else species
    received = format_html(
        gettext("received {day} ({days} d)"),
        day=format_html(
            '<span class="vr-id-text text-nowrap">{}</span>',
            laboratory_date(order.accession.received_at).isoformat(),
        ),
        days=order.days_waiting,
    )
    parts = (
        specimen_name(order.specimen),
        subject_name,
        PRIORITY_NAMES[order.priority],
        received,
    )
    joined = format_html_join(" · ", "{}", ((part,) for part in parts))
    return format_html("<span>{}</span>", joined)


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
