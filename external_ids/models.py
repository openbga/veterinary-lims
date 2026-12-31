"""Identifiers that other systems give to the laboratory's accessions, animals and specimens.

A practice's visit or requisition number, a referral laboratory's accession number, a state record
number: each is held as the other system writes it, beside the laboratory's own record. The
laboratory keeps the list of those systems (ExternalSystem): a code that never changes, the name,
the scheme (which of the system's numbers this is, for example "Visit number"), and whether it is
offered. A system is retired, never deleted.

An identifier (ExternalIdentifier) belongs to exactly one record: an accession, an animal or a
specimen, named by one of three foreign keys, with `kind` saying which; a database check holds
that exactly the one matching key is set, and foreign keys to records that are never deleted keep
it pointing at an existing one. Among identifiers that have not ended, one system gives a value
to at most one record of each kind (by the matching key, external_ids.identifiers.identifier_key):
the services decide this under the system's row lock, and a partial unique index holds it. An
identifier is corrected with a reason (the history keeps the earlier value) or ended with a reason
(it stays, shown as ended, and its value may then be given to another record); it is never
deleted. Nothing is ever fetched from the other system.

These are not the animal's own identifiers (animals.AnimalIdentifier: ear tags, microchips,
tattoos, registration numbers), which the animal carries and which have their own matching rules.

Every change goes through external_ids.services, which audits it; the database's own rules are in
migration 0001.
"""

from django.conf import settings
from django.db import models
from django.db.models import BooleanField, ExpressionWrapper, Q
from django.db.models.functions import Lower
from django.utils import timezone
from django.utils.translation import gettext_noop

from animals.models import CODE_MAX, CODE_PATTERN, code_format
from core.blank_text import NOT_BLANK_PATTERN

from .identifiers import KEY_MAX, VALUE_MAX

NAME_MAX = 120
SCHEME_MAX = 80


class ExternalSystem(models.Model):
    """One of the other systems whose identifiers the laboratory records, with the scheme of the
    numbers it gives. A system with two kinds of number (visits and requisitions) is kept as two
    entries, one per scheme."""

    code = models.CharField(
        max_length=CODE_MAX,
        unique=True,
        validators=[code_format],
        help_text="The laboratory's short code, for example RVC-VISIT. Letters are saved as "
        "capitals. It never changes once saved.",
        error_messages={"unique": gettext_noop("Another system already uses this code.")},
    )
    name = models.CharField(
        max_length=NAME_MAX,
        help_text="The system or organization that gives the numbers, for example Riverside "
        "Veterinary Clinic or State animal health records.",
    )
    scheme = models.CharField(
        max_length=SCHEME_MAX,
        help_text="Which of its numbers these are, for example Visit number, Requisition number "
        "or Accession number.",
    )
    is_active = models.BooleanField("Active", default=True)
    revision = models.PositiveIntegerField(default=1)
    created_at = models.DateTimeField(default=timezone.now, editable=False)

    class Meta:
        ordering = ["name", "scheme", "pk"]
        verbose_name = "external system"
        constraints = [
            models.UniqueConstraint(
                Lower("name"),
                Lower("scheme"),
                condition=Q(is_active=True),
                name="externalsystem_active_name_scheme",
                violation_error_message=gettext_noop(
                    "Another active system has this name and scheme."
                ),
            ),
            models.CheckConstraint(
                condition=Q(code__regex=CODE_PATTERN),
                name="externalsystem_code_format",
                violation_error_message="Use capital letters, digits, hyphens and underscores in "
                "the code.",
            ),
            models.CheckConstraint(
                condition=Q(name__regex=NOT_BLANK_PATTERN),
                name="externalsystem_name_given",
                violation_error_message="Write the system's name.",
            ),
            models.CheckConstraint(
                condition=Q(scheme__regex=NOT_BLANK_PATTERN),
                name="externalsystem_scheme_given",
                violation_error_message="Write the scheme.",
            ),
        ]

    def __str__(self):
        return f"{self.name} · {self.scheme}"


class RecordKind(models.TextChoices):
    """The kinds of record an identifier of another system can be on."""

    ACCESSION = "accession", "Accession"
    ANIMAL = "animal", "Animal"
    SPECIMEN = "specimen", "Specimen"


# The foreign key of each kind; exactly the one of its kind is set.
RECORD_FIELDS = {
    RecordKind.ACCESSION: "accession",
    RecordKind.ANIMAL: "animal",
    RecordKind.SPECIMEN: "specimen",
}


def _only(kind):
    field = RECORD_FIELDS[kind]
    condition = Q(kind=kind.value, **{f"{field}__isnull": False})
    for other in RECORD_FIELDS.values():
        if other != field:
            condition &= Q(**{f"{other}__isnull": True})
    return condition


# Ended identifiers after current ones: False (not ended) sorts first.
ENDED_LAST = ExpressionWrapper(Q(ended_at__isnull=False), output_field=BooleanField()).asc()


class CurrentFirstQuerySet(models.QuerySet):
    """Identifiers listed current first, then ended, each part in whatever order is asked: a
    list's sort (core.grids orders by its column) never puts an ended holder of a number before
    the current one."""

    def order_by(self, *fields):
        return super().order_by(ENDED_LAST, *fields)


class ExternalIdentifier(models.Model):
    """An identifier another system gives one of the laboratory's records, as that system writes
    it. Corrected or ended with a reason; never deleted."""

    objects = models.Manager()
    current_first = CurrentFirstQuerySet.as_manager()

    system = models.ForeignKey(ExternalSystem, on_delete=models.PROTECT, related_name="identifiers")
    kind = models.CharField(max_length=10, choices=RecordKind.choices)
    accession = models.ForeignKey(
        "accessions.Accession",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="external_identifiers",
    )
    animal = models.ForeignKey(
        "animals.Animal",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="external_identifiers",
    )
    specimen = models.ForeignKey(
        "accessions.Specimen",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="external_identifiers",
    )
    value = models.CharField(
        "identifier",
        max_length=VALUE_MAX,
        help_text="Exactly as the other system writes it.",
    )
    key = models.CharField(max_length=KEY_MAX, editable=False)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    created_at = models.DateTimeField(default=timezone.now, editable=False)
    ended_at = models.DateTimeField(null=True, blank=True)
    ended_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
    )
    end_reason = models.TextField(blank=True)
    revision = models.PositiveIntegerField(default=1)
    demonstration = models.BooleanField(
        default=False,
        db_default=False,
        editable=False,
        help_text="An invented value the demonstration seed added: marked as one wherever it is "
        "shown. Set when the identifier is added and never changed.",
    )

    class Meta:
        ordering = ["system__name", "system__scheme", "created_at", "pk"]
        verbose_name = "external identifier"
        constraints = [
            models.CheckConstraint(
                condition=_only(RecordKind.ACCESSION)
                | _only(RecordKind.ANIMAL)
                | _only(RecordKind.SPECIMEN),
                name="externalidentifier_one_record",
                violation_error_message="An identifier is on exactly one record of its kind.",
            ),
            models.UniqueConstraint(
                fields=["system", "kind", "key"],
                condition=Q(ended_at__isnull=True),
                name="externalidentifier_once_per_system",
                violation_error_message=gettext_noop(
                    "Another record of this kind already carries this identifier of this system."
                ),
            ),
            models.CheckConstraint(
                condition=Q(value__regex=NOT_BLANK_PATTERN) & Q(key__regex=NOT_BLANK_PATTERN),
                name="externalidentifier_value_given",
                violation_error_message="Type the identifier as the other system writes it.",
            ),
            models.CheckConstraint(
                condition=Q(ended_at__isnull=True, ended_by__isnull=True, end_reason="")
                | Q(
                    ended_at__isnull=False,
                    ended_by__isnull=False,
                    end_reason__regex=NOT_BLANK_PATTERN,
                ),
                name="externalidentifier_end_complete",
                violation_error_message="An ended identifier records when, by whom and why.",
            ),
        ]

    def __str__(self):
        # Never the value: an identifier of another system can name a person's visit, and stays
        # out of logs and titles.
        return f"{self.get_kind_display()} identifier"

    @property
    def record(self):
        """The accession, animal or specimen the identifier is on."""
        return getattr(self, RECORD_FIELDS[RecordKind(self.kind)])

    @property
    def record_id(self):
        return getattr(self, f"{RECORD_FIELDS[RecordKind(self.kind)]}_id")

    @property
    def is_ended(self):
        return self.ended_at is not None

    @property
    def shown_revision(self):
        """The revision of what a page shows of this identifier: its own and its system's (the
        system's name and scheme say which number it is). Both only ever increase, so this
        advances whenever either changes, and equals the identifier's own revision while its
        system has never changed. A correction or an ending posts it, and the service compares it
        under the system's and the identifier's locks."""
        return self.revision + self.system.revision - 1
