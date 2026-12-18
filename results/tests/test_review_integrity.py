"""Independent database, upgrade and demonstration checks for the result-entry feature."""

import io
from decimal import Decimal

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import DatabaseError, IntegrityError, connection, transaction
from django.utils import timezone

from accessions.order_models import OrderedTest, OrderStatus
from accessions.tests.conftest import PASSWORD
from accessions.tests.order_fixtures import place
from accounts.setup import setup_lab
from catalog.lab_tests import add_component, create_test
from catalog.models import ResultKind
from catalog.tests.method_helpers import approve_for_orders
from core.management.commands.reset_demo import Command as ResetCommand
from core.management.commands.seed_demo import DEMO_LAB_NAME
from results.models import OrderComment, Result, ResultRevision, ValueFields
from results.tests.conftest import enter
from results.tests.test_seed import run_seed

pytestmark = pytest.mark.django_db(transaction=True)


def record_revision(result, *, actor, reason="", **replacements):
    fields = {f.attname: getattr(result, f.attname) for f in ValueFields._meta.fields}
    return ResultRevision.objects.create(
        result=result,
        kind=result.kind,
        number=result.revision,
        changed_at=result.changed_at,
        changed_by=actor,
        reason=reason,
        **(fields | replacements),
    )


def test_first_entry_still_matches_revision_one_when_a_batch_also_corrects_it(
    order, tech, pathologist, sup
):
    """An import writes one line twice before commit. Check the saved history against each write."""
    moment = timezone.now()
    try:
        with transaction.atomic():
            result = Result.objects.create(
                order=order,
                component=order.test.components.get(code="NOTE"),
                kind=ResultKind.TEXT,
                value_text="Clear",
                entered_by=tech,
                changed_by=tech,
                entered_at=moment,
                changed_at=moment,
            )
            record_revision(result, actor=pathologist, value_text="Cloudy")
            result.value_text = "Light amber"
            result.changed_by = sup
            result.revision = 2
            result.changed_at = timezone.now()
            result.save()
            record_revision(result, actor=sup, reason="Appearance corrected.")
    except IntegrityError:
        return

    first = result.revisions.get(number=1)
    from results.selectors import value_authors

    observed = (first.changed_by_id, first.value_text, value_authors(order))
    assert observed == (result.entered_by_id, "Clear", {tech.pk, sup.pk})


@pytest.mark.parametrize("kind", ["numeric", "choice"])
def test_a_new_value_copies_the_symbol_or_label_from_its_referenced_record(
    kind, order, tech, value
):
    if kind == "numeric":
        enter(tech, order, {"ALB": "3"})
        result = Result.objects.get(order=order)
        result.value_text, result.value_decimal = "4", Decimal("4")
        column, replacement, expected = "unit_symbol", "mg/dL", result.unit.symbol
    else:
        enter(tech, order, {"HW": value("NEG")})
        result = Result.objects.get(order=order)
        result.choice = value("POS")
        column, replacement, expected = "value_text", result.value_text, result.choice.label
    assert replacement != expected
    try:
        with transaction.atomic():
            setattr(result, column, replacement)
            result.revision += 1
            result.changed_at = timezone.now()
            result.save()
            record_revision(result, actor=tech, reason="Rechecked the entry.")
    except IntegrityError:
        return

    assert getattr(Result.objects.get(pk=result.pk), column) == expected


def test_insert_and_upsert_preserve_one_result_per_order_component(tech, order):
    enter(tech, order, {"NOTE": "Clear"})
    original = Result.objects.get(order=order)
    duplicate = Result.objects.get(pk=original.pk)
    duplicate.pk = None
    with pytest.raises(IntegrityError, match="result_one_per_component"), transaction.atomic():
        duplicate.save(force_insert=True)

    # Submit a new copy of the line. Even the update arm of an upsert must retain its kind.
    columns = ", ".join(f.column for f in Result._meta.fields if not f.primary_key)
    with pytest.raises(IntegrityError, match="keeps its order"), transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute(
                f"INSERT INTO results_result ({columns}) SELECT {columns} "
                "FROM results_result WHERE id = %s "
                "ON CONFLICT (order_id, component_id) DO UPDATE "
                "SET kind = 'choice', revision = results_result.revision + 1",
                [original.pk],
            )
    assert list(Result.objects.filter(order=order).values_list("pk", "kind")) == [
        (original.pk, ResultKind.TEXT)
    ]


def test_merge_preserves_past_revisions_and_the_order_of_a_comment(tech, order, chem):
    enter(tech, order, {"NOTE": "Clear"}, comment="Synthetic first reading.")
    first = ResultRevision.objects.get()
    second_order = place(tech, order.specimen, chem)[0]
    comment = OrderComment.objects.get(order=order)
    with connection.cursor() as cursor:
        for action in ["UPDATE SET value_text = 'Cloudy'", "DELETE"]:
            with (
                pytest.raises(IntegrityError, match="never changed or deleted"),
                transaction.atomic(),
            ):
                cursor.execute(
                    "MERGE INTO results_resultrevision r USING (VALUES (%s::bigint)) s(id) "
                    f"ON r.id = s.id WHEN MATCHED THEN {action}",
                    [first.pk],
                )
        with pytest.raises(IntegrityError, match="stays on its order"), transaction.atomic():
            cursor.execute(
                "MERGE INTO results_ordercomment c USING (VALUES (%s::bigint, %s::bigint)) "
                "s(id, other_order) ON c.id = s.id WHEN MATCHED THEN "
                "UPDATE SET order_id = s.other_order, revision = c.revision + 1",
                [comment.pk, second_order.pk],
            )
    first.refresh_from_db()
    comment.refresh_from_db()
    assert first.value_text == "Clear"
    assert comment.order_id == order.pk


@pytest.mark.parametrize("isolation", ["REPEATABLE READ", "SERIALIZABLE"])
def test_appending_history_refuses_snapshot_isolation(tech, order, isolation):
    enter(tech, order, {"NOTE": "Clear"})
    result = Result.objects.get(order=order)
    result.revision += 1
    with pytest.raises(DatabaseError, match="READ COMMITTED"), transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute(f"SET TRANSACTION ISOLATION LEVEL {isolation}")
        record_revision(result, actor=tech, reason="Another reading.")


def test_seed_leaves_a_preexisting_order_with_the_same_codes_unentered(
    tech, sup, specimen, serum, dog, clinpath, posneg, monkeypatch
):
    """The matching order belongs to a clinic and already exists before seed_demo starts."""
    setup_lab(lab_name=DEMO_LAB_NAME, username=sup.username)
    test = create_test(
        actor=sup,
        code="HW-AG",
        name="Synthetic clinic antigen assay",
        section=clinpath,
        species=[dog],
        specimen_types=[serum],
    )
    add_component(
        actor=sup,
        test_id=test.pk,
        code="HW-AG",
        name="Synthetic antigen result",
        kind=ResultKind.CHOICE,
        choice_list=posneg.pk,
        order=1,
    )
    approve_for_orders(sup, test)
    order = place(tech, specimen, test)[0]
    before = (order.status, order.revision, [])
    run_seed(monkeypatch)
    order.refresh_from_db()
    actual = list(order.results.values_list("value_text", "is_demo"))
    assert (order.status, order.revision, actual) == before


def test_setup_lab_creates_no_results_and_remains_ineligible_for_reset():
    setup_lab(
        lab_name="Synthetic North Laboratory",
        username="review_owner",
        email="owner@example.invalid",
        password=PASSWORD,
    )
    assert not OrderedTest.objects.exists() and not ResultRevision.objects.exists()
    with pytest.raises(CommandError):
        ResetCommand()._require_demo_laboratory()


def test_reset_demo_rebuilds_result_values_history_and_comment(monkeypatch):
    def result_state():
        return {
            "results": list(
                # Several examples report the same line (BVDV-NOTE on three specimens): the specimen
                # breaks the tie, so the comparison never depends on the order PostgreSQL returns
                # equal keys in.
                Result.objects.order_by(
                    "order__test__code", "component__code", "order__specimen__code"
                ).values_list(
                    "order__test__code",
                    "component__code",
                    "value_text",
                    "not_done_reason",
                    "is_demo",
                    "revision",
                )
            ),
            "history": list(
                ResultRevision.objects.order_by(
                    "result__order__test__code",
                    "result__component__code",
                    "result__order__specimen__code",
                    "number",
                ).values_list("number", "value_text", "reason", "changed_by__username")
            ),
            "comments": list(OrderComment.objects.values_list("order__test__code", "text")),
        }

    run_seed(monkeypatch)
    before = result_state()
    assert before["results"] and before["history"] and before["comments"]
    assert OrderedTest.objects.filter(status=OrderStatus.COMPLETE).exists()
    monkeypatch.setenv("ALLOW_DEMO_RESET", "true")
    call_command("reset_demo", interactive=False, verbosity=0, stdout=io.StringIO())
    assert result_state() == before
    ResetCommand()._require_demo_laboratory()


@pytest.mark.parametrize("isolation", ["REPEATABLE READ", "SERIALIZABLE"])
@pytest.mark.parametrize("action", ["save", "complete"])
def test_result_writers_refuse_a_stricter_transaction_without_side_effects(
    order, tech, value, isolation, action
):
    from django.core.exceptions import ValidationError

    from results.services import ISOLATION
    from results.tests.conftest import complete

    enter(
        tech,
        order,
        {"ALB": "3.0", "GLU": "2.2", "RATIO": "1", "HW": value("NEG"), "NOTE": "Complete panel."},
    )
    order.refresh_from_db()
    before = (
        order.revision,
        order.status,
        ResultRevision.objects.filter(result__order=order).count(),
    )
    with pytest.raises(ValidationError) as refusal, transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute(f"SET TRANSACTION ISOLATION LEVEL {isolation}")
        if action == "save":
            enter(tech, order, {"NOTE": "Changed."}, reason="Synthetic correction.")
        else:
            complete(tech, order)
    assert ISOLATION in refusal.value.messages
    order.refresh_from_db()
    assert (
        order.revision,
        order.status,
        ResultRevision.objects.filter(result__order=order).count(),
    ) == before
