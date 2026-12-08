from decimal import Decimal
from functools import partial

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction

from animals.services import update_species
from catalog import selectors
from catalog.choice_lists import (
    add_choice_value,
    create_choice_list,
    update_choice_list,
    update_choice_value,
)
from catalog.lab_test_forms import ComponentEditForm, ComponentForm
from catalog.lab_tests import add_component, create_test, update_component, update_test
from catalog.models import (
    DECIMALS_MAX,
    ChoiceList,
    ChoiceValue,
    Component,
    ResultKind,
    Test,
    TestRevision,
)
from catalog.revisions import RevisionComponent
from catalog.services import update_section, update_specimen_type, update_unit
from core.models import AuditEvent

pytestmark = pytest.mark.django_db


@pytest.mark.parametrize(
    ("kind", "decimals", "with_unit", "with_list", "error_field"),
    [
        pytest.param(ResultKind.NUMERIC, 0, False, False, None, id="numeric-unitless-zero"),
        pytest.param(ResultKind.NUMERIC, DECIMALS_MAX, True, False, None, id="numeric-maximum"),
        pytest.param(ResultKind.NUMERIC, None, False, False, "decimals", id="numeric-no-places"),
        pytest.param(ResultKind.NUMERIC, -1, False, False, "decimals", id="numeric-negative"),
        pytest.param(
            ResultKind.NUMERIC,
            DECIMALS_MAX + 1,
            False,
            False,
            "decimals",
            id="numeric-above-maximum",
        ),
        pytest.param(ResultKind.NUMERIC, 0, False, True, "choice_list", id="numeric-with-list"),
        pytest.param(ResultKind.CHOICE, None, False, True, None, id="choice"),
        pytest.param(ResultKind.CHOICE, None, False, False, "choice_list", id="choice-no-list"),
        pytest.param(ResultKind.CHOICE, 0, False, True, "decimals", id="choice-with-zero"),
        pytest.param(ResultKind.CHOICE, None, True, True, "unit", id="choice-with-unit"),
        pytest.param(ResultKind.TEXT, None, False, False, None, id="text"),
        pytest.param(ResultKind.TEXT, 0, False, False, "decimals", id="text-with-zero"),
        pytest.param(ResultKind.TEXT, None, True, False, "unit", id="text-with-unit"),
        pytest.param(ResultKind.TEXT, None, False, True, "choice_list", id="text-with-list"),
        pytest.param("unknown", None, False, False, "kind", id="unknown-kind"),
    ],
)
def test_component_details_agree_across_form_service_and_database(
    keeper, antibody_test, mmol, pos_neg, kind, decimals, with_unit, with_list, error_field
):
    details = {
        "code": "CHECK",
        "name": "Review component",
        "kind": kind,
        "order": 10,
        "decimals": decimals,
        "unit": mmol if with_unit else None,
        "choice_list": pos_neg if with_list else None,
    }
    form = ComponentForm(
        data={
            **details,
            "unit": mmol.pk if with_unit else "",
            "choice_list": pos_neg.pk if with_list else "",
        }
    )
    original_revision = antibody_test.current_revision_id
    if error_field:
        assert not form.is_valid()
        assert error_field in form.errors
        with pytest.raises(ValidationError) as rejected:
            add_component(actor=keeper, test_id=antibody_test.pk, **details)
        assert error_field in rejected.value.message_dict
        with pytest.raises(IntegrityError), transaction.atomic():
            Component.objects.create(test=antibody_test, **details)
        assert not antibody_test.components.filter(code="CHECK").exists()
        antibody_test.refresh_from_db()
        assert antibody_test.current_revision_id == original_revision
        return

    assert form.is_valid(), form.errors
    saved = add_component(actor=keeper, test_id=antibody_test.pk, **form.cleaned_data)
    saved.refresh_from_db()
    assert (saved.kind, saved.decimals, saved.unit, saved.choice_list) == (
        kind,
        decimals,
        details["unit"],
        details["choice_list"],
    )


@pytest.mark.parametrize("service", ("add", "update"))
def test_services_refuse_fractional_decimal_places(keeper, antibody_test, service):
    details = {"name": "Updated index", "decimals": Decimal("1.5")}
    if service == "add":
        mutate = partial(
            add_component, test_id=antibody_test.pk, code="FRACTION", kind=ResultKind.NUMERIC
        )
        form = ComponentForm(
            data={**details, "code": "FRACTION", "kind": ResultKind.NUMERIC, "order": 4}
        )
    else:
        component = antibody_test.components.get(code="TITRE-IDX")
        mutate = partial(
            update_component,
            component_id=component.pk,
            expected_revision=component.revision,
            reason="Check whole decimal places",
        )
        form = ComponentEditForm(
            instance=component,
            data={
                **details,
                "expected_revision": component.revision,
                "order": component.order,
                "reason": "Check whole decimal places",
                "is_active": True,
            },
        )
    assert not form.is_valid()
    assert "decimals" in form.errors
    before = _catalog_state()
    try:
        saved = mutate(actor=keeper, **details)
    except ValidationError as rejected:
        assert "decimals" in rejected.message_dict
    else:
        saved.refresh_from_db()
        pytest.fail(f"Requested {details['decimals']} decimal places, saved {saved.decimals}.")
    assert _catalog_state() == before


def test_selectors_distinguish_orderability_from_named_retired_references(
    keeper, antibody_test, serology, serum, whole_blood, dog, cat
):
    any_species = create_test(
        actor=keeper,
        code="ANY-SPECIES",
        name="All species review test",
        section=serology,
        specimen_types=[whole_blood, serum],
    )
    add_component(
        actor=keeper, test_id=any_species.pk, code="TEXT", name="Finding", kind=ResultKind.TEXT
    )

    retired_line = create_test(
        actor=keeper,
        code="RETIRED-LINE",
        name="Retired line test",
        section=serology,
        specimen_types=[serum],
    )
    line = add_component(
        actor=keeper, test_id=retired_line.pk, code="TEXT", name="Finding", kind=ResultKind.TEXT
    )
    update_component(
        actor=keeper,
        component_id=line.pk,
        expected_revision=line.revision,
        reason="Withdraw finding",
        is_active=False,
    )

    retired_test = create_test(
        actor=keeper,
        code="RETIRED-TEST",
        name="Retired review test",
        section=serology,
        specimen_types=[serum],
    )
    add_component(
        actor=keeper, test_id=retired_test.pk, code="TEXT", name="Finding", kind=ResultKind.TEXT
    )
    retired_test = update_test(
        actor=keeper,
        test_id=retired_test.pk,
        expected_revision=retired_test.revision,
        reason="Withdraw test",
        is_active=False,
    )

    # The schema permits assembling a test before its first revision. It cannot be ordered yet.
    unfinished = Test.objects.create(code="UNFINISHED", name="Unfinished test", section=serology)
    unfinished.specimen_types.add(serum)
    Component.objects.create(
        test=unfinished, code="TEXT", name="Finding", kind=ResultKind.TEXT, order=1
    )

    update_section(
        actor=keeper,
        section_id=serology.pk,
        expected_revision=serology.revision,
        reason="Replace section",
        is_active=False,
    )
    retired_serum = update_specimen_type(
        actor=keeper,
        specimen_type_id=serum.pk,
        expected_revision=serum.revision,
        reason="Replace specimen type",
        is_active=False,
    )
    retired_dog = update_species(
        actor=keeper,
        species_id=dog.pk,
        expected_revision=dog.revision,
        reason="Replace species record",
        is_active=False,
    )

    for species, specimen_type, expected in (
        (retired_dog, retired_serum, [any_species, antibody_test]),
        (cat.pk, retired_serum.pk, [any_species]),
        (retired_dog.pk, whole_blood.pk, [any_species]),
        (cat, whole_blood, [any_species]),
    ):
        assert (
            list(selectors.orderable_tests(species=species, specimen_type=specimen_type))
            == expected
        )
        for record in (any_species, antibody_test, retired_line, retired_test, unfinished):
            assert selectors.test_applies(
                record.pk, species=species, specimen_type=specimen_type
            ) == (record in expected)

    assert retired_test not in selectors.offered_tests()
    assert retired_test in selectors.offered_tests(current=retired_test.pk)
    assert retired_line in selectors.offered_tests()
    assert retired_serum not in selectors.offered_specimen_types()
    assert retired_serum in selectors.offered_specimen_types(current=retired_serum.pk)


def test_retired_choice_records_are_offered_only_in_their_existing_context(
    keeper, antibody_test, pos_neg
):
    choice = antibody_test.components.get(code="RESULT")
    negative = pos_neg.values.get(code="NEG")
    other_list = create_choice_list(actor=keeper, code="OTHER", name="Other findings")
    other_value = add_choice_value(
        actor=keeper, choice_list_id=other_list.pk, code="OTHER", label="Other finding"
    )
    for value in (negative, other_value):
        update_choice_value(
            actor=keeper,
            choice_value_id=value.pk,
            expected_revision=value.revision,
            reason="Replace option",
            is_active=False,
        )
    update_choice_list(
        actor=keeper,
        choice_list_id=pos_neg.pk,
        expected_revision=pos_neg.revision,
        reason="Replace list for new components",
        is_active=False,
    )

    assert list(selectors.offered_choice_lists()) == [other_list]
    assert set(selectors.offered_choice_lists(current=pos_neg.pk)) == {pos_neg, other_list}
    assert pos_neg not in ComponentForm().fields["choice_list"].queryset
    assert pos_neg in ComponentEditForm(instance=choice).fields["choice_list"].queryset
    assert [v.code for v in selectors.offered_choice_values(pos_neg)] == ["POS"]
    assert [v.code for v in selectors.offered_choice_values(pos_neg.pk, current=negative.pk)] == [
        "NEG",
        "POS",
    ]
    assert [v.code for v in selectors.offered_choice_values(pos_neg, current=other_value)] == [
        "POS"
    ]


def test_historical_components_keep_their_order_and_facts_without_live_lookups(
    keeper, antibody_test, mmol, pos_neg, django_assert_num_queries
):
    frozen = antibody_test.current_revision
    numeric = antibody_test.components.get(code="TITRE-IDX")
    choice = antibody_test.components.get(code="RESULT")
    text = antibody_test.components.get(code="NOTE")

    corrected_unit = update_unit(
        actor=keeper,
        unit_id=mmol.pk,
        expected_revision=mmol.revision,
        reason="Correct the symbol",
        symbol="mmol/l",
    )
    update_choice_list(
        actor=keeper,
        choice_list_id=pos_neg.pk,
        expected_revision=pos_neg.revision,
        reason="Name correction",
        name="Antibody findings",
    )
    update_component(
        actor=keeper,
        component_id=numeric.pk,
        expected_revision=numeric.revision,
        reason="Move and correct line",
        name="Updated index",
        unit=corrected_unit,
        decimals=0,
        order=4,
    )
    update_component(
        actor=keeper,
        component_id=text.pk,
        expected_revision=text.revision,
        reason="Retire the comment",
        is_active=False,
    )
    antibody_test.refresh_from_db()
    current = antibody_test.current_revision
    frozen.refresh_from_db()

    with django_assert_num_queries(0):
        earlier_lines = selectors.revision_components(frozen)
        current_lines = selectors.revision_components(current)
    assert earlier_lines == [
        RevisionComponent(
            numeric.pk, "TITRE-IDX", "Antibody index", "numeric", 1, 2, mmol.pk, "mmol/L", None, ""
        ),
        RevisionComponent(
            choice.pk,
            "RESULT",
            "Interpretation",
            "choice",
            2,
            None,
            None,
            "",
            pos_neg.pk,
            "POS-NEG",
        ),
        RevisionComponent(text.pk, "NOTE", "Comment", "text", 3, None, None, "", None, ""),
    ]
    assert current_lines == [
        earlier_lines[1],
        RevisionComponent(
            numeric.pk, "TITRE-IDX", "Updated index", "numeric", 4, 0, mmol.pk, "mmol/l", None, ""
        ),
    ]
    assert frozen.content["components"][1]["choice_list"]["name"] == "Negative or positive"
    assert current.content["components"][0]["choice_list"]["name"] == "Antibody findings"


def test_revision_freezes_the_section_name_read_under_lock(keeper, antibody_test, serology):
    corrected_section = update_section(
        actor=keeper,
        section_id=serology.pk,
        expected_revision=serology.revision,
        reason="Correct the section name",
        name="Serology service",
    )
    assert serology.name != corrected_section.name
    saved = update_test(
        actor=keeper,
        test_id=antibody_test.pk,
        expected_revision=antibody_test.revision,
        reason="Clarify specimen instructions",
        section=serology,
        submitter_note="Send serum.",
    )
    assert saved.current_revision.content["test"]["section"]["name"] == corrected_section.name


def test_retiring_a_test_after_a_reference_name_change_keeps_the_current_revision(
    keeper, antibody_test, serology
):
    current_id = antibody_test.current_revision_id
    update_section(
        actor=keeper,
        section_id=serology.pk,
        expected_revision=serology.revision,
        reason="Correct the section name",
        name="Serology service",
    )
    saved = update_test(
        actor=keeper,
        test_id=antibody_test.pk,
        expected_revision=antibody_test.revision,
        reason="Withdraw test",
        is_active=False,
    )
    assert saved.current_revision_id == current_id


MUTATIONS = (
    "create_test",
    "update_test",
    "add_component",
    "update_component",
    "create_choice_list",
    "update_choice_list",
    "add_choice_value",
    "update_choice_value",
)


@pytest.fixture(params=MUTATIONS)
def mutate(request, antibody_test, pos_neg, serology, serum, whole_blood, cat):
    component = antibody_test.components.get(code="NOTE")
    option = pos_neg.values.get(code="NEG")
    reason = "Refresh synthetic catalog"
    return {
        "create_test": partial(
            create_test,
            code="NEW-TEST",
            name="New review test",
            section=serology,
            species=[cat],
            specimen_types=[whole_blood],
            reason=reason,
        ),
        "update_test": partial(
            update_test,
            test_id=antibody_test.pk,
            expected_revision=antibody_test.revision,
            reason=reason,
            name="Renamed review test",
            species=[cat],
            specimen_types=[serum, whole_blood],
        ),
        "add_component": partial(
            add_component,
            test_id=antibody_test.pk,
            code="NEW-LINE",
            name="New text line",
            kind=ResultKind.TEXT,
            reason=reason,
        ),
        "update_component": partial(
            update_component,
            component_id=component.pk,
            expected_revision=component.revision,
            reason=reason,
            name="Updated comment",
        ),
        "create_choice_list": partial(
            create_choice_list, code="NEW-LIST", name="New list", reason=reason
        ),
        "update_choice_list": partial(
            update_choice_list,
            choice_list_id=pos_neg.pk,
            expected_revision=pos_neg.revision,
            reason=reason,
            name="Updated list",
        ),
        "add_choice_value": partial(
            add_choice_value,
            choice_list_id=pos_neg.pk,
            code="NEW-VALUE",
            label="New value",
            reason=reason,
        ),
        "update_choice_value": partial(
            update_choice_value,
            choice_value_id=option.pk,
            expected_revision=option.revision,
            reason=reason,
            label="Updated value",
        ),
    }[request.param]


def _catalog_state():
    return {
        model: list(model.objects.order_by("pk").values())
        for model in (
            Test,
            Test.species.through,
            Test.specimen_types.through,
            Component,
            ChoiceList,
            ChoiceValue,
            TestRevision,
            AuditEvent,
        )
    }


def test_mutations_refuse_portal_superuser_and_stale_active_actor(mutate, make_user, clinic):
    portal = make_user("portal-review", client=clinic)
    superuser = make_user("superuser-review", is_superuser=True)
    stale_actor = make_user("stale-review", "supervisor")
    current = type(stale_actor).objects.get(pk=stale_actor.pk)
    current.is_active = False
    current.save(update_fields=["is_active"])
    assert stale_actor.is_active

    before = _catalog_state()
    for actor in (portal, superuser, stale_actor):
        with pytest.raises(PermissionDenied):
            mutate(actor=actor)
        assert _catalog_state() == before


def test_mutation_and_audit_roll_back_together_and_the_mutation_can_be_retried(
    mutate, keeper, monkeypatch
):
    class AuditWriteFailed(RuntimeError):
        pass

    before = _catalog_state()
    insert = AuditEvent.objects.create

    def fail_after_insert(**details):
        insert(**details)
        raise AuditWriteFailed

    with monkeypatch.context() as patch:
        patch.setattr(AuditEvent.objects, "create", fail_after_insert)
        with pytest.raises(AuditWriteFailed):
            mutate(actor=keeper)
    assert _catalog_state() == before

    saved = mutate(actor=keeper)
    event = AuditEvent.objects.exclude(pk__in=[row["id"] for row in before[AuditEvent]]).get()
    assert event.actor == keeper
    assert event.object_type == saved._meta.label_lower
    assert event.object_id == str(saved.pk)
