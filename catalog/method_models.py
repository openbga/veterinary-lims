"""The method register: the method behind each test, its approval status and its evidence.

A method is the laboratory's own description of how one test is performed (its name, the
procedure document that describes it and a summary of its principle and scope). A test has a
history of methods, numbered 1, 2, ... in the order they were recorded; at most one of them is
approved at a time (the database keeps it so), and that one is the method the test is performed
under. Each test revision written from then on names it (TestRevision.method), so an order made
against a revision, and the result and report made from that order, can say under which method
they were produced.

Status. A method is recorded in development, with its evidence. A supervisor or pathologist who
neither recorded the method nor changed it, nor recorded its evidence, approves it: their account
and the laboratory's day of the act are recorded (`approved_by`, `approved_on`, `approved_at`).
Approving a new method of a test retires the one approved before. A method is retired with a
reason, from development or once approved, and then nothing about it changes again: retired
methods' records, their evidence and its files are kept. Approval records the laboratory's own
decision that the method may be used; it does not make the laboratory accredited, compliant or
validated.

Evidence. A MethodEvidence record summarizes the documented evidence that the method is fit for
its intended use (a validation, a verification, or another documented demonstration), kept in full
in the laboratory's document system and, when given, attached as files through the attachments
app. A record is never edited; while its method is in development it can be withdrawn with a
reason and stays listed.

Changes. While a method is in development its name, procedure and summary can be changed. Once
approved they change only through a correction with a reason (MethodCorrection keeps the values
before and after) or a new method. Changes go through catalog.methods; the database refuses every
other change (migration 0016).
"""

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone

from core.blank_text import NOT_BLANK_PATTERN, WHITESPACE
from core.blank_text import is_blank as _is_blank


def is_blank(text):
    """Whether `text` is empty or only whitespace (core.blank_text, which database rules share)."""
    return _is_blank(text or "")


def stripped(text):
    """`text` without whitespace before and after, as core.blank_text reads whitespace."""
    return (text or "").strip(WHITESPACE)


def _given(name):
    return Q(**{f"{name}__regex": NOT_BLANK_PATTERN})


class MethodStatus(models.TextChoices):
    DEVELOPMENT = "development", "In development"
    APPROVED = "approved", "Approved"
    RETIRED = "retired", "Retired"


class EvidenceKind(models.TextChoices):
    """What the evidence is. Validation and verification follow the words of ISO/IEC 17025:2017
    §7.2.2 and §7.2.1.5; the record keeps what the laboratory says, it does not judge it."""

    VALIDATION = "validation", "Validation"
    VERIFICATION = "verification", "Verification"
    OTHER = "other", "Other documented evidence"


class Method(models.Model):
    test = models.ForeignKey(
        "catalog.Test",
        on_delete=models.PROTECT,
        related_name="methods",
        help_text="The test the method performs. It never changes once saved.",
    )
    version = models.PositiveIntegerField(
        help_text="1 for a test's first method, then 2, 3, ... It never changes once saved."
    )
    name = models.CharField(
        max_length=120,
        help_text="A short name for the method, for example Chemistry record A.",
    )
    procedure_ref = models.CharField(
        "Procedure document",
        max_length=200,
        help_text="The identifier and revision of the laboratory's document, for "
        "example EXAMPLE-04 revision 3.",
    )
    summary = models.TextField(
        "Principle and scope",
        max_length=2000,
        blank=True,
        help_text="Optional. Summarize the intended use and scope. Keep procedural details in the "
        "referenced document. Do not put a person's details here.",
    )
    status = models.CharField(
        max_length=12, choices=MethodStatus.choices, default=MethodStatus.DEVELOPMENT
    )
    is_demo = models.BooleanField(
        "Demonstration value",
        default=False,
        help_text="Invented by the demonstration seed; pages mark it as a demonstration value.",
    )
    created_at = models.DateTimeField(default=timezone.now)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    approved_on = models.DateField("Approved on", null=True, blank=True)
    approved_at = models.DateTimeField(null=True, blank=True)
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
        verbose_name="Approved by",
    )
    retired_on = models.DateField("Retired on", null=True, blank=True)
    retired_at = models.DateTimeField(null=True, blank=True)
    retired_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
        verbose_name="Retired by",
    )
    retired_reason = models.TextField("Reason for retiring", max_length=1000, blank=True)
    revision = models.PositiveIntegerField(default=1)

    class Meta:
        ordering = ["test", "-version"]
        constraints = [
            models.UniqueConstraint(
                fields=["test", "version"],
                name="method_test_version",
                violation_error_message="Another method of this test has this number.",
            ),
            models.UniqueConstraint(
                fields=["test"],
                condition=Q(status="approved"),
                name="method_one_approved",
                violation_error_message="Another method of this test is approved.",
            ),
            models.CheckConstraint(condition=Q(version__gte=1), name="method_version"),
            models.CheckConstraint(
                condition=Q(status__in=["development", "approved", "retired"]),
                name="method_status_known",
                violation_error_message="A method is in development, approved or retired.",
            ),
            models.CheckConstraint(
                condition=_given("name") & _given("procedure_ref"),
                name="method_stated",
                violation_error_message="Give the method's name and procedure document.",
            ),
            models.CheckConstraint(
                condition=Q(
                    status="development",
                    approved_on__isnull=True,
                    approved_at__isnull=True,
                    approved_by__isnull=True,
                )
                | Q(
                    ~Q(status="development"),
                    approved_on__isnull=False,
                    approved_at__isnull=False,
                    approved_by__isnull=False,
                )
                | Q(
                    status="retired",
                    approved_on__isnull=True,
                    approved_at__isnull=True,
                    approved_by__isnull=True,
                ),
                name="method_approval_complete",
                violation_error_message="An approved method names who approved it and when; a "
                "method in development names neither.",
            ),
            models.CheckConstraint(
                condition=Q(
                    ~Q(status="retired"),
                    retired_on__isnull=True,
                    retired_at__isnull=True,
                    retired_by__isnull=True,
                    retired_reason="",
                )
                | Q(
                    _given("retired_reason"),
                    status="retired",
                    retired_on__isnull=False,
                    retired_at__isnull=False,
                    retired_by__isnull=False,
                ),
                name="method_retirement_complete",
                violation_error_message="A retired method names who retired it, when and why.",
            ),
        ]

    def __str__(self):
        return f"{self.name} (method {self.version})"

    @property
    def label(self):
        """How pages name the method beside its test: "Method 2 · Synthetic method B"."""
        return f"Method {self.version} · {self.name}"

    @property
    def is_development(self):
        return self.status == MethodStatus.DEVELOPMENT

    @property
    def is_approved(self):
        return self.status == MethodStatus.APPROVED

    @property
    def is_retired(self):
        return self.status == MethodStatus.RETIRED

    @property
    def status_tone(self):
        return {"approved": "success", "development": "warning"}.get(self.status, "neutral")


class MethodEvidence(models.Model):
    """One record of the evidence that a method is fit for its intended use, summarizing a report
    kept in the laboratory's document system. Never edited; withdrawn with a reason while its
    method is in development, and kept."""

    method = models.ForeignKey(Method, on_delete=models.PROTECT, related_name="evidence")
    kind = models.CharField(max_length=16, choices=EvidenceKind.choices)
    title = models.CharField(
        max_length=160,
        help_text="A short name, for example Verification against the manufacturer's claims.",
    )
    report_ref = models.CharField(
        "Report",
        max_length=200,
        help_text="The report with its revision, as kept in the laboratory's document system.",
    )
    completed_on = models.DateField(
        "Completed on", help_text="The day the report was completed. Not in the future."
    )
    statement = models.TextField(
        "What it shows",
        max_length=2000,
        help_text="The report's conclusion about the method's fitness for its intended use, with "
        "any conditions. Do not put a person's details here.",
    )
    recorded_at = models.DateTimeField(default=timezone.now)
    recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    withdrawn_at = models.DateTimeField(null=True, blank=True)
    withdrawn_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    withdrawal_reason = models.TextField(blank=True, max_length=1000)

    class Meta:
        verbose_name = "method evidence record"
        ordering = ["method", "-completed_on", "-pk"]
        constraints = [
            models.CheckConstraint(
                condition=_given("title") & _given("report_ref") & _given("statement"),
                name="methodevidence_stated",
                violation_error_message="Give the title, the report and what it shows.",
            ),
            models.CheckConstraint(
                condition=Q(
                    withdrawn_at__isnull=True, withdrawn_by__isnull=True, withdrawal_reason=""
                )
                | Q(
                    _given("withdrawal_reason"),
                    withdrawn_at__isnull=False,
                    withdrawn_by__isnull=False,
                ),
                name="methodevidence_withdrawal_complete",
                violation_error_message="A withdrawn record names who withdrew it, when and why.",
            ),
        ]

    def __str__(self):
        return self.title

    @property
    def is_withdrawn(self):
        return self.withdrawn_at is not None


class MethodCorrection(models.Model):
    """A correction of an approved method's name, procedure or summary: the values before and
    after, the reason, who and when. Append-only (migration 0016); the method's row changes those
    fields only together with one of these, for the revision the correction made."""

    method = models.ForeignKey(Method, on_delete=models.PROTECT, related_name="corrections")
    revision = models.PositiveIntegerField(help_text="The method's revision this correction made.")
    before = models.JSONField()
    after = models.JSONField()
    reason = models.TextField(max_length=1000)
    corrected_at = models.DateTimeField(default=timezone.now)
    corrected_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )

    class Meta:
        ordering = ["method", "-revision"]
        constraints = [
            models.UniqueConstraint(
                fields=["method", "revision"], name="methodcorrection_method_revision"
            ),
            models.CheckConstraint(condition=_given("reason"), name="methodcorrection_reason"),
        ]

    def __str__(self):
        return f"Correction of {self.method} at revision {self.revision}"
