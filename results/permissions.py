"""Who enters results. Views and results.services both check these.

Technologists, pathologists and supervisors enter results, say a line was not done, write the
order's comment and mark an order complete; the admin role does this work too (accounts.roles:
admin implies the operational roles). Every staff role reads results and their history. A client
portal account reads nothing here (reports reach the portal with a later item)."""

from accounts.roles import has_role, require_role

ENTRY_ROLES = ("technologist", "pathologist", "supervisor")


def can_enter(user):
    return has_role(user, *ENTRY_ROLES)


def require_entrant(user):
    require_role(user, *ENTRY_ROLES)
