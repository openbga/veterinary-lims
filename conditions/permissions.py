"""The laboratory's entire list and records are private to its supervisors and administrators."""

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied

from accounts.roles import require_role

ROLES = ("supervisor", "admin")


def require_manager(actor):
    if not isinstance(actor, get_user_model()) or not actor.pk:
        raise PermissionDenied
    require_role(actor, *ROLES)
