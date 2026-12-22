"""Opening, reading and withdrawing an amendment of the latest released version.

Keep one open immutable instruction per accession. It is open until a release names it or a
supervisor withdraws it before anything is corrected under it. The supervisor corrects report
details at opening, so an effect on an unselected result rejects the entire instruction. Later
result edits and reviews use their usual services.
"""

import datetime
import json
from collections import defaultdict
from typing import NamedTuple

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import BooleanField, F, Func
from django.utils import timezone

from accessions.add_ons import check_receipt_correction
from accessions.days import laboratory_today
from accessions.models import Accession, Subject
from accessions.order_models import OrderedTest, OrderStatus
from accessions.orders import REPORTED
from accessions.selectors import with_parties
from accessions.services import OWNER_KEEPS_ANIMALS, REPORT_DETAILS, _key, prepare_report_details
from accessions.specimen_models import Specimen
from accessions.specimens import follow_accession_correction
from accounts.acting import holding
from accounts.models import User
from animals.models import Animal, Breed, Species
from animals.services import _check_choices, normal_age
from animals.vocabulary import check_sex
from catalog.models import SUSCEPTIBILITY_KINDS, ResultKind
from catalog.revisions import revision_components
from core.audit import record_event
from jobs.locks import share_lock
from results import order_images, sources
from results.calculations import descendants
from results.corrections import Correction
from results.intervals import order_judgement_inputs
from results.models import TEXT_MAX, Result, ResultRevision
from results.review_models import Review
from results.review_selectors import reviewed_by
from results.services import rejudge_locked
from results.values import storable

from . import case_records
from .add_ons import new_add_ons
from .content import DECIDED, content_sha256, instant, person, printed_result, read_accession
from .display import VALUE_DEMO, moment, specimen_subject, subjects_by_place
from .models import (
    Amendment,
    AmendmentTarget,
    AmendmentWithdrawal,
    ReportedOrder,
    ReportedState,
    ReportVersion,
)
from .permissions import require_supervisor

NOT_AVAILABLE = "Open an amendment on the latest released report. Only one can be open at a time."
STALE = "This report or accession changed. Reopen the amendment form and check the current details."
EMPTY = "Select a released result to correct or change a report detail."
NOT_ELIGIBLE = "Choose results reported as reviewed in the version being amended."
WAITING = "Correct, complete and independently review every reopened order before release."
SUMMARY_WAITING = "Correct each selected case summary and have it signed again."
NOT_OPEN = "This amendment is no longer open. Check the reports of this accession."
CORRECTED = (
    "Something was corrected under this amendment. Complete, review and release it instead "
    "of withdrawing it."
)
SUBJECT_FIELDS = (
    "amended_name",
    "species",
    "breed",
    "breed_text",
    "sex",
    "birth_date",
    "estimated_age_value",
    "estimated_age_unit",
    "estimated_age_given_on",
)
# Each printed detail of the accession and its parties, with the instruction fields that
# correct it. The first field names a difference that the instruction does not.
ACCESSION_PRINT = (
    (("accession", "client_reference"), ("client_reference",)),
    (("accession", "purpose"), ("purpose",)),
    (("accession", "priority"), ("priority",)),
    (("accession", "collected_on"), ("collected_on",)),
    (("accession", "received_at"), ("received_at",)),
    (("submitter", "organization"), ("submitter",)),
    (("submitter", "site"), ("submitter_site",)),
    (("submitter", "veterinarian"), ("veterinarian_id",)),
    (("submitter", "licence"), ("veterinarian_licence",)),
    (("owner",), ("owner_name", "owner_id")),
    (("premises",), ("collection_premises_id",)),
)
# The same for each printed animal. The age follows its basis and the collection date.
ANIMAL_PRINT = (
    ("name", ("amended_name",)),
    ("species", ("species_id",)),
    ("breed", ("breed_id", "breed_text")),
    ("sex", ("sex",)),
    (
        "age",
        (
            "age_text",
            "birth_date",
            "estimated_age_value",
            "estimated_age_unit",
            "estimated_age_given_on",
        ),
    ),
)
# What a report prints of a specimen it already listed. A specimen received or made since,
# or decided for the first time, is new work rather than a correction.
SPECIMEN_PRINT = (
    ("type", "specimen type"),
    ("animal", "animal"),
    ("collected_on", "Collection date"),
    ("derived", "kind of specimen"),
    ("parent", "made from"),
    ("made_on", "Date made"),
)
DECISION_PRINT = (
    ("statement", "Statement for the report"),
    ("rejection_reason", "reason for rejecting"),
)


class Candidate(NamedTuple):
    reported: ReportedOrder
    original: ResultRevision
    component: object


class Proposal(NamedTuple):
    accession: Accession
    base: ReportVersion
    subjects: list
    specimens: list
    candidates: dict  # result ID to Candidate
    orders: list
    claim: str
    case_summaries: dict


def _current(accession_id):
    return Amendment.objects.filter(
        base__accession_id=accession_id, successor__isnull=True, withdrawal__isnull=True
    )


def open_instruction(accession_id):
    return (
        _current(accession_id)
        .select_related("opened_by", "base")
        .defer("base__content", "base__release", "base__pdf")
        .first()
    )


def withdrawals(accession_id):
    """The accession's withdrawn amendments, oldest first, with who opened and withdrew each."""
    return (
        AmendmentWithdrawal.objects.filter(amendment__base__accession_id=accession_id)
        .select_related("amendment__base", "amendment__opened_by", "withdrawn_by")
        .defer("amendment__base__content", "amendment__base__release", "amendment__base__pdf")
        .order_by("withdrawn_at", "pk")
    )


def amendment_orders(accession_id):
    """Read by accession/specimen correction services under the accession lock."""
    if not Accession.objects.filter(pk=accession_id, status__in=REPORTED).exists():
        return None
    instruction = _current(accession_id).first()
    if instruction is None:
        return None
    return set(instruction.targets.values_list("reported__order_id", flat=True))


def _targets():
    return AmendmentTarget.objects.select_related(
        "original__result",
        "reported__order__test_revision",
        "reported__order__specimen",
        "reported__review",
    ).order_by("pk")


def selected_orders(instruction):
    """One link per reopened order, with the selected codes in the original report order."""
    orders = {}
    selected = defaultdict(set)
    for target in _targets().filter(amendment=instruction):
        order = target.reported.order
        orders.setdefault(order.pk, order)
        selected[order.pk].add(target.original.result.component_id)
    if instruction.case_summaries:
        for pk, summary in case_records.candidates(instruction.base.accession_id).items():
            if pk in instruction.case_summaries:
                yield summary.case.order, "Case summary"
    for order_id, order in orders.items():
        codes = [
            c.code
            for c in revision_components(order.test_revision)
            if c.component_id in selected[order_id]
        ]
        yield order, ", ".join(codes)


def _reported_choice(choice):
    # A sort order edit can advance the catalog revision without changing the finding.
    if choice is not None:
        return choice["id"], choice["code"], choice["label"]
    return None


def _value(row):
    """Compare the actual value, including qualifiers, ignoring numeric trailing zeros."""
    if row.not_done_reason:
        return "not done", row.not_done_reason
    if row.kind == ResultKind.TITRE:
        return row.qualifier, row.titre_reciprocal
    if row.kind == ResultKind.NARRATIVE:
        return row.kind, row.narrative
    if row.kind in SUSCEPTIBILITY_KINDS:
        copy = dict(row.susceptibility or {})
        # A drug's catalog revision can advance without changing what is reported.
        copy["rows"] = [
            {**item, "drug": {k: v for k, v in item["drug"].items() if k != "revision"}}
            for item in copy.get("rows", ())
        ]
        return row.kind, copy
    if row.kind == ResultKind.CULTURE:
        return row.value_text, [
            (
                item["specimen"],
                item["reference"],
                _reported_choice(item["amount"]),
                _reported_choice(item["identification"]),
            )
            for item in row.findings or ()
        ]
    if row.value_decimal is not None:
        return row.qualifier, row.value_decimal
    return row.kind, row.choice_id or row.value_text


def changed(target):
    original = target.original
    return original.result.revision > original.number and (
        target.rejudged or _value(original) != _value(original.result) or sources.changed(original)
    )


def _images_changed(target):
    before = target.reported.review.image_manifest
    now = order_images.manifest(target.reported.order_id)
    return order_images.print_identity(before) != order_images.print_identity(now)


def correction_of(order_id):
    """Read in one snapshot, or under the accession and order locks."""
    targets = list(
        _targets()
        .filter(
            reported__order_id=order_id,
            amendment__successor__isnull=True,
            amendment__withdrawal__isnull=True,
        )
        .select_related("amendment__base")
        .defer("amendment__base__pdf", "amendment__base__content", "amendment__base__release")
    )
    if not targets:
        return None
    instruction = targets[0].amendment
    selected = {t.original.result.component_id for t in targets}
    return Correction(
        instruction.base.code,
        instruction.reason,
        {
            c.component_id: c.code
            for c in revision_components(targets[0].reported.order.test_revision)
            if c.component_id in selected
        },
        any(changed(target) for target in targets) or _images_changed(targets[0]),
    )


def needs_correction():
    """The same reason the database refuses completion, used for the worklist count."""
    return Func(F("pk"), function="reports_needs_correction", output_field=BooleanField())


def _eligible(orders, base):
    """Only lines accepted in the base, still at the same acceptance today."""
    reported = {
        row.order_id: row
        for row in ReportedOrder.objects.filter(version=base, state=ReportedState.REVIEWED)
    }
    accepted = reviewed_by(reported)
    revisions = {
        (row.result.order_id, row.result.component_id): row
        for row in ResultRevision.objects.filter(
            result__order_id__in=reported, number=F("result__revision")
        ).select_related("result")
    }
    candidates = {}
    for order in orders:
        if order.pk not in accepted or accepted[order.pk].pk != reported[order.pk].review_id:
            continue
        record = reported[order.pk]
        record.order = order
        for line in revision_components(order.test_revision):
            if original := revisions.get((order.pk, line.component_id)):
                candidates[original.result_id] = Candidate(record, original, line)
    return candidates


def proposal(accession_id, *, locked=None):
    """The page reading, or the same facts under lock. The signed claim binds the
    selected IDs to exactly the accession, animals, orders and versions displayed.
    """
    accession = locked or with_parties(Accession.objects.all()).filter(pk=accession_id).first()
    if not accession or not accession.is_reported:
        return None
    base = ReportVersion.objects.filter(accession=accession).order_by("-number").first()
    if not base or _current(accession_id).exists() or new_add_ons(base):
        return None
    subjects = (
        Subject.objects.filter(accession=accession)
        .select_related("animal", "species", "breed")
        .order_by("pk")
    )
    specimens = Specimen.objects.filter(accession=accession).order_by("pk")
    orders = (
        OrderedTest.objects.filter(accession=accession)
        .select_related("test_revision")
        .order_by("pk")
    )
    if locked:
        subjects = subjects.select_for_update(of=("self",))
        specimens = specimens.select_for_update()
        orders = orders.select_for_update(of=("self",))
    subjects = list(subjects)
    by_id = {subject.pk: subject for subject in subjects}
    # A group keeps the copy taken at receipt (cancel and receive again to change it), and a pool
    # names its member animals, so only animals offer details to correct.
    subjects = [subject for subject in subjects if subject.animal_id is not None]
    specimens = {s.pk: s for s in specimens}
    orders = list(orders)
    if locked:
        list(
            Result.objects.filter(order__accession=accession)
            .select_for_update(of=("self",))
            .order_by("pk")
            .values_list("pk", flat=True)
        )
    for specimen in specimens.values():
        specimen.accession = accession
        specimen.subject = by_id[specimen.subject_id]
        if specimen.parent_id:
            specimen.parent = specimens[specimen.parent_id]
    for order in orders:
        order.specimen = specimens[order.specimen_id]
        order.accession = accession
    candidates = _eligible(orders, base)
    case_summaries = case_records.candidates(accession.pk)
    claim = content_sha256(
        {
            "accession": [accession.pk, accession.revision, base.pk],
            "animals": [
                [
                    s.pk,
                    s.animal_id,
                    s.animal_name,
                    s.species.revision,
                    s.breed.revision if s.breed_id else None,
                ]
                for s in subjects
            ],
            "specimens": [[s.pk, s.revision] for s in specimens.values()],
            "orders": [[o.pk, o.revision] for o in orders],
            "case_summaries": sorted(case_summaries),
            "lines": [
                [pk, c.original.pk, c.reported.pk, c.reported.review_id]
                for pk, c in candidates.items()
            ],
        }
    )
    return Proposal(
        accession,
        base,
        subjects,
        list(specimens.values()),
        candidates,
        orders,
        claim,
        case_summaries,
    )


def _hold_animals(accession, changes):
    """Take the animal service's locks in order before checking the signed reading.

    Hold both current and proposed choices. An edit committed while we wait will be
    visible to the claim check, and the validation below reads the same held rows.
    """
    species, breeds, animals = set(), set(), set()
    for species_id, breed_id, animal_id in Subject.objects.filter(accession=accession).values_list(
        "species_id", "breed_id", "animal_id"
    ):
        species.add(species_id)
        breeds.add(breed_id)
        animals.add(animal_id)
    for fields in changes.values():
        if "species" in fields:
            species.add(_key(fields["species"], "species", Species))
        if fields.get("breed") is not None:
            breeds.add(_key(fields["breed"], "breed", Breed))
    share_lock(Species, species)
    share_lock(Breed, breeds)
    share_lock(Animal, animals)


def _subject_changes(subject, values):
    stored = subject.species_id, subject.breed_id
    for field, value in values.items():
        if field in ("species", "breed"):
            value = getattr(value, "pk", value)
            field += "_id"
        elif field in ("amended_name", "breed_text"):
            if not isinstance(value, str):
                raise ValidationError("Write the name or breed as text.")
            value = storable(value).strip()
            if field == "amended_name" and value == subject.animal_name:
                continue
        elif field == "estimated_age_value":
            if isinstance(value, (float, bool)):
                raise ValidationError("Give the estimated age exactly.")
            value = normal_age(value)
        setattr(subject, field, value)
    _check_choices(subject, species_id=stored[0], breed_id=stored[1])
    check_sex(subject.species, subject.sex)
    subject.full_clean(
        exclude=["accession", "species", "breed", "animal"], validate_constraints=False
    )
    if subject.breed_id and subject.breed_text:
        raise ValidationError("Select a breed or give it as written. Use only one.")
    estimate = (
        subject.estimated_age_value is not None,
        bool(subject.estimated_age_unit),
        bool(subject.estimated_age_given_on),
    )
    if any(estimate) and (
        not all(estimate) or subject.birth_date or subject.estimated_age_value < 0
    ):
        raise ValidationError(
            "Give a date of birth or a complete, nonnegative age estimate with its unit and date."
        )
    if subject.estimated_age_given_on and subject.estimated_age_given_on > laboratory_today():
        raise ValidationError("The day the age estimate was given cannot be in the future.")


def _snapshot(record, fields):
    """Exact JSON-safe values, including the previous name where this is its first correction."""
    values = {}
    for field in fields:
        key = record._meta.get_field(field).attname
        value = record.animal_name if key == "amended_name" else getattr(record, key)
        if isinstance(value, datetime.date):
            value = value.isoformat()
        values[key] = None if value is None else str(value)
    return values


def _delta(before, after):
    return {k: [value, after[k]] for k, value in before.items() if value != after[k]}


def _prepare_details(page, proposed, animal_changes):
    before = _snapshot(page.accession, REPORT_DETAILS)
    details = {}
    if fields := _delta(before, _snapshot(proposed, REPORT_DETAILS)):
        details["accession"] = fields
    if animal_changes.keys() - {s.pk for s in page.subjects}:
        raise ValidationError("Choose only animals on this accession.")
    for subject in page.subjects:
        if subject.animal.client_id not in (proposed.owner_id, proposed.submitter_id):
            raise ValidationError({"owner": OWNER_KEEPS_ANIMALS})
        if values := animal_changes.get(subject.pk):
            before = _snapshot(subject, SUBJECT_FIELDS)
            try:
                _subject_changes(subject, values)
            except ValidationError as exc:
                raise ValidationError(
                    f"{subject.animal.number} — {' '.join(exc.messages)}"
                ) from exc
            if fields := _delta(before, _snapshot(subject, SUBJECT_FIELDS)):
                details[str(subject.pk)] = fields
        if subject.birth_date and subject.birth_date > proposed.collected_on:
            raise ValidationError(f"{subject.animal.number} was born after the collection date.")
        subject.age_at_collection(proposed.collected_on)
    # A received specimen can have an earlier day of its own, even with no order.
    # A descendant follows that same day.
    for specimen in page.specimens:
        specimen.accession = proposed
        born = specimen.subject.birth_date
        if born is not None and born > specimen.collection_date:
            raise ValidationError(
                f"{specimen.display_code} was collected before the corrected birth date."
            )
    return details


def _reason(reason, purpose):
    if (
        not isinstance(reason, str)
        or not (reason := storable(reason).strip())
        or len(reason) > TEXT_MAX
    ):
        raise ValidationError({"reason": f"Give a reason of 1 to {TEXT_MAX} characters {purpose}."})
    return reason


def _expanded_selection(page, selected):
    """A supervisor selects inputs. Seal all dependent calculations with those inputs.

    The claim and the target rows include the calculated revisions too. Follow the
    ordered test's formula, even when the catalog has since changed.
    """
    by_order = defaultdict(dict)
    inputs = defaultdict(set)
    for pk, line in page.candidates.items():
        order_id = line.reported.order_id
        by_order[order_id][line.component.component_id] = pk
        if pk in selected:
            if line.component.calculation:
                raise ValidationError("Select the input to correct a calculated result.")
            inputs[order_id].add(line.component.component_id)
    expanded = set(selected)
    for order in page.orders:
        if order.pk not in inputs:
            continue
        components = revision_components(order.test_revision)
        for line in descendants(components, inputs[order.pk]):
            result_id = by_order[order.pk].get(line.component_id)
            if result_id is None:
                raise ValidationError(NOT_ELIGIBLE)
            expanded.add(result_id)
    return expanded


def _affected(page, selected, before, proposed):
    """Check every order, including those on descendants, before any row is changed."""
    rejudge = set()
    numbers = defaultdict(set)
    titres = defaultdict(set)
    susceptible = defaultdict(set)
    for pk, order_id, kind in Result.objects.filter(order__accession=page.accession).values_list(
        "pk", "order_id", "kind"
    ):
        if kind == ResultKind.NUMERIC:
            numbers[order_id].add(pk)
        elif kind == ResultKind.TITRE:
            titres[order_id].add(pk)
        elif kind in SUSCEPTIBILITY_KINDS:
            susceptible[order_id].add(pk)
    for order in page.orders:
        order.accession = proposed
        after = order_judgement_inputs(order)
        if before[order.pk] == after or order.status == OrderStatus.CANCELLED:
            continue
        affected = numbers[order.pk]
        # A susceptibility was interpreted with the breakpoints for the species: it is named and
        # worked again for the corrected species (results.services.rejudge_locked).
        reworked = set()
        if before[order.pk].species != after.species:
            affected |= titres[order.pk]
            reworked = susceptible[order.pk]
        named = {pk for pk in selected if page.candidates[pk].reported.order_id == order.pk}
        if (order.status == OrderStatus.REVIEWED and not named) or (affected | reworked) - named:
            raise ValidationError(
                f"This changes the judgement for {order.test_code} on "
                f"{order.specimen.display_code}. Select its affected results. "
                "If they are still pending, finish and release them first."
            )
        rejudge.update(affected or named)
    return rejudge


def _save_details(page, proposed, instruction, actor):
    # A new revision also invalidates earlier correction and review forms.
    proposed.revision += 1
    fields = list(instruction.details.get("accession", {}))
    proposed.save(update_fields=[*fields, "revision"])
    if fields:
        record_event(
            actor=actor,
            action="accession.amended",
            obj=proposed,
            after={"amendment": instruction.pk, "fields": fields},
        )
    moved = page.accession.collected_on != proposed.collected_on
    for subject in page.subjects:
        fields = list(instruction.details.get(str(subject.pk), {}))
        if fields or moved:
            subject.save(update_fields=[*fields, "age_days", "age_estimated", "age_text"])
            record_event(
                actor=actor,
                action="subject.amended",
                obj=subject,
                after={"amendment": instruction.pk, "fields": fields, "age_recalculated": moved},
            )
    follow_accession_correction(
        actor=actor,
        accession=proposed,
        before=page.accession,
        reason=f"Amendment to report {page.base.code}",
    )


def _read(content, path):
    for key in path:
        if not isinstance(content, dict):
            return None
        content = content.get(key)
    return content


def _field_label(model, field):
    if field == "amended_name":
        return "animal name"
    return model._meta.get_field(field).verbose_name


def _printed_differences(base, current, places):
    """Each printed detail that reads otherwise than in the base copy, in print order:
    (instruction key, the fields that correct it, its public label).

    `places` maps an animal's place on the accession to its instruction key. Specimens
    have no instruction fields. Results are compared separately.
    """
    for path, fields in ACCESSION_PRINT:
        if _read(base, path) != _read(current, path):
            yield "accession", fields, f"Accession — {_field_label(Accession, fields[0])}"
    released = {item.get("place"): item for item in _read(base, ("animals",)) or []}
    for animal in _read(current, ("animals",)) or []:
        old = released.get(animal.get("place"), {})
        for key, fields in ANIMAL_PRINT:
            if old.get(key) != animal.get(key):
                label = f"Animal {animal.get('number')} — {_field_label(Subject, fields[0])}"
                yield places.get(animal.get("place")), fields, label
    released = {item.get("code"): item for item in _read(base, ("specimens",)) or []}
    for specimen in _read(current, ("specimens",)) or []:
        old = released.get(specimen.get("code"))
        if old is None:
            continue
        compared = list(SPECIMEN_PRINT)
        if old.get("decision") == specimen.get("decision"):
            compared.extend(DECISION_PRINT)
        elif old.get("decision") in DECIDED:
            compared.append(("decision_label", "decision"))
        for key, label in compared:
            if old.get(key) != specimen.get(key):
                yield None, (), f"Specimen {specimen.get('code')} — {label}"


def _changed_in_print(page, details):
    """A detail correction must change the released copy of a named field.

    An ordinary correction since the last release may already have moved the live value.
    Changing it back is a real edit to the record, but cannot justify another version.
    Compare only named fields, ignoring e.g. an unrelated address change.
    """
    base = json.loads(page.base.content)
    current = read_accession(page.accession.pk).content
    places = {subject.sequence: str(subject.pk) for subject in page.subjects}
    return any(
        key and set(fields) & set(details.get(key, {}))
        for key, fields, _label in _printed_differences(base, current, places)
    )


def _apply(page, proposed, selected, rejudge, instruction, actor):
    targets = []
    lines = []
    orders = {}
    for pk, line in page.candidates.items():
        if pk not in selected:
            continue
        order = line.reported.order
        orders[order.pk] = order
        targets.append(
            AmendmentTarget(
                amendment=instruction,
                reported=line.reported,
                original=line.original,
                rejudged=pk in rejudge,
            )
        )
        if pk in rejudge:
            lines.append((order, line.original.result, line.component))
    AmendmentTarget.objects.bulk_create(targets)
    _save_details(page, proposed, instruction, actor)
    if (
        not selected
        and not instruction.case_summaries
        and not _changed_in_print(page, instruction.details)
    ):
        raise ValidationError("These details match the released report. Choose a change to print.")
    for order in orders.values():
        previous = {"status": order.status, "revision": order.revision}
        order.revision += 1
        order.status = OrderStatus.IN_PROGRESS
        order.save(update_fields=["revision", "status"])
        record_event(
            actor=actor,
            action="orderedtest.reopened",
            obj=order,
            before=previous,
            after={
                "status": order.status,
                "revision": order.revision,
                "amendment": instruction.pk,
                "report": page.base.code,
            },
            reason=instruction.reason,
        )
    if lines:
        rejudge_locked(actor=actor, lines=lines, reason=instruction.reason)


@transaction.atomic
def open_amendment(
    *,
    actor,
    accession_id,
    shown,
    reason,
    results=(),
    case_summaries=(),
    details=None,
    animals=None,
    premises_shown=None,
):
    """Apply reasoned details and reopen the selected released results atomically."""
    from .services import _require_read_committed

    if not isinstance(actor, User):
        raise PermissionDenied
    require_supervisor(actor)
    if type(accession_id) is not int or not isinstance(shown, str):
        raise ValidationError(STALE)
    reason = _reason(reason, "for the report")
    if not isinstance(results, (list, tuple, set)) or any(type(pk) is not int for pk in results):
        raise ValidationError(NOT_ELIGIBLE)
    selected = set(results)
    animals = {} if animals is None else animals
    if not isinstance(animals, dict) or any(
        type(pk) is not int or not isinstance(fields, dict) or fields.keys() - set(SUBJECT_FIELDS)
        for pk, fields in animals.items()
    ):
        raise ValidationError("Correct only details of the animals on this accession.")
    with holding(actor) as current:
        require_supervisor(current)
        _require_read_committed()
        proposed = Accession.objects.filter(pk=accession_id).first()
        if not proposed or not proposed.is_reported:
            raise ValidationError(NOT_AVAILABLE)
        if details is not None:
            prepare_report_details(proposed, details, premises_shown=premises_shown)
        _hold_animals(proposed, animals)
        locked = Accession.objects.select_for_update().get(pk=accession_id)
        page = proposal(accession_id, locked=locked)
        if not page:
            raise ValidationError(NOT_AVAILABLE)
        if locked.revision != proposed.revision or page.claim != shown:
            raise ValidationError(STALE)
        check_receipt_correction(proposed, locked)
        if selected - page.candidates.keys():
            raise ValidationError(NOT_ELIGIBLE)
        selected = _expanded_selection(page, selected)
        summaries = case_records.selected(page, case_summaries)
        before = {order.pk: order_judgement_inputs(order) for order in page.orders}
        changes = _prepare_details(page, proposed, animals)
        if not selected and not changes and not summaries:
            raise ValidationError(EMPTY)
        rejudge = _affected(page, selected, before, proposed)
        instruction = Amendment.objects.create(
            base=page.base,
            opened_by=current,
            opened_at=timezone.now(),
            reason=reason,
            details=changes,
            target_count=len(selected),
            case_summaries=summaries,
        )
        _apply(page, proposed, selected, rejudge, instruction, current)
        record_event(
            actor=current,
            action="amendment.opened",
            obj=instruction,
            after={
                "base": page.base.pk,
                "report": page.base.code,
                "results": sorted(selected),
                "details": list(changes),
                **({"case_summaries": summaries} if summaries else {}),
            },
            reason=reason,
        )
        return instruction


def withdrawal_refusal(instruction):
    """Why the open `instruction` cannot be withdrawn now, or None. A detail named at opening,
    any new revision of a selected result or a new entry of a named case summary is a
    correction, which only a release closes. Read in one snapshot, or under the accession lock
    as withdraw_amendment does.
    """
    if instruction.details or case_records.summaries_corrected(instruction):
        return CORRECTED
    targets = list(
        AmendmentTarget.objects.filter(amendment=instruction).select_related(
            "original__result", "reported__order"
        )
    )
    latest = {}
    for order_id, review_id in (
        Review.objects.filter(order_id__in={t.reported.order_id for t in targets})
        .order_by("order_id", "-number")
        .distinct("order_id")
        .values_list("order_id", "pk")
    ):
        latest[order_id] = review_id
    if len(targets) != instruction.target_count or any(
        target.rejudged
        or target.original.result.revision != target.original.number
        or target.reported.order.status != OrderStatus.IN_PROGRESS
        or latest.get(target.reported.order_id) != target.reported.review_id
        for target in targets
    ):
        return CORRECTED
    return None


@transaction.atomic
def withdraw_amendment(*, actor, accession_id, amendment_id, reason):
    """Close the open amendment unused, and return its reopened orders to their reviews.

    The released version stays current and unchanged. The withdrawal is appended to the
    instruction; nothing about its opening is rewritten.
    """
    from .services import _require_read_committed

    if not isinstance(actor, User):
        raise PermissionDenied
    require_supervisor(actor)
    if type(accession_id) is not int or type(amendment_id) is not int:
        raise ValidationError(NOT_OPEN)
    reason = _reason(reason, "for withdrawing the amendment")
    with holding(actor) as current:
        require_supervisor(current)
        _require_read_committed()
        if Accession.objects.select_for_update().filter(pk=accession_id).first() is None:
            raise ValidationError(NOT_OPEN)
        instruction = _current(accession_id).select_related("base").first()
        if instruction is None or instruction.pk != amendment_id:
            raise ValidationError(NOT_OPEN)
        reopened = set(instruction.targets.values_list("reported__order_id", flat=True))
        orders = list(
            OrderedTest.objects.select_for_update(of=("self",))
            .filter(pk__in=reopened)
            .order_by("pk")
        )
        if refusal := withdrawal_refusal(instruction):
            raise ValidationError(refusal)
        withdrawal = AmendmentWithdrawal.objects.create(
            amendment=instruction, withdrawn_by=current, reason=reason
        )
        code = instruction.base.code
        for order in orders:
            previous = {"status": order.status, "revision": order.revision}
            order.revision += 1
            order.status = OrderStatus.REVIEWED
            order.save(update_fields=["revision", "status"])
            record_event(
                actor=current,
                action="orderedtest.amendment_withdrawn",
                obj=order,
                before=previous,
                after={
                    "status": order.status,
                    "revision": order.revision,
                    "amendment": instruction.pk,
                    "report": code,
                },
                reason=reason,
            )
        record_event(
            actor=current,
            action="amendment.withdrawn",
            obj=instruction,
            after={"report": code, "orders": [order.pk for order in orders]},
            reason=reason,
        )
        return withdrawal


def _detail_labels(instruction, animals, base, current):
    """The fields the instruction names, then every other printed detail that reads
    otherwise than in the base copy, such as an ordinary correction or a renamed
    animal since that release. Only labels are public. Never put the private
    before/after record in the report.
    """
    labels = []
    for key, fields in sorted(instruction.details.items()):
        subject = key != "accession"
        prefix = f"Animal {animals[int(key)][1]}" if subject else "Accession"
        model = Subject if subject else Accession
        labels.extend(f"{prefix} — {_field_label(model, field)}" for field in sorted(fields))
    places = {sequence: str(pk) for pk, (sequence, _number) in animals.items()}
    for key, fields, label in _printed_differences(base, current, places):
        named = set(instruction.details.get(key, {})) if key else set()
        if not named & set(fields) and label not in labels:
            labels.append(label)
    return labels


def summary(instruction, reported, current):
    """Freeze the change list and include the exact review and result revisions in
    the signed release preview. Old copies are never reconstructed from these rows.
    `current` is the copy being read now, without its amendment.
    """
    animals = {
        pk: (sequence, number)
        for pk, sequence, number in Subject.objects.filter(
            accession=instruction.base.accession_id
        ).values_list("pk", "sequence", "animal__number")
    }
    base = json.loads(
        ReportVersion.objects.filter(pk=instruction.base_id).values_list("content", flat=True)[0]
    )
    summary_changes, summaries_ready = case_records.summary_changes(instruction)
    changes = [*_detail_labels(instruction, animals, base, current), *summary_changes]
    reviews = {order_id: review_id for order_id, _, review_id in reported}
    corrected = set()
    selected = set()
    targets = []
    components = {}
    for target in _targets().filter(amendment=instruction):
        order = target.reported.order
        result = target.original.result
        if order.pk not in selected and _images_changed(target):
            changes.append(f"{order.specimen.display_code} — {order.test_code} / Images")
            if reviews.get(order.pk) and reviews[order.pk] != target.reported.review_id:
                corrected.add(order.pk)
        selected.add(order.pk)
        targets.append([result.pk, result.revision])
        # A genuine correction can read the same in print, for example a text value
        # replaced by a structured Not done. Only a correction and a new acceptance
        # qualify the order, but name any other revised line whose printed fields changed.
        correction = changed(target)
        if correction and reviews.get(order.pk) and reviews[order.pk] != target.reported.review_id:
            corrected.add(order.pk)
        if correction or (
            result.revision > target.original.number
            and printed_result(result) != printed_result(target.original)
        ):
            if order.pk not in components:
                components[order.pk] = {
                    c.component_id: c.code for c in revision_components(order.test_revision)
                }
            code = components[order.pk][result.component_id]
            changes.append(f"{order.specimen.display_code} — {order.test_code} / {code}")
    return {
        "id": instruction.pk,
        "base": instruction.base.code,
        "opened_by": person(instruction.opened_by),
        "opened_at": instant(instruction.opened_at),
        "reason": instruction.reason,
        "changes": changes,
        "results": targets,
        **({"case_summaries": instruction.case_summaries} if instruction.case_summaries else {}),
        "reviews": [[pk, reviews[pk]] for pk in sorted(reviews)],
    }, (
        summaries_ready
        and selected == corrected
        and bool(changes)
        and len(targets) == instruction.target_count
    )


# --- What each change printed before and prints now (an amended version's staff page) ----------

# The printed details a reference interval is chosen by (results.intervals): an animal's species,
# sex and age, and the collection date the age at collection is counted to. Breed is left out.
INTERVAL_BASIS = ("species", "sex", "age")
COLLECTION_DATE = "collected_on"
# What a copy prints for each animal detail, when an instruction field is printed under another.
ANIMAL_PRINTED_AS = {"breed": "breed", "age": "age at collection"}


def amended_copy(version):
    """The released copy that an amended `version` corrects, parsed; None for a version that is
    not an amendment. Only the earlier version's frozen copy is read, from the same accession and
    released before it, so a reader of `version` reads nothing they could not open as that
    version's own page. The instruction's private before/after record is never read."""
    if not version.amendment_id:
        return None
    content = (
        ReportVersion.objects.filter(
            accession_id=version.accession_id,
            number__lt=version.number,
            amendments=version.amendment_id,
        )
        .values_list("content", flat=True)
        .first()
    )
    return None if content is None else json.loads(content)


def _shown_value(text, *more):
    """One printed value: its text ("" when the copy prints it empty) and what prints with it."""
    return {"text": "" if text is None else str(text), "more": [part for part in more if part]}


def _detail_text(path, value):
    if path == ("premises",):
        if not value:  # a copy with no collection premises prints none
            return None
        parts = ("site_name", "premises_number", "location_identifier")
        return _shown_value(" · ".join(value[part] for part in parts if value.get(part)))
    if path[-1] == "received_at":
        return _shown_value(moment(value))
    return _shown_value(value)


def _line_text(line):
    if line is None:
        return None
    value = line.get("value", "")
    if value and line.get("demo"):
        value = f"{value} ({VALUE_DEMO})"
    if value and line.get("unit"):
        value = f"{value} {line['unit']}"
    interval = line.get("interval")
    return _shown_value(
        value,
        f"Reference interval {interval}" if interval else "",
        line.get("flag", ""),
        line.get("note", ""),
    )


def _images_text(test):
    if test is None:
        return None
    images = test.get("images") or []
    if not images:
        return _shown_value("No pictures")
    noun = "picture" if len(images) == 1 else "pictures"
    captions = "; ".join(image.get("caption") or "No caption" for image in images)
    return _shown_value(f"{len(images)} {noun}: {captions}")


def _summary_text(test):
    if test is None:
        return None
    summary = (test.get("case") or {}).get("summary")
    return _shown_value(summary["text"] if summary else "Pending pathologist sign-out")


def _sentence(label):
    label = str(label)
    return label[:1].upper() + label[1:]


def _row(where, identifier, field, was, now, *, note="", line="Detail", basis=False, printed=""):
    """One change as the page shows it. `same`: both copies print it alike (a date of birth
    corrected within the same printed age, a picture replaced under the same caption), so the
    difference is in what the copies do not print."""
    return {
        "where": where,
        "identifier": identifier,
        "note": note,
        "field": _sentence(field),
        "printed": printed,
        "was": was,
        "now": now,
        "line": line,
        "basis": basis,
        "same": was is not None and was == now,
    }


def _detail_rows(base, current):
    """Each printed detail's label, as _printed_differences and _detail_labels word it, with its
    row: the accession's, each animal's and each specimen's."""
    rows = {}
    number = _read(current, ("accession", "number")) or ""
    for path, fields in ACCESSION_PRINT:
        was, now = (_detail_text(path, _read(copy, path)) for copy in (base, current))
        for field in fields:
            label = _field_label(Accession, field)
            basis = path[-1] == COLLECTION_DATE
            rows.setdefault(
                f"Accession — {label}", _row("Accession", number, label, was, now, basis=basis)
            )
    released = {item.get("place"): item for item in _read(base, ("animals",)) or []}
    for animal in _read(current, ("animals",)) or []:
        old = released.get(animal.get("place"))
        for key, fields in ANIMAL_PRINT:
            was = None if old is None else _shown_value(old.get(key))
            now = _shown_value(animal.get(key))
            for field in fields:
                label = _field_label(Subject, field)
                printed = ANIMAL_PRINTED_AS.get(key, "")
                rows.setdefault(
                    f"Animal {animal.get('number')} — {label}",
                    _row(
                        "Animal",
                        animal.get("number") or "",
                        label,
                        was,
                        now,
                        note=animal.get("name") or "",
                        basis=key in INTERVAL_BASIS,
                        printed="" if printed == str(label).lower() else printed,
                    ),
                )
    subjects = [_subjects_of(copy) for copy in (base, current)]
    released = {item.get("code"): item for item in _read(base, ("specimens",)) or []}
    printed = (*SPECIMEN_PRINT, *DECISION_PRINT, ("decision_label", "decision"))
    for specimen in _read(current, ("specimens",)) or []:
        code = specimen.get("code")
        old = released.get(code)
        for key, label in printed:
            was, now = (
                None if item is None else _shown_value(_specimen_value(found, item, key))
                for found, item in zip(subjects, (old, specimen), strict=True)
            )
            rows.setdefault(
                f"Specimen {code} — {label}",
                _row("Specimen", code, label, was, now, basis=key == COLLECTION_DATE),
            )
    return rows


def _subjects_of(content):
    return subjects_by_place({"animals": [], **content})


def _specimen_value(subjects, specimen, key):
    if key == "animal":
        try:
            return specimen_subject(subjects, specimen)
        except KeyError:
            return ""
    return specimen.get(key)


def _tests_of(content):
    return {
        (specimen.get("code"), test.get("code")): test
        for specimen in _read(content, ("specimens",)) or []
        for test in specimen.get("tests") or []
    }


def _result_rows(base, current):
    """Each result label, as summary and case_records.summary_changes word it, with its row."""
    rows = {}
    released, now_tests = _tests_of(base), _tests_of(current)
    for key in (*now_tests, *(key for key in released if key not in now_tests)):
        code, test_code = key
        old, new = released.get(key), now_tests.get(key)
        named = new or old
        note = f"{named.get('name')} ({test_code})"
        prefix = f"{code} — {test_code} /"

        def add(suffix, field, was, now, _note=note, _code=code, _prefix=prefix):
            rows.setdefault(
                f"{_prefix} {suffix}",
                _row("Specimen", _code, field, was, now, note=_note, line="Result"),
            )

        lines = {}
        for which, test in enumerate((old, new)):
            for line in (test or {}).get("lines") or []:
                lines.setdefault(line.get("code"), [None, None])[which] = line
        for line_code, (was, now) in lines.items():
            name = (now or was).get("name")
            add(line_code, f"{name} ({line_code})", _line_text(was), _line_text(now))
        add("Images", "Report images", _images_text(old), _images_text(new))
        add("Case summary", "Case summary", _summary_text(old), _summary_text(new))
    return rows


def printed_changes(base, content):
    """Each item an amended version's copy (`content`) names under What changed, in its order,
    with what the corrected version's copy (`base`) printed for it and what `content` prints:
    {"where", "identifier", "note", "field", "printed", "was", "now", "same", "line", "basis"}.
    Where is Accession, Animal or Specimen with its number or code (and the animal's name or the
    test); was and now are {"text", "more"} as each copy prints the item, None where a copy
    prints no such item; same marks an item both copies print alike; line is Detail or Result;
    basis marks a species, sex, age or collection date, which the reference intervals are chosen
    by. A label the copies cannot pair is kept with "unpaired". Both values come from the two
    released copies alone, never from the instruction's private before/after record, so the page
    says no more than the two versions already print. The PDF, JSON and CSV keep the labels
    alone."""
    labels = (content.get("amendment") or {}).get("changes") or []
    if not labels:
        return []
    rows = {**_result_rows(base, content), **_detail_rows(base, content)}
    found = []
    for label in labels:
        row = rows.get(label)
        if row is None:  # a label this copy cannot pair: keep it, with nothing to compare
            where, _, field = str(label).partition(" — ")
            kind, _, identifier = where.partition(" ")
            if kind in ("Animal", "Specimen") and identifier:
                row = _row(kind, identifier, field, None, None)
            elif kind == "Accession":
                row = _row(kind, "", field, None, None)
            else:  # a result: "<specimen code> — <test code> / <line code>"
                row = _row("Specimen", where, field or where, None, None, line="Result")
            row["unpaired"] = True
        found.append(row)
    return found
