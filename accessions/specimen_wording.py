"""What a specimen's own page says of it, in the person's language (core.language): its kind,
condition on arrival and receipt decision, its source, its orders, its history, and what the page
confirms or refuses after one of its forms. The forms of a received, a derived and a pooled specimen
and the bench's Receipt decisions page take their words here too; those that order tests are still
in English. In English these are the words of the models. Identifiers, names, specimen types,
reasons and every text staff wrote stay as recorded, each set apart so that it keeps its order right
to left."""

from django.template.loader import render_to_string
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.utils.html import format_html
from django.utils.safestring import mark_safe
from django.utils.translation import gettext, gettext_noop, ngettext, pgettext, pgettext_lazy
from django.utils.translation import gettext_lazy as _

from catalog.models import SpecimenType
from core.history import changes_basis
from core.models import AuditEvent
from core.templatetags.interface_language import in_order
from runs.wording import apart, isolated, specimen_name, specimen_text

from .models import COLLECTION_BASIS_FIELDS
from .pool_models import original_receipt
from .specimen_models import ContainerProblem, CoolantState, DerivedKind
from .wording import DECISION_NAMES, worded_subject

COOLANT_NAMES = {
    CoolantState.NONE: _("No coolant (ambient)"),
    CoolantState.COLD: _("Cold packs, still cold"),
    CoolantState.WARM: _("Cold packs, warm"),
    CoolantState.DRY_ICE: _("Dry ice present"),
    CoolantState.DRY_ICE_GONE: _("Dry ice gone"),
}
PROBLEM_NAMES = {
    ContainerProblem.BROKEN: pgettext_lazy("container problem", "Broken"),
    ContainerProblem.LEAKED: pgettext_lazy("container problem", "Leaked"),
    ContainerProblem.UNLABELLED: pgettext_lazy("container problem", "Unlabelled"),
    ContainerProblem.WRONG_TUBE: pgettext_lazy("container problem", "Wrong tube"),
}
KIND_NAMES = {
    DerivedKind.ALIQUOT: pgettext_lazy("derived specimen", "Aliquot"),
    DerivedKind.CASSETTE: pgettext_lazy("derived specimen", "Tissue cassette"),
    DerivedKind.BLOCK: pgettext_lazy("derived specimen", "Tissue block"),
    DerivedKind.SLIDE: pgettext_lazy("derived specimen", "Slide"),
    DerivedKind.ISOLATE: pgettext_lazy("derived specimen", "Culture isolate"),
    DerivedKind.EXTRACT: pgettext_lazy("derived specimen", "Nucleic acid extract"),
}
FIELD_NAMES = {
    "kind": pgettext_lazy("derived specimen", "Kind"),
    "made_on": _("Date made"),
    "animal": _("Animal"),
    "group": pgettext_lazy("animal group", "Group"),
    "specimen_type_code": _("Specimen type"),
    "containers": _("Containers"),
    "collected_on": _("Collection date"),
    "coolant_state": _("Coolant on arrival"),
    "container_problems": _("Container problems"),
    "decision": _("Decision"),
    "deviation": pgettext_lazy("specimen", "Deviation"),
    "client_consulted": _("Client consulted"),
    "client_asked": _("Client asked for testing to go ahead"),
    "report_statement": _("Statement for the report"),
    "rejection_reason_label": _("Reason for rejecting"),
    "rejection_note": _("Note on the rejection"),
}
EVENT_NAMES = {
    "specimen.derived": _("Derived specimen recorded"),
    "specimen.derived_corrected": _("Derived specimen corrected"),
    "specimen.added": _("Specimen recorded"),
    "specimen.pool_recorded": _("Pool membership recorded"),
    "specimen.pool_corrected": _("Pool membership corrected"),
    "specimen.decided": _("Decision recorded"),
    "specimen.corrected": _("Specimen corrected"),
}
CORRECTIONS = ("specimen.corrected", "specimen.derived_corrected")

# What the page confirms (accessions.specimen_views, derived_views and pool_views).
RECORDED = gettext_noop("Specimen {specimen} recorded: {decision}.")  # on the bench's page
DERIVED_RECORDED = gettext_noop("Derived specimen {specimen} recorded.")
DERIVED_CORRECTED = gettext_noop("Derived specimen {specimen} corrected.")
POOL_RECORDED = gettext_noop("Pool membership recorded for {specimen}.")


def confirmed(text, specimen):
    """One of the confirmations above, naming `specimen`."""
    return format_html(gettext(text), specimen=specimen_name(specimen))


def recorded(specimen):
    """What the bench's page says once `specimen` is recorded."""
    return format_html(
        gettext(RECORDED),
        specimen=specimen_name(specimen),
        decision=DECISION_NAMES[specimen.decision],
    )


def decision_confirmed(specimen):
    """What the page says once `specimen` is decided."""
    return format_html(
        pgettext("specimen decision", "{specimen}: {decision}."),
        specimen=specimen_name(specimen),
        decision=DECISION_NAMES[specimen.decision],
    )


# --- The page -----------------------------------------------------------------------------------


def worded_specimen(specimen):
    """`specimen` with the names its page shows: name (its identifier), kind_name for a derived
    specimen, and for a received one decision_name, coolant_name and problem_names."""
    specimen.name = specimen_name(specimen)
    if specimen.parent_id is not None:
        specimen.kind_name = KIND_NAMES[specimen.kind]
    else:
        specimen.decision_name = DECISION_NAMES[specimen.decision]
        specimen.coolant_name = COOLANT_NAMES.get(specimen.coolant_state, "")
        specimen.problem_names = [
            PROBLEM_NAMES.get(value, value) for value in specimen.container_problems
        ]
    return specimen


def worded_lineage(lineage):
    """`lineage` (specimen_selectors.SpecimenLineage) with every specimen in it worded."""
    for specimen in (lineage.specimen, *lineage.ancestors, *lineage.children):
        worded_specimen(specimen)
    return lineage


def page_titles(specimen):
    """The page's title as plain text, for the tab, and as a heading."""
    return specimen_text(specimen), specimen_name(specimen)


def form_titles(text, **named):
    """The title `text` of a form as plain text, for the tab, and as a heading. `named` is the
    specimen or the accession number in it, set apart in both."""
    ((name, record),) = named.items()
    if name == "specimen":
        plain, marked = specimen_text(record), specimen_name(record)
    else:
        plain, marked = isolated(record), in_order(record)
    return gettext(text).format(**{name: plain}), format_html(gettext(text), **{name: marked})


def worded_card(specimen):
    """`specimen` as its card on the bench's Receipt decisions page shows it: worded, with its
    animal's or group's signalment and subject_name."""
    worded_specimen(specimen)
    subject = worded_subject(specimen.subject)
    if subject.is_pool:
        text = gettext("Pool %(number)s") % {"number": isolated(subject.number)}
        specimen.subject_name = apart(text)
    else:
        specimen.subject_name = in_order(subject.label)
    return specimen


def member_text(specimen):
    """`specimen` as a pool's forms offer it, worded as pool_selectors.member_choices labels it:
    its identifier, its animal's number, its row on a many-animal receipt and its species."""
    subject = specimen.subject
    parts = [specimen_text(specimen), isolated(subject.number)]
    row = original_receipt(specimen, subject)
    if row is not None:
        reference = isolated(row.reference)
        tube = pgettext("receipt", "Tube %(reference)s") % {"reference": reference}
        parts.append(tube if row.is_tube else reference)
    return " · ".join([*parts, isolated(subject.species_name)])


def source_decision(received, url):
    """The receipt decision a derived specimen follows, with the received specimen it is on."""
    values = {"specimen": received, "decision_name": received.decision_name, "plain": True}
    # The template's own output, without its line end.
    pill = mark_safe(render_to_string("accessions/_decision.html", values).strip())
    link = format_html('<a class="vr-id vr-id-wrap" href="{}">{}</a>', url, specimen_name(received))
    return format_html(
        pgettext("specimen decision", "{decision} on {specimen}"), decision=pill, specimen=link
    )


def decided(specimen):
    """When `specimen` was decided, and by whom; None while it is not."""
    if not specimen.decided_at:
        return None
    at = timezone.localtime(specimen.decided_at)
    person = specimen.decided_by
    return format_html(
        pgettext("specimen decision", "{time} by {person}"),
        time=format_html(
            '<time datetime="{}">{}</time>', at.isoformat(), at.strftime("%Y-%m-%d %H:%M")
        ),
        person=apart(person.get_full_name() or person.get_username()),
    )


# --- History ------------------------------------------------------------------------------------


def _value(name, value):
    if value is None or value == "" or value == []:
        return "—"
    if isinstance(value, bool):
        return gettext("Yes") if value else gettext("No")
    names = {"kind": KIND_NAMES, "coolant_state": COOLANT_NAMES, "decision": DECISION_NAMES}
    if name in names:
        return str(names[name].get(value, value))
    if name == "container_problems":
        return gettext(", ").join(str(PROBLEM_NAMES.get(item, item)) for item in value)
    if name == "collected_on":
        day = parse_date(value) if isinstance(value, str) else None
        return day.isoformat() if day else value
    return value


def _type_name(state, names):
    """A specimen type as an event names it: by the name it had then, which the event keeps; an
    event written before names were kept shows the type's current name (`names`, by code)."""
    code = state.get("specimen_type_code")
    if code is None:
        return "—"
    return state.get("specimen_type_name") or names.get(code, code)


def _changes(before, after, names):
    """What a change moved a specimen from and to, field by field."""
    changes = []
    for name, label in FIELD_NAMES.items():
        if name not in after or before.get(name) == after.get(name):
            continue
        if name in ("animal", "group") and name not in before:
            previous = before.get("group") or before.get("animal")
            if previous:
                changes.append((gettext("Animal or group"), previous, after[name]))
                continue
        pair = [_value(name, before.get(name)), _value(name, after.get(name))]
        if name == "specimen_type_code":
            pair = [_type_name(state, names) for state in (before, after)]
        changes.append((str(label), *pair))
    return changes


def _detail(event, specimen, parent, names):
    """The line under an event that is not a change of fields; None for one that is."""
    after = event.after or {}
    if event.action == "specimen.added":
        return format_html(
            pgettext("specimen decision", "{specimen}: {decision}."),
            specimen=specimen_name(specimen),
            decision=_value("decision", after.get("decision")),
        )
    if event.action in ("specimen.pool_recorded", "specimen.pool_corrected"):
        count = len(after["members"])
        text = ngettext(
            "Membership {number} · {count} member specimen.",
            "Membership {number} · {count} member specimens.",
            count,
        )
        return format_html(text, number=after["number"], count=count)
    if event.action == "specimen.derived":
        return format_html(
            gettext("{kind} of {specimen}, made {day}. Specimen type: {type}."),
            kind=_value("kind", after.get("kind")),
            specimen=specimen_name(parent),
            day=in_order(after.get("made_on")),
            type=apart(_type_name(after, names)),
        )
    return None


def specimen_history(specimen, parent):
    """The entries of `specimen`'s History panel, oldest first. `parent` is what a derived specimen
    was made from."""
    events = (
        AuditEvent.objects.filter(object_type="accessions.specimen", object_id=str(specimen.pk))
        .select_related("actor")
        .order_by("occurred_at", "pk")
    )
    names = dict(SpecimenType.objects.values_list("code", "name"))
    entries = []
    for event in events:
        before, after = event.before or {}, event.after or {}
        changed = event.action in (*CORRECTIONS, "specimen.decided")
        entries.append(
            {
                "title": EVENT_NAMES.get(event.action, event.action),
                "action": event.action,
                "at": event.occurred_at,
                "actor": event.actor,
                "reason": event.reason,
                "changes": _changes(before, after, names) if changed else [],
                "detail": _detail(event, specimen, parent, names),
                "interval_basis": event.action in CORRECTIONS
                and changes_basis(before, after, COLLECTION_BASIS_FIELDS),
            }
        )
    return entries
