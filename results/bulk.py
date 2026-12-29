"""First entries down one column of the same frozen test revision on a many-animal receipt."""

import hashlib
import json
from dataclasses import dataclass, replace

from django.core import signing
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils.translation import gettext_noop

from accessions.bulk_models import BulkRow, has_bulk_register
from accessions.models import Accession
from accessions.order_models import OPEN_STATUSES, OrderStatus
from accessions.order_selectors import accession_orders
from accounts.acting import holding
from animals.models import Animal
from catalog.models import ResultKind, Unit
from catalog.revisions import revision_components
from catalog.selectors import offered_choice_values
from jobs.locks import share_lock

from . import calculations
from .models import Result
from .permissions import require_entrant
from .services import Line, ShownClaim, closure, refusals, save_results

SALT = "results.animal-column"
# Shared with a run's column, which words them in the person's language (runs.views).
STALE = gettext_noop(
    "This column changed. Nothing was saved. Check the animals, open orders, units and "
    "choices against the current column before saving again."
)
NOTHING_ENTERED = gettext_noop("Enter at least one result.")
KINDS = (ResultKind.NUMERIC, ResultKind.CHOICE, ResultKind.TEXT)


@dataclass(frozen=True)
class Cell:
    order: object
    original: BulkRow
    result: Result | None

    @property
    def reference(self):
        return self.original.label

    @property
    def withdrawn(self):
        if self.order.specimen.subject_id != self.original.subject_id:
            return "Specimen reassigned"
        if self.order.accession.is_cancelled or self.order.status == OrderStatus.CANCELLED:
            return "Cancelled"
        return ""

    @property
    def editable(self):
        return (
            not self.withdrawn
            and self.result is None
            and self.order.status in OPEN_STATUSES
            and closure(self.order) is None
        )


@dataclass(frozen=True)
class Column:
    accession: Accession
    component: object
    cells: list[Cell]
    offered: list
    shown: ShownClaim

    @property
    def test(self):
        return self.cells[0].order

    def fingerprint(self, actor):
        """No results or names in the token. Each order, identity and choice stays bound."""
        state = [
            actor.pk,
            self.accession.pk,
            self.accession.revision,
            self.test.test_revision_id,
            self.component.component_id,
            self.component.unit_symbol,
            [[item.pk, item.label] for item in self.offered],
            self.shown,
            [
                [
                    cell.order.pk,
                    cell.order.revision,
                    cell.order.specimen_id,
                    cell.order.specimen.revision,
                    cell.order.specimen.subject_id,
                    cell.order.specimen.subject.animal_id,
                    cell.order.specimen.subject.animal.revision,
                    cell.order.specimen.subject.number,
                    cell.order.specimen.subject.name,
                    cell.editable,
                ]
                for cell in self.cells
                if not cell.withdrawn
            ],
        ]
        return hashlib.sha256(json.dumps(state, sort_keys=True).encode()).hexdigest()


def enterable(component):
    """A line typed by hand: a number, a choice or text, not one a formula works out."""
    return component.kind in KINDS and not component.calculation


def available_columns(accession, readings):
    """Missing lines on the original specimens only. Called by the authorized Results panel."""
    if not has_bulk_register():
        return []
    subjects = dict(
        BulkRow.objects.filter(receipt_id=accession.pk).values_list("specimen_id", "subject_id")
    )
    found = {}
    for order, lines in readings:
        if (
            subjects.get(order.specimen_id) != order.specimen.subject_id
            or order.status not in OPEN_STATUSES
            or closure(order)
        ):
            continue
        for line in lines:
            component = line.component
            if line.result is None and enterable(component):
                key = (order.test_revision_id, component.component_id)
                found.setdefault(key, (order, component))
    return list(found.values())


def drawn_units(components, component):
    """The unit of `component` and the revisions a column claims: its own unit's, and those of the
    lines calculated from it, which saving a value here also writes. `components` are those of the
    order's revision."""
    lines = [component, *calculations.descendants(components, [component.component_id])]
    units = Unit.objects.in_bulk({line.unit_id for line in lines if line.unit_id})
    return units.get(component.unit_id), {pk: unit.revision for pk, unit in units.items()}


def column(actor, accession, revision_id, component_id, *, redisplay=False):
    """New entries address original, still-assigned specimens on open orders. A stale POST
    may need a read-only row for a withdrawn order of this same receipt and revision."""
    require_entrant(actor)
    if (accession.is_cancelled and not redisplay) or not has_bulk_register():
        return None
    rows = {
        row.specimen_id: row
        for row in BulkRow.objects.filter(receipt_id=accession.pk).select_related("subject__animal")
    }
    matching = accession_orders(accession).filter(
        test_revision_id=revision_id, specimen_id__in=rows
    )
    if not redisplay:
        matching = matching.exclude(status=OrderStatus.CANCELLED)
    orders = [
        order
        for order in matching
        if redisplay or order.specimen.subject_id == rows[order.specimen_id].subject_id
    ]
    if not orders:
        return None
    components = revision_components(orders[0].test_revision)
    component = next(
        (c for c in components if c.component_id == component_id and enterable(c)),
        None,
    )
    if component is None:
        return None
    results = {
        r.order_id: r
        for r in Result.objects.filter(
            order_id__in=[o.pk for o in orders], component_id=component_id
        )
    }
    cells = [Cell(o, rows[o.specimen_id], results.get(o.pk)) for o in orders]
    offered = []
    if component.kind == ResultKind.CHOICE:
        offered = list(offered_choice_values(component.choice_list_id))
    unit, units = drawn_units(components, component)
    if unit:
        component = replace(component, unit_symbol=unit.symbol)
    return Column(
        accession, component, cells, offered, ShownClaim(units, {v.pk: v.revision for v in offered})
    )


def read_claim(token):
    if not isinstance(token, str):
        raise ValidationError(STALE)
    try:
        return signing.loads(token, salt=SALT)
    except signing.BadSignature as exc:
        raise ValidationError(STALE) from exc


@transaction.atomic
def save_column(*, actor, accession_id, revision_id, component_id, token, values):
    """Save supplied blanks together through normal result entry, never change a saved line
    and never mark a test complete or reviewed here."""
    require_entrant(actor)
    if any(
        type(pk) is not int or not 0 < pk <= 2**63 - 1
        for pk in (accession_id, revision_id, component_id)
    ):
        raise ValidationError(STALE)
    expected = read_claim(token)
    with holding(actor) as current:
        if current is None:
            raise PermissionDenied
        require_entrant(current)
        accession = Accession.objects.select_for_update().filter(pk=accession_id).first()
        if not accession:
            raise ValidationError(STALE)
        share_lock(Animal, accession.subjects.values_list("animal_id", flat=True))
        page = column(current, accession, revision_id, component_id)
        if page is None or expected != page.fingerprint(current):
            raise ValidationError(STALE)
        editable = {cell.order.pk: cell.order for cell in page.cells if cell.editable}
        if not isinstance(values, dict) or not values:
            raise ValidationError(NOTHING_ENTERED)
        if any(type(pk) is not int or pk not in editable for pk in values):
            raise ValidationError(STALE)
        errors = {}
        for pk in sorted(values):
            try:
                save_results(
                    actor=current,
                    order_id=pk,
                    expected_revision=editable[pk].revision,
                    lines={component_id: Line(value=values[pk])},
                    shown=page.shown,
                )
            except ValidationError as exc:
                errors[f"result-{pk}-{component_id}"] = refusals(exc)
        if errors:
            raise ValidationError(errors)
        return len(values)
