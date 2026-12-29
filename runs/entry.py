"""Enter one line of the run's test down its positions, through normal result entry.

A column is one component of one frozen test revision, for the run's orders of that revision. A
cell takes a first value on an open order whose line is empty, or the value entered again of a line
saved on a run the order left without its acceptance, by a rejection or a removal (runs.evidence),
with a reason naming both runs; other saved
values stay readable and are changed, completed and reviewed on each order, as anywhere else. A
decided run takes no more values here. The page's fingerprint binds the
run's revision, each order, its specimen, accession and animal, the unit and the choices shown, so
a save after any of them changed is refused with nothing saved (results.bulk_views.ColumnForm).

The save holds the run FOR SHARE (adding or removing positions waits), then the accessions of its
orders FOR UPDATE in ascending id, then their animals FOR SHARE, and saves each value through
results.services.save_results, which locks the same accession, the specimen and the order.
"""

import hashlib
import json
from dataclasses import dataclass, replace

from django.core import signing
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction

from accessions.models import Accession
from accessions.order_models import OPEN_STATUSES, OrderStatus
from accounts.acting import holding
from animals.models import Animal
from catalog.models import ResultKind, Unit
from catalog.revisions import revision_components
from catalog.selectors import offered_choice_values
from jobs.locks import share_lock
from results.bulk import KINDS, NOTHING_ENTERED, STALE
from results.models import Result
from results.permissions import require_entrant
from results.services import Line, ShownClaim, closure, refusals, save_results

from .evidence import left_with, reentry
from .models import Run
from .selectors import places
from .services import DECIDED

SALT = "runs.column"
# The reason kept with a value entered again: true of a rejected run and of one the order was
# only removed from, so it says the run was not accepted and names it.
AGAIN = (
    "Entered again on run {run}: it was saved on run {left}, which was not accepted when the "
    "order came off it."
)


def enterable(component):
    """A line typed by hand: a number, a choice or text, not one a formula works out."""
    return component.kind in KINDS and not component.calculation


def _open(order):
    return order.status in OPEN_STATUSES and closure(order) is None


@dataclass(frozen=True)
class Cell:
    place: object  # selectors.Place
    result: Result | None
    open: bool  # the order takes results now (_open), read once when the column is built
    again: bool = False  # the saved value is entered again after a run left without acceptance

    @property
    def order(self):
        return self.place.order

    @property
    def reference(self):
        return self.place.place

    @property
    def withdrawn(self):
        if self.order.accession.is_cancelled or self.order.status == OrderStatus.CANCELLED:
            return "Cancelled"
        return ""

    @property
    def editable(self):
        return not self.withdrawn and (self.result is None or self.again) and self.open


@dataclass(frozen=True)
class Column:
    run: Run
    revision: object
    component: object
    cells: list[Cell]
    offered: list
    shown: ShownClaim

    def fingerprint(self, actor):
        state = [
            actor.pk,
            self.run.pk,
            self.run.revision,
            self.revision.pk,
            self.component.component_id,
            self.component.unit_symbol,
            [[item.pk, item.label] for item in self.offered],
            self.shown,
            [
                [
                    cell.place.number,
                    cell.order.pk,
                    cell.order.revision,
                    cell.order.accession.revision,
                    cell.order.specimen_id,
                    cell.order.specimen.revision,
                    cell.order.specimen.subject_id,
                    cell.order.specimen.subject.animal_id,
                    getattr(cell.order.specimen.subject.animal, "revision", None),
                    cell.editable,
                    cell.again,
                ]
                for cell in self.cells
                if not cell.withdrawn
            ],
        ]
        return hashlib.sha256(json.dumps(state, sort_keys=True).encode()).hexdigest()


def available_columns(current):
    """The lines that still have an empty cell on an open order of the run: (revision,
    component, empty cells), in the revision's print order."""
    orders = [place.order for place in current if place.order and _open(place.order)]
    saved = set(
        Result.objects.filter(order_id__in=[o.pk for o in orders]).values_list(
            "order_id", "component_id"
        )
    )
    again = reentry([o.pk for o in orders])
    found = {}
    for order in orders:
        for component in revision_components(order.test_revision):
            key = (order.pk, component.component_id)
            if enterable(component) and (
                key not in saved or component.component_id in again.get(order.pk, ())
            ):
                key = (order.test_revision_id, component.component_id)
                revision, line, count = found.get(key, (order.test_revision, component, 0))
                found[key] = (revision, line, count + 1)
    return list(found.values())


def column(actor, run, revision_id, component_id, *, redisplay=False):
    """The column of `run` for this revision and component, or None. A stale POST may need a
    read-only row for an order cancelled since."""
    require_entrant(actor)
    if run.decision:
        return None
    cells_of = [
        place
        for place in places(run)
        if place.order is not None
        and place.order.test_revision_id == revision_id
        and (redisplay or place.order.status != OrderStatus.CANCELLED)
    ]
    if not cells_of:
        return None
    revision = cells_of[0].order.test_revision
    component = next(
        (
            c
            for c in revision_components(revision)
            if c.component_id == component_id and enterable(c)
        ),
        None,
    )
    if component is None:
        return None
    results = {
        r.order_id: r
        for r in Result.objects.filter(
            order_id__in=[p.order.pk for p in cells_of], component_id=component_id
        )
    }
    again = reentry([place.order.pk for place in cells_of])
    cells = [
        Cell(
            place,
            results.get(place.order.pk),
            _open(place.order),
            component_id in again.get(place.order.pk, ()),
        )
        for place in cells_of
    ]
    offered = []
    units = {}
    if component.kind == ResultKind.CHOICE:
        offered = list(offered_choice_values(component.choice_list_id))
    if component.unit_id:
        unit = Unit.objects.get(pk=component.unit_id)
        units[unit.pk] = unit.revision
        component = replace(component, unit_symbol=unit.symbol)
    return Column(
        run,
        revision,
        component,
        cells,
        offered,
        ShownClaim(units, {v.pk: v.revision for v in offered}),
    )


def read_claim(token):
    if not isinstance(token, str):
        raise ValidationError(STALE)
    try:
        return signing.loads(token, salt=SALT)
    except signing.BadSignature as exc:
        raise ValidationError(STALE) from exc


def _id(value):
    return type(value) is int and 0 < value <= 2**63 - 1


@transaction.atomic
def save_column(*, actor, run_id, revision_id, component_id, token, values):
    """Save the values given for empty cells together, or none. Never changes a saved line,
    completes or reviews an order."""
    require_entrant(actor)
    if not all(_id(pk) for pk in (run_id, revision_id, component_id)):
        raise ValidationError(STALE)
    expected = read_claim(token)
    with holding(actor) as current:
        if current is None:
            raise PermissionDenied
        require_entrant(current)
        share_lock(Run, [run_id])
        run = Run.objects.filter(pk=run_id).first()
        if run is None:
            raise ValidationError(STALE)
        if run.decision:
            raise ValidationError(DECIDED)
        page = column(current, run, revision_id, component_id)
        if page is None:
            raise ValidationError(STALE)
        accessions = sorted({cell.order.accession_id for cell in page.cells})
        list(Accession.objects.select_for_update().filter(pk__in=accessions).order_by("pk"))
        share_lock(
            Animal,
            sorted(
                {
                    cell.order.specimen.subject.animal_id
                    for cell in page.cells
                    if cell.order.specimen.subject.animal_id
                }
            ),
        )
        page = column(current, run, revision_id, component_id)
        if page is None or expected != page.fingerprint(current):
            raise ValidationError(STALE)
        editable = {cell.order.pk: cell.order for cell in page.cells if cell.editable}
        again = {cell.order.pk: cell.result for cell in page.cells if cell.editable and cell.again}
        if not isinstance(values, dict) or not values:
            raise ValidationError(NOTHING_ENTERED)
        if any(type(pk) is not int or pk not in editable for pk in values):
            raise ValidationError(STALE)
        # The run each value entered again was saved on, for the reason its history keeps.
        left = left_with([again[pk] for pk in values if pk in again])
        errors = {}
        for pk in sorted(values, key=lambda pk: (editable[pk].accession_id, pk)):
            try:
                save_results(
                    actor=current,
                    order_id=pk,
                    expected_revision=editable[pk].revision,
                    lines={component_id: Line(value=values[pk])},
                    shown=page.shown,
                    reason=(
                        AGAIN.format(run=run.number, left=", ".join(left[again[pk].pk]))
                        if pk in again
                        else ""
                    ),
                )
            except ValidationError as exc:
                errors[f"result-{pk}-{component_id}"] = refusals(exc)
        if errors:
            raise ValidationError(errors)
        return len(values)
