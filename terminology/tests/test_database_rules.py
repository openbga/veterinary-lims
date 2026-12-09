"""The rules of migration 0001, as the database enforces them whatever path makes the change:
raw SQL, queryset.update, a model's delete. Each test goes through `connection.cursor()`.

Dates are taken from the database's own UTC date, (now() AT TIME ZONE 'UTC')::date, the date its
trigger decides from, never from the clock of the machine running the tests, so every test passes
at any hour. Synthetic data only.
"""

from datetime import timedelta

import pytest
from django.db import DatabaseError, IntegrityError, connection, transaction

from terminology.models import CodeMap

pytestmark = pytest.mark.django_db

NEVER_CHANGES = "never change once saved"
COLUMNS = (
    "local_kind",
    "local_code",
    "system",
    "code",
    "display",
    "system_release",
    "valid_from",
    "valid_to",
    "note",
    "is_demo",
    "revision",
    "created_by_id",
)


def scalar(sql, params=()):
    with connection.cursor() as cursor:
        cursor.execute(sql, params)
        return cursor.fetchone()[0]


def utc_today():
    return scalar("SELECT (now() AT TIME ZONE 'UTC')::date")


def run(sql, params=()):
    with connection.cursor() as cursor:
        cursor.execute(sql, params)
        return cursor.rowcount


def insert(creator, **given):
    """A raw INSERT of a map. Defaults: an open-ended species map from 30 days before the
    database's UTC date."""
    values = {
        "local_kind": "species",
        "local_code": "DOG",
        "system": "Example terms",
        "code": "EX-1",
        "display": "",
        "system_release": "",
        "valid_from": utc_today() - timedelta(days=30),
        "valid_to": None,
        "note": "",
        "is_demo": False,
        "revision": 1,
        "created_by_id": creator.pk,
        **given,
    }
    marks = ", ".join(["%s"] * len(COLUMNS))
    return scalar(
        f"INSERT INTO terminology_codemap ({', '.join(COLUMNS)}, created_at) "
        f"VALUES ({marks}, now()) RETURNING id",
        [values[name] for name in COLUMNS],
    )


def refused(sql, params=(), *, match, error=IntegrityError):
    with pytest.raises(error, match=match), transaction.atomic():
        run(sql, params)


def row(pk):
    return CodeMap.objects.get(pk=pk)


@pytest.fixture
def mapped(keeper):
    """An open-ended map in use since 30 days before the database's UTC date."""
    return insert(keeper)


# What never changes --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("column", "value"),
    [
        ("id", "id + 1000000"),
        ("local_kind", "'test'"),
        ("local_code", "'CAT'"),
        ("system", "'Another system'"),
        ("valid_from", "valid_from - 1"),
        ("is_demo", "NOT is_demo"),
        ("created_at", "created_at + interval '1 day'"),
    ],
)
def test_what_a_map_points_at_never_changes_through_raw_sql(mapped, column, value):
    before = list(CodeMap.objects.values())
    refused(f"UPDATE terminology_codemap SET {column} = {value}", match=NEVER_CHANGES)
    assert list(CodeMap.objects.values()) == before


def test_the_creator_never_changes(mapped, make_user):
    other = make_user("other", "supervisor")
    refused("UPDATE terminology_codemap SET created_by_id = %s", [other.pk], match=NEVER_CHANGES)
    assert row(mapped).created_by.username == "keeper"


def test_an_id_never_changes_whatever_the_new_id_is(mapped):
    """No path changes a map's id, so audit events and anything else that names it stay true."""
    pk = mapped
    for new in (pk + 1, pk + 1000, 1, 0, -1):
        refused("UPDATE terminology_codemap SET id = %s", [new], match=NEVER_CHANGES)
    assert CodeMap.objects.get().pk == pk
    # Writing the same id again is not a change.
    assert run("UPDATE terminology_codemap SET id = id, revision = revision + 1") == 1


def test_an_id_does_not_change_through_the_orm_either(mapped):
    code_map = row(mapped)
    with pytest.raises(IntegrityError, match=NEVER_CHANGES), transaction.atomic():
        CodeMap.objects.filter(pk=mapped).update(id=mapped + 1_000_000)
    with pytest.raises(IntegrityError, match=NEVER_CHANGES), transaction.atomic():
        CodeMap.objects.filter(pk=mapped).update(local_code="CAT")
    code_map.refresh_from_db()
    assert code_map.pk == mapped and code_map.local_code == "DOG"


def test_no_map_is_ever_deleted(mapped):
    refused("DELETE FROM terminology_codemap", match="never deleted")
    refused("DELETE FROM terminology_codemap WHERE id = %s", [mapped], match="never deleted")
    with pytest.raises(IntegrityError, match="never deleted"), transaction.atomic():
        row(mapped).delete()
    with pytest.raises(IntegrityError, match="never deleted"), transaction.atomic():
        CodeMap.objects.filter(pk=mapped).delete()
    assert CodeMap.objects.filter(pk=mapped).exists()


def test_a_code_display_release_note_and_revision_can_be_corrected(mapped):
    run(
        "UPDATE terminology_codemap SET code = 'EX-2', display = 'Dog', "
        "system_release = '2026', note = 'checked', revision = revision + 1"
    )
    code_map = row(mapped)
    assert (code_map.code, code_map.display, code_map.system_release, code_map.note) == (
        "EX-2",
        "Dog",
        "2026",
        "checked",
    )
    assert code_map.revision == 2
    # Writing a fixed column with the value it has is not a change.
    run("UPDATE terminology_codemap SET local_code = local_code, system = system")


# Ends ----------------------------------------------------------------------------------------


def test_an_end_once_given_is_never_removed(keeper):
    pk = insert(keeper, valid_to=utc_today() + timedelta(days=30))
    refused("UPDATE terminology_codemap SET valid_to = NULL", match="never removed")
    assert row(pk).valid_to == utc_today() + timedelta(days=30)
    far = insert(keeper, local_code="CAT", valid_to=utc_today() + timedelta(days=400))
    refused(
        "UPDATE terminology_codemap SET valid_to = NULL WHERE id = %s", [far], match="never removed"
    )


def test_an_end_can_be_given_to_a_map_that_has_none(mapped):
    end = utc_today() + timedelta(days=10)
    run("UPDATE terminology_codemap SET valid_to = %s", [end])
    assert row(mapped).valid_to == end


@pytest.mark.parametrize("offset", [1, 0, -1, -30])
def test_an_end_within_a_day_of_the_utc_date_or_past_no_longer_moves(keeper, offset):
    pk = insert(keeper, valid_to=utc_today() + timedelta(days=offset))
    for new in (offset + 10, offset + 100):
        refused(
            "UPDATE terminology_codemap SET valid_to = %s",
            [utc_today() + timedelta(days=new)],
            match="no longer moves",
        )
    refused(
        "UPDATE terminology_codemap SET valid_to = %s",
        [utc_today() + timedelta(days=offset - 1)],
        match="no longer moves",
    )
    assert row(pk).valid_to == utc_today() + timedelta(days=offset)


def test_an_end_two_days_ahead_of_the_utc_date_still_moves(keeper):
    pk = insert(keeper, valid_to=utc_today() + timedelta(days=2))
    new = utc_today() + timedelta(days=20)
    run("UPDATE terminology_codemap SET valid_to = %s", [new])
    assert row(pk).valid_to == new
    earlier = utc_today() + timedelta(days=3)
    run("UPDATE terminology_codemap SET valid_to = %s", [earlier])
    assert row(pk).valid_to == earlier


@pytest.mark.parametrize("offset", [-2, -3, -400])
def test_an_end_earlier_than_the_utc_date_minus_one_is_refused(mapped, offset):
    refused(
        "UPDATE terminology_codemap SET valid_to = %s",
        [utc_today() + timedelta(days=offset)],
        match="not set earlier than yesterday",
    )
    assert row(mapped).valid_to is None


@pytest.mark.parametrize("offset", [-1, 0, 1])
def test_an_end_on_the_utc_date_minus_one_or_later_is_accepted(mapped, offset):
    end = utc_today() + timedelta(days=offset)
    run("UPDATE terminology_codemap SET valid_to = %s", [end])
    assert row(mapped).valid_to == end


def test_a_map_inserted_with_both_days_past_is_accepted(keeper):
    """It adds an answer for days gone and rewrites none: the database has no objection."""
    start = utc_today() - timedelta(days=100)
    pk = insert(keeper, valid_from=start, valid_to=start + timedelta(days=20))
    assert row(pk).valid_to == start + timedelta(days=20)


def test_a_change_other_than_the_end_of_an_ended_map_is_still_allowed(keeper):
    pk = insert(
        keeper,
        valid_from=utc_today() - timedelta(days=100),
        valid_to=utc_today() - timedelta(days=50),
    )
    run("UPDATE terminology_codemap SET display = 'Dog', note = 'n'")
    assert row(pk).display == "Dog"


# Overlap -------------------------------------------------------------------------------------


def test_a_raw_insert_that_overlaps_a_map_of_the_same_key_is_refused(mapped, keeper):
    with pytest.raises(IntegrityError, match="in use on some of the same days"):
        with transaction.atomic():
            insert(keeper, valid_from=utc_today() + timedelta(days=10), code="EX-2")
    assert CodeMap.objects.count() == 1


def test_the_overlap_check_ignores_the_capitals_of_the_system(mapped, keeper):
    for system in ("EXAMPLE TERMS", "example terms", "ExAmPlE tErMs"):
        with pytest.raises(IntegrityError, match="in use on some of the same days"):
            with transaction.atomic():
                insert(keeper, system=system, valid_from=utc_today() + timedelta(days=10))
    assert CodeMap.objects.count() == 1


def test_a_different_system_record_or_kind_does_not_overlap(mapped, keeper):
    insert(keeper, system="Another system", code="EX-2")
    insert(keeper, local_code="CAT", code="EX-3")
    insert(keeper, local_kind="test", code="EX-4")
    assert CodeMap.objects.count() == 4


def test_a_system_that_differs_by_a_space_is_another_system(mapped, keeper):
    insert(keeper, system="Example  terms", code="EX-2")
    assert CodeMap.objects.count() == 2


def test_maps_that_touch_do_not_overlap(keeper):
    middle = utc_today() + timedelta(days=10)
    insert(keeper, valid_from=utc_today() - timedelta(days=30), valid_to=middle)
    insert(keeper, valid_from=middle, code="EX-2")
    assert CodeMap.objects.count() == 2
    with pytest.raises(IntegrityError, match="in use on some of the same days"):
        with transaction.atomic():
            insert(keeper, valid_from=middle - timedelta(days=1), code="EX-3")


def test_a_withdrawn_map_overlaps_nothing_and_nothing_overlaps_it(keeper):
    start = utc_today() + timedelta(days=5)
    insert(keeper, valid_from=start - timedelta(days=40))  # open-ended, covers `start`
    withdrawn = insert(keeper, valid_from=start, valid_to=start, code="EX-2")
    assert row(withdrawn).valid_to == row(withdrawn).valid_from
    # And a map added over the withdrawn one's day is not refused by it either.
    other = "Other system"
    gone = insert(keeper, system=other, valid_from=start, valid_to=start, code="EX-3")
    insert(keeper, system=other, valid_from=start - timedelta(days=1), code="EX-4")
    assert CodeMap.objects.filter(pk=gone).exists()


def test_a_raw_update_that_would_overlap_is_refused(keeper):
    middle = utc_today() + timedelta(days=10)
    first = insert(keeper, valid_from=utc_today() - timedelta(days=30), valid_to=middle)
    insert(keeper, valid_from=middle, code="EX-2")
    with pytest.raises(IntegrityError, match="in use on some of the same days"):
        with transaction.atomic():
            run(
                "UPDATE terminology_codemap SET valid_to = %s WHERE id = %s",
                [middle + timedelta(days=5), first],
            )
    assert row(first).valid_to == middle
    # Moving it earlier is fine, and so is correcting the other map.
    run(
        "UPDATE terminology_codemap SET valid_to = %s WHERE id = %s",
        [middle - timedelta(days=3), first],
    )


def test_a_map_does_not_overlap_itself_when_corrected(mapped):
    run("UPDATE terminology_codemap SET display = 'Dog'")
    run("UPDATE terminology_codemap SET valid_to = %s", [utc_today() + timedelta(days=9)])
    assert CodeMap.objects.count() == 1


def test_the_same_first_day_with_the_systems_capitals_changed_is_refused(keeper):
    """Another map of the key from the same first day: refused by the overlap rule when it is in
    use, and by the unique rule when it is withdrawn (the overlap rule skips those)."""
    start = utc_today() + timedelta(days=5)
    insert(keeper, valid_from=start, valid_to=start)
    with pytest.raises(IntegrityError, match="codemap_key_first_day"):
        with transaction.atomic():
            insert(keeper, system="EXAMPLE TERMS", valid_from=start, code="EX-2")
    with pytest.raises(IntegrityError):
        with transaction.atomic():
            insert(keeper, system="EXAMPLE TERMS", valid_from=start, valid_to=start, code="EX-3")
    assert CodeMap.objects.count() == 1


# Isolation -----------------------------------------------------------------------------------


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("level", ["REPEATABLE READ", "SERIALIZABLE"])
def test_the_trigger_refuses_an_insert_at_a_stricter_isolation(make_user, level):
    keeper = make_user("keeper", "supervisor")
    with pytest.raises(IntegrityError, match="only at READ COMMITTED"):
        with transaction.atomic():
            run(f"SET TRANSACTION ISOLATION LEVEL {level}")
            insert(keeper)
    assert not CodeMap.objects.exists()


@pytest.mark.django_db(transaction=True)
def test_the_trigger_refuses_an_end_moved_at_a_stricter_isolation(make_user):
    keeper = make_user("keeper", "supervisor")
    pk = insert(keeper)
    with pytest.raises(IntegrityError, match="only at READ COMMITTED"):
        with transaction.atomic():
            run("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
            run("UPDATE terminology_codemap SET valid_to = %s", [utc_today() + timedelta(days=9)])
    assert row(pk).valid_to is None


@pytest.mark.django_db(transaction=True)
def test_the_trigger_accepts_read_committed_and_read_uncommitted(make_user):
    keeper = make_user("keeper", "supervisor")
    with transaction.atomic():
        run("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
        insert(keeper)
    with transaction.atomic():
        run("SET TRANSACTION ISOLATION LEVEL READ UNCOMMITTED")  # run as READ COMMITTED
        insert(keeper, local_code="CAT")
    assert CodeMap.objects.count() == 2


# Constraints ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("overrides", "constraint"),
    [
        ({"local_kind": "pet"}, "codemap_local_kind"),
        ({"local_kind": "Species"}, "codemap_local_kind"),
        ({"local_kind": ""}, "codemap_local_kind"),
        ({"local_code": "dog"}, "codemap_local_code_format"),
        ({"local_code": "Dog"}, "codemap_local_code_format"),
        ({"local_code": ""}, "codemap_local_code_format"),
        ({"local_code": "DO G"}, "codemap_local_code_format"),
        ({"local_code": "-DOG"}, "codemap_local_code_format"),
        ({"local_code": "DOG/"}, "codemap_local_code_format"),
        ({"local_code": "A/B/C", "local_kind": "breed"}, "codemap_local_code_format"),
        ({"local_kind": "breed", "local_code": "DOG"}, "codemap_local_code_parts"),
        ({"local_kind": "component", "local_code": "CBC"}, "codemap_local_code_parts"),
        ({"local_kind": "choice_value", "local_code": "POS"}, "codemap_local_code_parts"),
        ({"local_kind": "species", "local_code": "DOG/BEAGLE"}, "codemap_local_code_parts"),
        ({"local_kind": "organism", "local_code": "A/B"}, "codemap_local_code_parts"),
        ({"system": ""}, "codemap_system_and_code_given"),
        ({"code": ""}, "codemap_system_and_code_given"),
        ({"valid_to": "start-1"}, "codemap_ends_after_start"),
    ],
)
def test_the_constraints_refuse_a_malformed_row(keeper, overrides, constraint):
    start = utc_today() + timedelta(days=5)
    values = dict(overrides)
    if values.get("valid_to") == "start-1":
        values["valid_to"] = start - timedelta(days=1)
    with pytest.raises(IntegrityError, match=constraint):
        with transaction.atomic():
            insert(keeper, valid_from=start, **values)
    assert not CodeMap.objects.exists()


@pytest.mark.parametrize(
    ("kind", "code"),
    [
        ("species", "DOG"),
        ("breed", "DOG/BEAGLE"),
        ("specimen_type", "WB-EDTA"),
        ("test", "T4"),
        ("component", "CBC/WBC"),
        ("unit", "MMOL-L"),
        ("organism", "ECOLI"),
        ("choice_value", "POS-NEG/POS"),
        ("species", "9_LIVES"),
    ],
)
def test_the_constraints_accept_every_kind_in_its_form(keeper, kind, code):
    pk = insert(keeper, local_kind=kind, local_code=code)
    assert row(pk).local_code == code


def test_an_update_that_ends_before_the_first_day_is_refused(keeper):
    start = utc_today() + timedelta(days=5)
    insert(keeper, valid_from=start)
    with pytest.raises(IntegrityError, match="codemap_ends_after_start"):
        with transaction.atomic():
            run("UPDATE terminology_codemap SET valid_to = valid_from - 1")
    # An end on the first day is allowed (a map withdrawn before it applied).
    run("UPDATE terminology_codemap SET valid_to = valid_from")
    assert CodeMap.objects.get().valid_to == start


def test_an_update_to_a_malformed_value_is_refused_by_the_constraints_that_matter(keeper):
    insert(keeper)
    with pytest.raises(IntegrityError, match="codemap_system_and_code_given"):
        with transaction.atomic():
            run("UPDATE terminology_codemap SET code = ''")


def test_every_error_is_a_database_error_a_caller_can_catch(mapped):
    with pytest.raises(DatabaseError):
        with transaction.atomic():
            run("DELETE FROM terminology_codemap")
    assert CodeMap.objects.count() == 1
