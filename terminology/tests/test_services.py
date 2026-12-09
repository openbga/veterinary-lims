"""Code maps through terminology.services: who may keep them, the forms of a local code and of a
system, the overlap rule, the ends, the typed boundary, the audit trail and the isolation refusal.

Synthetic data only. Days come from `services.today()` (the `day` fixture), never from the clock
of the machine, so the tests pass at any hour.
"""

from datetime import date, datetime, timedelta

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connection, transaction

from clients.models import Client
from core.models import AuditEvent
from terminology import services
from terminology.models import CodeMap
from terminology.services import create_map, update_map

from .conftest import KEEPERS, NOT_KEEPERS

pytestmark = pytest.mark.django_db


def messages(error):
    """Every message of a ValidationError, whether it names fields or not."""
    return " ".join(error.value.messages)


def map_events(*actions):
    events = AuditEvent.objects.filter(object_type="terminology.codemap")
    return events.filter(action__in=actions) if actions else events


def revise(code_map, keeper, reason="Corrected", **data):
    return update_map(
        actor=keeper,
        map_id=code_map.pk,
        expected_revision=CodeMap.objects.get(pk=code_map.pk).revision,
        reason=reason,
        **data,
    )


# Who may keep code maps ----------------------------------------------------------------------


def new_map(actor, day, **values):
    values = {
        "local_kind": "species",
        "local_code": "DOG",
        "system": "Example terms",
        "code": "EX-1",
        "valid_from": day - timedelta(days=30),
        **values,
    }
    return create_map(actor=actor, **values)


@pytest.mark.parametrize("role", NOT_KEEPERS)
def test_a_role_that_does_not_keep_maps_cannot_add_or_correct_one(make_user, add_map, day, role):
    existing = add_map()
    actor = make_user("not-a-keeper", role)
    with pytest.raises(PermissionDenied):
        new_map(actor, day, local_code="CAT")
    # The role is asked before the reason and before the map is read.
    with pytest.raises(PermissionDenied):
        update_map(actor=actor, map_id=existing.pk, expected_revision=1, reason="", code="X")
    with pytest.raises(PermissionDenied):
        update_map(actor=actor, map_id=existing.pk, expected_revision=1, reason="r", code="X")
    assert CodeMap.objects.count() == 1
    assert existing.code == CodeMap.objects.get().code == "EX-0001"
    assert map_events().count() == 1  # the one the fixture's map made


def test_a_staff_account_without_a_role_cannot_keep_maps(make_user, add_map, day):
    existing = add_map()
    actor = make_user("no-role")
    with pytest.raises(PermissionDenied):
        new_map(actor, day, local_code="CAT")
    with pytest.raises(PermissionDenied):
        update_map(actor=actor, map_id=existing.pk, expected_revision=1, reason="r", code="X")
    assert CodeMap.objects.count() == 1


def test_a_portal_account_cannot_keep_maps_even_when_it_is_in_a_role_group(make_user, add_map, day):
    existing = add_map()
    clinic = Client.objects.create(name="Example Clinic", account_number="EXCLIN")
    plain = make_user("portal", client=clinic)
    with_role = make_user("portal-supervisor", "supervisor", "admin", client=clinic)
    for actor in (plain, with_role):
        with pytest.raises(PermissionDenied):
            new_map(actor, day, local_code="CAT")
        with pytest.raises(PermissionDenied):
            update_map(actor=actor, map_id=existing.pk, expected_revision=1, reason="r", code="X")
    assert CodeMap.objects.count() == 1


def test_a_deactivated_keeper_cannot_keep_maps(make_user, day):
    gone = make_user("gone", "supervisor", is_active=False)
    with pytest.raises(PermissionDenied):
        new_map(gone, day)
    assert not CodeMap.objects.exists()


@pytest.mark.parametrize("role", KEEPERS)
def test_the_supervisor_and_the_admin_add_and_correct_maps(make_user, day, role):
    actor = make_user("keeper-of-maps", role)
    code_map = new_map(actor, day)
    assert code_map.created_by_id == actor.pk
    changed = revise(code_map, actor, display="Dog")
    assert changed.display == "Dog" and changed.revision == 2


# The forms of a local code -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("kind", "typed", "saved"),
    [
        ("species", "DOG", "DOG"),
        ("species", "dog", "DOG"),
        ("species", "  dog  ", "DOG"),
        ("breed", "DOG / BEAGLE", "DOG/BEAGLE"),
        ("breed", "dog/beagle", "DOG/BEAGLE"),
        ("component", "cbc / wbc", "CBC/WBC"),
        ("choice_value", "pos-neg/pos", "POS-NEG/POS"),
        ("specimen_type", "serum", "SERUM"),
        ("test", "cbc", "CBC"),
        ("unit", "mmol-l", "MMOL-L"),
        ("organism", "ecoli", "ECOLI"),  # no list of organisms yet: allowed by code
    ],
)
def test_a_local_code_is_saved_in_capitals_without_spaces_around_the_slash(
    keeper, day, kind, typed, saved
):
    code_map = new_map(keeper, day, local_kind=kind, local_code=typed)
    code_map.refresh_from_db()
    assert code_map.local_code == saved
    assert code_map.local_kind == kind


@pytest.mark.parametrize("kind", ["breed", "component", "choice_value"])
def test_a_compound_kind_without_a_slash_is_refused(keeper, day, kind):
    with pytest.raises(ValidationError) as refused:
        new_map(keeper, day, local_kind=kind, local_code="DOG")
    assert "local_code" in refused.value.message_dict
    assert "slash" in messages(refused)
    assert not CodeMap.objects.exists()


@pytest.mark.parametrize("kind", ["species", "specimen_type", "test", "unit", "organism"])
def test_a_simple_kind_with_a_slash_is_refused(keeper, day, kind):
    with pytest.raises(ValidationError) as refused:
        new_map(keeper, day, local_kind=kind, local_code="DOG/BEAGLE")
    assert "local_code" in refused.value.message_dict
    assert not CodeMap.objects.exists()


@pytest.mark.parametrize("typed", ["", "   ", "DO G", "DOG!", "-DOG", "DOG/", "É"])
def test_a_malformed_local_code_is_refused_with_a_message(keeper, day, typed):
    with pytest.raises(ValidationError) as refused:
        new_map(keeper, day, local_code=typed)
    assert "local_code" in refused.value.message_dict


def test_a_kind_outside_the_list_is_refused(keeper, day):
    for kind in ("", "Species", "pet", None):
        with pytest.raises(ValidationError) as refused:
            new_map(keeper, day, local_kind=kind)
        assert "local_kind" in refused.value.message_dict


# The form of a system ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("typed", "saved"),
    [
        ("loinc", "LOINC"),
        ("LoInC", "LOINC"),
        ("  loinc  ", "LOINC"),
        ("snomed ct", "SNOMED CT"),
        ("snomed   ct", "SNOMED CT"),
        ("Snomed\tct", "SNOMED CT"),
        ("ucum", "UCUM"),
        ("Example   Terms", "Example Terms"),  # inner spaces collapsed, capitals kept
        ("  my local Set  ", "my local Set"),
    ],
)
def test_a_system_is_saved_normalised(keeper, day, typed, saved):
    code_map = new_map(keeper, day, system=typed)
    code_map.refresh_from_db()
    assert code_map.system == saved


def test_a_system_that_is_not_known_is_compared_without_capitals(keeper, day):
    first = new_map(keeper, day, system="Example Terms")
    assert first.system == "Example Terms"
    with pytest.raises(ValidationError) as refused:
        new_map(keeper, day, system="EXAMPLE terms", code="EX-2")
    assert "already has a map" in messages(refused)
    assert services.key_maps("species", "DOG", "EXAMPLE TERMS").count() == 1


def test_a_system_that_is_blank_or_not_text_is_refused(keeper, day):
    for system in ("", "   "):
        with pytest.raises(ValidationError):
            new_map(keeper, day, system=system)
    with pytest.raises(ValidationError) as refused:
        new_map(keeper, day, system=None)
    assert "system" in refused.value.message_dict


# Overlap -------------------------------------------------------------------------------------


def test_an_open_ended_map_refuses_a_later_start_of_the_same_key(keeper, day):
    new_map(keeper, day, valid_from=day - timedelta(days=30))
    with pytest.raises(ValidationError) as refused:
        new_map(keeper, day, valid_from=day + timedelta(days=10), code="EX-2")
    text = messages(refused)
    assert "Species DOG" in text and "EX-1" in text and "in use on some of these days" in text
    assert CodeMap.objects.count() == 1


def test_a_map_added_before_an_open_ended_one_that_it_runs_into_is_refused(keeper, day):
    new_map(keeper, day, valid_from=day + timedelta(days=10))
    with pytest.raises(ValidationError):
        new_map(
            keeper,
            day,
            valid_from=day + timedelta(days=1),
            valid_to=day + timedelta(days=11),
            code="EX-2",
        )
    with pytest.raises(ValidationError):  # open-ended on both sides
        new_map(keeper, day, valid_from=day + timedelta(days=1), code="EX-3")


def test_a_map_inside_another_maps_days_is_refused(keeper, day):
    new_map(
        keeper,
        day,
        valid_from=day - timedelta(days=30),
        valid_to=day + timedelta(days=30),
    )
    with pytest.raises(ValidationError):
        new_map(
            keeper,
            day,
            valid_from=day - timedelta(days=5),
            valid_to=day + timedelta(days=5),
            code="EX-2",
        )


def test_ranges_that_touch_do_not_overlap(keeper, day):
    middle = day + timedelta(days=10)
    earlier = new_map(keeper, day, valid_from=day - timedelta(days=30), valid_to=middle)
    later = new_map(keeper, day, valid_from=middle, code="EX-2")
    assert services.overlaps(earlier, later) is False
    assert services.overlaps(later, earlier) is False
    assert CodeMap.objects.count() == 2


def test_ranges_that_touch_are_allowed_in_either_order_of_adding(keeper, day):
    middle = day + timedelta(days=10)
    new_map(keeper, day, valid_from=middle, code="EX-2")
    new_map(keeper, day, valid_from=day - timedelta(days=30), valid_to=middle)
    assert CodeMap.objects.count() == 2


def test_other_keys_do_not_overlap(keeper, day):
    new_map(keeper, day)
    new_map(keeper, day, system="Another system", code="EX-2")  # another system
    new_map(keeper, day, local_code="CAT", code="EX-3")  # another record
    new_map(keeper, day, local_kind="test", local_code="DOG", code="EX-4")  # another kind
    assert CodeMap.objects.count() == 4


def test_a_withdrawn_map_overlaps_nothing(keeper, day):
    """An end equal to the first day (reachable only by moving the end of a map not yet in use)
    makes a map that is in use on no day."""
    start = day + timedelta(days=5)
    withdrawn = new_map(keeper, day, valid_from=start, code="EX-1")
    withdrawn = revise(withdrawn, keeper, valid_to=start)
    assert withdrawn.valid_to == withdrawn.valid_from == start
    assert services.status(withdrawn)[0] == "ended"
    assert services.status(withdrawn)[1] == "Never in use"
    # Another map of the key may be in use on the withdrawn one's day, and before and after it.
    covering = new_map(keeper, day, valid_from=day - timedelta(days=1), code="EX-2")
    assert services.overlaps(withdrawn, covering) is False
    assert services.overlaps(covering, withdrawn) is False
    assert CodeMap.objects.count() == 2


def test_a_second_map_from_the_same_day_is_refused_with_a_message(keeper, day):
    new_map(keeper, day, valid_from=day - timedelta(days=30))
    with pytest.raises(ValidationError) as refused:
        new_map(keeper, day, valid_from=day - timedelta(days=30), code="EX-2")
    assert refused.value.messages  # overlap, said before the unique rule is reached
    assert CodeMap.objects.count() == 1


def test_the_unique_key_and_first_day_is_refused_with_a_message_not_a_database_error(keeper, day):
    """The one case the overlap check lets through to the unique rule: a withdrawn map has the
    same first day (lower(system) compared)."""
    start = day + timedelta(days=5)
    withdrawn = new_map(keeper, day, valid_from=start, system="Example Terms")
    revise(withdrawn, keeper, valid_to=start)
    with pytest.raises(ValidationError) as refused:
        new_map(keeper, day, valid_from=start, system="EXAMPLE TERMS", code="EX-2")
    assert "already has a map in this system from that day" in messages(refused)
    assert CodeMap.objects.count() == 1


def test_a_refused_map_leaves_no_row_and_no_audit_event(keeper, day):
    new_map(keeper, day)
    before = map_events().count()
    with pytest.raises(ValidationError):
        new_map(keeper, day, valid_from=day, code="EX-2")
    assert CodeMap.objects.count() == 1
    assert map_events().count() == before


# Values --------------------------------------------------------------------------------------


def test_text_is_trimmed_and_the_code_kept_as_typed(keeper, day):
    code_map = new_map(
        keeper, day, code="  Ab-12.x  ", display="  A display  ", system_release=" r1 ", note=" n "
    )
    code_map.refresh_from_db()
    assert (code_map.code, code_map.display, code_map.system_release, code_map.note) == (
        "Ab-12.x",
        "A display",
        "r1",
        "n",
    )


def test_text_too_long_or_that_does_not_print_is_refused(keeper, day):
    with pytest.raises(ValidationError) as refused:
        new_map(keeper, day, code="x" * 101)
    assert "code" in refused.value.message_dict
    with pytest.raises(ValidationError) as refused:
        new_map(keeper, day, display="a\tb")
    assert "display" in refused.value.message_dict
    with pytest.raises(ValidationError) as refused:
        new_map(keeper, day, system_release="1.0\u200b")
    assert "system_release" in refused.value.message_dict
    with pytest.raises(ValidationError) as refused:
        new_map(keeper, day, code="   ")
    assert "code" in refused.value.message_dict
    assert not CodeMap.objects.exists()


def test_the_first_day_is_required_and_the_end_comes_after_it(keeper, day):
    with pytest.raises(ValidationError) as refused:
        new_map(keeper, day, valid_from=None)
    assert "valid_from" in refused.value.message_dict
    for end in (day - timedelta(days=30), day - timedelta(days=31)):
        with pytest.raises(ValidationError) as refused:
            new_map(keeper, day, valid_from=day - timedelta(days=30), valid_to=end)
        assert refused.value.message_dict == {"valid_to": [services.ENDS_BEFORE]}


def test_a_map_added_with_both_days_in_the_past_is_accepted(keeper, day):
    old = new_map(
        keeper, day, valid_from=day - timedelta(days=60), valid_to=day - timedelta(days=30)
    )
    assert services.status(old)[0] == "ended"
    assert CodeMap.objects.count() == 1


# The typed boundary --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad",
    [
        datetime(2030, 1, 1, 12, 0),
        "2030-01-01",
        20300101,
        1.5,
    ],
    ids=["datetime", "string", "int", "float"],
)
def test_a_first_day_or_end_that_is_not_a_date_is_a_type_error(keeper, day, bad):
    with pytest.raises(TypeError):
        new_map(keeper, day, valid_from=bad)
    with pytest.raises(TypeError):
        new_map(keeper, day, valid_to=bad)
    existing = new_map(keeper, day)
    with pytest.raises(TypeError):
        update_map(actor=keeper, map_id=existing.pk, expected_revision=1, reason="r", valid_to=bad)
    assert CodeMap.objects.count() == 1


@pytest.mark.parametrize("bad", [1, 0, "yes", "", None, 1.0])
def test_a_flag_that_is_not_a_boolean_is_a_type_error(keeper, day, bad):
    with pytest.raises(TypeError):
        new_map(keeper, day, is_demo=bad)
    assert not CodeMap.objects.exists()


@pytest.mark.parametrize("bad", [True, False, "1", 1.0, None, b"1"])
def test_a_revision_that_is_not_a_whole_number_is_a_type_error(keeper, add_map, bad):
    existing = add_map()
    with pytest.raises(TypeError):
        update_map(actor=keeper, map_id=existing.pk, expected_revision=bad, reason="r", code="X")
    existing.refresh_from_db()
    assert existing.revision == 1 and existing.code == "EX-0001"


@pytest.mark.parametrize("name", ["code", "display", "system_release", "note", "reason"])
def test_text_that_is_not_text_is_a_type_error(keeper, add_map, day, name):
    with pytest.raises(TypeError):
        new_map(keeper, day, local_code="CAT", **{name: 5})
    existing = add_map()
    data = {"reason": "r", "code": "OTHER"}
    data[name] = 5
    with pytest.raises(TypeError):
        update_map(actor=keeper, map_id=existing.pk, expected_revision=1, **data)


def test_a_boolean_true_demo_flag_is_stored_and_audited(keeper, day):
    code_map = new_map(keeper, day, is_demo=True)
    code_map.refresh_from_db()
    assert code_map.is_demo is True
    assert map_events("codemap.created").get().after["is_demo"] is True


# Correcting a map ----------------------------------------------------------------------------


def test_a_correction_changes_the_text_and_the_revision(add_map, keeper):
    code_map = add_map()
    changed = update_map(
        actor=keeper,
        map_id=code_map.pk,
        expected_revision=1,
        reason="Checked against the release",
        code="EX-0002",
        display="Dog",
        system_release="2026",
        note="n",
    )
    changed.refresh_from_db()
    assert (changed.code, changed.display, changed.system_release, changed.note) == (
        "EX-0002",
        "Dog",
        "2026",
        "n",
    )
    assert changed.revision == 2
    assert changed.local_code == "DOG" and changed.valid_from == code_map.valid_from


def test_a_stale_revision_is_refused_and_writes_nothing(add_map, keeper):
    code_map = add_map()
    revise(code_map, keeper, display="First")
    with pytest.raises(ValidationError) as refused:
        update_map(
            actor=keeper, map_id=code_map.pk, expected_revision=1, reason="r", display="Second"
        )
    assert refused.value.messages == [services.MAP_CHANGED]
    code_map.refresh_from_db()
    assert code_map.display == "First" and code_map.revision == 2
    assert map_events("codemap.updated").count() == 1
    with pytest.raises(ValidationError):  # a revision from the future is no better
        update_map(
            actor=keeper, map_id=code_map.pk, expected_revision=99, reason="r", display="Third"
        )


def test_a_save_that_changes_nothing_is_refused(add_map, keeper):
    code_map = add_map(display="Dog", valid_to=services.today() + timedelta(days=20))
    same = {
        "code": code_map.code,
        "display": "  Dog ",  # the same once trimmed
        "system_release": "",
        "note": "",
        "valid_to": code_map.valid_to,
    }
    with pytest.raises(ValidationError) as refused:
        update_map(actor=keeper, map_id=code_map.pk, expected_revision=1, reason="r", **same)
    assert refused.value.messages == [services.NO_CHANGE]
    with pytest.raises(ValidationError) as refused:
        update_map(actor=keeper, map_id=code_map.pk, expected_revision=1, reason="r")
    assert refused.value.messages == [services.NO_CHANGE]
    code_map.refresh_from_db()
    assert code_map.revision == 1
    assert map_events("codemap.updated").count() == 0


def test_a_reason_is_required(add_map, keeper):
    code_map = add_map()
    for reason in ("", "   ", None):
        with pytest.raises(ValidationError) as refused:
            update_map(
                actor=keeper,
                map_id=code_map.pk,
                expected_revision=1,
                reason=reason,
                display="Dog",
            )
        assert refused.value.message_dict == {"reason": [services.REASON_REQUIRED]}
    code_map.refresh_from_db()
    assert code_map.display == "" and code_map.revision == 1


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("local_kind", "unit"),
        ("local_code", "CAT"),
        ("system", "Another system"),
        ("valid_from", date(2020, 1, 1)),
        ("is_demo", True),
        ("revision", 5),
        ("id", 5),
        ("created_by", None),
        ("created_at", None),
        ("nothing_of_the_kind", "x"),
    ],
)
def test_what_a_map_points_at_cannot_be_changed(add_map, keeper, name, value):
    code_map = add_map()
    with pytest.raises(ValidationError) as refused:
        update_map(
            actor=keeper,
            map_id=code_map.pk,
            expected_revision=1,
            reason="r",
            display="Dog",
            **{name: value},
        )
    assert refused.value.messages == [services.FIXED]
    code_map.refresh_from_db()
    assert code_map.display == "" and code_map.revision == 1


def test_a_map_that_does_not_exist_is_not_found(add_map, keeper):
    code_map = add_map()
    with pytest.raises(CodeMap.DoesNotExist):
        update_map(
            actor=keeper,
            map_id=code_map.pk + 1_000_000,
            expected_revision=1,
            reason="r",
            display="x",
        )


def test_text_too_long_in_a_correction_is_refused(add_map, keeper):
    code_map = add_map()
    with pytest.raises(ValidationError) as refused:
        update_map(
            actor=keeper,
            map_id=code_map.pk,
            expected_revision=1,
            reason="r",
            display="d" * 256,
        )
    assert "display" in refused.value.message_dict
    with pytest.raises(ValidationError):
        update_map(actor=keeper, map_id=code_map.pk, expected_revision=1, reason="r", code="")


# Ends ----------------------------------------------------------------------------------------


def test_an_end_today_is_allowed(add_map, keeper, day):
    code_map = add_map()
    ended = revise(code_map, keeper, valid_to=day)
    ended.refresh_from_db()
    assert ended.valid_to == day
    assert services.status(ended)[0] == "ended"
    assert not services.in_use_on(ended, day)
    assert services.in_use_on(ended, day - timedelta(days=1))


def test_an_end_in_the_future_is_allowed_and_can_move_while_not_reached(add_map, keeper, day):
    code_map = add_map()
    ended = revise(code_map, keeper, valid_to=day + timedelta(days=10))
    assert ended.valid_to == day + timedelta(days=10)
    moved = revise(ended, keeper, valid_to=day + timedelta(days=20))
    assert moved.valid_to == day + timedelta(days=20)
    earlier = revise(moved, keeper, valid_to=day + timedelta(days=5))
    assert earlier.valid_to == day + timedelta(days=5)
    assert earlier.revision == 4


def test_an_end_in_the_past_is_refused(add_map, keeper, day):
    code_map = add_map()
    with pytest.raises(ValidationError) as refused:
        revise(code_map, keeper, valid_to=day - timedelta(days=1))
    assert refused.value.message_dict == {"valid_to": [services.END_PAST]}
    code_map.refresh_from_db()
    assert code_map.valid_to is None and code_map.revision == 1


def test_an_end_before_the_first_day_is_refused(add_map, keeper, day):
    start = day + timedelta(days=10)
    code_map = add_map(valid_from=start)
    with pytest.raises(ValidationError) as refused:
        revise(code_map, keeper, valid_to=start - timedelta(days=1))
    assert refused.value.message_dict == {
        "valid_to": [services.END_BEFORE_START.format(day=f"{start:%Y-%m-%d}")]
    }
    code_map.refresh_from_db()
    assert code_map.valid_to is None


def test_an_end_on_the_first_day_withdraws_a_map_not_yet_in_use(add_map, keeper, day):
    start = day + timedelta(days=10)
    code_map = add_map(valid_from=start)
    withdrawn = revise(code_map, keeper, valid_to=start)
    assert withdrawn.valid_to == start
    assert services.status(withdrawn, day) == ("ended", "Never in use")


def test_an_end_that_has_been_reached_cannot_move(add_map, keeper, day):
    reached = add_map(valid_from=day - timedelta(days=30), valid_to=day)
    for end in (day + timedelta(days=5), day - timedelta(days=1), None):
        with pytest.raises(ValidationError) as refused:
            revise(reached, keeper, valid_to=end)
        assert refused.value.message_dict == {"valid_to": [services.ALREADY_ENDED]}
    past = add_map(
        local_code="CAT", valid_from=day - timedelta(days=60), valid_to=day - timedelta(days=10)
    )
    with pytest.raises(ValidationError) as refused:
        revise(past, keeper, valid_to=day + timedelta(days=5))
    assert refused.value.message_dict == {"valid_to": [services.ALREADY_ENDED]}
    # The rest of an ended map can still be corrected, with its end left as it is.
    corrected = revise(reached, keeper, display="Dog", valid_to=reached.valid_to)
    assert corrected.display == "Dog" and corrected.valid_to == day


def test_an_end_cannot_be_removed(add_map, keeper, day):
    code_map = add_map(valid_to=day + timedelta(days=10))
    with pytest.raises(ValidationError) as refused:
        revise(code_map, keeper, valid_to=None)
    assert refused.value.message_dict == {"valid_to": [services.END_REMOVED]}
    code_map.refresh_from_db()
    assert code_map.valid_to == day + timedelta(days=10)


def test_leaving_the_end_out_of_a_correction_keeps_it(add_map, keeper, day):
    code_map = add_map(valid_to=day + timedelta(days=10))
    corrected = revise(code_map, keeper, display="Dog")
    assert corrected.valid_to == day + timedelta(days=10)


def test_moving_an_end_later_into_a_later_map_is_refused(add_map, keeper, day):
    boundary = day + timedelta(days=10)
    first = add_map(valid_from=day - timedelta(days=30), valid_to=boundary)
    add_map(valid_from=boundary, code="EX-2")
    with pytest.raises(ValidationError) as refused:
        revise(first, keeper, valid_to=boundary + timedelta(days=1))
    assert "EX-2" in messages(refused) and "already has a map" in messages(refused)
    first.refresh_from_db()
    assert first.valid_to == boundary and first.revision == 1
    # Moving it earlier, away from the later map, is fine.
    earlier = revise(first, keeper, valid_to=boundary - timedelta(days=3))
    assert earlier.valid_to == boundary - timedelta(days=3)


def test_a_refused_end_leaves_no_audit_event(add_map, keeper, day):
    code_map = add_map()
    with pytest.raises(ValidationError):
        revise(code_map, keeper, valid_to=day - timedelta(days=1))
    assert not map_events("codemap.updated").exists()


# The audit trail -----------------------------------------------------------------------------


def test_an_added_map_is_audited_with_its_values_actor_and_reason(keeper, day):
    start = day - timedelta(days=30)
    end = day + timedelta(days=30)
    code_map = new_map(
        keeper,
        day,
        code="EX-9",
        display="Dog",
        system_release="2026",
        note="a note",
        valid_from=start,
        valid_to=end,
        reason="Loaded from the licence's list",
    )
    event = map_events("codemap.created").get()
    assert event.actor == keeper
    assert event.object_id == str(code_map.pk)
    assert event.reason == "Loaded from the licence's list"
    assert event.before == {}
    after = event.after
    assert after["local_kind"] == "species" and after["local_code"] == "DOG"
    assert after["system"] == "Example terms" and after["code"] == "EX-9"
    assert after["display"] == "Dog" and after["system_release"] == "2026"
    assert after["note"] == "a note"
    assert after["valid_from"] == start.isoformat() and isinstance(after["valid_from"], str)
    assert after["valid_to"] == end.isoformat() and isinstance(after["valid_to"], str)
    assert after["is_demo"] is False
    assert after["revision"] == 1


def test_an_open_ended_map_is_audited_with_no_end(keeper, day):
    new_map(keeper, day)
    assert map_events("codemap.created").get().after["valid_to"] is None


def test_a_correction_is_audited_with_before_after_actor_and_reason(
    add_map, make_user, keeper, day
):
    other = make_user("other-keeper", "admin")
    code_map = add_map(display="Dog")
    end = day + timedelta(days=10)
    update_map(
        actor=other,
        map_id=code_map.pk,
        expected_revision=1,
        reason="Release 2 renamed it",
        display="Canine",
        valid_to=end,
    )
    event = map_events("codemap.updated").get()
    assert event.actor == other
    assert event.object_id == str(code_map.pk)
    assert event.reason == "Release 2 renamed it"
    assert event.before["display"] == "Dog" and event.after["display"] == "Canine"
    assert event.before["valid_to"] is None
    assert event.after["valid_to"] == end.isoformat()
    assert event.before["revision"] == 1 and event.after["revision"] == 2
    assert event.before["is_demo"] is False and event.after["is_demo"] is False
    assert event.after["valid_from"] == code_map.valid_from.isoformat()


def test_every_change_writes_exactly_one_event(add_map, keeper, day):
    code_map = add_map()
    revise(code_map, keeper, display="a")
    revise(code_map, keeper, display="b")
    assert map_events("codemap.created").count() == 1
    assert map_events("codemap.updated").count() == 2
    assert map_events().count() == 3


def test_a_demonstration_map_is_marked_in_the_audit_trail(keeper, day):
    code_map = new_map(keeper, day, is_demo=True)
    revise(code_map, keeper, display="x")
    assert all(event.after["is_demo"] is True for event in map_events())
    assert map_events("codemap.updated").get().before["is_demo"] is True


# The isolation refusal -----------------------------------------------------------------------


@pytest.mark.django_db(transaction=True)
def test_adding_a_map_at_repeatable_read_is_refused(make_user, day):
    actor = make_user("keeper", "supervisor")
    with pytest.raises(ValidationError) as refused:
        with transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
            new_map(actor, day)
    assert refused.value.messages == [services.ISOLATION]
    assert not CodeMap.objects.exists()


@pytest.mark.django_db(transaction=True)
def test_correcting_a_map_at_repeatable_read_is_refused(make_user, day):
    actor = make_user("keeper", "supervisor")
    code_map = new_map(actor, day)
    with pytest.raises(ValidationError) as refused:
        with transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
            update_map(
                actor=actor, map_id=code_map.pk, expected_revision=1, reason="r", display="x"
            )
    assert refused.value.messages == [services.ISOLATION]
    code_map.refresh_from_db()
    assert code_map.display == "" and code_map.revision == 1


@pytest.mark.django_db(transaction=True)
def test_serializable_is_refused_too(make_user, day):
    actor = make_user("keeper", "supervisor")
    with pytest.raises(ValidationError) as refused:
        with transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute("SET TRANSACTION ISOLATION LEVEL SERIALIZABLE")
            new_map(actor, day)
    assert refused.value.messages == [services.ISOLATION]


def test_read_committed_inside_a_larger_transaction_is_fine(keeper, day):
    with transaction.atomic():
        new_map(keeper, day)
        new_map(keeper, day, local_code="CAT", code="EX-2")
    assert CodeMap.objects.count() == 2


# today() -------------------------------------------------------------------------------------


def test_today_is_the_laboratorys_day_whatever_zone_is_active():
    from django.utils import timezone

    expected = services.today()
    with timezone.override("Pacific/Kiritimati"):
        assert services.today() == expected
    with timezone.override("Pacific/Pago_Pago"):
        assert services.today() == expected
