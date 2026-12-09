"""Reads of specimens and rejection reasons that pages and later items share.

The next items read through these: ordering tests asks orderable_specimens which specimens may take
tests (accepted, with or without a deviation, on an accession that is not cancelled), and a report
lists rejected_specimens (each with its reason) and deviation_statements. These read; they check no
role. The caller has checked the reader (accounts.roles.require_staff on staff pages). No portal
page reads specimens in this item.
"""

from django.db.models import Q

from .models import Status
from .specimen_models import TESTABLE, Decision, RejectionReason, Specimen


def _id(record):
    return getattr(record, "pk", record)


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


def accession_specimens(accession):
    """The specimens of `accession` (an Accession or its id), in their order on it."""
    return with_details(Specimen.objects.filter(accession_id=_id(accession))).order_by("sequence")


def orderable_specimens(accession=None):
    """The specimens that may take tests: accepted, or accepted with a deviation, on an accession
    that is not cancelled; of `accession` (an Accession or its id) when given. A pending or
    rejected specimen takes none."""
    queryset = Specimen.objects.filter(decision__in=TESTABLE).exclude(
        accession__status=Status.CANCELLED
    )
    if accession is not None:
        queryset = queryset.filter(accession_id=_id(accession))
    return with_details(queryset).order_by("accession_id", "sequence")


def rejected_specimens(accession):
    """The rejected specimens of `accession`, with their reasons, in their order: what a report
    lists as not tested."""
    return accession_specimens(accession).filter(decision=Decision.REJECTED)


def deviation_statements(accession):
    """(specimen identifier, statement for the report) of each specimen of `accession` accepted
    with a deviation, in their order: what a report prints about the results they may affect."""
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
