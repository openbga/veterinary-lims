"""Accessions: the laboratory's record of one submission, numbered when it is received.

An accession (Accession) names who sent it (the submitting organization, its site and
veterinarian), whose animals they are (an owner or producer organization, or a name as text),
who pays (bill_to), why the work is asked for, when the specimens were collected and when, how
and by whom they were received. It names one or more subjects. An animal keeps a copy of the
animal's species, breed, sex and age at collection as they were when the accession was received,
so a later change to the animal never changes what the accession recorded. A group keeps a
copy of its identity, species and premises, and the counts for this submission.

Numbers come from accessions.numbering: a year's counter (AccessionCounter, core.numbering) and
the prefix the administrator sets (AccessionSettings). A number is never given twice; a cancelled
accession keeps its number. Every change goes through accessions.services, which audits it; the
database's own rules are in migration 0002. The status starts at Received; Cancelled is the only
other value for now, and the items that add specimens, orders and reports add theirs.
"""

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone

from animals.vocabulary import Age, AgeUnit, Sex, age_at
from core.blank_text import NOT_BLANK_PATTERN
from core.numbering import Counter

from .group_models import GROUP_CONSTRAINTS, GroupSubjectFields
from .numbering import NUMBER_PATTERN, PREFIX_PATTERN

# The field of an accession (Accession) and of a specimen (Specimen, its own date where it has
# one) that a numeric result's reference interval is chosen by (results.intervals.Inputs): the
# collection date, the day the age is worked out on and the interval is valid for. A correction
# to it says so in the record's history (core.history).
COLLECTION_BASIS_FIELDS = frozenset({"collected_on"})

# Said beside every free-text field whose wording the change history keeps as written.
PERSON_NOTE = (
    "Do not repeat a person's name or contact details here; it is kept in the record's history."
)


class Purpose(models.TextChoices):
    """Why the submitter asks for the testing."""

    DIAGNOSTIC = "diagnostic", "Diagnostic"
    REGULATORY = "regulatory", "Regulatory"
    SURVEILLANCE = "surveillance", "Surveillance"
    RESEARCH = "research", "Research"
    EXPORT = "export", "Export"
    OTHER = "other", "Other"


class Route(models.TextChoices):
    """How the submission reached the laboratory."""

    COURIER = "courier", "Courier"
    MAIL = "mail", "Mail"
    DROP_OFF = "drop_off", "Drop-off"
    OTHER = "other", "Other"


class Priority(models.TextChoices):
    ROUTINE = "routine", "Routine"
    STAT = "stat", "STAT"


class Status(models.TextChoices):
    """Where the accession stands. Set by accessions.services (cancelling) and by the one status
    rule, accessions.orders.follow_orders: received and in progress from its orders; preliminary
    and final once a report version is released (what the released versions say, through the
    rule the reports app registers). The amended reports item adds amended."""

    RECEIVED = "received", "Received"
    IN_PROGRESS = "in_progress", "In progress"
    PRELIMINARY = "preliminary", "Preliminary"
    FINAL = "final", "Final"
    AMENDED = "amended", "Amended"
    CANCELLED = "cancelled", "Cancelled"


class SubjectKind(models.TextChoices):
    """What an accession's subject is."""

    ANIMAL = "animal", "Animal"
    GROUP = "group", "Group"
    POOL = "pool", "Pool"


class AccessionCounter(Counter):
    """The last sequence given in each year (core.numbering): `key` is the four-digit year."""


class AccessionSettings(models.Model):
    """The laboratory's accession numbering: one row (id 1), made the first time it is saved.
    Until then, numbers carry no prefix."""

    number_prefix = models.CharField(
        "Number prefix",
        max_length=4,
        blank=True,
        help_text="Up to four capital letters put before every new accession number, for example "
        "VD for VD26-000123. Leave blank for none. Numbers already given keep theirs.",
    )
    revision = models.PositiveIntegerField(default=1)

    class Meta:
        verbose_name = "accession numbering"
        constraints = [
            models.CheckConstraint(condition=Q(id=1), name="accession_settings_single_row"),
            models.CheckConstraint(
                condition=Q(number_prefix__regex=PREFIX_PATTERN),
                name="accession_settings_prefix_format",
                violation_error_message="Use up to four capital letters A to Z.",
            ),
        ]

    def __str__(self):
        return f"Accession number prefix: {self.number_prefix or 'none'}"


class Accession(models.Model):
    """One submission as the laboratory received it. Numbered once and never renumbered; the
    submitting organization never changes; cancelled with a reason, never deleted."""

    number = models.CharField("Accession number", max_length=20, unique=True, editable=False)
    year = models.PositiveSmallIntegerField(editable=False)
    sequence = models.PositiveIntegerField(editable=False)
    submitter = models.ForeignKey(
        "clients.Client",
        on_delete=models.PROTECT,
        related_name="submitted_accessions",
        verbose_name="submitting organization",
    )
    submitter_site = models.ForeignKey(
        "clients.ClientSite",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="accessions",
        verbose_name="submitting site",
    )
    veterinarian = models.ForeignKey(
        "clients.ClientContact",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="accessions",
        verbose_name="submitting veterinarian",
    )
    veterinarian_licence = models.CharField(
        "Licence or accreditation number",
        max_length=40,
        blank=True,
        help_text="The submitting veterinarian's, where given. Not shown in the change history.",
    )
    owner = models.ForeignKey(
        "clients.Client",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="owned_accessions",
        verbose_name="owner or producer organization",
    )
    owner_name = models.CharField(
        "Owner's name",
        max_length=160,
        blank=True,
        help_text="When the owner is a person the laboratory keeps no organization for. Not "
        "shown in the change history.",
    )
    bill_to = models.ForeignKey(
        "clients.Client",
        on_delete=models.PROTECT,
        related_name="billed_accessions",
        verbose_name="bill to",
    )
    # A site of kind premises of the submitter or the owner organization (accessions.services;
    # the database's rule is in migration 0021). What the report prints of it is
    # accessions.selectors.collection_premises.
    collection_premises = models.ForeignKey(
        "clients.ClientSite",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="collected_accessions",
        verbose_name="collection premises",
    )
    client_reference = models.CharField(
        "Client's reference",
        max_length=60,
        blank=True,
        help_text="The submitter's own number for this submission, exactly as written.",
    )
    purpose = models.CharField(
        "Purpose of testing", max_length=20, choices=Purpose.choices, default=Purpose.DIAGNOSTIC
    )
    collected_on = models.DateField("Collection date")
    received_at = models.DateTimeField("Received")
    received_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="+",
        verbose_name="received by",
    )
    route = models.CharField("How it came", max_length=20, choices=Route.choices)
    priority = models.CharField(max_length=10, choices=Priority.choices, default=Priority.ROUTINE)
    history = models.TextField(
        "Clinical history",
        max_length=4000,
        blank=True,
        help_text="The history the submitter gives: signs, duration, treatment, herd details. "
        f"{PERSON_NOTE}",
    )
    status = models.CharField(
        max_length=20, choices=Status.choices, default=Status.RECEIVED, editable=False
    )
    cancel_reason = models.TextField("Reason for cancelling", blank=True, editable=False)
    cancelled_at = models.DateTimeField(null=True, blank=True, editable=False)
    cancelled_by = models.ForeignKey(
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
        null=True,
        editable=False,
        related_name="+",
    )

    class Meta:
        ordering = ["-year", "-sequence"]
        constraints = [
            models.UniqueConstraint(
                fields=["year", "sequence"],
                name="accession_year_sequence",
                violation_error_message="This accession number is already taken.",
            ),
            models.CheckConstraint(
                condition=Q(number__regex=NUMBER_PATTERN),
                name="accession_number_format",
                violation_error_message="An accession number is an optional prefix, the year's "
                "two digits, a hyphen and at least six digits.",
            ),
            models.CheckConstraint(
                condition=Q(sequence__gte=1), name="accession_sequence_positive"
            ),
            models.CheckConstraint(
                condition=Q(status__in=Status.values),
                name="accession_status_value",
                violation_error_message="Choose a status from the list.",
            ),
            models.CheckConstraint(
                condition=Q(purpose__in=Purpose.values),
                name="accession_purpose_value",
                violation_error_message="Choose a purpose from the list.",
            ),
            models.CheckConstraint(
                condition=Q(route__in=Route.values),
                name="accession_route_value",
                violation_error_message="Choose how it came from the list.",
            ),
            models.CheckConstraint(
                condition=Q(priority__in=Priority.values),
                name="accession_priority_value",
                violation_error_message="Choose routine or STAT.",
            ),
            models.CheckConstraint(
                condition=Q(owner__isnull=True) | Q(owner_name=""),
                name="accession_owner_one_way",
                violation_error_message="Choose an owner organization or write the owner's name, "
                "not both.",
            ),
            models.CheckConstraint(
                condition=Q(veterinarian__isnull=False) | Q(veterinarian_licence=""),
                name="accession_licence_needs_veterinarian",
                violation_error_message="A licence or accreditation number is the submitting "
                "veterinarian's: choose the veterinarian too.",
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        status=Status.CANCELLED,
                        cancelled_at__isnull=False,
                        cancelled_by__isnull=False,
                    )
                    & Q(cancel_reason__regex=NOT_BLANK_PATTERN)
                )
                | (
                    ~Q(status=Status.CANCELLED)
                    & Q(cancelled_at__isnull=True, cancelled_by__isnull=True, cancel_reason="")
                ),
                name="accession_cancelled_with_reason",
                violation_error_message="A cancelled accession records who cancelled it, when "
                "and why.",
            ),
        ]

    def __str__(self):
        return self.number

    @property
    def is_cancelled(self):
        return self.status == Status.CANCELLED

    @property
    def is_stat(self):
        return self.priority == Priority.STAT

    @property
    def is_reported(self):
        """A released preliminary, final or amended version rules out cancellation."""
        return self.status in (Status.PRELIMINARY, Status.FINAL, Status.AMENDED)

    @property
    def owner_shown(self):
        """The owner or producer as pages name it: the organization's name, or the name as text."""
        return self.owner.name if self.owner_id else self.owner_name


class Subject(GroupSubjectFields):
    """One animal or group at receipt. A group keeps its own identification, premises and counts.
    An animal keeps a copy of its species, breed, sex and the basis of its age
    (its date of birth, or the estimated age, unit and the day it was given) as the animal's record
    gave them when the accession was received, and the age at collection worked from that basis
    (age_at_collection). The copy stays as it was when the animal's record changes later; a
    corrected collection date works the age again from the same basis."""

    accession = models.ForeignKey(Accession, on_delete=models.PROTECT, related_name="subjects")
    sequence = models.PositiveSmallIntegerField(
        editable=False, help_text="The subject's place on the accession, from 1."
    )
    kind = models.CharField(max_length=10, choices=SubjectKind.choices, default=SubjectKind.ANIMAL)
    animal = models.ForeignKey(
        "animals.Animal",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="subjects",
    )
    # Null keeps the existing name lookup. An amendment can also deliberately clear a name.
    amended_name = models.CharField(max_length=80, null=True, editable=False)
    species = models.ForeignKey("animals.Species", on_delete=models.PROTECT, related_name="+")
    breed = models.ForeignKey(
        "animals.Breed", on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    breed_text = models.CharField("Breed as written", max_length=80, blank=True)
    sex = models.CharField(max_length=20, choices=Sex.choices, blank=True)
    birth_date = models.DateField("Date of birth", null=True, blank=True)
    estimated_age_value = models.DecimalField(
        "Estimated age", max_digits=6, decimal_places=2, null=True, blank=True
    )
    estimated_age_unit = models.CharField(
        "Age unit", max_length=10, choices=AgeUnit.choices, blank=True
    )
    estimated_age_given_on = models.DateField("Age given on", null=True, blank=True)
    age_days = models.DecimalField(
        "Age at collection in days",
        # Exact for an estimate of two decimal places in any unit (a month is 30.4375 days).
        max_digits=14,
        decimal_places=6,
        null=True,
        blank=True,
        help_text="Exactly, from the date of birth or the estimate (animals.vocabulary.age_at).",
    )
    age_estimated = models.BooleanField(default=False)
    age_text = models.CharField("Age at collection", max_length=40, blank=True)
    created_at = models.DateTimeField(default=timezone.now, editable=False)

    class Meta:
        ordering = ["accession", "sequence"]
        constraints = [
            models.UniqueConstraint(
                fields=["accession", "sequence"], name="accession_subject_sequence"
            ),
            models.UniqueConstraint(
                fields=["accession", "animal"],
                name="accession_subject_animal_once",
                violation_error_message="This animal is already on the accession.",
            ),
            models.CheckConstraint(
                condition=Q(kind__in=SubjectKind.values), name="accession_subject_kind_value"
            ),
            models.CheckConstraint(
                condition=~Q(kind=SubjectKind.ANIMAL) | Q(animal__isnull=False),
                name="accession_subject_animal_named",
                violation_error_message="An animal subject names its animal.",
            ),
            *GROUP_CONSTRAINTS,
            models.CheckConstraint(
                condition=Q(breed__isnull=True) | Q(breed_text=""),
                name="accession_subject_breed_one_way",
            ),
            models.CheckConstraint(
                condition=Q(birth_date__isnull=True) | Q(estimated_age_value__isnull=True),
                name="accession_subject_age_basis_one_way",
            ),
            models.CheckConstraint(
                condition=Q(
                    estimated_age_value__isnull=True,
                    estimated_age_unit="",
                    estimated_age_given_on__isnull=True,
                )
                | Q(
                    estimated_age_value__isnull=False,
                    estimated_age_value__gte=0,
                    estimated_age_unit__in=AgeUnit.values,
                    estimated_age_given_on__isnull=False,
                ),
                name="accession_subject_estimate_complete",
            ),
            models.CheckConstraint(
                condition=(Q(age_days__isnull=True) & Q(age_estimated=False) & Q(age_text=""))
                | (Q(age_days__isnull=False) & Q(age_days__gte=0) & ~Q(age_text="")),
                name="accession_subject_age_complete",
                violation_error_message="An age at collection is its days and its text, or none.",
            ),
        ]

    def __str__(self):
        return f"{self.accession_id}/{self.sequence}"

    @property
    def animal_name(self):
        if self.amended_name is not None:
            return self.amended_name
        return self.animal.name if self.animal_id else ""

    @property
    def animal_label(self):
        return self.animal_name or (self.animal.number if self.animal_id else "")

    @property
    def breed_shown(self):
        return self.breed.name if self.breed_id else self.breed_text

    @property
    def age(self):
        """The copied age at collection as an animals.vocabulary.Age, or None."""
        return None if self.age_days is None else Age(self.age_days, self.age_estimated)

    def copy_basis(self, animal):
        """Take `animal`'s species, breed, sex and age basis as its record gives them now."""
        for name in (
            "species_id",
            "breed_id",
            "breed_text",
            "sex",
            "birth_date",
            "estimated_age_value",
            "estimated_age_unit",
            "estimated_age_given_on",
        ):
            setattr(self, name, getattr(animal, name))

    def age_at_collection(self, collected_on):
        """Work the age on `collected_on` from the copied basis (animals.vocabulary.age_at) and
        store it in age_days, age_estimated and age_text (none before the basis begins)."""
        age = age_at(
            collected_on,
            birth_date=self.birth_date,
            estimated_value=self.estimated_age_value,
            estimated_unit=self.estimated_age_unit,
            estimated_on=self.estimated_age_given_on,
        )
        if age is None:
            self.age_days, self.age_estimated, self.age_text = None, False, ""
        else:
            self.age_days, self.age_estimated = age.days, age.estimated
            self.age_text = age.describe()
        return age


# Specimens and the laboratory's rejection reasons (the specimens item), and the tests ordered on
# them (the order tests item).
from .bulk_models import BulkReceipt, BulkRow  # noqa: E402, F401
from .official_models import OfficialDeclaration, OfficialOrder  # noqa: E402, F401
from .order_models import OrderedTest  # noqa: E402, F401
from .pool_models import Pool, PoolMember, PoolRevision  # noqa: E402, F401
from .specimen_models import RejectionReason, Specimen  # noqa: E402, F401
