"""The test catalog's services, revisions and selectors: who keeps tests, components and choice
lists, what each change records, how a change keeps the earlier revision, and the questions an
order will ask (which tests apply, and what a revision's components are)."""

import pytest
from django.contrib.auth.models import Group
from django.core.exceptions import PermissionDenied, ValidationError

from catalog.choice_lists import (
    add_choice_value,
    create_choice_list,
    update_choice_list,
    update_choice_value,
)
from catalog.lab_tests import add_component, create_test, update_component, update_test
from catalog.models import (
    Component,
    ResultKind,
    Section,
    SpecimenType,
    Test,
    TestRevision,
    Unit,
)
from catalog.revisions import SCHEMA
from catalog.selectors import (
    offered_choice_values,
    orderable_tests,
    revision_components,
    test_applies,
)
from catalog.units import unit_for_symbol
from core.models import AuditEvent

from .conftest import KEEPERS, NOT_KEEPERS

pytestmark = pytest.mark.django_db


def fresh(obj):
    return type(obj).objects.get(pk=obj.pk)


def numeric(keeper, test, code="GLU", name="Glucose", **extra):
    return add_component(
        actor=keeper,
        test_id=test.pk,
        code=code,
        name=name,
        kind=ResultKind.NUMERIC,
        decimals=extra.pop("decimals", 0),
        **extra,
    )


@pytest.mark.parametrize("role", KEEPERS)
def test_keepers_add_a_test_with_its_components_and_each_change_is_a_revision(
    make_user, role, serology, serum, dog, mmol, pos_neg
):
    actor = make_user(f"keeper-{role}", role)
    test = create_test(
        actor=actor,
        code=" ab-1 ",
        name="  Example antibody  ",
        section=serology,
        species=[dog],
        specimen_types=[serum],
        turnaround=" 2 business days ",
        reason="New test",
    )
    assert (test.code, test.name, test.turnaround) == (
        "AB-1",
        "Example antibody",
        "2 business days",
    )
    first = test.current_revision
    assert first.number == 1 and first.content["components"] == []
    assert first.content["schema"] == SCHEMA and first.reason == "New test"

    value = numeric(actor, test, unit=mmol, decimals=2)
    choice = add_component(
        actor=actor,
        test_id=test.pk,
        code="RESULT",
        name="Interpretation",
        kind=ResultKind.CHOICE,
        choice_list=pos_neg,
    )
    test = fresh(test)
    assert test.current_revision.number == 3
    assert [c.order for c in (value, choice)] == [1, 2]
    lines = revision_components(test.current_revision)
    assert [(line.component_id, line.code, line.kind) for line in lines] == [
        (value.pk, "GLU", "numeric"),
        (choice.pk, "RESULT", "choice"),
    ]
    assert (lines[0].unit_symbol, lines[0].decimals) == ("mmol/L", 2)
    assert (lines[1].choice_list_id, lines[1].choice_list_code) == (pos_neg.pk, "POS-NEG")
    # Every revision is kept: the first still reports no components.
    assert [r.number for r in test.revisions.order_by("number")] == [1, 2, 3]
    assert fresh(first).content["components"] == []


def test_a_change_to_a_component_keeps_the_earlier_revision_as_it_was(keeper, antibody_test):
    earlier = antibody_test.current_revision
    component = antibody_test.components.get(code="TITRE-IDX")
    update_component(
        actor=keeper,
        component_id=component.pk,
        expected_revision=component.revision,
        reason="Renamed",
        name="Antibody ratio",
        decimals=3,
    )
    test = fresh(antibody_test)
    assert test.current_revision.number == earlier.number + 1
    was = {line.code: line for line in revision_components(fresh(earlier))}
    now = {line.code: line for line in revision_components(test.current_revision)}
    assert (was["TITRE-IDX"].name, was["TITRE-IDX"].decimals) == ("Antibody index", 2)
    assert (now["TITRE-IDX"].name, now["TITRE-IDX"].decimals) == ("Antibody ratio", 3)
    # The same component in both: an interval or a result points at it across revisions.
    assert was["TITRE-IDX"].component_id == now["TITRE-IDX"].component_id == component.pk


def test_a_retired_component_leaves_the_next_revision_and_returns_when_reactivated(
    keeper, antibody_test
):
    note = antibody_test.components.get(code="NOTE")
    note = update_component(
        actor=keeper,
        component_id=note.pk,
        expected_revision=note.revision,
        reason="Not reported",
        is_active=False,
    )
    retired = fresh(antibody_test).current_revision
    assert "NOTE" not in {line.code for line in revision_components(retired)}
    update_component(
        actor=keeper,
        component_id=note.pk,
        expected_revision=note.revision,
        reason="Reported again",
        is_active=True,
    )
    assert "NOTE" in {
        line.code for line in revision_components(fresh(antibody_test).current_revision)
    }


def test_retiring_a_test_makes_no_revision_but_its_details_do(keeper, antibody_test, cat):
    number = antibody_test.current_revision.number
    test = update_test(
        actor=keeper,
        test_id=antibody_test.pk,
        expected_revision=antibody_test.revision,
        reason="Withdrawn",
        is_active=False,
    )
    assert fresh(test).current_revision.number == number
    test = update_test(
        actor=keeper,
        test_id=test.pk,
        expected_revision=test.revision,
        reason="Offered for cats too",
        species=[*test.species.all(), cat],
    )
    current = fresh(test).current_revision
    assert current.number == number + 1
    assert [s["code"] for s in current.content["test"]["species"]] == ["CAT", "DOG"]


def test_audit_events_record_the_change_and_the_revision_it_made(keeper, antibody_test, dog, cat):
    update_test(
        actor=keeper,
        test_id=antibody_test.pk,
        expected_revision=antibody_test.revision,
        reason="Cats too",
        species=[*antibody_test.species.all(), cat],
        submitter_note="Send serum.",
    )
    event = AuditEvent.objects.filter(action="test.updated").get()
    assert event.reason == "Cats too" and event.actor == keeper
    assert event.before["species"] == [dog.pk]
    assert sorted(event.after["species"]) == sorted([dog.pk, cat.pk])
    assert event.after["test_revision"] == fresh(antibody_test).current_revision.number
    assert event.after["submitter_note"] == "Send serum."
    added = sorted(
        AuditEvent.objects.filter(action="component.created"),
        key=lambda event: event.after["test_revision"],
    )
    assert [e.after["test_revision"] for e in added] == [2, 3, 4]
    assert set(added[0].after) >= {"code", "name", "kind", "unit", "decimals", "choice_list"}


@pytest.mark.parametrize("role", NOT_KEEPERS)
def test_every_change_is_refused_to_roles_that_do_not_keep_the_catalog(
    make_user, role, antibody_test, serology, serum, pos_neg
):
    actor = make_user(f"reader-{role}", role)
    component = antibody_test.components.first()
    value = pos_neg.values.first()
    attempts = (
        lambda: create_test(
            actor=actor, code="X", name="X", section=serology, specimen_types=[serum]
        ),
        lambda: update_test(
            actor=actor, test_id=antibody_test.pk, expected_revision=1, reason="x", name="Y"
        ),
        lambda: numeric(actor, antibody_test, code="X"),
        lambda: update_component(
            actor=actor, component_id=component.pk, expected_revision=1, reason="x", name="Y"
        ),
        lambda: create_choice_list(actor=actor, code="X", name="X"),
        lambda: update_choice_list(
            actor=actor, choice_list_id=pos_neg.pk, expected_revision=1, reason="x", name="Y"
        ),
        lambda: add_choice_value(actor=actor, choice_list_id=pos_neg.pk, code="X", label="X"),
        lambda: update_choice_value(
            actor=actor, choice_value_id=value.pk, expected_revision=1, reason="x", label="Y"
        ),
    )
    for attempt in attempts:
        with pytest.raises(PermissionDenied):
            attempt()
    assert Test.objects.count() == 1 and Component.objects.count() == 3


def test_portal_accounts_and_accounts_without_a_role_are_refused(
    make_user, clinic, serology, serum
):
    for actor in (make_user("portal", client=clinic), make_user("root", is_superuser=True)):
        with pytest.raises(PermissionDenied):
            create_test(actor=actor, code="X", name="X", section=serology, specimen_types=[serum])


def test_a_role_removed_before_the_change_is_held_refuses_it(make_user, serology, serum):
    actor = make_user("leaving", "supervisor")
    Group.objects.get(name="supervisor").user_set.remove(actor)
    with pytest.raises(PermissionDenied):
        create_test(actor=actor, code="X", name="X", section=serology, specimen_types=[serum])


def test_stale_revisions_a_missing_reason_and_saves_that_change_nothing_are_refused(
    keeper, antibody_test, pos_neg
):
    component = antibody_test.components.get(code="NOTE")
    value = pos_neg.values.get(code="NEG")
    stale = (
        lambda: update_test(
            actor=keeper,
            test_id=antibody_test.pk,
            expected_revision=antibody_test.revision - 1,
            reason="x",
            name="Y",
        ),
        lambda: update_component(
            actor=keeper,
            component_id=component.pk,
            expected_revision=component.revision + 1,
            reason="x",
            name="Y",
        ),
        lambda: update_choice_list(
            actor=keeper, choice_list_id=pos_neg.pk, expected_revision=9, reason="x", name="Y"
        ),
        lambda: update_choice_value(
            actor=keeper, choice_value_id=value.pk, expected_revision=9, reason="x", label="Y"
        ),
    )
    for attempt in stale:
        with pytest.raises(ValidationError, match="changed. Reload"):
            attempt()
    with pytest.raises(ValidationError, match="reason is required"):
        update_test(
            actor=keeper,
            test_id=antibody_test.pk,
            expected_revision=antibody_test.revision,
            reason=" ",
            name="Y",
        )
    with pytest.raises(ValidationError, match="Change at least one detail"):
        update_test(
            actor=keeper,
            test_id=antibody_test.pk,
            expected_revision=antibody_test.revision,
            reason="Same",
            name=antibody_test.name,
            species=list(antibody_test.species.all()),
        )
    with pytest.raises(ValidationError, match="Change at least one detail"):
        update_component(
            actor=keeper,
            component_id=component.pk,
            expected_revision=component.revision,
            reason="Same",
            name=component.name,
        )
    assert fresh(antibody_test).current_revision.number == 4


def test_codes_kinds_and_lists_never_change(keeper, antibody_test, pos_neg):
    choice = antibody_test.components.get(code="RESULT")
    other = create_choice_list(actor=keeper, code="OTHER", name="Other list")
    for changes, field in (
        ({"code": "NEW"}, "code"),
        ({"kind": ResultKind.TEXT}, "kind"),
        ({"choice_list": other}, "choice_list"),
    ):
        with pytest.raises(ValidationError) as caught:
            update_component(
                actor=keeper,
                component_id=choice.pk,
                expected_revision=choice.revision,
                reason="x",
                **changes,
            )
        assert field in caught.value.message_dict
    with pytest.raises(ValidationError, match="never changes"):
        update_test(
            actor=keeper,
            test_id=antibody_test.pk,
            expected_revision=antibody_test.revision,
            reason="x",
            code="OTHER",
        )
    # The same code in other letters is the same code.
    update_test(
        actor=keeper,
        test_id=antibody_test.pk,
        expected_revision=antibody_test.revision,
        reason="Renamed",
        code="ab-panel",
        name="Renamed antibody test",
    )


@pytest.mark.parametrize(
    "kind, details, field",
    [
        (ResultKind.NUMERIC, {}, "decimals"),
        (ResultKind.NUMERIC, {"decimals": 7}, "decimals"),
        (ResultKind.CHOICE, {}, "choice_list"),
        (ResultKind.CHOICE, {"decimals": 1, "list": True}, "decimals"),
        (ResultKind.CHOICE, {"unit": True, "list": True}, "unit"),
        (ResultKind.TEXT, {"unit": True}, "unit"),
        (ResultKind.TEXT, {"list": True}, "choice_list"),
        (ResultKind.NUMERIC, {"decimals": 1, "list": True}, "choice_list"),
    ],
)
def test_a_component_has_the_details_of_its_kind_only(
    keeper, antibody_test, mmol, pos_neg, kind, details, field
):
    with pytest.raises(ValidationError) as caught:
        add_component(
            actor=keeper,
            test_id=antibody_test.pk,
            code="NEW",
            name="New line",
            kind=kind,
            unit=mmol if details.get("unit") else None,
            decimals=details.get("decimals"),
            choice_list=pos_neg if details.get("list") else None,
        )
    assert field in caught.value.message_dict
    assert not Component.objects.filter(code="NEW").exists()


def test_a_numeric_component_may_have_no_unit(keeper, antibody_test):
    ratio = numeric(keeper, antibody_test, code="RATIO", name="Ratio", decimals=2)
    assert ratio.unit is None
    line = revision_components(fresh(antibody_test).current_revision)[-1]
    assert (line.code, line.unit_id, line.unit_symbol) == ("RATIO", None, "")


def test_names_are_unique_among_active_records_and_codes_within_their_test(
    keeper, antibody_test, serology, serum
):
    with pytest.raises(ValidationError, match="Another active test"):
        create_test(
            actor=keeper,
            code="OTHER",
            name="example ANTIBODY test",
            section=serology,
            specimen_types=[serum],
        )
    with pytest.raises(ValidationError, match="already uses this code"):
        numeric(keeper, antibody_test, code="note", name="Another note")
    with pytest.raises(ValidationError, match="Another active component"):
        numeric(keeper, antibody_test, code="OTHER", name="comment")
    # Another test may use the same component code.
    other = create_test(
        actor=keeper, code="OTHER", name="Other test", section=serology, specimen_types=[serum]
    )
    numeric(keeper, other, code="NOTE", name="Comment")


def test_a_test_needs_a_section_and_a_specimen_type(keeper, serology, serum):
    with pytest.raises(ValidationError) as caught:
        create_test(actor=keeper, code="X", name="X", section=serology, specimen_types=[])
    assert "specimen_types" in caught.value.message_dict
    with pytest.raises(ValidationError) as caught:
        create_test(actor=keeper, code="X", name="X", section=None, specimen_types=[serum])
    assert "section" in caught.value.message_dict


def test_retired_records_are_not_chosen_anew_but_stay_where_they_are(
    keeper, antibody_test, serology, serum, dog, mmol
):
    """A retired section, species, specimen type or unit is refused for a new choice; one the test
    or component names already stays when its other details change."""
    retired = Section.objects.create(code="OLD", name="Old section", is_active=False)
    old_type = SpecimenType.objects.create(
        code="OLDTYPE", name="Old type", coolant="ambient", is_active=False
    )
    old_unit = Unit.objects.create(code="OLDUNIT", symbol="old/L", is_active=False)
    with pytest.raises(ValidationError, match="retired"):
        create_test(actor=keeper, code="X", name="X", section=retired, specimen_types=[serum])
    with pytest.raises(ValidationError, match="retired"):
        update_test(
            actor=keeper,
            test_id=antibody_test.pk,
            expected_revision=antibody_test.revision,
            reason="x",
            specimen_types=[serum, old_type],
        )
    with pytest.raises(ValidationError, match="retired"):
        numeric(keeper, antibody_test, code="NEW", name="New", unit=old_unit)
    # Retire what the test names, then change its other details: they stay.
    Section.objects.filter(pk=serology.pk).update(is_active=False)
    dog.is_active = False
    dog.save()
    Unit.objects.filter(pk=mmol.pk).update(is_active=False)
    test = update_test(
        actor=keeper,
        test_id=antibody_test.pk,
        expected_revision=antibody_test.revision,
        reason="Note",
        section=serology,
        species=[dog],
        specimen_types=[serum],
        submitter_note="Kept",
    )
    assert test.section == serology and list(test.species.all()) == [dog]
    component = antibody_test.components.get(code="TITRE-IDX")
    update_component(
        actor=keeper,
        component_id=component.pk,
        expected_revision=component.revision,
        reason="More places",
        unit=mmol,
        decimals=3,
    )


def test_a_retired_test_takes_no_new_or_reactivated_components(keeper, antibody_test):
    note = antibody_test.components.get(code="NOTE")
    note = update_component(
        actor=keeper,
        component_id=note.pk,
        expected_revision=note.revision,
        reason="Off",
        is_active=False,
    )
    update_test(
        actor=keeper,
        test_id=antibody_test.pk,
        expected_revision=antibody_test.revision,
        reason="Withdrawn",
        is_active=False,
    )
    with pytest.raises(ValidationError, match="test is retired"):
        numeric(keeper, antibody_test, code="NEW", name="New")
    with pytest.raises(ValidationError, match="test is retired"):
        update_component(
            actor=keeper,
            component_id=note.pk,
            expected_revision=note.revision,
            reason="On",
            is_active=True,
        )
    # Its components can still be corrected.
    update_component(
        actor=keeper,
        component_id=note.pk,
        expected_revision=note.revision,
        reason="Typo",
        name="Comments",
    )


def test_choice_lists_keep_their_values_in_order_and_retire_them(keeper, pos_neg):
    values = list(offered_choice_values(pos_neg))
    assert [(v.code, v.label, v.order, v.abnormal) for v in values] == [
        ("NEG", "Negative", 1, False),
        ("POS", "Positive", 2, True),
    ]
    neg = values[0]
    neg = update_choice_value(
        actor=keeper,
        choice_value_id=neg.pk,
        expected_revision=neg.revision,
        reason="Not used",
        is_active=False,
    )
    assert [v.code for v in offered_choice_values(pos_neg)] == ["POS"]
    assert [v.code for v in offered_choice_values(pos_neg, current=neg)] == ["NEG", "POS"]
    with pytest.raises(ValidationError, match="Another value of this list"):
        add_choice_value(actor=keeper, choice_list_id=pos_neg.pk, code="neg", label="No")
    with pytest.raises(ValidationError, match="Another active value"):
        add_choice_value(actor=keeper, choice_list_id=pos_neg.pk, code="P2", label="POSITIVE")
    update_choice_list(
        actor=keeper,
        choice_list_id=pos_neg.pk,
        expected_revision=pos_neg.revision,
        reason="Replaced",
        is_active=False,
    )
    with pytest.raises(ValidationError, match="list is retired"):
        add_choice_value(actor=keeper, choice_list_id=pos_neg.pk, code="INC", label="Equivocal")
    with pytest.raises(ValidationError, match="list is retired"):
        update_choice_value(
            actor=keeper,
            choice_value_id=neg.pk,
            expected_revision=neg.revision,
            reason="Back",
            is_active=True,
        )


def test_a_change_to_a_choice_list_makes_no_test_revision(keeper, antibody_test, pos_neg):
    number = antibody_test.current_revision.number
    add_choice_value(actor=keeper, choice_list_id=pos_neg.pk, code="INC", label="Equivocal")
    assert fresh(antibody_test).current_revision.number == number


def test_orderable_tests_answer_by_species_and_specimen_type(
    keeper, antibody_test, serology, serum, whole_blood, dog, cat
):
    every = create_test(
        actor=keeper,
        code="ANY",
        name="Any species test",
        section=serology,
        specimen_types=[serum, whole_blood],
    )
    # No active component yet: not orderable.
    assert list(orderable_tests(species=cat, specimen_type=serum)) == []
    numeric(keeper, every, code="X", name="Value")
    assert list(orderable_tests(species=dog, specimen_type=serum)) == [every, antibody_test]
    assert list(orderable_tests(species=cat, specimen_type=serum)) == [every]
    assert list(orderable_tests(species=dog.pk, specimen_type=whole_blood.pk)) == [every]
    assert test_applies(antibody_test, species=dog, specimen_type=serum)
    assert not test_applies(antibody_test, species=cat, specimen_type=serum)
    assert not test_applies(antibody_test, species=dog, specimen_type=whole_blood)
    update_test(
        actor=keeper,
        test_id=every.pk,
        expected_revision=every.revision,
        reason="Withdrawn",
        is_active=False,
    )
    assert list(orderable_tests(species=cat, specimen_type=serum)) == []


def test_unit_for_symbol_refuses_unknown_and_retired_symbols(mmol):
    assert unit_for_symbol(" mmol/L ") == mmol
    with pytest.raises(ValidationError, match="Unknown unit"):
        unit_for_symbol("MMOL/L")
    with pytest.raises(ValidationError, match="Unknown unit"):
        unit_for_symbol("mg/dl")
    Unit.objects.filter(pk=mmol.pk).update(is_active=False)
    with pytest.raises(ValidationError, match="retired"):
        unit_for_symbol("mmol/L")


def test_revisions_are_numbered_per_test_and_the_frozen_names_are_kept(
    keeper, antibody_test, serology, serum, mmol
):
    other = create_test(
        actor=keeper, code="OTHER", name="Other test", section=serology, specimen_types=[serum]
    )
    assert other.current_revision.number == 1
    frozen = antibody_test.current_revision
    Unit.objects.filter(pk=mmol.pk).update(symbol="mmol/l")
    # A revision keeps the symbol it read; the unit's own history records the correction.
    assert revision_components(fresh(frozen))[0].unit_symbol == "mmol/L"
    assert TestRevision.objects.filter(test=antibody_test).count() == 4


def test_setup_lab_loads_no_tests_or_choice_lists():
    from accounts.setup import setup_lab
    from catalog.models import ChoiceList

    setup_lab(
        lab_name="Example Reference Laboratory",
        username="owner",
        email="owner@example.invalid",
        password="a-long-unique-passphrase-93",
    )
    assert not Test.objects.exists() and not ChoiceList.objects.exists()


def original_demo_tests():
    """Check the later pathology examples separately, then verify all original codes."""
    from catalog.demo_catalog import DEMO_TESTS

    narrative = Test.objects.get(code="DEMO-NARR", section__code="HISTO", is_active=True)
    component = narrative.components.get()
    assert (component.code, component.kind) == ("NARRATIVE", ResultKind.NARRATIVE)
    case = Test.objects.get(code="DEMO-CASE", section__code="HISTO", is_active=True)
    component = case.components.get()
    assert (component.code, component.kind) == ("GROSS", ResultKind.TEXT)
    assert case.specimen_types.get().code == "BODY"
    original = Test.objects.exclude(
        code__in=[
            "DEMO-TITRE",
            "DEMO-CALC",
            "DEMO-FIND",
            "DEMO-CULT",
            "DEMO-AST",
            narrative.code,
            case.code,
        ]
    )
    assert set(original.values_list("code", flat=True)) == {item["code"] for item in DEMO_TESTS}
    return original


def test_the_demonstration_seed_adds_a_small_synthetic_catalog(monkeypatch):
    from django.core.management import call_command

    from catalog.demo_catalog import CHANGES, DEMO_CHOICE_LISTS, DEMO_TESTS
    from catalog.models import ChoiceList

    monkeypatch.setenv("DEMO_PASSWORD", "Synthetic-shared-fixture-4821")
    monkeypatch.setenv("DEMO_ADMIN_PASSWORD", "Synthetic-private-fixture-7713")
    call_command("seed_demo", verbosity=0)
    assert original_demo_tests().count() == len(DEMO_TESTS)
    finding = Test.objects.get(code="DEMO-FIND").components.get()
    assert finding.kind == "culture"
    assert {finding.amount_list.code, finding.identification_list.code} == {"DEMO-AMT", "DEMO-ID"}
    assert Test.objects.get(code="DEMO-TITRE").components.get().titre["is_demo"]
    assert (
        Test.objects.get(code="DEMO-CALC").components.get(code="SHARE").calculation["operation"]
        == "ratio"
    )
    # The supplied finding's two lists, and the susceptibility example's amounts, organisms and
    # drug panel (results.susceptibility_seed).
    assert ChoiceList.objects.count() == len(DEMO_CHOICE_LISTS) + 2 + 3
    assert set(Test.objects.filter(is_active=False).values_list("code", flat=True)) == {"FEC-SMEAR"}
    kinds = set(Component.objects.values_list("kind", flat=True))
    assert kinds == {
        ResultKind.NUMERIC,
        ResultKind.CHOICE,
        ResultKind.TEXT,
        ResultKind.TITRE,
        ResultKind.CULTURE,
        ResultKind.NARRATIVE,
        ResultKind.MIC,
    }
    heartworm = Test.objects.get(code="HW-AG")
    assert list(heartworm.species.values_list("code", flat=True)) == ["DOG"]
    assert not Test.objects.get(code="UA").species.exists()  # every species
    # CHEM was changed after it was added: its earlier revision is kept and differs. The
    # catalog seed's revisions name no method (the method seed's approvals add later ones).
    chem = Test.objects.get(code="CHEM")
    seeded = chem.revisions.filter(method=None).order_by("-number")
    earlier = seeded[1]
    assert seeded[0].content == chem.current_revision.content
    assert earlier.content["test"]["turnaround"] == "1 business day"
    assert chem.current_revision.content["test"]["turnaround"] == CHANGES[1][2]["turnaround"]
    events = AuditEvent.objects.filter(
        object_type__in=("catalog.test", "catalog.component", "catalog.choicelist")
    )
    assert {event.actor.username for event in events} == {"demo_supervisor"}
    counts = (Test.objects.count(), TestRevision.objects.count(), Component.objects.count())
    call_command("seed_demo", verbosity=0)  # a second run adds nothing
    assert (Test.objects.count(), TestRevision.objects.count(), Component.objects.count()) == counts
