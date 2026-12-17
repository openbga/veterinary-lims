"""Fields of a group subject and the labels shared by animal and group records."""

from django.db import models
from django.db.models import F, Q

from animals.models import GroupKind
from animals.vocabulary import Sex


class GroupSubjectFields(models.Model):
    group = models.ForeignKey(
        "animals.AnimalGroup",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="subjects",
    )
    group_snapshot = models.JSONField(null=True, blank=True, editable=False)
    group_total = models.DecimalField(
        "Number in group", max_digits=19, decimal_places=0, null=True, blank=True
    )
    group_affected = models.DecimalField(
        "Number affected", max_digits=19, decimal_places=0, null=True, blank=True
    )
    group_dead = models.DecimalField(
        "Number dead", max_digits=19, decimal_places=0, null=True, blank=True
    )

    class Meta:
        abstract = True

    @property
    def is_group(self):
        return self.group_id is not None

    @property
    def is_pool(self):
        return self.kind == "pool"

    @property
    def number(self):
        if self.is_pool:
            return self.pool.reference
        return self.group_snapshot["number"] if self.is_group else self.animal.number

    @property
    def name(self):
        if self.is_pool:
            return ""
        # An animal's name as the accession shows it, including a name an amendment corrected.
        return self.group_snapshot["name"] if self.is_group else self.animal_name

    @property
    def label(self):
        if self.is_pool:
            return f"Pool {self.number}"
        if self.is_group:
            return f"{self.number} {self.name}"
        return self.animal_label

    @property
    def species_name(self):
        return self.group_snapshot["species"] if self.is_group else self.species.common_name

    @property
    def group_kind(self):
        return GroupKind(self.group_snapshot["kind"]).label if self.is_group else ""


# One set of counts on a submission. Every individual animal stays a separate subject.
GROUP_CONSTRAINTS = [
    models.UniqueConstraint(
        fields=["accession"],
        condition=Q(kind="group"),
        name="accession_one_group",
        violation_error_message="This accession already names a group.",
    ),
    models.CheckConstraint(
        condition=(
            Q(
                kind="animal",
                animal__isnull=False,
                group__isnull=True,
                group_snapshot__isnull=True,
                group_total__isnull=True,
                group_affected__isnull=True,
                group_dead__isnull=True,
            )
            | Q(
                kind="pool",
                animal__isnull=True,
                group__isnull=True,
                group_snapshot__isnull=True,
                group_total__isnull=True,
                group_affected__isnull=True,
                group_dead__isnull=True,
                breed__isnull=True,
                breed_text="",
                birth_date__isnull=True,
                estimated_age_value__isnull=True,
                age_days__isnull=True,
            )
            | Q(
                kind="group",
                animal__isnull=True,
                group__isnull=False,
                group_snapshot__isnull=False,
                breed__isnull=True,
                breed_text="",
                birth_date__isnull=True,
                estimated_age_value__isnull=True,
                age_days__isnull=True,
            )
        ),
        name="accession_subject_identity",
        violation_error_message="Choose an animal or a group for this subject.",
    ),
    models.CheckConstraint(
        condition=Q(kind__in=["group", "pool"], sex="") | Q(kind="animal", sex__in=Sex.values),
        name="accession_subject_sex_value",
    ),
    models.CheckConstraint(
        condition=(
            # PostgreSQL's numeric NaN sorts above every finite value, even in numeric(19, 0).
            (
                Q(group_total__isnull=True)
                | Q(group_total__gt=0, group_total__lte=9_999_999_999_999_999_999)
            )
            & (
                Q(group_affected__isnull=True)
                | Q(group_affected__gte=0, group_affected__lte=9_999_999_999_999_999_999)
            )
            & (
                Q(group_dead__isnull=True)
                | Q(group_dead__gte=0, group_dead__lte=9_999_999_999_999_999_999)
            )
            & (
                Q(group_total__isnull=True)
                | Q(group_affected__isnull=True)
                | Q(group_affected__lte=F("group_total"))
            )
            & (
                Q(group_total__isnull=True)
                | Q(group_dead__isnull=True)
                | Q(group_dead__lte=F("group_total"))
            )
        ),
        name="accession_group_counts",
        violation_error_message="Check the group size and each count against it.",
    ),
]
