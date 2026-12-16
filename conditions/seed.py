"""Two invented records on the sealed demo's own example acceptance. No policy at setup."""

from contextlib import contextmanager

from accounts.models import User
from catalog.models import ResultKind
from core import demo
from core.models import Lab
from results.reviews import database_time

from .models import Action, Condition, Match
from .services import catalog_line, document, publish


@contextmanager
def demonstration(ctx, order):
    tests = ctx.created.get("catalog_tests", {})
    if (
        order.test_code not in tests
        or tests[order.test_code].pk != order.test_id
        or not demo.is_sealed(Lab.objects.get(pk=1))
        or Condition.objects.exists()
    ):
        yield
        return
    actor = User.objects.get(username="demo_supervisor")
    # Use the examples just entered on this demonstration order only.
    values = list(
        order.results.filter(is_demo=True, kind=ResultKind.NUMERIC, not_done_reason="").order_by(
            "pk"
        )[:2]
    )
    if len(values) != 2:
        yield
        return
    for suffix, value in zip(("A", "B"), values, strict=True):
        line = catalog_line(actor, value.component_id)
        publish(
            actor=actor,
            code=f"DEMO-{suffix}",
            name=f"Demonstration record {suffix}",
            authority="Example records office",
            category="Demonstration",
            list_version="Example edition",
            source="Invented demonstration register",
            target_minutes=90,
            expected_revision=0,
            component_id=value.component_id,
            shown=line.claim,
            values=[value.value_text],
        )
    yield
    match = Match.objects.get(code="DEMO-B", review__order=order)
    document(
        actor=actor,
        match_id=match.pk,
        action=Action.RECORD,
        expected_entry=0,
        authority="Example records office",
        notified_by="Jules Example",
        person="Pat Example",
        channel="Demonstration call",
        notified_at=database_time(),
        case_class="Example class",
        follow_up="Demonstration only. No further correspondence recorded.",
    )
