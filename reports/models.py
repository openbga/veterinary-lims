"""Released reports: the numbered versions of an accession's report, each a frozen copy of what
it reports and the PDF made from that copy.

A ReportVersion is one release by a holder of the capability Can review and release results
(reports.permissions): the accession's next number (`26-000123-R1`, `26-000123-R2`), whether it
is preliminary (some ordered test is not reviewed yet, or a specimen not decided) or final (every
order reviewed or cancelled and every specimen accepted or rejected), who released it and when,
the frozen copy of what it reports (`content`, canonical JSON, reports.content) with its SHA-256,
what the release adds to it (`release`: its number, kind, time, who released it and the versions
it replaces, canonical JSON) and the PDF made from both (reports.pdf) with its SHA-256 and size.
Each version replaces every earlier version of its accession. A version may follow a final one
when a test was ordered since; reviewed results change only through amendments.

A ReportedOrder says, for each order of the accession when the version was released, how the
version reports it: reviewed (with the accepting review), pending or cancelled. The figure
Reviewed, not yet released counts accessions with a reviewed order whose latest acceptance
no version reports (reports.selectors).

Both are kept as written: never changed or deleted. The database holds that, the numbering,
the checksums, and the agreement of a version's kind, number and replaced versions with its
accession as it stands when the version is written (migration 0002). Who may release, whether an
accession may take a release now, and what the page showed are reports.services'.
"""

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone

from core.blank_text import NOT_BLANK_PATTERN

from .delivery_models import (  # noqa: F401 - registered with this app and exported here
    DeliveryMethod,
    RecipientRevocation,
    ReportDelivery,
    ReportDispatch,
    ReportRecipient,
)

# A report's PDF is at most this large (the database checks it too).
MAX_PDF_BYTES = 20 * 1024 * 1024
# Every SHA-256 is kept as 64 lowercase hexadecimal digits.
SHA256_PATTERN = r"^[0-9a-f]{64}$"
# The version's number in its code: the accession number, "-R" and the version's number.
CODE_SEPARATOR = "-R"


class Kind(models.TextChoices):
    PRELIMINARY = "preliminary", "Preliminary"
    FINAL = "final", "Final"


class ReportedState(models.TextChoices):
    """How a version reports one of its accession's orders."""

    REVIEWED = "reviewed", "Reviewed"
    PENDING = "pending", "Pending"
    CANCELLED = "cancelled", "Cancelled"


class VersionManager(models.Manager):
    def get_queryset(self):
        # Lists never load the frozen copy or the PDF; reports.selectors reads them for one
        # version.
        return super().get_queryset().defer("content", "release", "pdf")


class ReportVersion(models.Model):
    accession = models.ForeignKey(
        "accessions.Accession",
        on_delete=models.PROTECT,
        related_name="report_versions",
        editable=False,
    )
    amendment = models.OneToOneField(
        "Amendment", on_delete=models.PROTECT, related_name="successor", null=True, editable=False
    )
    number = models.PositiveIntegerField(editable=False)
    code = models.CharField("Report number", max_length=40, unique=True, editable=False)
    kind = models.CharField(max_length=20, choices=Kind.choices, editable=False)
    released_at = models.DateTimeField(editable=False)
    released_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, editable=False, related_name="+"
    )
    content = models.TextField(
        editable=False, help_text="What the version reports, as canonical JSON (reports.content)."
    )
    content_sha256 = models.CharField(max_length=64, editable=False)
    release = models.TextField(
        editable=False,
        help_text="The release's own details (number, kind, time, by whom, versions replaced), "
        "as canonical JSON.",
    )
    pdf = models.BinaryField(editable=False)
    pdf_sha256 = models.CharField("PDF SHA-256", max_length=64, editable=False)
    pdf_size = models.PositiveIntegerField(editable=False)
    orders_count = models.PositiveIntegerField(
        editable=False, help_text="How many of the accession's orders the version reports."
    )

    objects = VersionManager()

    class Meta:
        verbose_name = "report version"
        ordering = ["accession", "number"]
        constraints = [
            models.UniqueConstraint(
                fields=["accession", "number"], name="reportversion_accession_number"
            ),
            models.CheckConstraint(
                condition=Q(number__gte=1), name="reportversion_number_positive"
            ),
            models.CheckConstraint(
                condition=Q(kind__in=Kind.values), name="reportversion_kind_value"
            ),
            models.CheckConstraint(
                condition=Q(content_sha256__regex=SHA256_PATTERN, pdf_sha256__regex=SHA256_PATTERN),
                name="reportversion_sha256_format",
            ),
            models.CheckConstraint(
                condition=Q(pdf_size__gte=1, pdf_size__lte=MAX_PDF_BYTES),
                name="reportversion_pdf_size",
            ),
        ]

    def __str__(self):
        return self.code

    @property
    def is_final(self):
        return self.kind == Kind.FINAL

    @property
    def kind_label(self):
        kind = self.get_kind_display()
        return f"Amended ({kind.lower()})" if self.amendment_id else kind

    @property
    def filename(self):
        return f"{self.code}.pdf"


class ReportedOrder(models.Model):
    """One order of the accession as a version reports it."""

    version = models.ForeignKey(
        ReportVersion, on_delete=models.PROTECT, related_name="reported_orders", editable=False
    )
    order = models.ForeignKey(
        "accessions.OrderedTest",
        on_delete=models.PROTECT,
        related_name="reported_in",
        editable=False,
    )
    state = models.CharField(max_length=20, choices=ReportedState.choices, editable=False)
    case_approval = models.ForeignKey(
        "results.CaseApproval",
        on_delete=models.PROTECT,
        related_name="+",
        null=True,
        editable=False,
    )
    review = models.ForeignKey(
        "results.Review",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
        editable=False,
        help_text="The review that accepted the order, for an order reported as reviewed.",
    )

    class Meta:
        verbose_name = "reported order"
        ordering = ["version", "pk"]
        constraints = [
            models.UniqueConstraint(fields=["version", "order"], name="reportedorder_once"),
            models.CheckConstraint(
                condition=Q(state__in=ReportedState.values), name="reportedorder_state_value"
            ),
            models.CheckConstraint(
                condition=Q(state=ReportedState.REVIEWED, review__isnull=False)
                | (~Q(state=ReportedState.REVIEWED) & Q(review__isnull=True)),
                name="reportedorder_review_when_reviewed",
            ),
        ]
        indexes = [
            models.Index(
                fields=["order"],
                condition=Q(state="reviewed"),
                name="reportedorder_reviewed_idx",
            ),
        ]

    def __str__(self):
        return f"{self.version_id}/{self.order_id}"


class Amendment(models.Model):
    """A supervisor's immutable instruction. Open until the next release names it or a
    supervisor withdraws it (AmendmentWithdrawal).

    One open at a time, on the latest version. A withdrawn one leaves that version current,
    so another can be opened on it. Detail changes are recorded at opening, with their
    original and corrected values, outside the audit log.
    """

    base = models.ForeignKey(
        ReportVersion, on_delete=models.PROTECT, related_name="amendments", editable=False
    )
    opened_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+", editable=False
    )
    opened_at = models.DateTimeField(default=timezone.now, editable=False)
    reason = models.TextField(editable=False)
    details = models.JSONField(default=dict, editable=False)
    target_count = models.PositiveIntegerField(editable=False)
    case_summaries = models.JSONField(default=list, db_default=[], editable=False)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(reason__regex=NOT_BLANK_PATTERN), name="amendment_reason"
            ),
            models.CheckConstraint(
                condition=Q(target_count__gt=0) | ~Q(details={}) | ~Q(case_summaries=[]),
                name="amendment_has_changes",
            ),
        ]


class AmendmentTarget(models.Model):
    """A named line, pinned to its printed order, accepting review and starting revision."""

    amendment = models.ForeignKey(
        Amendment, on_delete=models.PROTECT, related_name="targets", editable=False
    )
    reported = models.ForeignKey(
        ReportedOrder, on_delete=models.PROTECT, related_name="targets", editable=False
    )
    original = models.ForeignKey(
        "results.ResultRevision", on_delete=models.PROTECT, related_name="+", editable=False
    )
    rejudged = models.BooleanField(default=False, editable=False)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["amendment", "original"], name="amendment_line_once"),
        ]


class AmendmentWithdrawal(models.Model):
    """A supervisor's decision to close an open amendment without a release, kept as written.

    Allowed only while nothing was corrected under it. Its reopened orders return to the
    acceptance the base version reports, which stays the current report.
    """

    amendment = models.OneToOneField(
        Amendment, on_delete=models.PROTECT, related_name="withdrawal", editable=False
    )
    withdrawn_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+", editable=False
    )
    withdrawn_at = models.DateTimeField(default=timezone.now, editable=False)
    reason = models.TextField(editable=False)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(reason__regex=NOT_BLANK_PATTERN), name="amendment_withdrawal_reason"
            ),
        ]


class ReportNoticePreference(models.Model):
    """A portal account's own email choice, independent of its access or contact record.

    Until the first change there is no row. The default also serves as the form's original
    state at revision zero.
    """

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        primary_key=True,
        on_delete=models.PROTECT,
        related_name="report_notice_preference",
    )
    enabled = models.BooleanField(default=True)
    revision = models.PositiveIntegerField(default=0)


class ReportNoticeRoute(models.Model):
    """One original way to reach the address of a version's notice.

    An account and a contact can share an address. Each remains an independent route, held by
    id and checked again before sending. The keyed digest binds the route to its address at
    release without keeping another copy of the address.
    """

    notice = models.ForeignKey("jobs.Notice", on_delete=models.PROTECT, related_name="+")
    version = models.ForeignKey(ReportVersion, on_delete=models.PROTECT, related_name="+")
    account = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT, related_name="+"
    )
    contact = models.ForeignKey(
        "clients.ClientContact", null=True, on_delete=models.PROTECT, related_name="+"
    )
    delivery = models.ForeignKey(
        ReportDelivery, null=True, on_delete=models.PROTECT, related_name="+"
    )
    address_digest = models.CharField(max_length=64, editable=False)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(account__isnull=False, contact__isnull=True)
                | Q(account__isnull=True, contact__isnull=False),
                name="reportnotice_one_route",
            ),
            models.UniqueConstraint(
                fields=["version", "account", "delivery"],
                condition=Q(account__isnull=False),
                nulls_distinct=False,
                name="reportnotice_account_delivery_once",
            ),
            models.CheckConstraint(
                condition=Q(delivery__isnull=True) | Q(account__isnull=False),
                name="reportnotice_delivery_account",
            ),
            models.UniqueConstraint(
                fields=["version", "contact"], name="reportnotice_contact_once"
            ),
        ]
