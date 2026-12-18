"""Who enters and who reviews results. Views and the services both check these.

Technologists, pathologists and supervisors enter results, say a line was not done, write the
order's comment and mark an order complete; the admin role does this work too (accounts.roles:
admin implies the operational roles). Each order also needs personal
authorization. Every staff role reads results and their history. A client
portal account reads nothing here (reports reach the portal with a later item).

Reviewing is not a role's: a person with any staff role who holds the capability Can review and
release results (REVIEW_CAPABILITY, granted to the account or to one of its groups, never implied
by a role, the admin role included) accepts a complete order or returns it to the entrant. Nobody
reviews an order whose values they entered or changed (results.reviews decides that on the order).
"""

from accounts.roles import (
    ROLES,
    has_capability,
    has_role,
    require_capability,
    require_role,
    require_staff,
)
from authorizations.permissions import ENTRY_ROLES as ENTRY_ROLES
from authorizations.permissions import REVIEW_CAPABILITY as REVIEW_CAPABILITY


def can_enter(user):
    return has_role(user, *ENTRY_ROLES)


def require_entrant(user):
    require_role(user, *ENTRY_ROLES)


def can_review(user, roles=None, capabilities=None):
    """Whether `user` may review results: a staff role and the capability. `roles` and
    `capabilities`, when given, are a reading already taken (accounts.roles.
    roles_and_capabilities, the menu's) and are decided from instead of reading again."""
    if roles is not None and capabilities is not None:
        return bool(roles.intersection(ROLES)) and REVIEW_CAPABILITY in capabilities
    return has_role(user, *ROLES) and has_capability(user, REVIEW_CAPABILITY)


def require_reviewer(user):
    require_staff(user)
    require_capability(user, REVIEW_CAPABILITY)
