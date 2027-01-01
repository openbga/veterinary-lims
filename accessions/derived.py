"""Create and correct specimens made by the laboratory.

Lock order is the acting account, accession FOR UPDATE, parent FOR UPDATE, derived specimen
FOR UPDATE (correction), and selected catalog type FOR SHARE. The preliminary lookup before
these locks reads only immutable keys. Every specimen writer takes the accession first, so the
next sibling number, the parent's eligibility and date, its children and all open orders are
stable while we decide. A derived parent is eligible because its received ancestor must remain
accepted while it has children. The database enforces this even for writes outside the services.
"""

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils.translation import gettext_noop

from accounts.acting import holding
from catalog.models import SpecimenType
from core.audit import record_event
from core.constraints import save_unique

from . import specimens
from .days import laboratory_date, laboratory_today
from .numbering import format_derived_code
from .orders import refuse_change_with_orders
from .pool_rules import check_edit
from .registry import Registry
from .specimen_models import DerivedKind, Specimen
from .specimen_permissions import require_specimen_corrector, require_specimen_recorder

# What the forms show is marked: they are in the person's language (accessions.derived_forms).
PARENT_INELIGIBLE = gettext_noop("Choose an accepted specimen or a specimen made from one.")
DERIVED_ONLY = "Choose a specimen made from another specimen."
CODE_TOO_LONG = gettext_noop("This parent's next specimen identifier exceeds the supported length.")
BEFORE_PARENT = gettext_noop("The parent was made on %(day)s.")
BEFORE_RECEIPT = gettext_noop("The accession was received on %(day)s.")
AFTER_CHILD = gettext_noop("%(specimen)s was made from this specimen on %(day)s.")
_kind_checks = Registry()


def register_kind_check(check, *, app):
    """Later apps protect the kind of a record they currently reference."""
    _kind_checks.register(check, check, app=app)


def _set_details(specimen, parent, *, kind, made_on, specimen_type, type_shown):
    specimen.kind = specimens._choice(kind, DerivedKind, "kind", "Choose a derived specimen kind.")
    day = specimens._date(made_on, "made_on")
    if day is None:
        raise ValidationError({"made_on": "Give the date the specimen was made."})
    if day > laboratory_today():
        raise ValidationError({"made_on": specimens.COLLECTED_IN_FUTURE})
    if parent.made_on is not None and day < parent.made_on:
        raise ValidationError(
            {"made_on": ValidationError(BEFORE_PARENT, params={"day": parent.made_on})}
        )
    received = laboratory_date(parent.accession.received_at)
    if day < received:
        raise ValidationError(
            {"made_on": ValidationError(BEFORE_RECEIPT, params={"day": received})}
        )
    specimen.made_on = day
    type_id = specimens._key(specimen_type, "specimen_type", SpecimenType)
    if type_id is None:
        raise ValidationError({"specimen_type": specimens.TYPE_NOT_OFFERED})
    shown = specimens._shown(type_shown, "specimen_type")
    if shown is None:
        raise ValidationError({"specimen_type": specimens.SHOWN_MISSING})
    specimen.specimen_type = specimens._held_type(
        type_id, shown=shown, stored=specimen.specimen_type_id
    )
    if specimen.specimen_type.name != shown:
        raise ValidationError({"specimen_type": specimens.type_renamed(specimen.specimen_type)})


def _audited(specimen, parent):
    return {
        "accession": parent.accession.number,
        "subject": parent.subject_id,
        ("group" if parent.subject.is_group else "animal"): parent.subject.number,
        "parent": parent.code,
        "code": specimen.code,
        "kind": specimen.kind,
        "is_demonstration": specimen.is_demonstration,
        "made_on": specimen.made_on.isoformat(),
        "specimen_type": specimen.specimen_type_id,
        "specimen_type_code": specimen.specimen_type.code,
        "specimen_type_name": specimen.specimen_type.name,
    }


@transaction.atomic
def add_derived_specimen(
    *,
    actor,
    parent_id,
    expected_revision,
    specimen_type,
    type_shown,
    kind,
    made_on,
):
    """Record the next child of a parent at the revision shown, with its own type, kind and day."""
    specimens._held(actor, require_specimen_recorder)
    parent_id = specimens._key(parent_id, "parent", Specimen)
    expected_revision = specimens._whole(expected_revision, "expected_revision")
    with holding(actor) as current:
        current = specimens._held(current, require_specimen_recorder)
        specimens._require_read_committed()
        accession, parent = specimens._locked_specimen(parent_id, expected_revision)
        if parent.subject.is_pool or not parent.is_testable:
            raise ValidationError(PARENT_INELIGIBLE)
        specimen = Specimen(
            is_demonstration=parent.is_demonstration,
            accession=accession,
            parent=parent,
            subject=parent.subject,
            created_by=current,
            containers=None,
            decision=None,
            coolant_state="",
        )
        _set_details(
            specimen,
            parent,
            kind=kind,
            made_on=made_on,
            specimen_type=specimen_type,
            type_shown=type_shown,
        )
        last = (
            Specimen.objects.filter(parent=parent)
            .order_by("-sequence")
            .values_list("sequence", flat=True)
            .first()
        )
        specimen.sequence = (last or 0) + 1
        specimen.code = format_derived_code(parent.code, specimen.sequence)
        if len(specimen.code) > Specimen._meta.get_field("code").max_length:
            raise ValidationError(CODE_TOO_LONG)
        save_unique(specimen)
        record_event(
            actor=current, action="specimen.derived", obj=specimen, after=_audited(specimen, parent)
        )
        return specimen


@transaction.atomic
def correct_derived_specimen(
    *,
    actor,
    specimen_id,
    expected_revision,
    parent_revision,
    specimen_type,
    type_shown,
    kind,
    made_on,
    reason,
):
    """Correct the kind, own type or date. Preserve the lineage, identifier and the prior values."""
    specimens._held(actor, require_specimen_corrector)
    specimen_id = specimens._key(specimen_id, "specimen", Specimen)
    expected_revision = specimens._whole(expected_revision, "expected_revision")
    parent_revision = specimens._whole(parent_revision, "parent_revision")
    reason = specimens._reason(reason)
    with holding(actor) as current:
        current = specimens._held(current, require_specimen_corrector)
        specimens._require_read_committed()
        parent_id = (
            Specimen.objects.filter(pk=specimen_id).values_list("parent_id", flat=True).first()
        )
        if parent_id is None:
            raise ValidationError(DERIVED_ONLY)
        accession, parent = specimens._locked_specimen(parent_id, parent_revision)
        specimen = (
            Specimen.objects.select_for_update(of=("self",))
            .select_related("specimen_type")
            .get(pk=specimen_id, parent=parent)
        )
        specimen.accession = accession
        specimen.parent = parent
        if specimen.revision != expected_revision:
            raise ValidationError(specimens.SPECIMEN_CHANGED)
        before = _audited(specimen, parent)
        _set_details(
            specimen,
            parent,
            kind=kind,
            made_on=made_on,
            specimen_type=specimen_type,
            type_shown=type_shown,
        )
        check_edit(specimen, before)
        after = _audited(specimen, parent)
        if all(before[k] == after[k] for k in ("kind", "specimen_type", "made_on")):
            raise ValidationError(specimens.NO_CHANGE)
        if before["kind"] != after["kind"]:
            for check in _kind_checks.values():
                check(specimen, before["kind"])
        if before["made_on"] != after["made_on"]:
            earlier = (
                Specimen.objects.filter(parent=specimen, made_on__lt=specimen.made_on)
                .order_by("made_on", "pk")
                .first()
            )
            if earlier is not None:
                named = {
                    "specimen": earlier.display_code,
                    "day": earlier.made_on,
                    "child": earlier,  # for the form, which words its code
                }
                raise ValidationError({"made_on": ValidationError(AFTER_CHILD, params=named)})
        refuse_change_with_orders(
            specimen, stored_subject=before["subject"], stored_type=before["specimen_type"]
        )
        specimen.revision += 1
        save_unique(specimen)
        record_event(
            actor=current,
            action="specimen.derived_corrected",
            obj=specimen,
            before=before,
            after=after,
            reason=reason,
        )
        return specimen
