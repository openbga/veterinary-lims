"""Who keeps the list of other systems, and who adds, corrects and ends an identifier of another
system on a record. Views and external_ids.services both check these.

An identifier is changed by the roles that may change the record it is on: on an accession or a
specimen, the roles that receive and correct accessions (accessions.permissions.RECEIVE_ROLES); on
an animal, the roles that keep animals (animals.permissions.ANIMAL_ROLES). Every staff role reads
identifiers and the systems; a client portal account reads none here. The admin role does this
work too (accounts.roles: admin implies the operational roles).
"""

from accessions.permissions import RECEIVE_ROLES
from accounts.roles import has_role, require_role
from animals.permissions import ANIMAL_ROLES

from .models import RecordKind

# Who keeps the laboratory's list of other systems.
SYSTEM_ROLES = ("supervisor",)

# Who adds, corrects and ends identifiers on each kind of record.
CHANGE_ROLES = {
    RecordKind.ACCESSION: RECEIVE_ROLES,
    RecordKind.ANIMAL: ANIMAL_ROLES,
    RecordKind.SPECIMEN: RECEIVE_ROLES,
}


def can_keep_systems(user):
    return has_role(user, *SYSTEM_ROLES)


def require_system_keeper(user):
    require_role(user, *SYSTEM_ROLES)


def require_any_identifier_changer(user):
    """Who asks, before an identifier is read: a role that changes identifiers on some kind of
    record, so that no one else learns whether an identifier exists or what it holds. The role
    for the identifier's own kind is checked once it is read."""
    require_role(user, *sorted({role for roles in CHANGE_ROLES.values() for role in roles}))


def can_change_identifiers(user, kind):
    return has_role(user, *CHANGE_ROLES[RecordKind(kind)])


def require_identifier_changer(user, kind):
    require_role(user, *CHANGE_ROLES[RecordKind(kind)])
