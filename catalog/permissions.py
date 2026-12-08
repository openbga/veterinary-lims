"""Who keeps the laboratory's sections, specimen types and units. Views and services both check
these. Every staff role reads them."""

from accounts.roles import has_role, require_role

# Staff who create, correct and retire sections, specimen types and units (the admin role does
# this work too).
KEEPER_ROLES = ("supervisor",)
# The role a section's lead holds (the admin role does a supervisor's work, so it qualifies too).
LEAD_ROLE = "supervisor"


def can_keep_catalog(user):
    return has_role(user, *KEEPER_ROLES)


def require_catalog_keeper(user):
    require_role(user, *KEEPER_ROLES)
