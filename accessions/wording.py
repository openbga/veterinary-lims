"""An accession's status, purpose and priority, a specimen's receipt decision, an order's status and
a subject's signalment as a translated page names them, in the person's language (core.language):
the staff Accessions and Specimens lists, section worklists, a section's result entry list, a hold's
orders, Pathology cases, Send-outs (worded_subject), Report deliveries (from a released copy,
worded_copy) and the filters of Review results and Returned results, and the status in the client
portal (reports.portal). Pages that are still in English show the model's own labels, and so do
history and the audit trail. In English the two are the same words."""

import re

from django.utils.html import format_html
from django.utils.translation import gettext_lazy as _
from django.utils.translation import npgettext, pgettext, pgettext_lazy

from animals.models import GroupKind
from animals.vocabulary import AgeUnit, Sex, age_parts
from core.templatetags.interface_language import frame_code

from .models import Priority, Purpose, Status
from .order_models import OrderStatus
from .specimen_models import Decision

STATUS_NAMES = {
    Status.RECEIVED: pgettext_lazy("accession status", "Received"),
    Status.IN_PROGRESS: pgettext_lazy("accession status", "In progress"),
    Status.PRELIMINARY: pgettext_lazy("accession status", "Preliminary"),
    Status.FINAL: pgettext_lazy("accession status", "Final"),
    Status.AMENDED: pgettext_lazy("accession status", "Amended"),
    Status.CANCELLED: pgettext_lazy("accession status", "Cancelled"),
}
PURPOSE_NAMES = {
    Purpose.DIAGNOSTIC: pgettext_lazy("purpose of testing", "Diagnostic"),
    Purpose.REGULATORY: pgettext_lazy("purpose of testing", "Regulatory"),
    Purpose.SURVEILLANCE: pgettext_lazy("purpose of testing", "Surveillance"),
    Purpose.RESEARCH: pgettext_lazy("purpose of testing", "Research"),
    Purpose.EXPORT: pgettext_lazy("purpose of testing", "Export"),
    Purpose.OTHER: pgettext_lazy("purpose of testing", "Other"),
}
PRIORITY_NAMES = {
    Priority.ROUTINE: pgettext_lazy("priority", "Routine"),
    Priority.STAT: _("STAT"),
}
DECISION_NAMES = {
    Decision.PENDING: pgettext_lazy("specimen decision", "Not decided yet"),
    Decision.ACCEPTED: pgettext_lazy("specimen decision", "Accepted"),
    Decision.DEVIATION: pgettext_lazy("specimen decision", "Accepted with a deviation"),
    Decision.REJECTED: pgettext_lazy("specimen decision", "Rejected"),
}
# The statuses a worklist shows (order_models.OPEN_STATUSES).
OPEN_ORDER_NAMES = {
    OrderStatus.ORDERED: pgettext_lazy("order status", "Ordered"),
    OrderStatus.IN_PROGRESS: pgettext_lazy("order status", "In progress"),
}
# Those of a case until its sign-out (results.pathology_selectors.open_cases). A reviewed necropsy
# order says instead whether its findings or its summary are signed.
OPEN_CASE_NAMES = {
    **OPEN_ORDER_NAMES,
    OrderStatus.COMPLETE: pgettext_lazy("order status", "Complete"),
}
ORDER_NAMES = {
    **OPEN_CASE_NAMES,
    OrderStatus.REVIEWED: pgettext_lazy("order status", "Reviewed"),
    OrderStatus.CANCELLED: pgettext_lazy("order status", "Cancelled"),
}
# A subject's signalment tags ({% signalment translated=True %}).
SEX_NAMES = {
    Sex.MALE: pgettext_lazy("animal sex", "Male"),
    Sex.FEMALE: pgettext_lazy("animal sex", "Female"),
    Sex.MALE_CASTRATED: pgettext_lazy("animal sex", "Castrated male"),
    Sex.FEMALE_SPAYED: pgettext_lazy("animal sex", "Spayed female"),
    Sex.UNKNOWN: pgettext_lazy("animal sex", "Sex unknown"),
}
GROUP_KIND_NAMES = {
    GroupKind.HERD: pgettext_lazy("animal group", "Herd"),
    GroupKind.FLOCK: pgettext_lazy("animal group", "Flock"),
    GroupKind.PEN: pgettext_lazy("animal group", "Pen"),
    GroupKind.TANK: pgettext_lazy("animal group", "Tank"),
    GroupKind.LOT: pgettext_lazy("animal group", "Lot"),
    GroupKind.OTHER: pgettext_lazy("animal group", "Other"),
}


def worded(rows):
    """The accessions `rows`, each with the names a translated list shows: status_name,
    purpose_name and priority_name."""
    for row in rows:
        row.status_name = STATUS_NAMES[row.status]
        row.purpose_name = PURPOSE_NAMES[row.purpose]
        row.priority_name = PRIORITY_NAMES[row.priority]
    return rows


def worded_specimens(rows):
    """The received specimens `rows`, each with decision_name, the name a translated list shows."""
    for row in rows:
        row.decision_name = DECISION_NAMES[row.decision]
    return rows


def worded_open_orders(rows):
    """The open orders `rows`, each with status_name, the name a translated worklist shows."""
    for row in rows:
        row.status_name = OPEN_ORDER_NAMES[row.status]
    return rows


def worded_orders(rows):
    """The orders `rows`, whatever their status, each with status_name, the name a translated page
    shows."""
    for row in rows:
        row.status_name = ORDER_NAMES[row.status]
    return rows


def _worded_count(count, unit, estimated):
    text = {
        AgeUnit.DAYS: npgettext("animal age", "%(num)d day", "%(num)d days", count),
        AgeUnit.WEEKS: npgettext("animal age", "%(num)d week", "%(num)d weeks", count),
        AgeUnit.MONTHS: npgettext("animal age", "%(num)d month", "%(num)d months", count),
        AgeUnit.YEARS: npgettext("animal age", "%(num)d year", "%(num)d years", count),
    }[unit] % {"num": count}
    return pgettext("animal age", "about %(age)s") % {"age": text} if estimated else text


def worded_age(age):
    """An animals.vocabulary.Age as Age.describe words it, in the active language."""
    return _worded_count(*age_parts(age.days), age.estimated)


# The English words a released report's copy keeps (reports.content), back to what they name.
_COPIED_SEXES = {sex.label: name for sex, name in SEX_NAMES.items()}
_COPIED_GROUP_KINDS = {kind.label: name for kind, name in GROUP_KIND_NAMES.items()}
_COPIED_UNITS = {unit.label.lower().removesuffix("s"): unit for unit in AgeUnit}
_COPIED_AGE = re.compile(rf"(about )?([0-9]+) ({'|'.join(_COPIED_UNITS)})s?")


def _as_copied(text):
    """A copy's own words, marked English while another language is active."""
    return format_html('<span lang="en">{}</span>', text) if text and frame_code() else text


def worded_copy(row):
    """A subject's row of a released report's frozen copy, with the names of its signalment tags in
    the active language: sex_name and age_name for an animal, group_kind_name for a group. The copy
    keeps those words in English; one that is not among the words above stays as it was released.
    The species and the breed are records and stay as entered."""
    if "sex" in row:
        row["sex_name"] = _COPIED_SEXES.get(row["sex"]) or _as_copied(row["sex"])
        age = row.get("age", "")
        found = _COPIED_AGE.fullmatch(age)
        row["age_name"] = (
            _worded_count(int(found[2]), _COPIED_UNITS[found[3]], bool(found[1]))
            if found
            else _as_copied(age)
        )
    elif "kind" in row:
        row["group_kind_name"] = _COPIED_GROUP_KINDS.get(row["kind"]) or _as_copied(row["kind"])
    return row


def worded_subject(subject):
    """A specimen's subject with the names of its signalment tags: sex_name and age_name for an
    animal, group_kind_name for a group. The species and the breed are records and stay as
    entered."""
    if subject.is_group:
        subject.group_kind_name = GROUP_KIND_NAMES[subject.group_snapshot["kind"]]
    elif not subject.is_pool:
        subject.sex_name = SEX_NAMES[subject.sex]
        subject.age_name = worded_age(subject.age) if subject.age else ""
    return subject


def worded_cases(rows):
    """The case orders `rows` (results.pathology_selectors.worklist_rows), each with status_name
    while it is not reviewed, and its specimen's subject worded (worded_subject)."""
    for row in rows:
        row.status_name = OPEN_CASE_NAMES.get(row.status, "")
        worded_subject(row.specimen.subject)
    return rows
