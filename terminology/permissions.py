"""Who keeps the code maps. Views and services both check these. Every staff role reads the maps;
a client portal account gets nothing (accounts.roles: it holds no role)."""

from accounts.roles import has_role, require_role, require_staff

# Staff who add, correct, end and import code maps (the admin role does this work too).
KEEPER_ROLES = ("supervisor",)


def can_keep_maps(user):
    return has_role(user, *KEEPER_ROLES)


def require_map_keeper(user):
    require_role(user, *KEEPER_ROLES)


def require_map_reader(user):
    require_staff(user)
