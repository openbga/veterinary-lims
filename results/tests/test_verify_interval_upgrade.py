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
# Ruled (VI-01, VI-04): the interval is folded into the app's unmerged migrations; 0001 holds the
# foreign key and its CHECK, 0002 the final rules, and there is no 0003 to upgrade to.
STATES = (("results", "0001_results"), OLD)


class _Rollback(Exception):
    """Leaves a migration-state exercise as it found the database."""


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
@pytest.mark.usefixtures("order_before_billing")
def test_0003_preserves_the_numeric_decision_and_revision(tech, order, dog, sup, grams, had_match):
    """Ruled (VI-01): the interval foreign key is in the first migration, so no state of the app
    holds a judged number without its interval id and nothing upgrades from one. At every
    migration state a judged number without its interval id is refused; a no-match number names
    none. At the latest state the numeric decision and revision are kept as before.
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
    assert NEW not in MigrationExecutor(connection).loader.graph.nodes
    for state_key in STATES:
        # Each state is visited and rolled back whole (PostgreSQL's DDL is transactional).
        with pytest.raises(_Rollback), transaction.atomic():
            migrate([state_key])
            state = MigrationExecutor(connection).loader.project_state([state_key]).apps
            create = state.get_model("results", "Result").objects.create
            line = dict(
                order_id=order.pk,
                component_id=component.pk,
                entered_by_id=tech.pk,
                entered_at=changed_at,
                **fields,
            )
            if found:
                with pytest.raises(IntegrityError, match="interval_with_its_copy"):
                    with transaction.atomic():
                        create(**line)
            else:
                old_result = create(**line)
                state.get_model("results", "ResultRevision").objects.create(
                    result_id=old_result.pk, number=1, **fields
                )
                with connection.cursor() as cursor:
                    cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
                    cursor.execute("SET CONSTRAINTS ALL DEFERRED")
            raise _Rollback

    enter(tech, order, {"ALB": "4.0"})
    result = Result.objects.get(order=order, component=component)
    for row in (result, result.revisions.get(number=1)):
        assert row.interval_id == (found.pk if found else None)
        assert row.judgement == fields["judgement"] and row.flag == fields["flag"]

    # A study added after the first reading may influence the correction, never the old copy.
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


@pytest.mark.usefixtures("order_before_billing")
def test_0003_preserves_an_interval_kept_only_in_superseded_history(tech, order, dog, sup, grams):
    """Ruled (VI-01): no migration state holds a judged revision without its interval id, so a
    copy kept only in superseded history is never without it: at every state such a revision is
    refused, and through the service revision 1 keeps the interval after a not-done correction."""
    component = order.test.components.get(code="ALB")
    found = study(sup, component, dog, grams)
    at = timezone.now()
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
    not_done = dict(
        kind="numeric",
        not_done_reason="Synthetic specimen unsuitable.",
        judgement="not_judged",
        changed_at=at,
        changed_by_id=tech.pk,
    )
    for state_key in STATES:
        with pytest.raises(_Rollback), transaction.atomic():
            migrate([state_key])
            state = MigrationExecutor(connection).loader.project_state([state_key]).apps
            held = state.get_model("results", "Result").objects.create(
                order_id=order.pk,
                component_id=component.pk,
                entered_at=at,
                entered_by_id=tech.pk,
                **not_done,
            )
            # At 0001 the CHECK refuses it; at 0002 the rule that a revision records its result
            # refuses it first. Either way no judged revision exists without its interval id.
            with pytest.raises(IntegrityError, match="interval_with_its_copy|records its result"):
                with transaction.atomic():
                    state.get_model("results", "ResultRevision").objects.create(
                        result_id=held.pk, number=1, **first
                    )
            raise _Rollback

    enter(tech, order, {"ALB": "4.0"})
    result = Result.objects.get(order=order, component=component)
    reason = "Corrected the synthetic entry."
    enter(tech, order, {"ALB": ("not done", "Synthetic specimen unsuitable.")}, reason=reason)
    result.refresh_from_db()
    assert result.revision == 2
    original, latest = result.revisions.order_by("number")
    assert original.interval_id == found.pk
    assert {key: getattr(original, key) for key in first if key not in ("changed_at",)} == {
        key: value for key, value in first.items() if key != "changed_at"
    }
    assert latest.reason == reason
    for row in (result, latest):
        assert row.interval_id is None and row.judgement == "not_judged"


@pytest.mark.usefixtures("order_before_billing")
def test_upgrade_from_the_first_review_installs_the_current_integrity_rules(tech, order):
    """Ruled (VI-04): the first review's 0002 never left this night's test databases, and the
    folded migrations are the only path: going down to 0001 removes every rule, and coming back
    installs bodies identical to a fresh database's, which already refuse a judged number without
    its interval id."""

    def active_rule_bodies():
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT tgname, pg_get_functiondef(tgfoid) FROM pg_trigger "
                "WHERE NOT tgisinternal AND tgrelid IN "
                "('results_result'::regclass, 'results_resultrevision'::regclass)"
            )
            return dict(cursor.fetchall())

    # Ruled (26): the rules of 0002 as a fresh database has them; the independent review item's
    # later migrations add their own and are taken down first (the root conftest restores them).
    migrate([OLD])
    clean_install = active_rule_bodies()
    assert clean_install
    assert NEW not in MigrationExecutor(connection).loader.graph.nodes
    with transaction.atomic():
        migrate([("results", "0001_results")])
        assert active_rule_bodies() == {}
        migrate([OLD])
        after_upgrade = active_rule_bodies()
    different = sorted(
        name
        for name in clean_install.keys() | after_upgrade.keys()
        if clean_install.get(name) != after_upgrade.get(name)
    )
    assert not different, f"Installed result triggers differing from a fresh database: {different}"
