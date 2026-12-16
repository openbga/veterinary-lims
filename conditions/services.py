"""Publication, automatic matches and prior notifications. No communication leaves this app.

The account gate precedes all other locks. Publication holds the catalog rows in catalog order
then takes the exclusive policy lock. An acceptance takes it shared after its order locks and
before dating the review. Neither path needs a lock taken earlier by the other. READ COMMITTED
gives the next statement the preceding writer's committed state. A notification holds the accession,
order and match in turn, so a cancellation, a changed result or another entry is seen or waits.
"""

import json
from datetime import UTC, datetime
from typing import NamedTuple

from django.core.exceptions import ValidationError
from django.db import connection, transaction
from django.utils import timezone
from django.utils.crypto import constant_time_compare, salted_hmac

from accessions.models import Accession
from accessions.order_models import OrderedTest, OrderStatus
from accounts.acting import holding
from catalog.models import ChoiceList, ChoiceValue, Component, ResultKind, Test, Unit, code_format
from core import demo
from core.audit import record_event
from core.models import Lab
from jobs.locks import share_lock
from results.models import Review
from results.reviews import database_time
from results.services import _require_read_committed
from results.values import read_number, read_text, storable

from .models import DETAILS, Action, Condition, Match, Notification, Rule
from .permissions import require_manager

STALE = "This record changed. Your input has been kept. Reload and compare before saving."
CATALOG_CHANGED = "The catalog line or its choices changed. Reload and check the values."
INACTIVE = "This test, line, unit or choice list is no longer active. Choose an active line."
KINDS = (ResultKind.NUMERIC, ResultKind.TEXT, ResultKind.CHOICE)
VALUES = "Enter at least one matching value."
NO_CHANGE = "Change at least one detail before saving."
POLICY_FIELDS = (
    "is_active",
    "name",
    "category",
    "authority",
    "source",
    "list_version",
    "target_minutes",
    "component_id",
    "unit_symbol",
    "test_revision_id",
)


def _whole(value, *, minimum=1):
    if type(value) is not int or not minimum <= value <= 2**63 - 1:
        raise ValidationError("Reload the page to check the record and its revision.")
    return value


def _required(name, value):
    if not isinstance(value, str) or not value.strip():
        raise ValidationError({name: "This field is required."})
    return storable(value).strip()


def _reason(value, needed):
    if needed:
        return _required("reason", value)
    if value != "":
        raise ValidationError("A reason is only used to change an existing record.")
    return ""


class CatalogLine(NamedTuple):
    component: Component
    choices: list

    @property
    def claim(self):
        """Bind the form to exactly what its choice labels, line and unit meant."""
        c = self.component
        data = [
            c.pk,
            c.revision,
            c.test.current_revision_id,
            c.unit.revision if c.unit_id else None,
            [(v.pk, v.revision) for v in self.choices],
        ]
        return salted_hmac("condition.line", json.dumps(data), algorithm="sha256").hexdigest()

    @property
    def active(self):
        c = self.component
        return (
            c.kind in KINDS
            and c.is_active
            and c.test.is_active
            and c.test.current_revision_id is not None
            and (not c.unit_id or c.unit.is_active)
            and (not c.choice_list_id or (c.choice_list.is_active and bool(self.choices)))
        )


def catalog_line(actor, component_id, *, lock=False):
    require_manager(actor)
    found = Component.objects.filter(pk=_whole(component_id))
    if lock:
        share_lock(Test, found.values_list("test_id", flat=True))
        share_lock(Component, [component_id])
        ids = found.values_list("unit_id", "choice_list_id").first()
        if ids:
            share_lock(Unit, [ids[0]])
            share_lock(ChoiceList, [ids[1]])
    component = found.select_related("test", "unit", "choice_list").first()
    if component is None:
        raise Component.DoesNotExist
    choices = []
    if component.choice_list_id:
        values = ChoiceValue.objects.filter(choice_list_id=component.choice_list_id)
        if lock:
            share_lock(ChoiceValue, values.values_list("pk", flat=True))
        choices = list(values.filter(is_active=True))
    return CatalogLine(component, choices)


def _rules(line, values):
    c = line.component
    if not isinstance(values, (list, tuple)) or not values:
        raise ValidationError({"values": VALUES})
    if c.kind == ResultKind.TEXT:
        if len(values) != 1 or not isinstance(values[0], str):
            raise ValidationError({"values": "Enter one exact text value."})
        return [Rule(value=read_text(values[0]))]
    choices = {choice.pk: choice for choice in line.choices}
    seen = set()
    rules = []
    for raw in values:
        if c.kind == ResultKind.CHOICE:
            if type(raw) is not int or raw not in choices:
                raise ValidationError({"values": "Choose active values from this line's list."})
            choice = choices[raw]
            rule, key = Rule(value=choice.label, choice=choice), raw
        elif c.kind == ResultKind.NUMERIC:
            if not isinstance(raw, str):
                raise ValidationError({"values": "Give each number as typed."})
            try:
                value = read_number(raw, decimals=c.decimals)
            except ValidationError as exc:
                raise ValidationError({"values": exc.messages}) from exc
            rule = Rule(value=value.text, number=value.number, qualifier=value.qualifier)
            key = value.number, value.qualifier
        else:
            raise ValidationError(INACTIVE)
        if key in seen:
            raise ValidationError({"values": "Give each matching value only once."})
        seen.add(key)
        rules.append(rule)
    return rules


def _current(code, expected_revision):
    _whole(expected_revision, minimum=0)
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(76172,1)")
    latest = Condition.objects.filter(code=code).order_by("-revision").first()
    if latest is not None and expected_revision == 0:
        raise ValidationError(
            {"code": "This code already exists. Open its condition to revise it."}
        )
    if expected_revision != (latest.revision if latest else 0):
        raise ValidationError(STALE)
    return latest


def _write_policy(condition, rules):
    condition.full_clean(validate_constraints=False, validate_unique=False)
    condition.save(force_insert=True)
    for rule in rules:
        rule.condition = condition
    Rule.objects.bulk_create(rules)
    record_event(
        actor=condition.published_by,
        obj=condition,
        action="condition.published" if condition.is_active else "condition.retired",
        after={
            "revision": condition.revision,
            "component": condition.component_id,
            "values": [rule.pk for rule in rules],
        },
    )
    return condition


@transaction.atomic
def publish(
    *,
    actor,
    code,
    expected_revision,
    component_id,
    shown,
    name,
    category,
    authority,
    source,
    list_version,
    target_minutes,
    values,
    reason="",
):
    require_manager(actor)
    code = _required("code", code).upper()
    try:
        code_format(code)
    except ValidationError as exc:
        raise ValidationError({"code": exc.messages}) from exc
    if type(target_minutes) is not int or not 1 <= target_minutes <= 2**31 - 1:
        raise ValidationError({"target_minutes": "Enter a positive whole number of minutes."})
    with holding(actor) as current:
        require_manager(current)
        _require_read_committed()
        line = catalog_line(current, component_id, lock=True)
        if not line.active:
            raise ValidationError(INACTIVE)
        if not isinstance(shown, str) or not constant_time_compare(line.claim, shown):
            raise ValidationError(CATALOG_CHANGED)
        rules = _rules(line, values)
        previous = _current(code, expected_revision)
        if previous and previous.component_id != component_id:
            raise ValidationError("Each condition keeps its test line. Start a different code.")
        require_manager(current)
        condition = Condition(
            code=code,
            revision=expected_revision + 1,
            is_active=True,
            name=_required("name", name),
            category=_required("category", category),
            authority=_required("authority", authority),
            source=_required("source", source),
            list_version=_required("list_version", list_version),
            target_minutes=target_minutes,
            component=line.component,
            unit_symbol=line.component.unit.symbol if line.component.unit_id else "",
            test_revision_id=line.component.test.current_revision_id,
            rule_count=len(rules),
            published_by=current,
            published_at=database_time(),
            reason=_reason(reason, previous is not None),
        )
        if previous is not None and _same_policy(previous, condition, rules):
            raise ValidationError(NO_CHANGE)
        return _write_policy(condition, rules)


def _rule_keys(rules):
    return {(rule.value, rule.choice_id, rule.qualifier, rule.number) for rule in rules}


def _same_policy(previous, condition, rules):
    """Whether a revision would repeat the current one: same details, test revision and values."""
    return all(
        getattr(previous, name) == getattr(condition, name) for name in POLICY_FIELDS
    ) and _rule_keys(previous.rules.all()) == _rule_keys(rules)


@transaction.atomic
def retire(*, actor, code, expected_revision, reason):
    require_manager(actor)
    with holding(actor) as current:
        require_manager(current)
        _require_read_committed()
        old = _current(_required("code", code), _whole(expected_revision))
        if not old.is_active:
            raise ValidationError(STALE)
        return _write_policy(
            Condition(
                code=old.code,
                revision=old.revision + 1,
                is_active=False,
                name=old.name,
                category=old.category,
                authority=old.authority,
                source=old.source,
                list_version=old.list_version,
                target_minutes=old.target_minutes,
                component_id=old.component_id,
                unit_symbol=old.unit_symbol,
                test_revision_id=old.test_revision_id,
                rule_count=0,
                published_by=current,
                published_at=database_time(),
                reason=_reason(reason, True),
            ),
            [],
        )


def hold_policy():
    """Last lock taken by an accepting review, before reading the clock."""
    if not connection.in_atomic_block:
        raise RuntimeError("Policy must be held in the review transaction.")
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock_shared(76172,1)")


def record_matches(review):
    """Internal to results.reviews, under the review's account, order and policy locks."""
    if not connection.in_atomic_block or not isinstance(review, Review) or not review.is_accepted:
        raise RuntimeError("A match is recorded only during acceptance.")
    # The specimen marker is immutable and was read under the review's locks. It also
    # covers manual acceptance of examples after an unsealed seed has finished.
    if review.order.specimen.is_demonstration:
        lab = Lab.objects.filter(pk=1).first()
        if lab is None or not demo.is_sealed(lab):
            return
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT code, rule_id, result_revision_id, due_at
            FROM conditions_candidates(%s) candidate
            WHERE NOT EXISTS (SELECT FROM conditions_match existing
                WHERE existing.code = candidate.code
                AND existing.result_revision_id = candidate.result_revision_id)
            """,
            [review.pk],
        )
        candidates = cursor.fetchall()
    for code, rule_id, revision_id, due in candidates:
        match = Match.objects.create(
            code=code,
            rule_id=rule_id,
            review=review,
            result_revision_id=revision_id,
            due_at=due,
        )
        record_event(
            actor=review.reviewed_by,
            obj=match,
            action="condition.matched",
            after={"review": review.pk, "result_revision": revision_id, "rule": rule_id},
        )


def _prior_notification(action, details, now):
    if action == Action.WITHDRAW:
        if details:
            raise ValidationError("Withdraw with a reason only.")
        return {}
    when = details.get("notified_at")
    if not isinstance(when, datetime) or timezone.is_naive(when) or when.astimezone(UTC) > now:
        raise ValidationError({"notified_at": "Enter the time of a notification already made."})
    return {"notified_at": when, **{key: _required(key, details.get(key)) for key in DETAILS}}


@transaction.atomic
def document(*, actor, match_id, expected_entry, action, reason="", **details):
    require_manager(actor)
    _whole(match_id)
    _whole(expected_entry, minimum=0)
    if action not in Action.values:
        raise ValidationError("Choose an action for this match.")
    with holding(actor) as current:
        require_manager(current)
        _require_read_committed()
        accession_id, order_id = Match.objects.values_list(
            "review__order__accession_id", "review__order_id"
        ).get(pk=match_id)
        share_lock(Accession, [accession_id])
        share_lock(OrderedTest, [order_id])
        match = (
            Match.objects.select_for_update(of=("self",))
            .select_related("review__order__accession", "result_revision__result")
            .get(pk=match_id)
        )
        last = match.entries.filter(successor__isnull=True).first()
        require_manager(current)
        if (
            match.review.order.accession.is_cancelled
            or match.review.order.status != OrderStatus.REVIEWED
            or match.result_revision.result.revision != match.result_revision.number
            or expected_entry != (last.pk if last else 0)
            or (action == Action.RECORD) != (last is None or last.action == Action.WITHDRAW)
        ):
            raise ValidationError(STALE)
        now = database_time()
        if last and now < last.recorded_at:
            raise ValidationError("The database clock moved back. Try again after the last entry.")
        details = _prior_notification(action, details, now)
        if action == Action.CORRECT and all(
            getattr(last, name) == value for name, value in details.items()
        ):
            raise ValidationError(NO_CHANGE)
        entry = Notification(
            match=match,
            previous=last,
            recorded_by=current,
            recorded_at=now,
            action=action,
            reason=_reason(reason, action != Action.RECORD),
            **details,
        )
        entry.full_clean(exclude=["previous", "notified_at"], validate_constraints=False)
        entry.save(force_insert=True)
        record_event(
            actor=current,
            obj=entry,
            action=f"notification.{entry.get_action_display().lower()}",
            after={"match": match.pk, "previous": entry.previous_id},
        )
        return entry
