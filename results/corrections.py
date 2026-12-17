"""The limits on a reopened order, supplied by the app that issues reports."""

from typing import NamedTuple

from accessions.registry import Registry

READERS = Registry()
NEEDS_CORRECTION = Registry()
LOCKED = "Only the result lines named in the open amendment can change. The comment stays locked."
UNCHANGED = (
    "Correct a selected result or the report images before marking this order complete again."
)


class Correction(NamedTuple):
    base: str
    reason: str
    components: dict  # component ID to code, in report order
    changed: bool


def correction_of(order):
    """The current instruction for this order, in a page snapshot or under the order lock."""
    if order.accession.is_reported:
        for reader in READERS.values():
            if found := reader(order.pk):
                return found
    return None
