"""Changes to the laboratory's choice lists and their values: the answers a choice component's
result is chosen from (Negative, Positive; None seen, Few, Many). Each change holds the acting
account, checks its role on that reading, locks the record, rechecks its revision and records an
attributed audit event in the same transaction. A code never changes once saved, a value stays in
its list, and nothing is deleted (migration 0004): a retired value stays on the results that chose
it and is not offered for new ones.

A list's values are not part of a test's revision: a value added to a list is offered at once for
every component that reads from it, and a result keeps the value it chose.

Lock order: the acting account, then the list (FOR UPDATE when a value is added, so that two
additions take their default orders one after the other; FOR SHARE when a value changes), then the
value.
"""

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Max

from animals.services import normalise_code
from core.audit import record_event, snapshot
from core.constraints import save_unique
from jobs.locks import share_lock

from .lab_tests import whole_number
from .models import ChoiceList, ChoiceValue
from .permissions import require_catalog_keeper
from .services import CODE_FIXED, NO_CHANGE, _held_keeper, _reason

LIST_FIELDS = ("name", "is_active")
VALUE_FIELDS = ("label", "order", "abnormal", "is_active")
LIST_CHANGED = "This choice list changed. Reload and review the current record."
VALUE_CHANGED = "This value changed. Reload and review the current record."
WHOLE_ORDER = "Give the order as a whole number."
LIST_RETIRED = (
    "This choice list is retired. Reactivate it before adding or reactivating its values."
)


@transaction.atomic
def create_choice_list(*, actor, code, name, reason=""):
    actor = _held_keeper(actor)
    choice_list = ChoiceList(code=normalise_code(code), name=(name or "").strip())
    choice_list.full_clean()
    save_unique(choice_list)
    record_event(
        actor=actor,
        action="choicelist.created",
        obj=choice_list,
        after=snapshot(choice_list),
        reason=(reason or "").strip(),
    )
    return choice_list


@transaction.atomic
def update_choice_list(*, actor, choice_list_id, expected_revision, reason, **data):
    """Change a list's name or status. Its code never changes. A retired list stays on the
    components that read from it and is not offered for new ones."""
    require_catalog_keeper(actor)  # who asks, before the reason and before anything is locked
    reason = _reason(reason)
    actor = _held_keeper(actor)
    choice_list = ChoiceList.objects.select_for_update().get(pk=choice_list_id)
    if choice_list.revision != expected_revision:
        raise ValidationError(LIST_CHANGED)
    if "code" in data and normalise_code(data["code"]) != choice_list.code:
        raise ValidationError({"code": CODE_FIXED})
    before = snapshot(choice_list)
    for name in LIST_FIELDS:
        if name in data:
            setattr(choice_list, name, data[name])
    choice_list.name = (choice_list.name or "").strip()
    choice_list.full_clean()
    if snapshot(choice_list) == before:
        raise ValidationError(NO_CHANGE)
    choice_list.revision += 1
    save_unique(choice_list)
    record_event(
        actor=actor,
        action="choicelist.updated",
        obj=choice_list,
        before=before,
        after=snapshot(choice_list),
        reason=reason,
    )
    return choice_list


def _held_list(choice_list_id):
    """The list held FOR SHARE until the transaction ends, read under that lock: retiring it waits
    for this change, and one retired before is read retired."""
    share_lock(ChoiceList, [choice_list_id])
    return ChoiceList.objects.get(pk=choice_list_id)


def next_value_order(choice_list):
    """The order after the list's last value: where a new one goes by default."""
    last = ChoiceValue.objects.filter(choice_list=choice_list).aggregate(last=Max("order"))["last"]
    return (last or 0) + 1


@transaction.atomic
def add_choice_value(*, actor, choice_list_id, code, label, order=None, abnormal=False, reason=""):
    """Add a value to an active list, offered after its others unless `order` is given."""
    numbers = {"order": order}
    whole_number(numbers, "order", WHOLE_ORDER)
    order = numbers["order"]
    actor = _held_keeper(actor)
    # Held FOR UPDATE, not FOR SHARE: a second addition waits here and then reads this one's order.
    choice_list = ChoiceList.objects.select_for_update().get(pk=choice_list_id)
    if not choice_list.is_active:
        raise ValidationError(LIST_RETIRED)
    value = ChoiceValue(
        choice_list=choice_list,
        code=normalise_code(code),
        label=(label or "").strip(),
        order=next_value_order(choice_list) if order is None else order,
        abnormal=abnormal,
    )
    value.full_clean()
    save_unique(value)
    record_event(
        actor=actor,
        action="choicevalue.created",
        obj=value,
        after=snapshot(value),
        reason=(reason or "").strip(),
    )
    return value


@transaction.atomic
def update_choice_value(*, actor, choice_value_id, expected_revision, reason, **data):
    """Change a value's label, order, whether it is abnormal, or its status. Its code and list
    never change."""
    require_catalog_keeper(actor)
    reason = _reason(reason)
    data = dict(data)
    whole_number(data, "order", WHOLE_ORDER)
    actor = _held_keeper(actor)
    # A value's list never changes (the database refuses it), so this reading names the list to
    # hold before the value's own lock.
    values = ChoiceValue.objects.filter(pk=choice_value_id)
    list_id = values.values_list("choice_list_id", flat=True).get()
    choice_list = _held_list(list_id)
    value = ChoiceValue.objects.select_for_update().get(pk=choice_value_id)
    if value.revision != expected_revision:
        raise ValidationError(VALUE_CHANGED)
    if "code" in data and normalise_code(data["code"]) != value.code:
        raise ValidationError({"code": CODE_FIXED})
    before = snapshot(value)
    for name in VALUE_FIELDS:
        if name in data:
            setattr(value, name, data[name])
    value.label = (value.label or "").strip()
    value.full_clean()
    if snapshot(value) == before:
        raise ValidationError(NO_CHANGE)
    if value.is_active and not before["is_active"] and not choice_list.is_active:
        raise ValidationError(LIST_RETIRED)
    value.revision += 1
    save_unique(value)
    record_event(
        actor=actor,
        action="choicevalue.updated",
        obj=value,
        before=before,
        after=snapshot(value),
        reason=reason,
    )
    return value
