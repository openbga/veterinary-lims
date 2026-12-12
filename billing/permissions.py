from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connection

from accounts.acting import hold_actor
from accounts.models import User
from accounts.roles import require_role
from core.preferences import WRITABLE_ISOLATION

BILLING_ROLES = ("billing",)


def require_billing(user):
    if not isinstance(user, User):
        raise PermissionDenied
    require_role(user, *BILLING_ROLES)


def billing_actor(actor):
    require_billing(actor)
    current = hold_actor(actor)
    require_billing(current)
    with connection.cursor() as cursor:
        cursor.execute("SELECT current_setting('transaction_isolation')")
        if cursor.fetchone()[0] not in WRITABLE_ISOLATION:
            raise ValidationError("Billing changes require READ COMMITTED isolation.")
    return current
