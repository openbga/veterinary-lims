"""The membership shown to a recorder or reviewer, in the order supplied."""

import json
from dataclasses import dataclass

from django.core import signing
from django.db.models import Exists, OuterRef, Prefetch, Q

from .order_models import RESULTED_STATUSES, OrderedTest
from .pool_models import PoolMember, PoolRevision, original_receipt
from .specimen_permissions import require_specimen_corrector, require_specimen_recorder
from .specimen_selectors import orderable_specimens


@dataclass(frozen=True)
class MemberChoices:
    specimens: dict
    labels: dict
    claim: str
    current: tuple


def member_label(specimen, subject):
    """The immutable specimen and animal numbers, plus the original row where applicable."""
    parts = [specimen.display_code, subject.number]
    row = original_receipt(specimen, subject)
    if row is not None:
        parts.append(row.label)
    return " · ".join(parts)


def member_choices(*, actor, accession, pool_specimen=None):
    """One bounded choice list on this accession. Compare it again under the writer's locks."""
    (require_specimen_corrector if pool_specimen else require_specimen_recorder)(actor)
    offered = (
        orderable_specimens(accession)
        .filter(subject__kind="animal")
        .select_related("subject__bulk_row")
    )
    if pool_specimen:
        offered = offered.filter(subject__species_id=pool_specimen.subject.species_id)
    specimens = {s.pk: s for s in offered}
    labels = {
        s.pk: f"{member_label(s, s.subject)} · {s.subject.species_name}" for s in specimens.values()
    }
    current = ()
    target = None
    if pool_specimen:
        revision = pool_specimen.subject.pool.revisions.latest("number")
        current = tuple(revision.members.values_list("specimen_id", flat=True))
        target = [pool_specimen.pk, pool_specimen.revision, revision.pk, current]
    facts = [
        actor.pk,
        accession.pk,
        accession.revision,
        accession.status,
        accession.submitter_id,
        accession.owner_id,
        accession.submitter_site_id,
        accession.collection_premises_id,
        target,
        [
            [s.pk, s.revision, s.subject_id, s.subject.species_id, s.specimen_type_id, labels[s.pk]]
            for s in specimens.values()
        ],
    ]
    claim = signing.Signer(salt="accessions.pool").signature(json.dumps(facts))
    return MemberChoices(specimens, labels, claim, current)


def membership(pool):
    """The exact membership seen by the reviewer, read in the page's snapshot."""
    return revision_history(pool).first()


def revision_history(pool):
    """Caller has authorized the staff page. Read each member under its original subject."""
    return (
        PoolRevision.objects.filter(pool=pool)
        .select_related("created_by")
        .prefetch_related(
            Prefetch(
                "members",
                queryset=PoolMember.objects.select_related(
                    "specimen", "subject__animal", "subject__bulk_row"
                ),
                to_attr="rows",
            )
        )
    )


def current_member(specimen):
    """Only a current list restricts corrections to a source specimen."""
    # Some historical writers operate before the pool tables exist.
    if not specimen.accession.subjects.filter(kind="pool").exists():
        return False
    later = PoolRevision.objects.filter(
        pool_id=OuterRef("revision__pool_id"), number__gt=OuterRef("revision__number")
    )
    return PoolMember.objects.filter(~Exists(later), specimen_id=specimen.pk).exists()


def has_pool_results(specimen):
    return OrderedTest.objects.filter(
        Q(status__in=RESULTED_STATUSES) | Q(results__isnull=False), specimen=specimen
    ).exists()


def membership_open(specimen):
    accession = specimen.accession
    return (
        not accession.is_cancelled and not accession.is_reported and not has_pool_results(specimen)
    )
