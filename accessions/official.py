"""Administrative forms attached to intended tests, and their use on real orders.

A receipt holds its accounts and organizations, then the tests and sections in ascending
order before any new animal's species. Later changes use the normal order lock sequence:
actor, accession, test, section. The accession serializes every declaration, order and
correction. The only mutable input to an existing form's checks is the accession or its
specimens. All policy comes from the pinned revision.
"""

import datetime

from django.core.exceptions import ValidationError
from django.db import connection, transaction
from django.utils.translation import gettext_noop

from accounts.acting import holding
from catalog.models import Section, Test
from catalog.official_forms import REQUIRED_FIELDS, clean_text
from core.audit import record_event
from jobs.locks import share_lock

from .days import laboratory_date
from .models import Accession, Subject
from .official_models import OfficialDeclaration, OfficialOrder
from .permissions import require_receiver

TEXT_FIELDS = (
    "serial",
    "animal_identifier",
    "description",
    "markings",
    "home_premises",
    "accreditation",
)
DETAIL_FIELDS = (*TEXT_FIELDS, "drawn_on", "no_markings")
CHANGED = "The official form or test changed. Check the current details and try again."
NOT_AVAILABLE = "Choose an active official test with a result line in an active section."
MISMATCH = gettext_noop(
    "The draw date must match the collection date of the specimen ordered against."
)


class OfficialFormError(ValidationError):
    """A refusal on one of the receipt's form rows."""

    def __init__(self, index, error):
        self.index = index
        self.error = error
        super().__init__(error)


def _id(value, field):
    if type(value) is not int or not 1 <= value < 2**63:
        raise ValidationError({field: "Choose from the list."})
    return value


def eligible_tests():
    """Called only for a receiver. The placement checks still apply when a test is ordered."""
    return (
        Test.objects.filter(
            is_active=True,
            section__is_active=True,
            current_revision__content__test__has_key="official_form",
        )
        .exclude(current_revision__content__components=[])
        .select_related("current_revision")
    )


def _lock_tests(ids):
    share_lock(Test, ids)
    sections = Test.objects.filter(pk__in=ids).values_list("section_id", flat=True)
    share_lock(Section, sections)
    return eligible_tests().in_bulk(ids)


def _test(row, tests):
    test = tests.get(_id(row.get("test_id"), "test"))
    if test is None:
        raise ValidationError({"test": NOT_AVAILABLE})
    if type(row.get("revision")) is not int or test.current_revision.number != row["revision"]:
        raise ValidationError({"test": CHANGED})
    return test


def prepare_receipt(forms, chosen, new_count):
    """Bind rows by animal ID or zero-based position among the new animals actually supplied."""
    if not isinstance(forms, (list, tuple)):
        raise ValidationError("Give the official forms as a list.")
    if not forms:
        return []
    positions = {pk: index for index, pk in enumerate(chosen)}
    prepared, ids, seen = [], set(), set()
    for index, row in enumerate(forms):
        try:
            if not isinstance(row, dict):
                raise ValidationError("Give each official form as its details.")
            row = row.copy()
            test_id = _id(row.get("test_id"), "test")
            if "animal_id" in row and "new_animal" not in row:
                position = positions.get(_id(row["animal_id"], "subject"))
            elif (
                "animal_id" not in row
                and type(row.get("new_animal")) is int
                and 0 <= row["new_animal"] < new_count
            ):
                position = len(chosen) + row["new_animal"]
            else:
                position = None
            if position is None:
                raise ValidationError({"subject": "Choose one animal on this accession."})
            if (position, test_id) in seen:
                raise ValidationError({"test": "Give one form per animal and test."})
            seen.add((position, test_id))
            ids.add(test_id)
            prepared.append((position, row))
        except ValidationError as exc:
            raise OfficialFormError(index, exc) from exc
    tests = _lock_tests(ids)
    result = []
    for index, (position, row) in enumerate(prepared):
        try:
            result.append((position, _test(row, tests), row))
        except ValidationError as exc:
            raise OfficialFormError(index, exc) from exc
    return result


def _facts(accession, required, accreditation):
    """Keep only the accession facts the form uses, apart from the audit trail."""
    facts = {"purpose": accession.purpose}
    errors = {}
    for key in ("client_reference", "collection_premises", "veterinarian", "owner"):
        if key not in required and not (key == "veterinarian" and accreditation):
            continue
        if key == "owner":
            value = accession.owner_id or accession.owner_name.strip()
        elif key == "client_reference":
            value = accession.client_reference.strip()
        else:
            value = getattr(accession, f"{key}_id")
        if not value:
            errors[key] = (
                f"Official paperwork requires {REQUIRED_FIELDS[key].lower()} on the accession."
            )
        facts[key] = value
    if errors:
        raise ValidationError(errors)
    return facts


def _check(declaration, accession):
    policy = declaration.form
    required = policy["required_fields"]
    errors = {}
    day = declaration.drawn_on
    if type(day) is not datetime.date:
        errors["drawn_on"] = "Give the draw date on the form."
    else:
        elapsed = (laboratory_date(accession.received_at) - day).days
        if elapsed < 0:
            errors["drawn_on"] = "The draw date cannot follow receipt."
        elif elapsed > policy["max_days"]:
            limit = policy["max_days"]
            errors["drawn_on"] = (
                f"Receipt exceeds this test's limit of {limit} calendar "
                f"day{'s' if limit != 1 else ''} after the draw."
            )
        elif declaration.subject.birth_date and day < declaration.subject.birth_date:
            errors["drawn_on"] = "The draw date precedes the animal's birth."
    if type(declaration.no_markings) is not bool:
        errors["no_markings"] = "Confirm whether the form states there are no markings."
    elif declaration.no_markings and declaration.markings:
        errors["markings"] = "Enter markings or confirm their absence, not both."
    for key in TEXT_FIELDS:
        if key in required or key == "serial":
            if key == "markings" and declaration.no_markings:
                continue
            if not getattr(declaration, key).strip():
                errors[key] = "This field is required by the official form."
    try:
        facts = _facts(accession, required, declaration.accreditation)
    except ValidationError as exc:
        errors.update(exc.message_dict)
    if errors:
        raise ValidationError(errors)
    return facts


def _record(actor, accession, subject, test, details, *, previous=None, reason=""):
    if not subject.animal_id:
        raise ValidationError({"subject": "Choose an individual animal."})
    record = OfficialDeclaration(
        subject=subject,
        test=test,
        test_revision=test.current_revision,
        previous=previous,
        number=previous.number + 1 if previous else 1,
        recorded_by=actor,
        reason=reason,
        drawn_on=details.get("drawn_on"),
        no_markings=details.get("no_markings", False),
    )
    for field in TEXT_FIELDS:
        value = clean_text(
            details.get(field, ""),
            name=field,
            limit=record._meta.get_field(field).max_length,
        )
        setattr(record, field, value)
    record.accession_facts = _check(record, accession)
    if previous and all(
        getattr(previous, name) == getattr(record, name)
        for name in (*DETAIL_FIELDS, "accession_facts", "test_revision_id")
    ):
        raise ValidationError("Change at least one form detail before saving a correction.")
    record.save(force_insert=True)
    record_event(
        actor=actor,
        action="officialform.corrected" if previous else "officialform.recorded",
        obj=record,
        after={
            "subject": subject.pk,
            "test_revision": test.current_revision_id,
            "number": record.number,
            "previous": record.previous_id,
        },
        reason=reason,
    )
    return record


def save_receipt_forms(actor, accession, subjects, prepared):
    for index, (position, test, row) in enumerate(prepared):
        try:
            _record(actor, accession, subjects[position], test, row)
        except ValidationError as exc:
            raise OfficialFormError(index, exc) from exc


@transaction.atomic
def record_official_form(
    *,
    actor,
    accession_id,
    expected_revision,
    subject_id,
    test_id,
    revision,
    reason,
    previous_id=None,
    **details,
):
    """Add or correct paperwork for later orders. A stale page never replaces a newer form."""
    from .services import ACCESSION_CHANGED, CANCELLED, _check_role, _read_committed, _reason

    require_receiver(actor)
    _read_committed()
    reason = _reason(reason)
    with holding(actor) as current:
        current = _check_role(current, require_receiver)
        accession = Accession.objects.select_for_update().get(pk=_id(accession_id, "accession"))
        if accession.is_cancelled:
            raise ValidationError(CANCELLED)
        if type(expected_revision) is not int or accession.revision != expected_revision:
            raise ValidationError(ACCESSION_CHANGED)
        subject = Subject.objects.filter(accession=accession, pk=_id(subject_id, "subject")).first()
        if not subject:
            raise ValidationError({"subject": "Choose one animal on this accession."})
        tests = _lock_tests([_id(test_id, "test")])
        test = _test({"test_id": test_id, "revision": revision}, tests)
        previous = OfficialDeclaration.objects.filter(
            subject=subject, test=test, replacement__isnull=True
        ).first()
        if previous_id is not None:
            _id(previous_id, "previous")
        if previous and previous_id is None:
            raise ValidationError(
                "This animal already has a form for this test. Use Correct form on the accession."
            )
        if getattr(previous, "pk", None) != previous_id:
            raise ValidationError(CHANGED)
        record = _record(
            current, accession, subject, test, details, previous=previous, reason=reason
        )
        accession.revision += 1
        accession.save(update_fields=["revision"])
        return record


def current_forms(subject_id, test_ids, *, identifiers_only=False):
    """Latest declaration for each requested test. Never fall back to an older revision."""
    if not test_ids:
        return {}
    forms = OfficialDeclaration.objects.filter(
        subject_id=subject_id, test_id__in=test_ids, replacement__isnull=True
    )
    if identifiers_only:
        forms = forms.select_related("test_revision").only(
            "test_id", "test_revision__content", "serial"
        )
    else:
        forms = forms.select_related("test_revision", "subject")
    return {row.test_id: row for row in forms}


def for_placement(accession, specimen, tests, shown):
    """Under the order locks, check every intended declaration before placing any order."""
    official = [test for test in tests if test.official_form is not None]
    if not official:
        return {}
    forms = current_forms(specimen.subject_id, [test.pk for test in official])
    errors = []
    for test in official:
        form = forms.get(test.pk)
        if not form or form.test_revision_id != test.current_revision_id:
            errors.append(
                f"{test.code} needs an official form for this animal and test revision. "
                "Ask a receiver to record it on the accession."
            )
            continue
        if (
            not isinstance(shown, dict)
            or type(shown.get(test.pk)) is not int
            or shown[test.pk] != form.pk
        ):
            errors.append(f"{test.code} · {CHANGED}")
            continue
        if form.drawn_on != specimen.collection_date:
            errors.append(f"{test.code} · {MISMATCH}")
        try:
            if form.accession_facts != _check(form, accession):
                errors.append(
                    f"{test.code} · Accession details changed. Correct the official form first."
                )
        except ValidationError as exc:
            errors.extend(f"{test.code} · {error}" for error in exc.messages)
    if errors:
        raise ValidationError({"tests": errors})
    return forms


def mark_correction(record):
    """Allow only this revision from a writer that checks the paperwork before commit.

    The database marker is scoped to the current transaction, table, row and proposed
    revision. A predecessor writer knows nothing about these checks and must stop.
    """
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT set_config('openbga.official_correction', %s, true)",
            [f"{record._meta.db_table}.{record.pk}.{record.revision}"],
        )


def check_correction(accession, *, accession_changed=True):
    """The caller holds the accession lock. Check the new dates including inherited ones.

    An unplaced form can be corrected after a change to a named party, but cannot be
    used until that correction. Existing orders retain their original named parties.
    """
    if accession_changed:
        # A cancelled order leaves the issued form in history. A form never ordered
        # only constrains corrections while the catalog still offers that revision.
        unused = list(
            OfficialDeclaration.objects.filter(
                subject__accession=accession,
                replacement__isnull=True,
                issued_orders__isnull=True,
            ).select_related("test_revision", "subject")
        )
        tests = _lock_tests({form.test_id for form in unused}) if unused else {}
        for form in unused:
            test = tests.get(form.test_id)
            if test and test.current_revision_id == form.test_revision_id:
                _check(form, accession)
    links = (
        OfficialOrder.objects.filter(order__accession=accession)
        .exclude(order__status="cancelled")
        .select_related(
            "order__specimen__accession", "declaration__subject", "declaration__test_revision"
        )
    )
    for link in links:
        form = link.declaration
        if form.drawn_on != link.order.specimen.collection_date:
            raise ValidationError(MISMATCH)
        if form.accession_facts != _check(form, accession):
            raise ValidationError(
                "These details are on an official order. Keep them or cancel the order first."
            )


def report_forms(orders):
    """Only the issued identifiers. Never fetch the private declaration text for a report."""
    wanted = {
        order.pk: order.test_revision.official_form
        for order in orders
        if order.test_revision.official_form is not None
    }
    if not wanted:
        return {}
    serials = dict(
        OfficialOrder.objects.filter(order_id__in=wanted).values_list(
            "order_id", "declaration__serial"
        )
    )
    return {
        pk: {"number": form["number"], "edition": form["edition"], "serial": serials[pk]}
        for pk, form in wanted.items()
    }
