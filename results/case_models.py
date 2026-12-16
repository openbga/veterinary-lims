"""Administrative case records. The gross findings are a normal versioned text result."""

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone

from core.blank_text import NOT_BLANK_PATTERN


class NecropsyCase(models.Model):
    order = models.OneToOneField(
        "accessions.OrderedTest", on_delete=models.PROTECT, related_name="necropsy_case"
    )
    first_finding = models.OneToOneField(
        "results.ResultRevision", on_delete=models.PROTECT, related_name="+"
    )

    @property
    def first_recorded_at(self):
        return self.first_finding.changed_at


class CaseEntry(models.Model):
    """Corrections are new rows. The original author and time stay with every entry."""

    case = models.ForeignKey(NecropsyCase, on_delete=models.PROTECT)
    number = models.PositiveIntegerField()
    recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    recorded_at = models.DateTimeField(default=timezone.now, editable=False)
    reason = models.TextField(blank=True)

    class Meta:
        abstract = True
        ordering = ("case", "number")
        constraints = [
            models.UniqueConstraint(fields=("case", "number"), name="%(class)s_version"),
            models.CheckConstraint(
                condition=Q(number=1, reason="") | Q(number__gt=1, reason__regex=NOT_BLANK_PATTERN),
                name="%(class)s_reason",
            ),
        ]


# The listed dispositions. "Other" keeps the laboratory's own wording on one line
# (core.widgets.ListOrOtherField), so the record stores the text as chosen or typed.
DISPOSITIONS = ("Cremation", "Disposal", "Return")
DISPOSITION_MAX = 80


class CaseDisposition(CaseEntry):
    disposition = models.CharField(max_length=DISPOSITION_MAX)
    date = models.DateField()

    class Meta(CaseEntry.Meta):
        constraints = [
            *CaseEntry.Meta.constraints,
            models.CheckConstraint(
                condition=Q(disposition__regex=NOT_BLANK_PATTERN) & ~Q(disposition__contains="\n"),
                name="case_disposition_value",
            ),
        ]


class CaseSummary(CaseEntry):
    text = models.TextField()

    class Meta(CaseEntry.Meta):
        constraints = [
            *CaseEntry.Meta.constraints,
            models.CheckConstraint(
                condition=Q(text__regex=NOT_BLANK_PATTERN), name="case_summary_text"
            ),
        ]


class CaseApproval(models.Model):
    """A new approval can sign unchanged wording against a different set of section reviews."""

    summary = models.ForeignKey(CaseSummary, on_delete=models.PROTECT, related_name="approvals")
    sign_off = models.OneToOneField("core.SignOff", on_delete=models.PROTECT, related_name="+")
