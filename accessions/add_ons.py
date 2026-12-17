"""Staff attestations for new work requested after receipt.

Read the same state when offering tests and under the accession lock at placement.
Another order can consume specimen without changing either the specimen or the
accession revision. A release can leave the accession's status unchanged too.
"""

import datetime
import hashlib
import json
from typing import NamedTuple

from django.core.exceptions import ValidationError
from django.utils import timezone

from .order_models import AddOnRequest, OrderedTest, RequestChannel, RequestedBy
from .registry import Registry

REPORT_READERS = Registry()
RECEIPT_CHECKS = Registry()
STALE = (
    "The accession, its orders or its report changed. Check the request and the remaining "
    "specimen again. Nothing was saved."
)
AMENDMENT_OPEN = "Release the open amendment before placing an add-on."
ONLY_ADD_ON = "Select Add-on after receipt or clear the add-on details."
CONFIRM = "Confirm that enough specimen remains for all the tests in this request."
REQUESTER_MAX = AddOnRequest._meta.get_field("requester").max_length


class AddOn(NamedTuple):
    requester: str
    channel: str
    requested_at: datetime.datetime
    sufficient: bool
    shown: str


class ReportState(NamedTuple):
    version_id: int
    code: str
    final: bool
    open_amendment: int | None


class AddOnState(NamedTuple):
    digest: str
    report: ReportState | None


def add_on_state(specimen):
    """For a specimen with its accession read along, in one snapshot or under lock."""
    accession = specimen.accession
    report = None
    if accession.is_reported:
        for read in REPORT_READERS.values():
            if report := read(accession.pk):
                break
    orders = list(
        OrderedTest.objects.filter(accession_id=accession.pk)
        .order_by("pk")
        .values_list("pk", "revision", "status")
    )
    state = [
        accession.pk,
        accession.revision,
        accession.status,
        accession.received_at.isoformat(),
        specimen.pk,
        specimen.revision,
        orders,
        report,
    ]
    return AddOnState(hashlib.sha256(json.dumps(state).encode()).hexdigest(), report)


def final_released(accession):
    """Whether a final version of `accession` is released, read through the reports app's reader.
    A release after a final one is final too, so this never becomes false again."""
    if not accession.is_reported:
        return False
    for read in REPORT_READERS.values():
        if report := read(accession.pk):
            return report.final
    return False


def checked_request(requested_by, add_on, specimen, ordered_at):
    """Under the placement locks, return the request to keep on every order or None."""
    if requested_by != RequestedBy.ADD_ON:
        if add_on is not None:
            raise ValidationError({"requested_by": ONLY_ADD_ON})
        return None
    if not isinstance(add_on, AddOn):
        raise ValidationError({"requested_by": "Give the add-on request details."})
    current = add_on_state(specimen)
    if current.report and current.report.open_amendment is not None:
        raise ValidationError(AMENDMENT_OPEN)
    if current.digest != add_on.shown:
        raise ValidationError(STALE)
    errors = {}
    requester = add_on.requester.strip() if isinstance(add_on.requester, str) else ""
    try:
        requester.encode()
    except UnicodeEncodeError:
        requester = ""
    if not requester or len(requester) > REQUESTER_MAX or "\x00" in requester:
        errors["requester"] = f"Give the requester's name in 1 to {REQUESTER_MAX} characters."
    if not isinstance(add_on.channel, str) or add_on.channel not in RequestChannel.values:
        errors["channel"] = "Choose how the request arrived."
    moment = add_on.requested_at
    if not isinstance(moment, datetime.datetime) or timezone.is_naive(moment):
        errors["requested_at"] = "Give the request date and time with its time zone."
    else:
        try:
            moment = moment.astimezone(datetime.UTC)
        except OverflowError:
            errors["requested_at"] = "Give a valid request date and time."
        else:
            if moment <= specimen.accession.received_at:
                errors["requested_at"] = "The request must be after receipt."
            elif moment > ordered_at:
                errors["requested_at"] = "The request cannot be in the future."
    if add_on.sufficient is not True:
        errors["sufficient"] = CONFIRM
    if errors:
        raise ValidationError(errors)
    return add_on._replace(requester=requester, requested_at=moment)


def check_receipt_correction(proposed, locked):
    """A later correction cannot move receipt past a recorded request, even if cancelled."""
    if (
        proposed.received_at != locked.received_at
        and AddOnRequest.objects.filter(
            order__accession=locked, requested_at__lte=proposed.received_at
        ).exists()
    ):
        raise ValidationError(
            {"received_at": "Receipt must precede all add-ons, even cancelled ones."}
        )
    if proposed.received_at != locked.received_at:
        for check in RECEIPT_CHECKS.values():
            check(proposed, locked)
