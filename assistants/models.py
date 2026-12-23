"""The laboratory's assistant policy, the assistants it registered, each person's connections,
their credentials as digests and the content-free history of every approval, renewal, end and
call (docs/assistant-access.md)."""

from django.conf import settings
from django.contrib.postgres.fields import ArrayField
from django.db import models
from django.db.models import Q
from django.utils import timezone
from django.utils.translation import gettext_noop

from core.request_logging import current_request_id


class Group(models.TextChoices):
    """Groups of look-ups the administrator switches on or off together."""

    ACCESSIONS = "accessions", "Accessions and specimens"
    ANIMALS = "animals", "Animals"
    ORDERS = "orders", "Orders and worklists"
    RESULTS = "results", "Results and reports"
    CATALOG = "catalog", "The catalog"
    CLIENTS = "clients", "Client organizations"


class Disclosure(models.TextChoices):
    """The class of every field a look-up can return (assistants.schema.Field). The optional ones'
    labels are translated on the approval page only (assistants.consent)."""

    FACTS = "facts", "Record facts"
    OWNERS = "owners", gettext_noop("Owner and submitter details")
    PREMISES = "premises", gettext_noop("Premises and location identifiers")
    TEXT = "text", gettext_noop("Text people wrote")


# Record facts are returned whenever a look-up is on; these start off.
OPTIONAL_CLASSES = (Disclosure.OWNERS, Disclosure.PREMISES, Disclosure.TEXT)


def _codes():
    return ArrayField(models.CharField(max_length=80), default=list, blank=True)


class Policy(models.Model):
    """One row. Until an administrator saves it, the absent row reads as a policy that is off."""

    id = models.PositiveSmallIntegerField(primary_key=True, default=1)
    is_enabled = models.BooleanField(default=False)
    roles = _codes()
    allow_portal = models.BooleanField(default=False)
    metadata_hosts = ArrayField(models.CharField(max_length=253), default=list, blank=True)
    lifetime_days = models.PositiveSmallIntegerField(default=30)
    idle_days = models.PositiveSmallIntegerField(default=7)
    calls_per_minute = models.PositiveIntegerField(default=60)
    groups = _codes()
    classes = _codes()
    revision = models.PositiveIntegerField(default=0)
    changed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    changed_at = models.DateTimeField(auto_now=True)

    class Meta:
        default_permissions = ()
        constraints = [
            models.CheckConstraint(condition=Q(pk=1), name="assistant_single_policy"),
            models.CheckConstraint(
                condition=Q(
                    lifetime_days__range=(1, 90), idle_days__range=(1, 30), calls_per_minute__gt=0
                ),
                name="assistant_positive_limits",
            ),
        ]


class Client(models.Model):
    """An assistant the laboratory registered by hand, with its exact return addresses."""

    client_id = models.CharField(max_length=512, unique=True)
    name = models.CharField(max_length=120)
    redirect_uris = ArrayField(models.CharField(max_length=2048), default=list)
    is_active = models.BooleanField(default=True)
    revision = models.PositiveIntegerField(default=1)
    changed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    changed_at = models.DateTimeField(auto_now=True)

    class Meta:
        default_permissions = ()
        ordering = ("name", "pk")


class Connection(models.Model):
    """One person's approval of one assistant. What it approved never changes or grows."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    client_id = models.CharField(max_length=512)
    client_name = models.CharField(max_length=120)
    registration = models.ForeignKey(Client, on_delete=models.PROTECT, null=True, related_name="+")
    redirect_uri = models.CharField(max_length=2048)
    resource = models.CharField(max_length=512)
    tools = _codes()
    # The optional classes the person approved. What a call returns is also narrowed to the
    # classes the policy allows at that moment.
    classes = _codes()
    approved_at = models.DateTimeField(default=timezone.now)
    expires_at = models.DateTimeField()
    # A digest of the account's stored password at approval (assistants.base.standing): a new
    # password ends the connection at its next use, as it ends the person's sessions.
    standing = models.CharField(max_length=64)
    last_used_at = models.DateTimeField(null=True)
    window_start = models.DateTimeField(null=True)
    calls = models.PositiveIntegerField(default=0)
    ended_at = models.DateTimeField(null=True)
    ended_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT, related_name="+"
    )
    end_reason = models.TextField(blank=True)

    class Meta:
        default_permissions = ()
        ordering = ("-approved_at", "-pk")
        indexes = [
            models.Index(fields=["user", "-approved_at"], name="assistant_owner_connections"),
            models.Index(
                fields=["client_id"], condition=Q(ended_at=None), name="assistant_live_clients"
            ),
        ]
        constraints = [
            models.CheckConstraint(
                condition=Q(expires_at__gt=models.F("approved_at")),
                name="assistant_connection_expires",
            ),
        ]


class Credential(models.Model):
    """A code or token, kept only as the SHA-256 digest of what was handed out."""

    class Kind(models.TextChoices):
        CODE = "code", "Authorization code"
        ACCESS = "access", "Access token"
        REFRESH = "refresh", "Refresh token"

    connection = models.ForeignKey(Connection, on_delete=models.PROTECT, related_name="credentials")
    digest = models.CharField(max_length=64, unique=True)
    kind = models.CharField(max_length=10, choices=Kind)
    challenge = models.CharField(max_length=43, blank=True)
    created_at = models.DateTimeField(default=timezone.now)
    expires_at = models.DateTimeField()
    used_at = models.DateTimeField(null=True)

    class Meta:
        default_permissions = ()
        constraints = [
            models.CheckConstraint(
                condition=Q(kind="code") & ~Q(challenge="")
                | Q(kind__in=["access", "refresh"], challenge=""),
                name="assistant_code_has_challenge",
            ),
        ]


class Activity(models.Model):
    """Who, which connection and assistant, what was asked for by name and the outcome: never
    the content of a request or of an answer. Append-only (assistants migration 0002)."""

    class Action(models.TextChoices):
        APPROVAL = "approval", "Connection approved"
        REFUSAL = "refusal", "Connection refused"
        TOKEN = "token", "Authorization exchanged"
        REFRESH = "refresh", "Connection renewed"
        ENDED = "ended", "Connection ended"
        CALL = "call", "Assistant request"

    class Outcome(models.TextChoices):
        ALLOWED = "allowed", "Allowed"
        DENIED = "denied", "Refused"
        INVALID = "invalid", "Invalid request"
        LIMITED = "limited", "Rate limited"
        NOT_FOUND = "not_found", "Not found"

    occurred_at = models.DateTimeField(default=timezone.now)
    request_ref = models.CharField(max_length=32, blank=True, default=current_request_id)
    account = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT, related_name="+"
    )
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT, related_name="+"
    )
    connection = models.ForeignKey(
        Connection, null=True, on_delete=models.PROTECT, related_name="+"
    )
    client_name = models.CharField(max_length=120, blank=True)
    action = models.CharField(max_length=12, choices=Action)
    outcome = models.CharField(max_length=12, choices=Outcome)
    operation = models.CharField(max_length=80, blank=True)
    # A look-up records the record it opened or the number of rows it returned, and the classes
    # of the fields it returned: never the search text or the answer.
    object_type = models.CharField(max_length=80, blank=True)
    object_id = models.CharField(max_length=40, blank=True)
    row_count = models.PositiveIntegerField(null=True)
    classes = _codes()

    class Meta:
        default_permissions = ()
        ordering = ("-occurred_at", "-pk")
        indexes = [
            models.Index(fields=["-occurred_at", "-id"], name="assistant_activity_latest"),
            models.Index(fields=["account", "-occurred_at"], name="assistant_activity_person"),
        ]
