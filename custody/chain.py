"""Read an append-only specimen history, checking every signature before using its facts.

The order of entry is distinct from the order of handovers. A correction replaces a single
hand-over in the effective chain. Its two neighbours still have to agree with it. A handover
correction renames the party between two transfers as two corrections signed one after the
other: the first leaves the following transfer naming the old party, and the second corrects it.
The old entry stays in the signed history, including the facts it originally replaced.
"""

import json
from dataclasses import dataclass, field
from datetime import UTC

from django.core.exceptions import ValidationError
from django.db.models import Q

from accessions.days import laboratory_zone
from accessions.specimen_models import Specimen
from accessions.specimen_selectors import lineage_places
from core import signoffs
from core.models import SignOffMeaning

from .models import CustodyEvent

INVALID = "A custody entry could not be verified. Contact a laboratory administrator."
STALE = "This record has changed. Reopen it and compare the current details before saving."


class Unverified(Exception):
    """Stop before showing, signing or exporting a record that cannot be verified."""


def local_time(value):
    """Show the same local time and UTC offset on the record and PDF, even in a repeated hour."""
    return value.astimezone(laboratory_zone()).isoformat(sep=" ", timespec="seconds")


def facts(accession, specimen, event, previous):
    """The signed snapshot. Only the stable identifiers of the accession and specimen are used."""
    return {
        "accession_id": accession.pk,
        "accession": accession.number,
        "specimen_id": specimen.pk,
        "specimen": specimen.code,
        "entry": event.number,
        "transfer": event.transfer,
        "corrects_id": event.corrects_id,
        "handed_by": event.handed_by,
        "handed_to": event.handed_to,
        "occurred_at": event.occurred_at.astimezone(UTC).isoformat(timespec="microseconds"),
        "seal": event.seal,
        "reason": event.reason,
        "previous_checksum": previous,
    }


def _bound(signature, event, expected):
    if (
        signature.record_type != CustodyEvent._meta.label_lower
        or signature.record_id != event.pk
        or signature.signed_by_id != event.recorded_by_id
        or signature.meaning != SignOffMeaning.APPROVED
        or signature.signed_at < event.occurred_at
        or not signoffs.intact(signature)
    ):
        return False
    # JSON true and the integer 1 must not compare equal in a signed record.
    return json.dumps(signoffs.signed(signature).get("record"), sort_keys=True) == json.dumps(
        expected, sort_keys=True
    )


@dataclass
class Chain:
    specimen: Specimen
    entries: list = field(default_factory=list)
    transfers: dict = field(default_factory=dict)
    corrected: dict = field(default_factory=dict)
    # A correction that renamed a recipient the following transfer still names as its giver. Only
    # the entry signed next, correcting that following transfer to the same name, may follow it.
    pending: CustodyEvent | None = None

    @property
    def checksum(self):
        return self.entries[-1].signature.checksum if self.entries else ""

    @property
    def holder(self):
        return self.transfers[len(self.transfers)].handed_to if self.transfers else ""

    def check_next(self, event, *, pair=False):
        """Check the neighbours of a new transfer or replacement without reordering history.

        A correction may leave the following transfer naming the old recipient only as the first
        half of a handover correction (`pair`). Returns whether it does: the next entry must then
        correct the following transfer, whose giver the preceding-transfer check makes the same
        name."""
        if self.pending is not None and (
            event.corrects_id is None or event.transfer != self.pending.transfer + 1
        ):
            raise ValidationError(STALE)
        if event.corrects_id is None:
            if event.transfer != len(self.transfers) + 1 or event.reason:
                raise ValidationError(STALE)
        else:
            target = self.transfers.get(event.transfer)
            if not target or target.pk != event.corrects_id:
                raise ValidationError(STALE)
            if not event.reason.strip():
                raise ValidationError({"reason": "Give a reason for the correction."})
            fields = ("handed_by", "handed_to", "occurred_at", "seal")
            if all(getattr(target, key) == getattr(event, key) for key in fields):
                raise ValidationError("Change at least one detail to make a correction.")
        before = self.transfers.get(event.transfer - 1)
        after = self.transfers.get(event.transfer + 1)
        errors = {}
        if before and before.handed_to != event.handed_by:
            errors["handed_by"] = "Use the recipient of the preceding transfer."
        opens = bool(after and after.handed_by != event.handed_to)
        if opens and not (pair and event.corrects_id is not None):
            errors["handed_to"] = (
                "Use the person who handed over in the following transfer, or correct the "
                "handover to change the name in both transfers."
            )
        if before and before.occurred_at > event.occurred_at:
            errors["occurred_at"] = "The time cannot be earlier than the preceding transfer."
        if after and after.occurred_at < event.occurred_at:
            errors["occurred_at"] = "The time cannot be later than the following transfer."
        if errors:
            raise ValidationError(errors)
        return opens

    def verify(self, accession, event):
        if (
            event.case_id != accession.pk
            or event.specimen_id != self.specimen.pk
            or event.number != len(self.entries) + 1
            or not _bound(
                event.signature, event, facts(accession, self.specimen, event, self.checksum)
            )
        ):
            raise Unverified
        try:
            opens = self.check_next(event, pair=True)
        except ValidationError as error:
            raise Unverified from error
        if event.corrects_id is not None:
            event.corrects = self.transfers[event.transfer]
            self.corrected[event.corrects_id] = event.number
        # The two entries of one handover correction name each other on the page and PDF.
        event.paired_with = None
        if self.pending is not None:
            self.pending.paired_with = event.number
            event.paired_with = self.pending.number
        self.pending = event if opens else None
        self.transfers[event.transfer] = event
        self.entries.append(event)

    def close(self):
        """A history never ends with half of a handover correction (the database refuses to
        commit one)."""
        if self.pending is not None:
            raise Unverified


def read_chains(accession, specimen=None):
    """After authorization, under one reading or the writer's locks. No query per event."""
    if specimen is None:
        specimens = Specimen.objects.filter(accession=accession).order_by(lineage_places())
        events = CustodyEvent.objects.filter(
            Q(case_id=accession.pk) | Q(specimen__accession=accession)
        )
    else:
        if specimen.accession_id != accession.pk:
            raise Unverified
        specimens = [specimen]
        events = CustodyEvent.objects.filter(specimen=specimen)
    chains = {row.pk: Chain(row) for row in specimens}
    for event in events.select_related("signature").order_by("specimen_id", "number"):
        chain = chains.get(event.specimen_id)
        if chain is None:
            raise Unverified
        chain.verify(accession, event)
    for chain in chains.values():
        chain.close()
    return chains
