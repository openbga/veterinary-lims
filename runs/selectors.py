"""What the run pages and the run sheet read. Every staff role reads runs."""

from dataclasses import dataclass

from django.db.models import Case, Count, Exists, F, OuterRef, Q, Value, When

from accessions.order_models import OrderedTest
from accessions.order_selectors import with_order_details
from accounts.roles import require_staff
from core.lists import ListQuery
from results.models import Result
from results.selectors import entry_progress

from .forms import AWAITING, UNDECIDED, MaterialFilter, RunFilter
from .models import SHAPES, ControlMaterial, ControlReading, Position, Run, well


def recorded():
    """A run (OuterRef pk) holding a result on one of its current orders or a control value."""
    return Exists(
        Result.objects.filter(
            order__run_positions__run_id=OuterRef("pk"),
            order__run_positions__removed_at__isnull=True,
        )
    ) | Exists(
        ControlReading.objects.filter(
            position__run_id=OuterRef("pk"), position__removed_at__isnull=True
        )
    )


def runs(user):
    """Every run, each with its test, counts, whether anything is recorded on it and whether
    `user` is its operator."""
    require_staff(user)
    return Run.objects.select_related("test", "operator", "decided_by").annotate(
        has_records=recorded(),
        read_by_operator=Case(When(operator_id=user.pk, then=Value(True)), default=Value(False)),
        test_code=F("test__code"),
        test_name=F("test__name"),
        order_count=Count(
            "positions",
            filter=Q(positions__removed_at__isnull=True, positions__order__isnull=False),
        ),
        control_count=Count(
            "positions",
            filter=Q(positions__removed_at__isnull=True, positions__order__isnull=True),
        ),
    )


def awaiting(queryset):
    """Runs not decided yet that hold something recorded, whose operator is not the reader: the
    runs the reader may accept or reject now."""
    return queryset.filter(decision="", has_records=True, read_by_operator=False)


def _refine(queryset, cleaned):
    decision = cleaned.get("decision")
    if decision == AWAITING:
        return awaiting(queryset)
    if decision == UNDECIDED:
        return queryset.filter(decision="")
    if decision:
        return queryset.filter(decision=decision)
    return queryset


RUNS = ListQuery(
    rows=runs,
    form_class=RunFilter,
    search_fields=("number", "instrument", "test__code", "test__name", "operator__username"),
    filter_fields={"test": "test"},
    refine=_refine,
)


def materials(user):
    require_staff(user)
    return (
        ControlMaterial.objects.select_related("test")
        .prefetch_related("ranges__component__unit")
        .annotate(test_code=F("test__code"), test_name=F("test__name"))
    )


MATERIALS = ListQuery(
    rows=materials,
    form_class=MaterialFilter,
    search_fields=("name", "test__code", "test__name"),
    filter_fields={"test": "test"},
)


@dataclass(frozen=True)
class Place:
    """One current position of a run: its number, its well and the order or control in it."""

    row: Position
    order: OrderedTest | None

    @property
    def number(self):
        return self.row.number

    @property
    def well(self):
        return well(self.row.run.layout, self.row.number)

    @property
    def place(self):
        return self.well or str(self.row.number)

    @property
    def control(self):
        return self.row.control


def places(run):
    """The run's current positions in order, each order with its details and entry progress."""
    rows = list(
        Position.objects.filter(run=run, removed_at__isnull=True)
        .select_related("added_by")
        .order_by("number")
    )
    for row in rows:
        row.run = run
    ids = [row.order_id for row in rows if row.order_id]
    orders = {
        order.pk: order
        for order in entry_progress(
            with_order_details(OrderedTest.objects.filter(pk__in=ids)).select_related(
                "specimen__subject__pool"
            )
        )
    }
    return [Place(row, orders.get(row.order_id)) for row in rows]


def removed(run):
    return list(
        Position.objects.filter(run=run, removed_at__isnull=False)
        .select_related("removed_by", "order__accession", "order__specimen")
        .order_by("removed_at", "pk")
    )


def plate(run, current):
    """The plate as rows of cells (letter, then each column's Place or None); [] without one."""
    if run.layout not in SHAPES:
        return []
    rows, columns = SHAPES[run.layout]
    by_number = {place.number: place for place in current}
    return [
        (
            letter,
            [by_number.get(column * rows + index + 1) for column in range(columns)],
        )
        for index, letter in enumerate("ABCDEFGHIJKLMNOP"[:rows])
    ]


def runs_of(order_ids):
    """The current run of each order given: {order id: Run}."""
    return {
        row.order_id: row.run
        for row in Position.objects.filter(
            order_id__in=order_ids, removed_at__isnull=True
        ).select_related("run")
    }
