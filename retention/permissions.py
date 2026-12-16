from django.core.exceptions import PermissionDenied

from accounts.roles import require_role

RECORD_ROLES = ("technologist", "supervisor")
REVIEW_ROLES = ("supervisor",)


def require(actor, *, supervisor=False):
    if actor is None:
        raise PermissionDenied
    require_role(actor, *(REVIEW_ROLES if supervisor else RECORD_ROLES))
