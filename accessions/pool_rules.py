"""Check pool orders against the revision actually kept with each order."""

from django.core.exceptions import ValidationError
from django.utils.translation import gettext_noop

from .add_ons import final_released
from .pool_selectors import current_member
from .specimen_models import TESTABLE

RELEASED = gettext_noop("This accession has a released report. Its pool records are fixed.")
FINAL_RELEASED = gettext_noop(
    "A final report has been released. No new pool can be recorded on this accession."
)
IDENTITY = "A pool keeps its own specimen and cannot be assigned to another subject."
MEMBER_FIXED = gettext_noop(
    "This specimen is a current pool member. It must keep its animal, type and eligibility."
)
OVER_LIMIT = gettext_noop(
    "The following tests have no recorded pool limit or allow fewer members than this record "
    "lists: %(names)s."
)


def check_edit(specimen, before):
    """Run under the accession lock on ordinary specimen and derived-specimen corrections."""
    moved = specimen.subject_id != before["subject"]
    if specimen.subject.is_pool:
        if specimen.accession.is_reported:
            raise ValidationError(RELEASED)
        if moved or specimen.decision not in TESTABLE:
            raise ValidationError(IDENTITY)
    elif "pool" in before:
        raise ValidationError(IDENTITY)
    elif (
        moved
        or not specimen.is_testable
        or specimen.specimen_type_id != before["specimen_type"]
        or specimen.kind != before.get("kind", "")
    ) and current_member(specimen):
        raise ValidationError(MEMBER_FIXED)


def pools_open(accession):
    """Whether a new pool may be recorded: until a final report is released, read under the
    accession's lock when saving. After any release, the memberships already recorded are fixed,
    and so is a pool recorded later, from the moment it is saved."""
    return not accession.is_cancelled and not final_released(accession)


def allows_members(revision, count):
    limit = revision.pool_member_limit
    return type(limit) is int and 2 <= count <= limit <= 2**31 - 1


def require_limits(revisions, count, *, field):
    refused = [
        revision.content["test"]["code"]
        for revision in revisions
        if not allows_members(revision, count)
    ]
    if refused:
        raise ValidationError(
            {field: ValidationError(OVER_LIMIT, params={"names": ", ".join(refused)})}
        )
