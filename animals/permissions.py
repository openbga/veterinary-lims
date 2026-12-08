"""Who keeps the laboratory's species and breeds. Views and services both check these. Every staff
role reads them."""

from accounts.roles import has_role, require_role

# Staff who create, correct and retire species and breeds (the admin role does this work too).
KEEPER_ROLES = ("supervisor",)


def can_keep_species(user):
    return has_role(user, *KEEPER_ROLES)


def require_species_keeper(user):
    require_role(user, *KEEPER_ROLES)
