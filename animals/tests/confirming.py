"""Confirming a duplicate identifier as a page does: send back the token of the notice the
service issued (animals.services.DuplicateIdentifier.confirmation)."""

from animals.services import DuplicateIdentifier


def confirmed(call):
    """Run `call` (a function taking the confirmation keywords); when it finds a duplicate, confirm
    the notice it issued and run it again, as a person ticking "save anyway" does."""
    try:
        return call()
    except DuplicateIdentifier as duplicate:
        return call(confirm_duplicates=True, confirmation=duplicate.confirmation)
