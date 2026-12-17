"""Save administrative entries with their audit, at READ COMMITTED.

Lock the acting account first, then the accession (also held by order, review and report
writers), specimen and tests in id order. A class writer locks only its one test after the
account, including when no class yet exists.
"""

from collections.abc import Mapping
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connection, transaction
from django.utils import timezone
from django.utils.crypto import constant_time_compare

from accessions.days import laboratory_date, laboratory_zone
from accessions.models import Accession
from accessions.order_models import OrderedTest, OrderStatus
from accessions.specimen_models import Specimen
from accounts.acting import holding
from accounts.models import User
from catalog.models import Test
from core.audit import record_event
from core.preferences import WRITABLE_ISOLATION
from jobs.locks import share_lock

from . import selectors
from .models import LOCATIONS, AppliedClass, Event, Kind, RetentionClass, Schedule
from .permissions import require

STALE = "The record changed. Reload it and compare the current details before saving again."


@contextmanager
def _acting(actor, *, supervisor):
    if not isinstance(actor, User):
        raise PermissionDenied
    with transaction.atomic(), holding(actor) as current:
        require(current, supervisor=supervisor)
        with connection.cursor() as cursor:
            cursor.execute("SELECT current_setting('transaction_isolation')")
            if cursor.fetchone()[0] not in WRITABLE_ISOLATION:
                raise ValidationError("Save retention changes at READ COMMITTED isolation.")
        yield current


def _check(value, actual):
    if not isinstance(value, str) or not constant_time_compare(value, actual):
        raise ValidationError(STALE)


def _text(value, field, length=1000):
    if (
        not isinstance(value, str)
        or not value.strip()
        or "\x00" in value
        or len(value.strip()) > length
    ):
        raise ValidationError({field: f"Enter up to {length} characters."})
    return value.strip()


def _key(value):
    if type(value) is not int or not (0 < value < 2**63):
        raise ValidationError("Choose an existing record.")
    return value


def set_class(*, actor, test_id, claim, name, days, positive_days=None, reason):
    """A new version never rewrites any prior review, including for a retired test."""
    with _acting(actor, supervisor=True) as current:
        test = Test.objects.select_for_update().only("revision").filter(pk=_key(test_id)).first()
        if test is None:
            raise ValidationError(STALE)
        before = RetentionClass.objects.filter(test=test).order_by("-number").first()
        require(current, supervisor=True)
        _check(claim, selectors.class_claim(test, before))
        name = _text(name, "name", 80)
        now = timezone.now()
        limit = (date.max - laboratory_date(now)).days
        if type(days) is not int or not 1 <= days <= limit:
            raise ValidationError({"days": f"Enter a whole number from 1 to {limit}."})
        if positive_days is not None and (
            type(positive_days) is not int or not days < positive_days <= limit
        ):
            raise ValidationError(
                {"positive_days": f"Use more than {days} days, up to {limit}, or leave blank."}
            )
        if before and (name, days, positive_days) == (
            before.name,
            before.days,
            before.positive_days,
        ):
            raise ValidationError("Change the class name or a period before recording a version.")
        policy = RetentionClass.objects.create(
            test=test,
            number=before.number + 1 if before else 1,
            name=name,
            days=days,
            positive_days=positive_days,
            recorded_by=current,
            recorded_at=now,
            reason=_text(reason, "reason"),
        )
        record_event(
            actor=current,
            action="retention.class_recorded",
            obj=policy,
            before={"class": before.pk} if before else None,
            after={
                "test": test.pk,
                "version": policy.number,
                "days": days,
                "positive_days": positive_days,
            },
        )
        return policy


@contextmanager
def _locked(actor, specimen_id, claim, action):
    supervisor = action not in (Kind.LOCATION, Kind.DISPOSAL)
    with _acting(actor, supervisor=supervisor) as current:
        accession_id = (
            Specimen.objects.filter(pk=_key(specimen_id))
            .values_list("accession_id", flat=True)
            .first()
        )
        if accession_id is None:
            raise ValidationError(STALE)
        Accession.objects.select_for_update().only("pk").get(pk=accession_id)
        Specimen.objects.select_for_update().only("pk").get(pk=specimen_id)
        test_ids = (
            OrderedTest.objects.filter(specimen_id=specimen_id)
            .exclude(status=OrderStatus.CANCELLED)
            .values_list("test_id", flat=True)
        )
        share_lock(Test, test_ids)
        require(current, supervisor=supervisor)
        reading = selectors.read(selectors.specimens().get(pk=specimen_id))
        _check(claim, reading.claim(action))
        yield current, reading, timezone.now()


def review(*, actor, specimen_id, claim, classifications, reason):
    """Freeze each applicable class version and explicit selection. Release is day zero."""
    with _locked(actor, specimen_id, claim, "review") as (current, facts, now):
        if facts.review_block:
            raise ValidationError(facts.review_block)
        expected = {row.order.pk for row in facts.orders if row.policy.positive_days is not None}
        if (
            not isinstance(classifications, Mapping)
            or set(classifications) != expected
            or any(
                type(key) is not int or type(value) is not bool
                for key, value in classifications.items()
            )
        ):
            raise ValidationError("Choose the classification for each test with two periods.")
        bindings = [
            AppliedClass(
                reported_order=row.reported,
                policy=row.policy,
                positive=classifications.get(row.order.pk),
            )
            for row in facts.orders
        ]
        if facts.specimen.due_day and set(
            facts.schedule.bindings.values_list("reported_order_id", "policy_id", "positive")
        ) == {(b.reported_order_id, b.policy_id, b.positive) for b in bindings}:
            raise ValidationError("This review already matches the current record.")
        try:
            due = facts.released_on + timedelta(days=max(b.days for b in bindings))
        except OverflowError:
            raise ValidationError("The first due day would fall outside the calendar.") from None
        schedule = Schedule.objects.create(
            specimen=facts.specimen,
            specimen_revision=facts.specimen.revision,
            accession_revision=facts.specimen.accession.revision,
            report=facts.report,
            zone=laboratory_zone().key,
            released_on=facts.released_on,
            due_on=due,
            recorded_at=now,
            recorded_by=current,
            reason=_text(reason, "reason"),
        )
        for binding in bindings:
            binding.schedule = schedule
        AppliedClass.objects.bulk_create(bindings)
        record_event(
            actor=current,
            action="retention.reviewed",
            obj=schedule,
            before={"schedule": facts.schedule.pk} if facts.schedule else None,
            after={
                "specimen": specimen_id,
                "report": facts.report.pk,
                "due_on": due.isoformat(),
                "policies": [b.policy_id for b in bindings],
            },
        )
        return schedule


def _check_time(facts, occurred_at, kind, now):
    if not isinstance(occurred_at, datetime) or timezone.is_naive(occurred_at):
        raise ValidationError({"occurred_at": "Enter the local date and time of the event."})
    try:
        instant = occurred_at.astimezone(UTC)
        local = instant.astimezone(occurred_at.tzinfo)
        day = laboratory_date(instant)
    except OverflowError, ValueError:
        raise ValidationError({"occurred_at": "Enter a valid local date and time."}) from None
    if local.replace(tzinfo=None) != occurred_at.replace(tzinfo=None):
        raise ValidationError({"occurred_at": "This local clock time does not exist."})
    specimen = facts.specimen
    error = ""
    if instant > now.astimezone(UTC):
        error = "This time is in the future."
    elif instant < specimen.accession.received_at or (specimen.made_on and day < specimen.made_on):
        error = "The event predates receipt or the derived specimen."
    elif kind == Kind.DISPOSAL and day < specimen.due_day:
        error = f"The recorded date must be on or after {specimen.due_day}."
    else:
        previous = facts.location
        if kind == Kind.CORRECTION:
            previous = (
                Event.objects.filter(specimen=specimen, kind__in=LOCATIONS, event__isnull=True)
                .exclude(pk=facts.location.pk)
                .order_by("-pk")
                .first()
            )
        if previous and instant < previous.occurred_at:
            error = "The event predates the previous location entry."
    if error:
        raise ValidationError({"occurred_at": error})


def record(*, actor, specimen_id, claim, kind, occurred_at=None, location="", reason=""):
    """Record a past event, or append a reasoned correction. No physical action is performed."""
    if kind not in Kind.values:
        raise ValidationError("Choose an entry type.")
    with _locked(actor, specimen_id, claim, kind) as (current, facts, now):
        if kind != Kind.WITHDRAWAL and facts.blocked:
            raise ValidationError(facts.blocked)
        if kind == Kind.WITHDRAWAL and not facts.specimen.recorded:
            raise ValidationError("There is no current disposal entry to withdraw.")
        if kind == Kind.CORRECTION and not facts.location:
            raise ValidationError("There is no location entry to correct.")
        if kind == Kind.DISPOSAL and (blocked := facts.disposal_block(laboratory_date(now))):
            raise ValidationError(blocked)
        corrects = {Kind.CORRECTION: facts.location, Kind.WITHDRAWAL: facts.event}.get(kind)
        if kind == Kind.WITHDRAWAL:
            if occurred_at is not None:
                raise ValidationError("A withdrawal uses the time of entry.")
        else:
            _check_time(facts, occurred_at, kind, now)
        if kind in LOCATIONS:
            location = _text(location, "location", 80)
            if (
                facts.location
                and location == facts.location.location
                and (kind == Kind.LOCATION or occurred_at == facts.location.occurred_at)
            ):
                raise ValidationError("The current location already matches this entry.")
        elif location != "":
            raise ValidationError("A disposal entry cannot change a location.")
        if corrects:
            reason = _text(reason, "reason")
        elif reason != "":
            raise ValidationError("Only corrections need a reason.")
        event = Event.objects.create(
            specimen=facts.specimen,
            kind=kind,
            occurred_at=occurred_at,
            location=location,
            schedule=facts.schedule if kind == Kind.DISPOSAL else None,
            recorded_at=now,
            recorded_by=current,
            reason=reason,
            corrects=corrects,
        )
        record_event(
            actor=current,
            action=f"retention.{kind}",
            obj=event,
            before={"event": corrects.pk} if corrects else None,
            after={
                "specimen": specimen_id,
                "schedule": event.schedule_id,
                "occurred_at": occurred_at.isoformat() if occurred_at else None,
            },
        )
        return event
