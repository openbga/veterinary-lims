"""The current authority for a connection and its content-free event history."""

import hashlib
import secrets
from datetime import timedelta
from urllib.parse import urlsplit

from django.conf import settings
from django.db import connection as database
from django.db.models import Max
from django.utils import timezone

from accounts.compromised import is_marked
from accounts.models import CompromisedPassword, Deactivation
from accounts.roles import ROLES
from clients.portal import current_access
from core import demo, second_factor
from core.models import AuditEvent
from jobs.actor import is_system_account

from .models import Activity, Policy

POLICY_LOCK = (19574, 0)


def current_policy():
    """Never create settings as a side effect of visiting a public address."""
    return Policy.objects.filter(pk=1).first() or Policy()


def hold_policy(writing=False):
    """Connections hold the shared gate until the response and its record are ready.

    The gate covers the initially absent policy, client registrations and changes to
    the list of metadata hosts. Take any actor gates before this one. Writers can
    end grants under this lock without taking the recipients' account gates.
    """
    if not database.in_atomic_block:
        raise RuntimeError("The assistant policy gate needs an open transaction.")
    mode = "pg_advisory_xact_lock" if writing else "pg_advisory_xact_lock_shared"
    with database.cursor() as cursor:
        cursor.execute(f"SELECT {mode}(%s, %s)", POLICY_LOCK)
    return current_policy()


def origin():
    """A fixed issuer. Never base an audience or a callback on an incoming Host header."""
    value = settings.PUBLIC_URL.rstrip("/")
    if not value.isascii() or any(ord(c) < 33 or c in "\\?#@" for c in value):
        return ""
    try:
        parsed = urlsplit(value)
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or parsed.path
            or parsed.port == 0
            or parsed.netloc.endswith(":")
        ):
            return ""
    except ValueError:
        return ""
    return "https://" + parsed.netloc.lower()


def resource():
    root = origin()
    return f"{root}/mcp" if root else ""


def demo_allows(client_id):
    # A demonstration stays a demonstration if its seal cannot be verified after
    # a key change. Checking the recorded seal event also avoids reading any secret.
    return (
        client_id in settings.ASSISTANT_DEMO_CLIENTS
        or not AuditEvent.objects.filter(
            action=demo.SEAL_ACTION, object_type="core.lab", object_id="1"
        ).exists()
    )


def eligible(user, policy):
    """The grant is tied to one currently authorized account, never a browser session."""
    if not policy.is_enabled or not user or not user.pk or not user.is_active:
        return False
    if is_system_account(user) or is_marked(user.pk):
        return False
    if second_factor.requires(user) and not second_factor.has_second_factor(user):
        return False
    if user.client_id is not None:
        return policy.allow_portal and current_access(user) is not None
    # The administrator decides who may connect by actual group membership. Being
    # able to do a supervisor's work does not grant a supervisor's connection.
    return user.groups.filter(name__in=set(ROLES).intersection(policy.roles)).exists()


def standing(user):
    """What ends the person's sessions for good: their stored password and the latest record of
    the account's deactivation and of its password marked as compromised. Read under the account's
    gate at approval, so a later deactivation or mark has a later id; ids, not times, as a
    deactivation's time is when its transaction began. A digest, so no password hash is copied."""
    latest = Max("pk", default=0)
    deactivated = Deactivation.objects.filter(user_id=user.pk).aggregate(id=latest)["id"]
    marked = CompromisedPassword.objects.filter(user_id=user.pk).aggregate(id=latest)["id"]
    value = f"{user.password}\0{deactivated}\0{marked}"
    return hashlib.sha256(value.encode()).hexdigest()


def lapsed(connection):
    """Whether, since approval, the person's password changed, the account was deactivated or
    its password was marked as compromised. Restoring the account does not restore the
    connection."""
    return not secrets.compare_digest(connection.standing, standing(connection.user))


def live_until(connection, policy):
    return min(
        connection.expires_at,
        connection.approved_at + timedelta(days=policy.lifetime_days),
        (connection.last_used_at or connection.approved_at) + timedelta(days=policy.idle_days),
    )


def record(
    action,
    *,
    outcome=Activity.Outcome.ALLOWED,
    connection=None,
    account=None,
    actor=None,
    client_name="",
    operation="",
    object_type="",
    object_id="",
    row_count=None,
    classes=(),
):
    """Only identifiers, codes and counts. All labels come from allowed registrations or code;
    a look-up's record is its type and id, never what was searched for or returned."""
    if not database.in_atomic_block:
        raise RuntimeError("An assistant activity belongs to the transaction that handled it.")
    if connection is not None:
        account = connection.user
        client_name = connection.client_name
    elif account is None or not account.is_authenticated:
        # Anyone can send a request that names no account and no connection. Keeping those would
        # let them grow an append-only table without limit; the request log has them.
        return None
    return Activity.objects.create(
        connection=connection,
        account=account,
        actor=actor or (account if action != Activity.Action.ENDED else None),
        client_name=client_name,
        action=action,
        outcome=outcome,
        operation=operation,
        object_type=object_type,
        object_id=object_id,
        row_count=row_count,
        classes=list(classes),
    )


REFUSAL_INTERVAL = timedelta(minutes=1)


def refused_recently(connection, action, outcome):
    """Keep a refusal to one row per connection, action, outcome and minute. The caller holds
    the connection's row lock, so parallel refusals cannot both add one."""
    return (
        connection is not None
        and Activity.objects.filter(
            connection=connection,
            action=action,
            outcome=outcome,
            occurred_at__gt=timezone.now() - REFUSAL_INTERVAL,
        ).exists()
    )


def end(connection, *, actor=None, reason):
    """The caller has authorized and locked this connection under the policy gate."""
    if connection.ended_at is not None:
        return False
    if not database.in_atomic_block:
        raise RuntimeError("End a connection with its audit record.")
    connection.ended_at = timezone.now()
    connection.ended_by = actor
    connection.end_reason = reason
    connection.save(update_fields=["ended_at", "ended_by", "end_reason"])
    record(Activity.Action.ENDED, connection=connection, actor=actor)
    return True
