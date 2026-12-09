"""Compatibility and referential integrity of the interval added in results.0003."""

from datetime import date
from decimal import Decimal

import pytest
from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.db.models import F, ProtectedError
from django.utils import timezone

from accessions.tests.test_order_upgrade import migrate
from catalog.intervals import UnitShown, create_interval
from catalog.lab_tests import update_component
from results.models import Result
from results.tests.conftest import enter

pytestmark = pytest.mark.django_db(transaction=True)
OLD = ("results", "0002_result_database_rules")
NEW = ("results", "0003_result_interval")


def study(sup, component, dog, unit):
    return create_interval(
        actor=sup,
        component=component.pk,
        species=dog.pk,
        low="5.0",
        high="20.0",
        source="Synthetic comparison study",
        valid_from=date(2000, 1, 1),
        unit_shown=UnitShown(unit.pk, unit.revision),
        is_demo=True,
    )


@pytest.mark.parametrize("had_match", [False, True], ids=["no-match", "judged"])
def test_0003_preserves_the_numeric_decision_and_revision(tech, order, dog, sup, grams, had_match):
    """The 0002 schema stored limits, revision, flag and unit wording, without an interval FK.

    On the rebased 0002 tree the selector is present. A reported number can have either state.
    Use historical models to keep this test independent of the current writer's column list.
    """
    component = order.test.components.get(code="ALB")
    found = study(sup, component, dog, grams) if had_match else None
    changed_at = timezone.now()
    fields = dict(
        kind="numeric",
        value_text="4.0",
        value_decimal=Decimal("4.0"),
        collected_on=order.specimen.collection_date,
        unit_id=grams.pk,
        unit_symbol=grams.symbol,
        judgement="judged" if found else "no_interval",
        interval_revision=found.revision if found else None,
        interval_low=found.low if found else None,
        interval_high=found.high if found else None,
        interval_unit_symbol=grams.symbol if found else "",
        interval_is_demo=bool(found),
        flag="low" if found else "",
        changed_by_id=tech.pk,
        changed_at=changed_at,
    )
    # PostgreSQL rolls the whole schema exercise back if the upgrade or assertion fails.
    with transaction.atomic():
        migrate([OLD])
        state = MigrationExecutor(connection).loader.project_state([OLD]).apps
        old_result = state.get_model("results", "Result").objects.create(
            order_id=order.pk,
            component_id=component.pk,
            entered_by_id=tech.pk,
            entered_at=changed_at,
            **fields,
        )
        state.get_model("results", "ResultRevision").objects.create(
            result_id=old_result.pk, number=1, **fields
        )
        with connection.cursor() as cursor:
            cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
            cursor.execute("SET CONSTRAINTS ALL DEFERRED")
        migrate([NEW])
        result = Result.objects.get(pk=old_result.pk)
        for row in (result, result.revisions.get(number=1)):
            assert row.interval_id == (found.pk if found else None)
            assert {key: getattr(row, key) for key in fields} == fields

        # A study added after the old reading may influence the correction, never the old copy.
        if not had_match:
            found = study(sup, component, dog, grams)
        enter(tech, order, {"ALB": "21.0"}, reason="Repeated the synthetic measurement.")
        result.refresh_from_db()
        assert (result.interval_id, result.flag, result.revision) == (found.pk, "high", 2)
        first = result.revisions.get(number=1)
        assert (first.judgement, first.interval_id, first.flag) == (
            fields["judgement"],
            found.pk if had_match else None,
            fields["flag"],
        )


def test_both_foreign_keys_protect_even_a_superseded_interval(tech, order, dog, sup, grams):
    """Once a number is changed to not done, only the historical revision refers to its study."""
    component = order.test.components.get(code="ALB")
    found = study(sup, component, dog, grams)
    enter(tech, order, {"ALB": "4.0"})
    result = Result.objects.get(order=order, component=component)
    first = result.revisions.get(number=1)
    with pytest.raises(ProtectedError) as current:
        found.delete()
    assert set(current.value.protected_objects) == {result, first}

    enter(
        tech,
        order,
        {"ALB": ("not done", "Specimen unsuitable.")},
        reason="Corrected the synthetic entry.",
    )
    result.refresh_from_db()
    assert result.interval_id is None
    with pytest.raises(ProtectedError) as historical:
        found.delete()
    assert set(historical.value.protected_objects) == {first}


def test_interval_upper_limit_keeps_its_written_scale(tech, order, dog, sup, grams):
    component = order.test.components.get(code="ALB")
    study(sup, component, dog, grams)
    enter(tech, order, {"ALB": "21.0"})
    result = Result.objects.get(order=order, component=component)
    with (
        pytest.raises(IntegrityError, match="as the interval is when written"),
        transaction.atomic(),
    ):
        Result.objects.filter(pk=result.pk).update(
            interval_high=Decimal("20.00"), revision=F("revision") + 1
        )


def test_judged_requires_matching_unit_ids_even_when_interval_copy_is_exact(
    tech, order, dog, sup, mmol
):
    component = order.test.components.get(code="ALB")
    update_component(
        actor=sup,
        component_id=component.pk,
        expected_revision=component.revision,
        unit=mmol,
        reason="Synthetic unit change.",
    )
    study(sup, component, dog, mmol)
    enter(tech, order, {"ALB": "4.0"})
    result = Result.objects.get(order=order, component=component)
    assert result.judgement == "other_unit"
    with pytest.raises(IntegrityError, match="own unit"), transaction.atomic():
        Result.objects.filter(pk=result.pk).update(judgement="judged", revision=F("revision") + 1)


def test_0003_preserves_an_interval_kept_only_in_superseded_history(tech, order, dog, sup, grams):
    component = order.test.components.get(code="ALB")
    found = study(sup, component, dog, grams)
    at = timezone.now()
    line = dict(
        order_id=order.pk,
        component_id=component.pk,
        entered_at=at,
        entered_by_id=tech.pk,
    )
    first = dict(
        kind="numeric",
        value_text="4.0",
        value_decimal=Decimal("4.0"),
        unit_id=grams.pk,
        unit_symbol=grams.symbol,
        collected_on=order.specimen.collection_date,
        judgement="judged",
        interval_revision=found.revision,
        interval_low=found.low,
        interval_high=found.high,
        interval_unit_symbol=grams.symbol,
        interval_is_demo=True,
        flag="low",
        changed_at=at,
        changed_by_id=tech.pk,
    )
    correction = dict(
        kind="numeric",
        value_text="",
        not_done_reason="Synthetic specimen unsuitable.",
        judgement="not_judged",
        changed_at=timezone.now(),
        changed_by_id=sup.pk,
    )
    reason = "Corrected the synthetic entry."
    with transaction.atomic():
        migrate([OLD])
        state = MigrationExecutor(connection).loader.project_state([OLD]).apps
        old_result = state.get_model("results", "Result")
        revisions = state.get_model("results", "ResultRevision").objects
        pk = old_result.objects.create(**line, **first).pk
        revisions.create(result_id=pk, number=1, **first)
        old_result(pk=pk, revision=2, **line, **correction).save(force_update=True)
        revisions.create(result_id=pk, number=2, reason=reason, **correction)
        with connection.cursor() as cursor:
            cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
            cursor.execute("SET CONSTRAINTS ALL DEFERRED")

        migrate([NEW])
        result = Result.objects.get(pk=pk)
        assert result.revision == 2
        original, latest = result.revisions.order_by("number")
        assert original.interval_id == found.pk
        assert {key: getattr(original, key) for key in first} == first
        assert latest.reason == reason
        for row in (result, latest):
            assert row.interval_id is None
            assert {key: getattr(row, key) for key in correction} == correction


def test_upgrade_from_the_first_review_installs_the_current_integrity_rules(tech, order):
    """Compare the installed result trigger bodies after two genuine migration paths.

    The first-review commit recorded 0002 under the same name. Run that exact migration
    with its own dependencies and then use HEAD's ordinary migration graph to upgrade.
    """
    from pathlib import Path
    from subprocess import check_output
    from types import ModuleType

    def active_rule_bodies():
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT tgname, pg_get_functiondef(tgfoid) FROM pg_trigger "
                "WHERE NOT tgisinternal AND tgrelid IN "
                "('results_result'::regclass, 'results_resultrevision'::regclass)"
            )
            return dict(cursor.fetchall())

    clean_install = active_rule_bodies()
    root = Path(__file__).resolve().parents[2]
    original = "41c3396:results/migrations/0002_result_database_rules.py"
    # Pinned source from this repository's reviewed Git object, without changing checkouts.
    module = ModuleType("original_result_rules")
    exec(
        compile(check_output(["git", "show", original], cwd=root), original, "exec"),
        module.__dict__,
    )
    with transaction.atomic():
        migrate([("results", "0001_results")])
        old_executor = MigrationExecutor(connection)
        old_executor.loader.graph.nodes[OLD] = module.Migration(OLD[1], OLD[0])
        old_executor.migrate([OLD])
        state = old_executor.loader.project_state([OLD]).apps
        moment = timezone.now()
        fields = dict(
            kind="text",
            value_text="Synthetic first review",
            changed_at=moment,
            changed_by_id=tech.pk,
        )
        old_result = state.get_model("results", "Result").objects.create(
            order_id=order.pk,
            component_id=order.test.components.get(code="NOTE").pk,
            entered_by_id=tech.pk,
            entered_at=moment,
            **fields,
        )
        state.get_model("results", "ResultRevision").objects.create(
            result_id=old_result.pk, number=1, **fields
        )
        with connection.cursor() as cursor:
            cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
        migrate([NEW])
        assert (
            Result.objects.get(pk=old_result.pk).revisions.get().value_text == fields["value_text"]
        )
        after_upgrade = active_rule_bodies()
        different = sorted(
            name
            for name in clean_install.keys() | after_upgrade.keys()
            if clean_install.get(name) != after_upgrade.get(name)
        )
        assert not different, (
            f"Installed result triggers differing from a fresh database: {different}"
        )
