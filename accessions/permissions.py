"""Who receives, corrects and cancels accessions, and who sets the number prefix. Views and
services both check these. Every staff role reads accessions; a client portal account reads
none here (the portal's view of accessions comes with reports)."""

from accounts.roles import has_role, require_role

# Staff who receive accessions, correct their details and cancel them (the admin role does this
# work too).
RECEIVE_ROLES = ("client_services", "supervisor")

# Who sets the accession number prefix.
NUMBERING_ROLES = ("admin",)


def can_receive(user):
    return has_role(user, *RECEIVE_ROLES)


def require_receiver(user):
    require_role(user, *RECEIVE_ROLES)


def can_set_numbering(user):
    return has_role(user, *NUMBERING_ROLES)


def require_numbering_admin(user):
    require_role(user, *NUMBERING_ROLES)
