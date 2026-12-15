"""Panels (catalog.panels): who keeps them, the code and name rules, the tests and species a panel
names, the revision each change freezes, what the history records, and the typed arguments; and
the catalog's question which panels a species is offered (catalog.selectors.panels_for_species).

The database's own rules for panels are in test_panel_database.py."""

import json

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, connection, transaction

from catalog.lab_tests import create_test, update_test
from catalog.models import Panel, PanelRevision
from catalog.panel_models import PANEL_NAME_MAX
from catalog.panels import (
    CHOOSE_FROM_LIST,
    NEEDS_TEST,
    PANEL_CHANGED,
    RETIRED_CHOICE,
    SCHEMA,
    create_panel,
    update_panel,
)
from catalog.selectors import panel_applies, panels_for_species
from catalog.services import CODE_FIXED, NO_CHANGE
from core.models import AuditEvent

from .conftest import KEEPERS, NOT_KEEPERS

pytestmark = pytest.mark.django_db

# Every code point str.isspace() accepts that a person could paste in place of a name (rule 28).
BLANKS = ["", "   ", "\u00a0", "\u3000", "\u2003", "\u0085", " \u00a0\u3000\t\n "]


def fresh(obj):
    return type(obj).objects.get(pk=obj.pk)


def messages(exc):
    """The messages of a ValidationError caught by pytest.raises, as one flat list of text."""
    error = exc.value
    if hasattr(error, "error_dict"):
        return [text for texts in error.message_dict.values() for text in texts]
    return error.messages


def panel_events():
    return AuditEvent.objects.filter(action__startswith="panel.")


def nothing_saved():
    return not (Panel.objects.exists() or PanelRevision.objects.exists() or panel_events().exists())


def named_tests(panel):
    return sorted(panel.tests.values_list("code", flat=True))


def named_species(panel):
    return sorted(panel.species.values_list("code", flat=True))


@pytest.fixture
def make_lab_test(keeper, serology, serum):
    """An active test offered for every species, made through the catalog's service."""

    def make(code, name, **values):
        return create_test(
            actor=keeper,
            code=code,
            name=name,
            section=serology,
            specimen_types=[serum],
            **values,
        )

    return make


@pytest.fixture
def glucose(make_lab_test):
    return make_lab_test("GLU", "Glucose")


@pytest.fixture
def urea(make_lab_test):
    return make_lab_test("UREA", "Urea")


@pytest.fixture
def calcium(make_lab_test):
    return make_lab_test("CA", "Calcium")


@pytest.fixture
def wellness(keeper, glucose, urea, dog):
    """An active panel of glucose and urea offered for dogs, at revision 1."""
    return create_panel(
        actor=keeper,
        code="WELLNESS",
        name="Canine wellness screen",
        tests=[glucose, urea],
        species=[dog],
        reason="First panel",
    )


def change(actor, panel, reason="Reviewed", **data):
    """Update `panel` as a form loaded just now would (its revision read from the database)."""
    return update_panel(
        actor=actor,
        panel_id=panel.pk,
        expected_revision=Panel.objects.get(pk=panel.pk).revision,
        reason=reason,
        **data,
    )


# --- Who keeps panels -------------------------------------------------------------------------


@pytest.mark.parametrize("role", KEEPERS)
def test_supervisors_and_admins_create_and_update_panels(make_user, role, glucose, urea, dog):
    actor = make_user(f"keeper-{role}", role)
    panel = create_panel(
        actor=actor,
        code=" well-1 ",
        name="  Wellness screen  ",
        tests=[glucose],
        species=[dog],
        reason="  New panel  ",
    )
    assert (panel.code, panel.name, panel.revision, panel.is_active) == (
        "WELL-1",
        "Wellness screen",
        1,
        True,
    )
    assert named_tests(panel) == ["GLU"] and named_species(panel) == ["DOG"]
    updated = change(actor, panel, tests=[glucose, urea], reason="Added urea")
    assert (updated.revision, named_tests(updated)) == (2, ["GLU", "UREA"])
    assert {event.actor_id for event in panel_events()} == {actor.pk}
    assert [event.action for event in panel_events()] == ["panel.created", "panel.updated"]


@pytest.mark.parametrize("role", NOT_KEEPERS)
def test_other_roles_are_refused_and_nothing_is_saved(make_user, role, glucose, wellness):
    actor = make_user(f"reader-{role}", role)
    before = (Panel.objects.count(), PanelRevision.objects.count(), panel_events().count())
    with pytest.raises(PermissionDenied):
        create_panel(actor=actor, code="OTHER", name="Another", tests=[glucose])
    with pytest.raises(PermissionDenied):
        change(actor, wellness, name="Renamed")
    with pytest.raises(PermissionDenied):
        change(actor, wellness, is_active=False)
    assert (Panel.objects.count(), PanelRevision.objects.count(), panel_events().count()) == before
    stored = fresh(wellness)
    assert (stored.name, stored.revision, stored.is_active) == ("Canine wellness screen", 1, True)


def test_accounts_without_a_role_portal_and_inactive_accounts_are_refused(
    make_user, clinic, glucose, wellness
):
    refused = [
        make_user("norole"),
        make_user("portal", client=clinic),
        make_user("gone", "supervisor", is_active=False),
        make_user("gone-admin", "admin", is_active=False),
    ]
    events = panel_events().count()
    for actor in refused:
        with pytest.raises(PermissionDenied):
            create_panel(actor=actor, code="OTHER", name="Another", tests=[glucose])
        with pytest.raises(PermissionDenied):
            change(actor, wellness, name="Renamed")
    assert list(Panel.objects.values_list("code", flat=True)) == ["WELLNESS"]
    assert panel_events().count() == events and fresh(wellness).revision == 1


def test_creating_decides_the_role_before_it_looks_at_the_arguments(make_user, wellness):
    actor = make_user("reader", "technologist")
    with pytest.raises(PermissionDenied):
        create_panel(actor=actor, code=5, name=5, tests="not a list", species="x", reason=5)
    assert panel_events().count() == 1  # the panel's own creation


def test_updating_decides_the_role_before_it_looks_at_the_arguments(make_user, wellness):
    actor = make_user("reader", "technologist")
    with pytest.raises(PermissionDenied):
        update_panel(
            actor=actor,
            panel_id="x",
            expected_revision="y",
            reason=5,
            is_active="no",
            tests="not a list",
        )
    assert panel_events().count() == 1


def test_a_role_taken_away_or_an_account_deactivated_since_it_was_read_is_refused(
    make_user, glucose, wellness
):
    actor = make_user("fading", "supervisor")
    actor.groups.clear()
    with pytest.raises(PermissionDenied):
        change(actor, wellness, name="Renamed")
    with pytest.raises(PermissionDenied):
        create_panel(actor=actor, code="OTHER", name="Another", tests=[glucose])
    leaving = make_user("leaving", "supervisor")
    type(leaving).objects.filter(pk=leaving.pk).update(is_active=False)
    assert leaving.is_active  # the caller's object still says so
    with pytest.raises(PermissionDenied):
        change(leaving, wellness, name="Renamed")
    assert fresh(wellness).name == "Canine wellness screen"


# --- The code ---------------------------------------------------------------------------------


def test_the_code_is_saved_in_capitals_and_a_taken_or_malformed_one_is_refused(
    keeper, glucose, wellness
):
    panel = create_panel(actor=keeper, code="  mixed_1-a  ", name="Mixed", tests=[glucose])
    assert panel.code == "MIXED_1-A"
    with pytest.raises(ValidationError) as exc:
        create_panel(actor=keeper, code="wellness", name="Other name", tests=[glucose])
    assert exc.value.message_dict["code"] == ["Another panel already uses this code."]
    for bad in ("", "   ", "-LEADING", "HAS SPACE", "SLASH/1", "X" * 21):
        with pytest.raises(ValidationError) as exc:
            create_panel(actor=keeper, code=bad, name=f"Name {len(bad)}", tests=[glucose])
        assert "code" in exc.value.message_dict, bad
    assert sorted(Panel.objects.values_list("code", flat=True)) == ["MIXED_1-A", "WELLNESS"]


def test_the_code_never_changes_once_saved(keeper, wellness):
    with pytest.raises(ValidationError) as exc:
        change(keeper, wellness, code="OTHER", name="Renamed")
    assert exc.value.message_dict["code"] == [CODE_FIXED]
    # The same code, however it is typed, is not a change of it.
    renamed = change(keeper, wellness, code=" wellness ", name="Renamed")
    assert (renamed.code, renamed.name) == ("WELLNESS", "Renamed")
    stored = fresh(wellness)
    assert (stored.code, stored.name, stored.revision) == ("WELLNESS", "Renamed", 2)


# --- The name ---------------------------------------------------------------------------------


def test_the_name_is_required_and_saved_without_surrounding_spaces(keeper, glucose):
    panel = create_panel(actor=keeper, code="A", name="  Spaced name\u3000 ", tests=[glucose])
    assert panel.name == "Spaced name"
    # Blank inside is not blank.
    inside = create_panel(actor=keeper, code="B", name="Two words", tests=[glucose])
    assert inside.name == "Two words"


@pytest.mark.parametrize("blank", BLANKS)
def test_a_blank_name_is_refused_by_the_service_including_unicode_blanks(
    keeper, glucose, wellness, blank
):
    events = panel_events().count()
    with pytest.raises(ValidationError) as exc:
        create_panel(actor=keeper, code="BLANK", name=blank, tests=[glucose])
    assert "name" in exc.value.message_dict
    with pytest.raises(ValidationError) as exc:
        change(keeper, wellness, name=blank)
    assert "name" in exc.value.message_dict
    assert not Panel.objects.filter(code="BLANK").exists()
    assert fresh(wellness).name == "Canine wellness screen" and fresh(wellness).revision == 1
    assert panel_events().count() == events


@pytest.mark.parametrize("blank", BLANKS)
def test_the_database_refuses_a_blank_name_on_insert_and_update(wellness, blank):
    """Rule 28: the database's blank test is the shared pattern, not the server's locale."""
    insert = (
        "INSERT INTO catalog_panel (code, name, is_active, revision) VALUES ('RAW', %s, true, 1)"
    )
    with pytest.raises(IntegrityError, match="panel_name_given"), transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute(insert, [blank])
    with pytest.raises(IntegrityError, match="panel_name_given"), transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute("UPDATE catalog_panel SET name = %s WHERE id = %s", [blank, wellness.pk])
    assert not Panel.objects.filter(code="RAW").exists()
    assert fresh(wellness).name == "Canine wellness screen"


def test_the_database_accepts_a_name_with_a_blank_inside(wellness):
    with connection.cursor() as cursor:
        cursor.execute(
            "UPDATE catalog_panel SET name = %s WHERE id = %s", ["Two words", wellness.pk]
        )
    assert fresh(wellness).name == "Two words"


def test_a_name_has_a_limit_and_an_active_name_is_used_once(keeper, glucose, wellness):
    with pytest.raises(ValidationError) as exc:
        create_panel(actor=keeper, code="LONG", name="x" * (PANEL_NAME_MAX + 1), tests=[glucose])
    assert "name" in exc.value.message_dict
    create_panel(actor=keeper, code="LONG", name="x" * PANEL_NAME_MAX, tests=[glucose])
    with pytest.raises(ValidationError) as exc:
        create_panel(actor=keeper, code="COPY", name="  CANINE WELLNESS screen ", tests=[glucose])
    assert exc.value.messages == ["Another active panel already has this name."]
    # A retired panel's name is free again, and a retired panel may not return under a taken one.
    change(keeper, wellness, is_active=False)
    copy = create_panel(actor=keeper, code="COPY", name="Canine wellness screen", tests=[glucose])
    with pytest.raises(ValidationError) as exc:
        change(keeper, fresh(wellness), is_active=True)
    assert exc.value.messages == ["Another active panel already has this name."]
    assert copy.is_active and not fresh(wellness).is_active


# --- The tests --------------------------------------------------------------------------------


def test_a_panel_orders_at_least_one_test(keeper, wellness):
    for empty in ([], (), set()):
        with pytest.raises(ValidationError) as exc:
            create_panel(actor=keeper, code="NONE", name="No tests", tests=empty)
        assert exc.value.message_dict["tests"] == [NEEDS_TEST]
        with pytest.raises(ValidationError) as exc:
            change(keeper, wellness, tests=empty)
        assert exc.value.message_dict["tests"] == [NEEDS_TEST]
    assert not Panel.objects.filter(code="NONE").exists()
    assert named_tests(wellness) == ["GLU", "UREA"] and fresh(wellness).revision == 1
    assert panel_events().count() == 1


def test_tests_may_be_given_as_records_or_ids_in_any_collection_and_repeats_count_once(
    keeper, glucose, urea, calcium
):
    one = create_panel(actor=keeper, code="ONE", name="One", tests=(glucose, urea.pk, glucose))
    two = create_panel(actor=keeper, code="TWO", name="Two", tests={calcium.pk, urea.pk})
    assert named_tests(one) == ["GLU", "UREA"] and named_tests(two) == ["CA", "UREA"]
    assert [row["code"] for row in one.current_revision.content["tests"]] == ["GLU", "UREA"]


def test_a_test_that_does_not_exist_is_refused(keeper, glucose, wellness):
    with pytest.raises(ValidationError) as exc:
        create_panel(actor=keeper, code="GONE", name="Gone", tests=[glucose.pk, 987654])
    assert exc.value.message_dict["tests"] == [CHOOSE_FROM_LIST]
    with pytest.raises(ValidationError) as exc:
        change(keeper, wellness, tests=[987654])
    assert exc.value.message_dict["tests"] == [CHOOSE_FROM_LIST]
    assert not Panel.objects.filter(code="GONE").exists() and fresh(wellness).revision == 1


def test_a_newly_chosen_retired_test_is_refused_and_one_already_named_is_kept(
    keeper, glucose, urea, calcium, wellness
):
    for test in (urea, calcium):
        update_test(
            actor=keeper,
            test_id=test.pk,
            expected_revision=fresh(test).revision,
            reason="Retired",
            is_active=False,
        )
    with pytest.raises(ValidationError) as exc:
        create_panel(actor=keeper, code="NEW", name="New", tests=[glucose, calcium])
    assert exc.value.message_dict["tests"] == [RETIRED_CHOICE.format(name="Calcium")]
    with pytest.raises(ValidationError) as exc:
        change(keeper, wellness, tests=[glucose, urea, calcium])
    assert exc.value.message_dict["tests"] == [RETIRED_CHOICE.format(name="Calcium")]
    assert not Panel.objects.filter(code="NEW").exists() and fresh(wellness).revision == 1
    # The panel names urea already: it stays while other details change.
    renamed = change(keeper, wellness, name="Renamed")
    assert named_tests(renamed) == ["GLU", "UREA"]
    same_tests = change(keeper, renamed, tests=[glucose, urea], name="Renamed again")
    assert named_tests(same_tests) == ["GLU", "UREA"]
    # Dropping it is allowed, and it cannot then be chosen again.
    dropped = change(keeper, same_tests, tests=[glucose])
    assert named_tests(dropped) == ["GLU"]
    with pytest.raises(ValidationError) as exc:
        change(keeper, dropped, tests=[glucose, urea])
    assert exc.value.message_dict["tests"] == [RETIRED_CHOICE.format(name="Urea")]


# --- The species ------------------------------------------------------------------------------


def test_a_newly_chosen_retired_species_is_refused_and_one_already_named_is_kept(
    keeper, glucose, dog, cat, wellness
):
    type(cat).objects.filter(pk=cat.pk).update(is_active=False)
    with pytest.raises(ValidationError) as exc:
        create_panel(actor=keeper, code="NEW", name="New", tests=[glucose], species=[cat])
    assert exc.value.message_dict["species"] == [RETIRED_CHOICE.format(name="Cat")]
    with pytest.raises(ValidationError) as exc:
        change(keeper, wellness, species=[dog, cat])
    assert exc.value.message_dict["species"] == [RETIRED_CHOICE.format(name="Cat")]
    with pytest.raises(ValidationError) as exc:
        change(keeper, wellness, species=[987654])
    assert exc.value.message_dict["species"] == [CHOOSE_FROM_LIST]
    assert fresh(wellness).revision == 1 and named_species(wellness) == ["DOG"]
    # The dog is retired after the panel names it: other changes keep it.
    type(dog).objects.filter(pk=dog.pk).update(is_active=False)
    renamed = change(keeper, wellness, name="Renamed")
    assert named_species(renamed) == ["DOG"]
    assert [row["code"] for row in renamed.current_revision.content["species"]] == ["DOG"]


def test_no_species_chosen_offers_the_panel_for_every_species(keeper, glucose, dog, cat, wellness):
    everywhere = create_panel(actor=keeper, code="ALL", name="All species", tests=[glucose])
    assert named_species(everywhere) == [] and everywhere.current_revision.content["species"] == []
    assert [panel.code for panel in panels_for_species(dog)] == ["ALL", "WELLNESS"]
    assert [panel.code for panel in panels_for_species(cat)] == ["ALL"]
    # Emptying the species of a panel offers it for every species, and is a change of it.
    opened = change(keeper, wellness, species=[])
    assert named_species(opened) == [] and opened.current_revision.number == 2
    assert [panel.code for panel in panels_for_species(cat)] == ["ALL", "WELLNESS"]
    assert panel_applies(opened, cat) and panel_applies(everywhere, cat.pk)


def test_panels_for_a_species_are_the_active_ones_offered_for_it_by_name(
    keeper, glucose, dog, cat, django_assert_num_queries
):
    for code, name, species in (
        ("ZED", "Zed panel", []),
        ("DOGS", "Dog panel", [dog]),
        ("CATS", "Cat panel", [cat]),
        ("BOTH", "Both panel", [dog, cat]),
        ("OLD", "Aardvark retired", [dog]),
    ):
        create_panel(actor=keeper, code=code, name=name, tests=[glucose], species=species)
    old = Panel.objects.get(code="OLD")
    change(keeper, old, is_active=False)
    with django_assert_num_queries(1):
        found = [(panel.code, panel.current_revision.number) for panel in panels_for_species(dog)]
    assert found == [("BOTH", 1), ("DOGS", 1), ("ZED", 1)]
    assert [panel.code for panel in panels_for_species(cat.pk)] == ["BOTH", "CATS", "ZED"]
    assert not panel_applies(Panel.objects.get(code="DOGS"), cat)
    assert panel_applies(Panel.objects.get(code="BOTH"), cat)


# --- Revisions --------------------------------------------------------------------------------


def test_creating_a_panel_writes_revision_one_with_its_content_as_frozen(
    keeper, glucose, urea, dog, wellness
):
    revision = wellness.current_revision
    assert (revision.panel_id, revision.number, revision.reason) == (wellness.pk, 1, "First panel")
    assert revision.created_by_id == keeper.pk
    assert revision.content == {
        "schema": SCHEMA,
        "panel": {"id": wellness.pk, "code": "WELLNESS", "name": "Canine wellness screen"},
        "tests": [
            {"id": glucose.pk, "code": "GLU", "name": "Glucose"},
            {"id": urea.pk, "code": "UREA", "name": "Urea"},
        ],
        "species": [{"id": dog.pk, "code": "DOG", "common_name": "Dog"}],
    }
    assert (revision.code, revision.name) == ("WELLNESS", "Canine wellness screen")
    assert revision.test_ids == [glucose.pk, urea.pk]
    assert wellness.revision == 1 and PanelRevision.objects.count() == 1


def test_a_change_to_the_name_tests_or_species_writes_the_next_revision(
    keeper, glucose, urea, calcium, dog, cat, wellness
):
    first = wellness.current_revision
    named = change(keeper, wellness, name="Dog wellness", reason="Renamed")
    tests = change(keeper, named, tests=[glucose, urea, calcium], reason="Calcium")
    species = change(keeper, tests, species=[dog, cat], reason="Cats too")
    numbers = list(wellness.revisions.order_by("number").values_list("number", "reason"))
    assert numbers == [(1, "First panel"), (2, "Renamed"), (3, "Calcium"), (4, "Cats too")]
    assert [p.revision for p in (named, tests, species)] == [2, 3, 4]
    assert fresh(wellness).current_revision.number == 4
    # Each revision shows the panel as it was.
    by_number = {r.number: r.content for r in wellness.revisions.all()}
    assert by_number[1] == first.content and fresh(first).content == first.content
    assert by_number[2]["panel"]["name"] == "Dog wellness"
    assert [t["code"] for t in by_number[2]["tests"]] == ["GLU", "UREA"]
    assert [t["code"] for t in by_number[3]["tests"]] == ["CA", "GLU", "UREA"]
    assert [s["code"] for s in by_number[3]["species"]] == ["DOG"]
    assert [s["code"] for s in by_number[4]["species"]] == ["CAT", "DOG"]
    assert all(c["schema"] == SCHEMA for c in by_number.values())


def test_a_revision_names_the_tests_as_they_read_when_it_was_written(
    keeper, glucose, urea, wellness
):
    update_test(
        actor=keeper,
        test_id=glucose.pk,
        expected_revision=fresh(glucose).revision,
        reason="Renamed",
        name="Blood glucose",
    )
    # A rename of a test writes no revision of the panel by itself.
    assert wellness.revisions.count() == 1
    changed = change(keeper, wellness, name="Dog wellness")
    names = {t["code"]: t["name"] for t in changed.current_revision.content["tests"]}
    assert names == {"GLU": "Blood glucose", "UREA": "Urea"}
    earlier = wellness.revisions.get(number=1)
    assert {t["code"]: t["name"] for t in earlier.content["tests"]}["GLU"] == "Glucose"


def test_retiring_or_reactivating_a_panel_alone_writes_no_revision(keeper, glucose, wellness):
    update_test(
        actor=keeper,
        test_id=glucose.pk,
        expected_revision=fresh(glucose).revision,
        reason="Renamed",
        name="Blood glucose",
    )
    current = wellness.current_revision_id
    retired = change(keeper, wellness, is_active=False, reason="Not used")
    assert (retired.is_active, retired.revision) == (False, 2)
    assert retired.current_revision_id == current and wellness.revisions.count() == 1
    again = change(keeper, retired, is_active=True, reason="Used again")
    assert (again.is_active, again.revision) == (True, 3)
    assert again.current_revision_id == current and wellness.revisions.count() == 1
    # Retiring and renaming in one save is a change of what the panel is.
    both = change(keeper, again, is_active=False, name="Old wellness")
    assert both.current_revision.number == 2 and both.current_revision_id != current
    events = list(panel_events().order_by("occurred_at"))
    assert [e.after["panel_revision"] for e in events] == [1, 1, 1, 2]
    assert [e.after["is_active"] for e in events] == [True, False, True, False]


def test_a_save_that_changes_nothing_is_refused_with_no_revision_and_no_audit(
    keeper, glucose, urea, dog, wellness
):
    before = (PanelRevision.objects.count(), panel_events().count())
    same = (
        {},
        {"name": "Canine wellness screen"},
        {"name": "  Canine wellness screen  "},
        {"tests": [urea, glucose, glucose.pk]},
        {"species": {dog.pk}},
        {"is_active": True},
        {"name": "Canine wellness screen", "tests": [glucose.pk, urea.pk], "species": [dog]},
    )
    for data in same:
        with pytest.raises(ValidationError) as exc:
            change(keeper, wellness, **data)
        assert exc.value.messages == [NO_CHANGE], data
    assert (PanelRevision.objects.count(), panel_events().count()) == before
    assert fresh(wellness).revision == 1 and fresh(wellness).current_revision.number == 1


def test_a_stale_expected_revision_is_refused_and_nothing_changes(keeper, wellness):
    current = fresh(wellness).revision
    change(keeper, wellness, name="First rename")
    before = (PanelRevision.objects.count(), panel_events().count())
    for stale in (current, current + 5, 0):
        with pytest.raises(ValidationError) as exc:
            update_panel(
                actor=keeper,
                panel_id=wellness.pk,
                expected_revision=stale,
                reason="Late",
                name="Second rename",
            )
        assert exc.value.messages == [PANEL_CHANGED]
    with pytest.raises(ValidationError) as exc:
        update_panel(
            actor=keeper, panel_id=987654, expected_revision=1, reason="Gone", name="Nothing"
        )
    assert exc.value.messages == [PANEL_CHANGED]
    assert (PanelRevision.objects.count(), panel_events().count()) == before
    assert fresh(wellness).name == "First rename"


def test_an_update_needs_a_reason(keeper, wellness):
    for reason in ("", "   ", "\u3000", None):
        with pytest.raises(ValidationError) as exc:
            change(keeper, wellness, reason=reason, name="Renamed")
        assert "reason" in exc.value.message_dict
    assert fresh(wellness).name == "Canine wellness screen"
    changed = change(keeper, wellness, reason="  Because  ", name="Renamed")
    assert changed.current_revision.reason == "Because"


# --- What the history keeps -------------------------------------------------------------------


def test_creating_and_updating_are_audited_with_before_after_and_the_reason(
    keeper, glucose, urea, calcium, dog, cat, wellness
):
    created = AuditEvent.objects.get(action="panel.created")
    assert (created.actor_id, created.object_type, created.object_id) == (
        keeper.pk,
        "catalog.panel",
        str(wellness.pk),
    )
    assert created.reason == "First panel" and created.before == {}
    assert created.after == {
        "code": "WELLNESS",
        "name": "Canine wellness screen",
        "is_active": True,
        "tests": sorted([glucose.pk, urea.pk]),
        "species": [dog.pk],
        "panel_revision": 1,
    }
    change(
        keeper,
        wellness,
        reason="Reworked",
        name="Dog and cat wellness",
        tests=[glucose, calcium],
        species=[dog, cat],
    )
    updated = AuditEvent.objects.get(action="panel.updated")
    assert (updated.actor_id, updated.object_id, updated.reason) == (
        keeper.pk,
        str(wellness.pk),
        "Reworked",
    )
    assert updated.before == {
        "code": "WELLNESS",
        "name": "Canine wellness screen",
        "is_active": True,
        "tests": sorted([glucose.pk, urea.pk]),
        "species": [dog.pk],
    }
    assert updated.after == {
        "code": "WELLNESS",
        "name": "Dog and cat wellness",
        "is_active": True,
        "tests": sorted([glucose.pk, calcium.pk]),
        "species": sorted([dog.pk, cat.pk]),
        "panel_revision": 2,
    }


def test_the_history_of_a_panel_holds_no_personal_data(keeper, glucose, wellness):
    change(keeper, wellness, name="Renamed")
    texts = [
        json.dumps({"before": event.before, "after": event.after}) + event.reason
        for event in panel_events()
    ]
    for text in texts:
        for personal in ("Kim", "Keeper", "keeper@example", "password"):
            assert personal not in text
    for revision in PanelRevision.objects.all():
        assert "Kim" not in json.dumps(revision.content) and "@" not in json.dumps(revision.content)
    assert {key for event in panel_events() for key in event.after} == {
        "code",
        "name",
        "is_active",
        "tests",
        "species",
        "panel_revision",
    }


def test_a_refused_change_leaves_no_event_and_no_record_behind(keeper, glucose, wellness):
    before = (Panel.objects.count(), PanelRevision.objects.count(), panel_events().count())
    attempts = (
        lambda: create_panel(actor=keeper, code="NEW", name="", tests=[glucose]),
        lambda: create_panel(actor=keeper, code="NEW", name="New", tests=[]),
        lambda: create_panel(actor=keeper, code="NEW", name="New", tests=[987654]),
        lambda: create_panel(actor=keeper, code="NEW", name="New", tests=[glucose], species=[987]),
        lambda: create_panel(actor=keeper, code="WELLNESS", name="New", tests=[glucose]),
        lambda: change(keeper, wellness, name="Renamed", tests=[987654]),
        lambda: change(keeper, wellness, name="Renamed", species=[987654]),
        lambda: change(keeper, wellness, name=""),
    )
    for attempt in attempts:
        with pytest.raises(ValidationError):
            attempt()
    assert (Panel.objects.count(), PanelRevision.objects.count(), panel_events().count()) == before
    stored = fresh(wellness)
    assert (stored.name, stored.revision, named_tests(stored)) == (
        "Canine wellness screen",
        1,
        ["GLU", "UREA"],
    )


# --- Typed arguments --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad",
    ["GLU", 5, None, {1: "a"}, [True], [1.0], ["1"], [None], [[1]], (x for x in [1]), "", b"1"],
    ids=lambda value: "generator" if hasattr(value, "__next__") else repr(value),
)
def test_tests_that_are_not_a_collection_of_records_or_whole_number_ids_are_refused(
    keeper, glucose, wellness, bad
):
    with pytest.raises(ValidationError) as exc:
        create_panel(actor=keeper, code="TYPED", name="Typed", tests=bad)
    assert "tests" in exc.value.message_dict
    with pytest.raises(ValidationError) as exc:
        change(keeper, wellness, tests=bad)
    assert "tests" in exc.value.message_dict
    assert not Panel.objects.filter(code="TYPED").exists()
    assert fresh(wellness).revision == 1 and panel_events().count() == 1


@pytest.mark.parametrize("bad", ["DOG", 5, {1: "a"}, [True], [1.5], ["1"], [None], [[1]]], ids=repr)
def test_species_that_are_not_a_collection_of_records_or_whole_number_ids_are_refused(
    keeper, glucose, dog, wellness, bad
):
    with pytest.raises(ValidationError) as exc:
        create_panel(actor=keeper, code="TYPED", name="Typed", tests=[glucose], species=bad)
    assert "species" in exc.value.message_dict
    with pytest.raises(ValidationError) as exc:
        change(keeper, wellness, species=bad)
    assert "species" in exc.value.message_dict
    assert not Panel.objects.filter(code="TYPED").exists()
    assert named_species(wellness) == ["DOG"] and fresh(wellness).revision == 1


@pytest.mark.parametrize("bad", ["no", "True", 1, 0, None, [True]], ids=repr)
def test_is_active_must_be_a_boolean(keeper, wellness, bad):
    with pytest.raises(ValidationError) as exc:
        change(keeper, wellness, is_active=bad)
    assert "is_active" in exc.value.message_dict
    stored = fresh(wellness)
    assert stored.is_active and stored.revision == 1 and panel_events().count() == 1


@pytest.mark.parametrize("bad", [5, None, ["a"], b"x", True])
def test_the_name_must_be_text(keeper, glucose, wellness, bad):
    with pytest.raises(ValidationError) as exc:
        create_panel(actor=keeper, code="TYPED", name=bad, tests=[glucose])
    assert "name" in exc.value.message_dict
    with pytest.raises(ValidationError) as exc:
        change(keeper, wellness, name=bad)
    assert "name" in exc.value.message_dict
    assert not Panel.objects.filter(code="TYPED").exists()
    assert fresh(wellness).name == "Canine wellness screen"


@pytest.mark.parametrize("bad", ["1", 1.0, None, True, [1], b"1"], ids=repr)
def test_the_panel_and_its_revision_are_whole_numbers(keeper, wellness, bad):
    with pytest.raises(ValidationError) as exc:
        update_panel(
            actor=keeper, panel_id=bad, expected_revision=1, reason="Typed", name="Renamed"
        )
    assert exc.value.messages == [PANEL_CHANGED]
    with pytest.raises(ValidationError) as exc:
        update_panel(
            actor=keeper, panel_id=wellness.pk, expected_revision=bad, reason="Typed", name="New"
        )
    assert exc.value.messages == [PANEL_CHANGED]
    assert fresh(wellness).name == "Canine wellness screen" and panel_events().count() == 1


def test_an_unknown_argument_is_a_programming_error_not_a_silent_change(keeper, wellness):
    with pytest.raises(TypeError, match="surprise"):
        change(keeper, wellness, surprise=1)
    with pytest.raises(TypeError, match="revision"):
        change(keeper, wellness, revision=9, name="Renamed")
    assert fresh(wellness).revision == 1


@pytest.mark.parametrize("bad", [5, ["a"]], ids=repr)
def test_a_new_panels_code_must_be_text(keeper, glucose, bad):
    with pytest.raises(ValidationError) as exc:
        create_panel(actor=keeper, code=bad, name="Typed", tests=[glucose])
    assert "code" in exc.value.message_dict
    assert nothing_saved()


@pytest.mark.parametrize("bad", [5, ["a"]], ids=repr)
def test_the_code_given_with_an_update_must_be_text(keeper, wellness, bad):
    with pytest.raises(ValidationError) as exc:
        change(keeper, wellness, code=bad, name="Renamed")
    assert "code" in exc.value.message_dict
    assert fresh(wellness).name == "Canine wellness screen" and panel_events().count() == 1


@pytest.mark.parametrize("bad", [5, b"x"], ids=repr)
def test_the_reason_for_a_new_panel_must_be_text(keeper, glucose, bad):
    with pytest.raises(ValidationError) as exc:
        create_panel(actor=keeper, code="TYPED", name="Typed", tests=[glucose], reason=bad)
    assert "reason" in exc.value.message_dict
    assert nothing_saved()


@pytest.mark.parametrize("bad", [5, b"x"], ids=repr)
def test_the_reason_for_an_update_must_be_text(keeper, wellness, bad):
    with pytest.raises(ValidationError) as exc:
        change(keeper, wellness, reason=bad, name="Renamed")
    assert "reason" in exc.value.message_dict
    assert fresh(wellness).name == "Canine wellness screen" and panel_events().count() == 1
