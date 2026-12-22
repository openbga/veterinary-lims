"""Laboratory policy, the facts matched at acceptance, and the record of prior notification.

A code identifies one condition through all its revisions. Each revision freezes the catalog
line and its set of equality alternatives. No record has a mutable current pointer.
"""

from datetime import timedelta

from django.conf import settings
from django.db import models
from django.db.models import F, Q
from django.utils import timezone

from catalog.models import CODE_MAX, CODE_PATTERN
from catalog.revisions import revision_components
from core.blank_text import NOT_BLANK_PATTERN
from results.models import DECIMAL_PLACES, TEXT_MAX, WHOLE_DIGITS, ExactDecimalField, Qualifier


def _present(*names):
    return Q(**{f"{name}__regex": NOT_BLANK_PATTERN for name in names})


def _actor():
    return models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")


class Condition(models.Model):
    code = models.CharField(max_length=CODE_MAX)
    revision = models.PositiveIntegerField()
    list_version = models.CharField(max_length=80)
    name = models.CharField(max_length=120)
    authority = models.CharField(max_length=160)
    category = models.CharField(max_length=80)
    source = models.TextField(max_length=TEXT_MAX)
    target_minutes = models.PositiveIntegerField()
    test_revision = models.ForeignKey("catalog.TestRevision", on_delete=models.PROTECT)
    component = models.ForeignKey("catalog.Component", on_delete=models.PROTECT)
    # Symbols can change independently of the test revision. Capture what the writer saw.
    unit_symbol = models.CharField(max_length=40, blank=True)
    rule_count = models.PositiveIntegerField()
    is_active = models.BooleanField()
    published_at = models.DateTimeField()
    published_by = _actor()
    reason = models.TextField(max_length=TEXT_MAX, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["code", "revision"], name="condition_revision"),
            models.CheckConstraint(
                condition=Q(code__regex=CODE_PATTERN, target_minutes__gt=0)
                & _present("list_version", "name", "authority", "category", "source")
                & (
                    Q(revision=1, reason="", is_active=True)
                    | Q(revision__gt=1) & _present("reason")
                )
                & (Q(is_active=True, rule_count__gt=0) | Q(is_active=False, rule_count=0)),
                name="condition_policy_present",
            ),
        ]

    @property
    def line(self):
        return next(
            line
            for line in revision_components(self.test_revision)
            if line.component_id == self.component_id
        )

    @property
    def test_code(self):
        return self.test_revision.content["test"]["code"]

    def __str__(self):
        return f"{self.code} · {self.name}"


class Rule(models.Model):
    """One of a revision's alternatives. The kind and unit are on its frozen test line."""

    condition = models.ForeignKey(Condition, on_delete=models.PROTECT, related_name="rules")
    value = models.TextField(max_length=TEXT_MAX)
    choice = models.ForeignKey("catalog.ChoiceValue", null=True, on_delete=models.PROTECT)
    qualifier = models.CharField(max_length=1, blank=True, choices=Qualifier.choices)
    number = ExactDecimalField(
        null=True, max_digits=WHOLE_DIGITS + DECIMAL_PLACES, decimal_places=DECIMAL_PLACES
    )

    class Meta:
        ordering = ["pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["condition", "number", "qualifier"], name="rule_number_once"
            ),
            models.UniqueConstraint(fields=["condition", "choice"], name="rule_choice_once"),
            models.CheckConstraint(
                condition=_present("value") & Q(qualifier__in=Qualifier.values),
                name="rule_value_present",
            ),
        ]


class Match(models.Model):
    """The first accepted review matching this condition and immutable result revision."""

    code = models.CharField(max_length=CODE_MAX)
    rule = models.ForeignKey(Rule, on_delete=models.PROTECT)
    review = models.ForeignKey("results.Review", on_delete=models.PROTECT)
    result_revision = models.ForeignKey("results.ResultRevision", on_delete=models.PROTECT)
    due_at = models.DateTimeField(db_index=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["code", "result_revision"], name="match_once_per_revision"
            ),
        ]

    @property
    def condition(self):
        return self.rule.condition

    @property
    def reviewed_line(self):
        return next(
            line
            for line in revision_components(self.review.order.test_revision)
            if line.component_id == self.condition.component_id
        )

    @property
    def elapsed(self):
        elapsed = (self.as_of - self.review.reviewed_at) // timedelta(minutes=1)
        hours, minutes = divmod(max(0, elapsed), 60)
        return f"{hours} h {minutes} min" if hours else f"{minutes} min"

    @property
    def tone(self):
        return {"Pending": "warning", "Overdue": "danger", "Recorded": "success"}.get(
            self.status, "neutral"
        )

    @property
    def status(self):
        if not self.is_current:
            return "Earlier review"
        if self.has_notification:
            return "Recorded"
        return "Overdue" if self.due_at < self.as_of else "Pending"


class Action(models.TextChoices):
    RECORD = "record", "Recorded"
    CORRECT = "correct", "Corrected"
    WITHDRAW = "withdraw", "Withdrawn"


DETAILS = ("authority", "person", "channel", "notified_by", "case_class", "follow_up")


class Notification(models.Model):
    match = models.ForeignKey(Match, on_delete=models.PROTECT, related_name="entries")
    previous = models.OneToOneField(
        "self", null=True, on_delete=models.PROTECT, related_name="successor"
    )
    action = models.CharField(max_length=10, choices=Action)
    authority = models.CharField(max_length=160, blank=True)
    person = models.CharField(max_length=120, blank=True)
    channel = models.CharField(max_length=80, blank=True)
    notified_by = models.CharField(max_length=120, blank=True)
    notified_at = models.DateTimeField(null=True)
    case_class = models.CharField(max_length=80, blank=True)
    follow_up = models.TextField(max_length=TEXT_MAX, blank=True)
    reason = models.TextField(max_length=TEXT_MAX, blank=True)
    recorded_by = _actor()
    recorded_at = models.DateTimeField(default=timezone.now)

    @property
    def audit_action(self):
        """The audit action that records this entry: notification.recorded, .corrected or
        .withdrawn (core.history.ACTION_KINDS)."""
        return f"notification.{self.get_action_display().lower()}"

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["match"], condition=Q(previous=None), name="notification_first_once"
            ),
            models.CheckConstraint(
                condition=(
                    Q(action=Action.RECORD, reason="")
                    | Q(action__in=(Action.CORRECT, Action.WITHDRAW), previous__isnull=False)
                    & _present("reason")
                )
                & (
                    Q(action=Action.WITHDRAW, notified_at=None, **dict.fromkeys(DETAILS, ""))
                    | Q(
                        action__in=(Action.RECORD, Action.CORRECT),
                        notified_at__isnull=False,
                        notified_at__lte=F("recorded_at"),
                    )
                    & _present(*DETAILS)
                ),
                name="notification_complete_or_withdrawn",
            ),
        ]
