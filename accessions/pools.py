"""Record externally supplied pool membership. One subject, specimen and order identity.

Accession writers serialize first. Lock subjects, specimens and relevant orders by primary key,
then the species labels on the signed list. The database advances the pool specimen and open
order revisions on correction, invalidating stale entry, ordering and review forms together.
"""

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils.crypto import constant_time_compare
from django.utils.translation import gettext_noop

from accounts.acting import holding
from animals.models import KEY_MAX, Species, identifier_key
from core.audit import record_event
from jobs.locks import share_lock

from . import specimens
from .models import Subject, SubjectKind
from .order_models import OrderedTest, OrderStatus
from .pool_models import REFERENCE_FORMAT, Pool, PoolMember, PoolRevision
from .pool_rules import FINAL_RELEASED, RELEASED, pools_open, require_limits
from .pool_selectors import has_pool_results, member_choices
from .specimen_models import TESTABLE, Specimen
from .specimen_permissions import require_specimen_corrector, require_specimen_recorder

# Each refusal the forms show is marked; the forms word it (accessions.pool_forms).
STALE = gettext_noop(
    "The accession or its specimens changed. Check the current membership and save again."
)
ELIGIBLE = gettext_noop(
    "Choose eligible specimens of different animals of one species on this accession."
)
UNCHANGED = gettext_noop("Change the membership or its order before saving.")
HAS_RESULTS = gettext_noop("An order on this pool has results. Its membership is fixed.")


def _selected(options, members, shown):
    if not isinstance(shown, str) or not constant_time_compare(options.claim, shown):
        raise ValidationError(STALE)
    if (
        not isinstance(members, (list, tuple))
        or len(members) < 2
        or any(type(pk) is not int or pk not in options.specimens for pk in members)
    ):
        raise ValidationError({"members": ELIGIBLE})
    selected = [options.specimens[pk] for pk in members]
    if (
        len({s.subject.animal_id for s in selected}) != len(selected)
        or len({s.subject.species_id for s in selected}) != 1
    ):
        raise ValidationError({"members": ELIGIBLE})
    if tuple(members) == options.current:
        raise ValidationError({"members": UNCHANGED})
    return selected


def _held_records(actor, accession_id, specimen_id=None):
    specimens._require_read_committed()
    accession = specimens._locked_accession(specimens._key(accession_id, "accession"))
    # A new pool may follow a preliminary report; a recorded membership is fixed once released.
    if specimen_id is None and not pools_open(accession):
        raise ValidationError(FINAL_RELEASED)
    if specimen_id is not None and accession.is_reported:
        raise ValidationError(RELEASED)
    subjects = list(Subject.objects.select_for_update().filter(accession=accession).order_by("pk"))
    registered = list(
        Specimen.objects.select_for_update(of=("self",))
        .filter(accession=accession)
        .select_related("subject")
        .order_by("pk")
    )
    target = None
    orders = []
    if specimen_id is not None:
        target = next((s for s in registered if s.pk == specimen_id and s.subject.is_pool), None)
        if target is None:
            raise ValidationError(STALE)
        target.accession = accession
        orders = list(
            OrderedTest.objects.select_for_update(of=("self",))
            .filter(specimen=target)
            .exclude(status=OrderStatus.CANCELLED)
            .select_related("test_revision")
            .order_by("pk")
        )
        if has_pool_results(target):
            raise ValidationError(HAS_RESULTS)
    share_lock(Species, [s.species_id for s in subjects])
    options = member_choices(actor=actor, accession=accession, pool_specimen=target)
    return accession, subjects, target, orders, options


def _append(actor, specimen, pool, selected, *, reason="", orders=()):
    previous = pool.revisions.first()
    revision = PoolRevision.objects.create(
        pool=pool,
        number=previous.number + 1 if previous else 1,
        member_count=len(selected),
        created_by=actor,
        reason=reason,
    )
    PoolMember.objects.bulk_create(
        [
            PoolMember(
                revision=revision,
                position=i,
                specimen=s,
                subject=s.subject,
                specimen_revision=s.revision,
            )
            for i, s in enumerate(selected, start=1)
        ]
    )
    if previous:
        specimen.refresh_from_db(fields=["revision"])
    record_event(
        actor=actor,
        action="specimen.pool_corrected" if previous else "specimen.pool_recorded",
        obj=specimen,
        before={"membership": previous.pk, "number": previous.number} if previous else None,
        after={
            "membership": revision.pk,
            "number": revision.number,
            "pool_subject": pool.pk,
            "members": [s.pk for s in selected],
            "orders": [o.pk for o in orders],
            "specimen_revision": specimen.revision,
        },
        reason=reason,
    )
    return specimen


def _reference(value):
    """The identifier as written on the external record and the key it is compared by."""
    reference = specimens._text(value, "reference", 60)
    key = identifier_key(reference)
    if not reference.isprintable() or not 1 <= len(key) <= KEY_MAX:
        raise ValidationError({"reference": REFERENCE_FORMAT})
    return {"reference": reference, "reference_key": key}


@transaction.atomic
def record_pool(*, actor, accession_id, reference, members, pool_shown, **receipt):
    """Add an accession-local subject, its explicit receipt and the complete membership."""
    require_specimen_recorder(actor)
    with holding(actor) as current:
        current = specimens._held(current, require_specimen_recorder)
        accession, subjects, _, _, options = _held_records(current, accession_id)
        selected = _selected(options, members, pool_shown)
        if receipt.get("decision") not in TESTABLE:
            raise ValidationError({"decision": "Record the acceptance shown for this pool."})
        if "containers" not in receipt:
            raise ValidationError({"containers": "Give the recorded number of containers."})
        position = max(s.sequence for s in subjects) + 1
        if position > 32767:
            raise ValidationError("This accession has no more subject numbers.")
        subject = Subject.objects.create(
            accession=accession,
            sequence=position,
            species_id=selected[0].subject.species_id,
            kind=SubjectKind.POOL,
        )
        pool = Pool(subject=subject, accession=accession, **_reference(reference))
        pool.full_clean()
        pool.save(force_insert=True)
        specimen = specimens.add_specimen(
            actor=current, accession_id=accession.pk, subject=subject, **receipt
        )
        return _append(current, specimen, pool, selected)


@transaction.atomic
def correct_pool(*, actor, accession_id, specimen_id, members, pool_shown, reason):
    """Replace only the membership. Keep the pool and its orders on the original specimen."""
    require_specimen_corrector(actor)
    reason = specimens._reason(reason)
    if type(specimen_id) is not int:
        raise ValidationError(STALE)
    with holding(actor) as current:
        current = specimens._held(current, require_specimen_corrector)
        _, _, specimen, orders, options = _held_records(current, accession_id, specimen_id)
        selected = _selected(options, members, pool_shown)
        require_limits((o.test_revision for o in orders), len(selected), field="members")
        return _append(
            current, specimen, specimen.subject.pool, selected, reason=reason, orders=orders
        )
