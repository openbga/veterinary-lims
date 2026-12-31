"""What the pages and the forms of identifiers of other systems and of those systems say, in the
person's language (core.language): the record an identifier is on, who added and ended it and when,
the line above each form, the rows of Find by identifier and the history of an identifier and of a
system. In English these are the words of services.record_label, which the history stores and
what an accession's or a specimen's page confirms (both still in English) use. Identifiers, numbers,
the names of systems and their schemes, names of people and reasons stay as entered, each set apart
so that it keeps its order right to left."""

from django.template.loader import render_to_string
from django.utils.html import format_html
from django.utils.safestring import mark_safe
from django.utils.translation import gettext, pgettext, pgettext_lazy
from django.utils.translation import gettext_lazy as _

from core.models import AuditEvent
from core.templatetags.interface_language import in_order
from runs.wording import apart, isolated, specimen_name, specimen_text

from .models import RecordKind
from .templatetags.external_identifiers import lab_zone

RECORD_NAMES = {
    RecordKind.ACCESSION: pgettext_lazy("external identifier", "Accession {number}"),
    RecordKind.ANIMAL: pgettext_lazy("external identifier", "Animal {number}"),
    RecordKind.SPECIMEN: pgettext_lazy("external identifier", "Specimen {number}"),
}
RECORD_KINDS = {
    RecordKind.ACCESSION: _("Accession"),
    RecordKind.ANIMAL: _("Animal"),
    RecordKind.SPECIMEN: _("Specimen"),
}
SYSTEM_ACTIVE = pgettext_lazy("external system", "Active")
SYSTEM_RETIRED = pgettext_lazy("external system", "Retired")
EVENT_NAMES = {
    "external_identifier.added": _("Identifier added"),
    "external_identifier.corrected": _("Identifier corrected"),
    "external_identifier.ended": _("Identifier ended"),
    "externalsystem.created": _("System added"),
    "externalsystem.updated": _("System changed"),
}


def _number(kind, record):
    return specimen_name(record) if kind == RecordKind.SPECIMEN else in_order(record.number)


def _named(kind, number):
    return format_html(str(RECORD_NAMES[kind]), number=number)


def record_name(kind, record):
    """The record as services.record_label shows it to a person."""
    return _named(kind, _number(kind, record))


def record_text(kind, record):
    """The same as plain text, set apart where markup cannot do it: a tab's title, a refusal."""
    specimen = kind == RecordKind.SPECIMEN
    number = specimen_text(record) if specimen else isolated(record.number)
    return str(RECORD_NAMES[kind]).format(number=number)


def number_link(kind, record, url):
    """The record's number, linked to its own page. A demonstration specimen's mark may go to the
    next line, its code may not; both are in one span, as a phone's cell lays out a link's parts
    apart and would drop the space between them."""
    specimen = kind == RecordKind.SPECIMEN
    number = format_html(
        '<span class="vr-id">{}</span>', record.code if specimen else record.number
    )
    if specimen and record.is_demonstration:
        number = format_html("<span>{} {}</span>", number, gettext("(demonstration)"))
    return format_html('<a href="{}">{}</a>', url, number)


def record_link(kind, record, url):
    """The record with its number linked to its own page."""
    return _named(kind, number_link(kind, record, url))


def add_titles(kind, record):
    """The title of the form that adds an identifier to `record`, as plain text for the tab, and
    the same as a heading."""
    text = gettext("Add external identifier to {record}")
    return (
        text.format(record=record_text(kind, record)),
        format_html(text, record=record_name(kind, record)),
    )


def page_titles(identifier, kind, record):
    """The title of the identifier's own page, as plain text for the tab, and the same as a heading.
    Never its value, which can name a person's visit: it is in the facts."""
    text = gettext("{scheme} on {record}")
    scheme = identifier.system.scheme
    return (
        text.format(scheme=isolated(scheme), record=record_text(kind, record)),
        format_html(text, scheme=in_order(scheme), record=record_name(kind, record)),
    )


def about_new(kind, record):
    """The line above the form that adds an identifier to `record`."""
    return format_html(
        gettext(
            "On {record}. Type the identifier exactly as the other system writes it; it is never "
            "fetched from that system."
        ),
        record=record_name(kind, record),
    )


def _value(identifier):
    value = format_html('<span class="vr-id">{}</span>', identifier.value)
    if not identifier.demonstration:
        return value
    label = {"label": gettext("Demonstration value"), "tone": "neutral", "plain": True}
    # The template's own output, without the line end that would come before a comma.
    mark = mark_safe(render_to_string("includes/status.html", label).strip())
    return format_html("{} {}", value, mark)


def about_identifier(identifier, kind, record):
    """The line above the forms that correct and end `identifier`: what never changes."""
    return format_html(
        gettext(
            "{identifier}, {system}, on {record}. Its system and record never change: to move it, "
            "end it and add it to the right record."
        ),
        identifier=_value(identifier),
        system=apart(identifier.system),
        record=record_name(kind, record),
    )


def when_by(moment, person):
    """The laboratory's day and time of `moment`, and who."""
    at = lab_zone(moment)
    return format_html(
        pgettext("external identifier", "{time} by {person}"),
        time=format_html(
            '<time datetime="{}">{}</time>',
            at.isoformat(),
            at.strftime("%Y-%m-%d %H:%M"),
        ),
        person=apart(person.get_full_name() or person.get_username()),
    )


def identifier_history(identifier, kind, record):
    """The entries of the History panel of `identifier`, oldest first."""
    events = (
        AuditEvent.objects.filter(
            object_type="external_ids.externalidentifier", object_id=str(identifier.pk)
        )
        .select_related("actor")
        .order_by("occurred_at", "pk")
    )
    entries = []
    for event in events:
        before, after = event.before or {}, event.after or {}
        changes, detail = [], None
        if event.action == "external_identifier.corrected":
            earlier, now = before.get("value") or "—", after.get("value") or "—"
            changes.append((gettext("Identifier"), earlier, now))
        if event.action == "external_identifier.added":
            # The record as the page shows it (a demonstration specimen with its label); the
            # stored payload names it plainly. An identifier never moves to another record.
            detail = format_html(
                pgettext("external identifier", "{identifier} on {record}."),
                identifier=in_order(after.get("value")),
                record=record_name(kind, record),
            )
        entries.append(
            {
                "title": EVENT_NAMES.get(event.action, event.action),
                "action": event.action,
                "at": lab_zone(event.occurred_at),  # the laboratory's day and time
                "actor": event.actor,
                "reason": event.reason,
                "changes": changes,
                "detail": detail,
            }
        )
    return entries


def _yes_or_no(value):
    return gettext("Yes") if value else gettext("No")


def system_history(system):
    """The entries of the History panel of `system`, oldest first. Its name and scheme stay as
    recorded."""
    events = (
        AuditEvent.objects.filter(
            object_type="external_ids.externalsystem", object_id=str(system.pk)
        )
        .select_related("actor")
        .order_by("occurred_at", "pk")
    )
    entries = []
    for event in events:
        before, after = event.before or {}, event.after or {}
        changes = []
        if event.action == "externalsystem.updated":
            for field, label, shown in (
                ("name", pgettext("external system", "Name"), str),
                ("scheme", pgettext("external identifier", "Scheme"), str),
                ("is_active", SYSTEM_ACTIVE, _yes_or_no),
            ):
                if before.get(field) != after.get(field):
                    changes.append((label, shown(before.get(field)), shown(after.get(field))))
        entries.append(
            {
                "title": EVENT_NAMES.get(event.action, event.action),
                "action": event.action,
                "at": lab_zone(event.occurred_at),  # the laboratory's day and time
                "actor": event.actor,
                "reason": event.reason,
                "changes": changes,
            }
        )
    return entries
