"""The one place accessions call animals.services: recording a new animal inside a receipt, its
organization's identifier lock, and the duplicate-identifier refusal pages answer. When the
animals services change how a duplicate is confirmed, this module and the receipt form change."""

from animals.services import DuplicateIdentifier, create_animal, hold_identifiers

__all__ = ["DuplicateIdentifier", "hold_animal_identifiers", "record_animal"]


def hold_animal_identifiers(client_ids):
    """Take the identifier lock of each organization (animals.services.hold_identifiers), by id:
    after the acting account, before any row lock."""
    for client_id in sorted(set(client_ids)):
        hold_identifiers(client_id)


def record_animal(*, actor, client_id, identifiers, confirm_duplicates, reason, details):
    """Record a new animal in the caller's transaction (animals.services.create_animal)."""
    return create_animal(
        actor=actor,
        client_id=client_id,
        identifiers=identifiers,
        confirm_duplicates=confirm_duplicates,
        reason=reason,
        **details,
    )
