"""Specimens on an accession, their condition on receipt and the receipt decision, and the
laboratory's list of reasons for rejecting one.

A specimen (Specimen) is one specimen of one of the accession's animals (its Subject): its type
(catalog.SpecimenType), the number of containers it came in, and its own collection date when it
differs from the accession's. Its identifier is the accession number, a hyphen and its place on
the accession (`26-000123-1`, accessions.numbering), issued under the accession's row lock
and never given again: a specimen is never deleted, and a rejected specimen or a cancelled
accession keeps its identifier. Each derived specimen extends its parent's identifier
(`26-000123-1.2`).

On receipt the laboratory records the coolant as it found it and any container problems, and
decides the specimen: accepted; accepted with a deviation (the deviation, whether the client was
consulted and asked for testing to go ahead, and the statement the report prints naming the results
the deviation may affect); or rejected, with a reason from the laboratory's list (RejectionReason)
and a note. A specimen may wait for the decision (pending). Tests are ordered only on an accepted
specimen, with or without a deviation (accessions.specimen_selectors.orderable_specimens).

What this records supports ISO/IEC 17025:2017 §7.4.2 (unambiguous identification of items, kept
while the laboratory holds them, allowing subdivision) and §7.4.3 (deviations on receipt recorded,
the customer consulted, and a disclaimer in the report naming the results a deviation may affect),
as reproduced in the FDA and Vet-LIRN white paper (2022). It records what the laboratory did; it
does not make a laboratory conform.

Receipt changes go through accessions.specimens and preparations through accessions.derived.
Both record their audit events in the saving transaction. Migrations 0004, 0006 and 0030
enforce the database rules.
"""

from django.conf import settings
from django.contrib.postgres.fields import ArrayField
from django.db import models
from django.db.models import Q
from django.db.models.functions import Lower
from django.utils import timezone
from django.utils.translation import gettext_noop

from animals.models import CODE_MAX, CODE_PATTERN, code_format
from core.blank_text import NOT_BLANK_PATTERN

# Said beside every free-text field whose wording the change history keeps as written.
PERSON_NOTE = gettext_noop(
    "Do not repeat a person's name or contact details here; it is kept in the record's history."
)
MAX_CONTAINERS = 99
NARRATIVE_MAX = 2000


class CoolantState(models.TextChoices):
    """The coolant as the laboratory found it when the specimen arrived."""

    NONE = "none", "No coolant (ambient)"
    COLD = "cold", "Cold packs, still cold"
    WARM = "warm", "Cold packs, warm"
    DRY_ICE = "dry_ice", "Dry ice present"
    DRY_ICE_GONE = "dry_ice_gone", "Dry ice gone"


class ContainerProblem(models.TextChoices):
    BROKEN = "broken", "Broken"
    LEAKED = "leaked", "Leaked"
    UNLABELLED = "unlabelled", "Unlabelled"
    WRONG_TUBE = "wrong_tube", "Wrong tube"


class DerivedKind(models.TextChoices):
    ALIQUOT = "aliquot", "Aliquot"
    CASSETTE = "cassette", "Tissue cassette"
    BLOCK = "block", "Tissue block"
    SLIDE = "slide", "Slide"
    ISOLATE = "isolate", "Culture isolate"
    EXTRACT = "extract", "Nucleic acid extract"


class Decision(models.TextChoices):
    """The receipt decision. Accepted and accepted with a deviation may take tests."""

    PENDING = "pending", "Not decided yet"
    ACCEPTED = "accepted", "Accepted"
    DEVIATION = "deviation", "Accepted with a deviation"
    REJECTED = "rejected", "Rejected"


# The decisions on which tests may be ordered.
TESTABLE = (Decision.ACCEPTED, Decision.DEVIATION)


class RejectionReason(models.Model):
    """One of the laboratory's reasons for rejecting a specimen: a code that never changes, the
    wording the report prints, and whether it is offered. Retired, never deleted."""

    code = models.CharField(
        max_length=CODE_MAX,
        unique=True,
        validators=[code_format],
        help_text="The laboratory's short code, for example LEAKED. Letters are saved as "
        "capitals. It never changes once saved.",
        error_messages={"unique": "Another rejection reason already uses this code."},
    )
    label = models.CharField(
        "Wording",
        max_length=160,
        help_text="As staff choose it and the report prints it, for example Container leaked in "
        "transit.",
    )
    is_active = models.BooleanField("Active", default=True)
    revision = models.PositiveIntegerField(default=1)
    created_at = models.DateTimeField(default=timezone.now, editable=False)

    class Meta:
        ordering = ["label", "pk"]
        constraints = [
            models.UniqueConstraint(
                Lower("label"),
                condition=Q(is_active=True),
                name="rejectionreason_active_label",
                violation_error_message="Another active rejection reason already has this wording.",
            ),
            models.CheckConstraint(
                condition=Q(code__regex=CODE_PATTERN),
                name="rejectionreason_code_format",
                violation_error_message="Use capital letters, digits, hyphens and underscores in "
                "the code.",
            ),
            models.CheckConstraint(
                condition=Q(label__regex=NOT_BLANK_PATTERN),
                name="rejectionreason_label_given",
                violation_error_message="Write the wording.",
            ),
        ]

    def __str__(self):
        return self.label


def _no_deviation():
    return Q(deviation="", report_statement="", client_consulted=False, client_asked=False)


def _no_rejection():
    return Q(rejection_reason__isnull=True, rejection_note="")


def _decided():
    return Q(decided_at__isnull=False, decided_by__isnull=False)


class Specimen(models.Model):
    accession = models.ForeignKey(
        "accessions.Accession", on_delete=models.PROTECT, related_name="specimens"
    )
    subject = models.ForeignKey(
        "accessions.Subject",
        on_delete=models.PROTECT,
        related_name="specimens",
        verbose_name="animal",
    )
    parent = models.ForeignKey(
        "self",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="children",
        editable=False,
    )
    kind = models.CharField(
        max_length=20, choices=DerivedKind.choices, blank=True, default="", db_default=""
    )
    made_on = models.DateField("Date made", null=True, blank=True)
    is_demonstration = models.BooleanField(default=False, db_default=False, editable=False)
    sequence = models.PositiveIntegerField(
        editable=False,
        help_text="The received specimen's place on the accession or the derived specimen's place "
        "under its parent, from 1.",
    )
    code = models.CharField("Specimen identifier", max_length=40, unique=True, editable=False)
    specimen_type = models.ForeignKey(
        "catalog.SpecimenType",
        on_delete=models.PROTECT,
        related_name="+",
        verbose_name="specimen type",
    )
    containers = models.PositiveSmallIntegerField(
        "Containers",
        default=1,
        null=True,
        blank=True,
        help_text="How many tubes, cups, jars or bags it came in.",
    )
    collected_on = models.DateField(
        "Collection date",
        null=True,
        blank=True,
        help_text="Kept only when it differs from the accession's collection date.",
    )
    coolant_state = models.CharField(
        "Coolant on arrival", max_length=20, choices=CoolantState.choices, blank=True
    )
    container_problems = ArrayField(
        models.CharField(max_length=20, choices=ContainerProblem.choices),
        default=list,
        blank=True,
        verbose_name="container problems",
    )
    decision = models.CharField(
        max_length=20,
        choices=Decision.choices,
        default=Decision.PENDING,
        null=True,
        blank=True,
        editable=False,
    )
    deviation = models.TextField(
        "Deviation",
        max_length=NARRATIVE_MAX,
        blank=True,
        help_text="How the specimen departs from what the laboratory specifies, as found on "
        f"receipt. {PERSON_NOTE}",
    )
    client_consulted = models.BooleanField("Client consulted", default=False)
    client_asked = models.BooleanField("Client asked for testing to go ahead", default=False)
    report_statement = models.TextField(
        "Statement for the report",
        max_length=NARRATIVE_MAX,
        blank=True,
        help_text=f"Printed on the report: which results the deviation may affect. {PERSON_NOTE}",
    )
    rejection_reason = models.ForeignKey(
        RejectionReason,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="specimens",
        verbose_name="reason for rejecting",
    )
    rejection_note = models.TextField(
        "Note on the rejection",
        max_length=NARRATIVE_MAX,
        blank=True,
        help_text=f"What was found, and what the client was told. {PERSON_NOTE}",
    )
    decided_at = models.DateTimeField(null=True, blank=True, editable=False)
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        editable=False,
        related_name="+",
    )
    revision = models.PositiveIntegerField(default=1)
    created_at = models.DateTimeField(default=timezone.now, editable=False)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        editable=False,
        related_name="+",
    )

    class Meta:
        ordering = ["accession", "sequence"]
        # The supervisor dashboard's receipt outcomes count decisions by month from these times
        # (accessions.dashboard.outcomes), as the Specimens list's Decided dates filter them.
        indexes = [
            models.Index(
                fields=["decided_at"],
                condition=Q(decided_at__isnull=False),
                name="specimen_decided_at",
            )
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["accession", "sequence"],
                condition=Q(parent__isnull=True),
                name="specimen_accession_sequence",
                violation_error_message="This specimen identifier is already taken.",
            ),
            models.UniqueConstraint(
                fields=["parent", "sequence"],
                condition=Q(parent__isnull=False),
                name="specimen_parent_sequence",
                violation_error_message="This derived specimen identifier is already taken.",
            ),
            models.CheckConstraint(
                condition=Q(
                    parent__isnull=True,
                    kind="",
                    made_on__isnull=True,
                    decision__isnull=False,
                    containers__isnull=False,
                )
                | (
                    Q(
                        parent__isnull=False,
                        kind__in=DerivedKind.values,
                        made_on__isnull=False,
                        decision__isnull=True,
                        containers__isnull=True,
                        coolant_state="",
                        collected_on__isnull=True,
                        container_problems=[],
                        decided_at__isnull=True,
                        decided_by__isnull=True,
                    )
                    & _no_deviation()
                    & _no_rejection()
                ),
                name="specimen_received_or_derived",
                violation_error_message="Give receipt details for a received specimen or a kind "
                "and date made for a derived specimen.",
            ),
            models.CheckConstraint(condition=Q(sequence__gte=1), name="specimen_sequence_positive"),
            models.CheckConstraint(
                condition=Q(containers__gte=1, containers__lte=MAX_CONTAINERS),
                name="specimen_containers_range",
                violation_error_message=f"Give between 1 and {MAX_CONTAINERS} containers.",
            ),
            models.CheckConstraint(
                condition=Q(coolant_state__in=CoolantState.values) | Q(parent__isnull=False),
                name="specimen_coolant_state_value",
                violation_error_message="Choose the coolant as found from the list.",
            ),
            models.CheckConstraint(
                condition=Q(container_problems__contained_by=ContainerProblem.values),
                name="specimen_container_problems_values",
                violation_error_message="Choose container problems from the list.",
            ),
            models.CheckConstraint(
                condition=Q(decision__in=Decision.values),
                name="specimen_decision_value",
                violation_error_message="Choose a decision from the list.",
            ),
            models.CheckConstraint(
                condition=Q(client_asked=False) | Q(client_consulted=True),
                name="specimen_asked_when_consulted",
                violation_error_message="The client asked for testing to go ahead only when "
                "consulted.",
            ),
            models.CheckConstraint(
                condition=(
                    Q(decision=Decision.PENDING)
                    & Q(decided_at__isnull=True, decided_by__isnull=True)
                    & _no_deviation()
                    & _no_rejection()
                )
                | (Q(decision=Decision.ACCEPTED) & _decided() & _no_deviation() & _no_rejection())
                | (
                    Q(decision=Decision.DEVIATION)
                    & _decided()
                    & Q(
                        deviation__regex=NOT_BLANK_PATTERN,
                        report_statement__regex=NOT_BLANK_PATTERN,
                    )
                    & _no_rejection()
                )
                | (
                    Q(decision=Decision.REJECTED)
                    & _decided()
                    & _no_deviation()
                    & Q(rejection_reason__isnull=False, rejection_note__regex=NOT_BLANK_PATTERN)
                ),
                name="specimen_decision_complete",
                violation_error_message="A decision records what it needs: a deviation its text "
                "and the report's statement, a rejection its reason and note, and every decision "
                "who made it and when.",
            ),
        ]

    def __str__(self):
        return self.code

    @property
    def display_code(self):
        return f"{self.code} (demonstration)" if self.is_demonstration else self.code

    @property
    def collection_date(self):
        """The day it was collected: its own date or the accession's. A derived specimen holds no
        collection date: it was collected when its received specimen was (results judge its
        numbers on that day), read through its parents, which never change."""
        received = self
        while received.parent_id is not None:
            received = received.parent
        return received.collected_on or received.accession.collected_on

    @property
    def is_testable(self):
        """The receipt decision permits testing, directly or through a fixed parent chain.

        The database admits a child only below an eligible parent and preserves eligibility as
        long as it has children. Accession cancellation is checked separately by the selector.
        """
        return self.parent_id is not None or self.decision in TESTABLE

    @property
    def is_pending(self):
        return self.decision == Decision.PENDING

    def problems_shown(self):
        labels = dict(ContainerProblem.choices)
        return [labels.get(value, value) for value in self.container_problems]
