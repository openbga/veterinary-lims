"""Reads of specimens and rejection reasons that pages and later items share.

The next items read through these: ordering tests asks orderable_specimens which specimens may take
tests (accepted, with or without a deviation, on an accession that is not cancelled), and a report
lists rejected_specimens (each with its reason) and deviation_statements. These read; they check no
role. The caller has checked the reader (accounts.roles.require_staff on staff pages). No portal
page reads specimens in this item.
"""

from collections import defaultdict
from typing import NamedTuple

from django.contrib.postgres.fields import ArrayField
from django.db.models import F, Func, IntegerField, Q, Value
from django.db.models.functions import Cast

from .models import Status
from .specimen_models import TESTABLE, Decision, RejectionReason, Specimen


def _id(record):
    return getattr(record, "pk", record)


def received_specimens():
    """Specimens as received, each with its receipt decision: what the Specimens list shows and
    the receipt figures count. A derived specimen (an aliquot, block or slide made from one) is a
    row of the same table with a parent and no receipt facts of its own (its decision is NULL,
    the database's specimen_received_or_derived rule): it is never counted as "not decided yet",
    rejected or accepted here. Every reading of receipt decisions starts from this. Both marks are
    read (no parent, and a decision), which the database rule makes the same rows."""
    return Specimen.objects.filter(parent__isnull=True, decision__isnull=False)


def with_details(queryset):
    """`queryset` of specimens with their accession, animal (and its copied species), type,
    rejection reason and the accounts that recorded and decided them read along."""
    return queryset.select_related(
        "accession",
        "subject__animal",
        "subject__species",
        "specimen_type",
        "rejection_reason",
        "created_by",
        "decided_by",
    )


def lineage_places(code="code"):
    """The places of a specimen identifier after the accession number, as whole numbers
    (`26-000123-1.10` gives [1, 10]): sorting by them puts each received specimen before its
    whole branch, in numeric order, `-1.10` after `-1.9` (the print order)."""
    lineage = Func(F(code), Value("-"), Value(3), function="split_part")
    places = Func(lineage, Value("."), function="string_to_array")
    return Cast(places, ArrayField(IntegerField()))


def accession_specimens(accession):
    """All specimens of this accession in print order (lineage_places)."""
    return with_details(Specimen.objects.filter(accession_id=_id(accession))).order_by(
        lineage_places()
    )


class SpecimenLineage(NamedTuple):
    specimen: Specimen
    ancestors: tuple[Specimen, ...]
    children: tuple[Specimen, ...]

    @property
    def received(self):
        """The received specimen carrying the receipt decision for this branch."""
        return self.ancestors[0] if self.ancestors else self.specimen

    @property
    def parent(self):
        return self.ancestors[-1] if self.ancestors else None


def specimens_with_lineage(accession):
    """One accession (instance or id) in report print order, read in one query.

    Each SpecimenLineage contains the specimen with its details, all ancestors from received
    specimen to immediate parent, and its direct children. Print each received specimen followed
    by its complete branch, in numeric sibling order. Results on a derived specimen take the
    deviation statement of its received ancestor (row.received). The caller authorizes access.
    """
    children = defaultdict(list)
    for specimen in accession_specimens(accession):
        children[specimen.parent_id].append(specimen)
    rows = []
    stack = [(specimen, ()) for specimen in reversed(children[None])]
    while stack:
        specimen, ancestors = stack.pop()
        branch = tuple(children[specimen.pk])
        rows.append(SpecimenLineage(specimen, ancestors, branch))
        path = (*ancestors, specimen)
        for child in reversed(branch):
            child.parent = specimen  # The FK can use the parent already in this reading.
            stack.append((child, path))
    return rows


def orderable_specimens(accession=None):
    """The specimens that may take tests: accepted, or accepted with a deviation, on an accession
    that is not cancelled; of `accession` (an Accession or its id) when given. A pending or
    rejected specimen takes none. A derived specimen follows its source: a parent with children
    stays testable, as enforced by the database. In print order within each accession
    (lineage_places)."""
    queryset = Specimen.objects.filter(Q(decision__in=TESTABLE) | Q(parent__isnull=False)).exclude(
        accession__status=Status.CANCELLED
    )
    if accession is not None:
        queryset = queryset.filter(accession_id=_id(accession))
    return with_details(queryset).order_by("accession_id", lineage_places())


def rejected_specimens(accession):
    """The rejected specimens of `accession`, with their reasons, in their order: what a report
    lists as not tested."""
    return accession_specimens(accession).filter(decision=Decision.REJECTED)


def deviation_statements(accession):
    """(specimen identifier, statement for the report) of each specimen of `accession` accepted
    with a deviation, in their order. Results on a derived specimen take the deviation statement
    of its received ancestor, identified by specimens_with_lineage(accession)."""
    return list(
        accession_specimens(accession)
        .filter(decision=Decision.DEVIATION)
        .values_list("code", "report_statement")
    )


def offered_rejection_reasons(current=None):
    """Active rejection reasons, plus `current` (a RejectionReason or its id) when retired."""
    condition = Q(is_active=True)
    if current is not None:
        condition |= Q(pk=_id(current))
    return RejectionReason.objects.filter(condition).order_by("label", "pk")
