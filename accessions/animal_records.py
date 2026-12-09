"""The one place accessions call animals.services: recording a new animal inside a receipt, its
organization's identifier lock, the duplicate-identifier refusal pages answer, and the key two
identifiers are compared by. When the animals services change how a duplicate is confirmed, this
module and the receipt form change.

A duplicate is confirmed per new animal: animals.services.create_animal raises DuplicateIdentifier
with `confirmation`, a token it signs over what the notice shows (the acting account, the
organization, "new" and each identifier's scheme, key and holders); the receipt page carries it in
that animal's row and sends it back with the "save anyway" box, and the service counts it only if
the same facts hold under the organization's identifier lock."""

from animals.models import identifier_key
from animals.services import DuplicateIdentifier, create_animal, hold_identifiers

__all__ = [
    "DuplicateIdentifier",
    "hold_animal_identifiers",
    "identifier_key",
    "record_animal",
]


def hold_animal_identifiers(client_ids):
    """Take the identifier lock of each organization (animals.services.hold_identifiers), by id:
    after the acting account, before any row lock."""
    for client_id in sorted(set(client_ids)):
        hold_identifiers(client_id)


def record_animal(
    *, actor, client_id, identifiers, confirm_duplicates, confirmation, reason, details
):
    """Record a new animal in the caller's transaction (animals.services.create_animal), with the
    person's confirmation of a duplicate notice: `confirm_duplicates` (a bool) and the token
    (`confirmation`) the notice for this animal was issued with."""
    return create_animal(
        actor=actor,
        client_id=client_id,
        identifiers=identifiers,
        confirm_duplicates=confirm_duplicates,
        confirmation=confirmation,
        reason=reason,
        **details,
    )
