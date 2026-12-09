"""The database's own rules for systems and identifiers of other systems (migration 0001 and the
model constraints), tried with SQL that skips external_ids.services; the selectors; the accession
and animal list searches that find a record by an identifier of another system; and what those
searches cost in queries."""

import pytest
from django.db import IntegrityError, connection, transaction
from django.db.models import ProtectedError
from django.test.utils import CaptureQueriesContext

from accessions import selectors as accession_selectors
from accessions.models import Accession
from accessions.selectors import search_accessions
from accessions.services import cancel_accession
from accessions.specimen_models import Specimen
from animals import selectors as animal_selectors
from animals.models import Animal
from animals.selectors import search_animals
from external_ids.models import ExternalIdentifier, ExternalSystem
from external_ids.selectors import (
    identifier_carriers,
    kind_of,
    offered_systems,
    record_identifiers,
    search_identifiers,
    search_specimens,
)
from external_ids.services import end_identifier

from .helpers import insert_identifier, new_specimen, run


def refused(sql, params=(), match=None):
    """Run `sql` in its own savepoint and expect the database to refuse it."""
    with pytest.raises(IntegrityError, match=match), transaction.atomic():
        run(sql, params)


def fresh(identifier):
    return ExternalIdentifier.objects.get(pk=identifier.pk)


def end(actor, identifier, reason="Wrong record"):
    return end_identifier(
        actor=actor,
        identifier_id=identifier.pk,
        expected_revision=identifier.revision,
        reason=reason,
    )


UPDATE = "UPDATE external_ids_externalidentifier SET {} WHERE id = %s"


# --- Checks and the partial unique index --------------------------------------------------------


@pytest.mark.django_db
def test_an_identifier_is_on_exactly_one_record_of_its_kind(cs, visits, accession, rex, specimen):
    constraint = "externalidentifier_one_record"
    with pytest.raises(IntegrityError, match=constraint), transaction.atomic():
        insert_identifier(visits, cs, kind="accession")  # no record
    with pytest.raises(IntegrityError, match=constraint), transaction.atomic():
        insert_identifier(visits, cs, kind="animal", accession=accession, animal=rex)  # two
    with pytest.raises(IntegrityError, match=constraint), transaction.atomic():
        insert_identifier(visits, cs, kind="accession", accession=accession, specimen=specimen)
    with pytest.raises(IntegrityError, match=constraint), transaction.atomic():
        insert_identifier(
            visits, cs, kind="specimen", animal=rex, specimen=specimen, accession=accession
        )
    # the kind must name the record that is set
    for kind, record in (("animal", accession), ("specimen", accession), ("accession", specimen)):
        field = "accession" if record is accession else "specimen"
        with pytest.raises(IntegrityError, match=constraint), transaction.atomic():
            insert_identifier(visits, cs, kind=kind, **{field: record})
    with pytest.raises(IntegrityError, match=constraint), transaction.atomic():
        insert_identifier(visits, cs, kind="other", accession=accession)
    assert not ExternalIdentifier.objects.exists()
    for record in (accession, rex, specimen):  # and each right one is accepted
        insert_identifier(visits, cs, **{kind_of(record).value: record}, value=f"V-{record.pk}")
    assert ExternalIdentifier.objects.count() == 3


@pytest.mark.django_db
def test_an_update_cannot_move_an_identifier_to_the_wrong_kind_of_record(
    cs, visits, accession, rex
):
    row = insert_identifier(visits, cs, accession=accession)
    refused(UPDATE.format("kind = 'animal'"), [row])
    refused(UPDATE.format("animal_id = %s"), [rex.pk, row])


@pytest.mark.django_db
@pytest.mark.parametrize("kind", ["accession", "animal", "specimen"])
def test_the_partial_unique_index_holds_one_current_holder_per_system_kind_and_key(
    cs, visits, referral, accession, rex, cow, specimen, receive, serum, kind
):
    other_accession = receive(animals=[rex])
    records = {
        "accession": (accession, other_accession),
        "animal": (rex, cow),
        "specimen": (specimen, new_specimen(other_accession, serum, cs)),
    }
    first, second = records[kind]
    given = {kind: first}
    first_row = insert_identifier(visits, cs, **given, value="V-1", key="v-1")
    with (
        pytest.raises(IntegrityError, match="externalidentifier_once_per_system"),
        transaction.atomic(),
    ):
        insert_identifier(visits, cs, **{kind: second}, value="v-1", key="v-1")
    with (
        pytest.raises(IntegrityError, match="externalidentifier_once_per_system"),
        transaction.atomic(),
    ):
        insert_identifier(visits, cs, **given, value="V-1 again", key="v-1")  # even on its record
    # another system, another key, other kinds: allowed
    insert_identifier(referral, cs, **{kind: second}, value="V-1", key="v-1")
    insert_identifier(visits, cs, **{kind: second}, value="V-2", key="v-2")
    # an ended holder lets the key go to another record
    run(
        UPDATE.format("ended_at = now(), ended_by_id = %s, end_reason = 'Wrong', revision = 2"),
        [cs.pk, first_row],
    )
    insert_identifier(visits, cs, **{kind: second}, value="V-1", key="v-1")
    # ended rows may repeat a key
    insert_identifier(visits, cs, **{kind: second}, value="V-1", key="v-1", ended=True)
    insert_identifier(visits, cs, **{kind: first}, value="V-1", key="v-1", ended=True)
    assert ExternalIdentifier.objects.filter(system=visits, key="v-1").count() == 4


@pytest.mark.django_db
def test_ending_cannot_be_undone_so_a_key_cannot_have_two_current_holders_again(
    cs, visits, accession, receive, rex
):
    other = receive(animals=[rex])
    first = insert_identifier(visits, cs, accession=accession, key="v-1")
    run(UPDATE.format("ended_at = now(), ended_by_id = %s, end_reason = 'x'"), [cs.pk, first])
    insert_identifier(visits, cs, accession=other, key="v-1")
    refused(UPDATE.format("ended_at = NULL, ended_by_id = NULL, end_reason = ''"), [first])


@pytest.mark.django_db
@pytest.mark.parametrize(
    "assignment",
    [
        "ended_at = now()",  # without who and why
        "ended_by_id = {user}",
        "end_reason = 'Why'",
        "ended_at = now(), ended_by_id = {user}",
        "ended_at = now(), end_reason = 'Why'",
        "ended_by_id = {user}, end_reason = 'Why'",
        "ended_at = now(), ended_by_id = {user}, end_reason = '   '",
        "ended_at = now(), ended_by_id = {user}, end_reason = ''",
    ],
)
def test_an_ended_identifier_records_when_by_whom_and_why(cs, visits, accession, assignment):
    row = insert_identifier(visits, cs, accession=accession)
    refused(
        UPDATE.format(assignment.format(user=cs.pk)),
        [row],
        match="externalidentifier_end_complete",
    )
    run(
        UPDATE.format("ended_at = now(), ended_by_id = %s, end_reason = 'Why'"), [cs.pk, row]
    )  # complete: accepted


@pytest.mark.django_db
def test_an_identifier_has_a_value_and_a_key(cs, visits, accession):
    for value, key in (("", "v"), ("   ", "v"), ("V-1", ""), ("", "")):
        with (
            pytest.raises(IntegrityError, match="externalidentifier_value_given"),
            transaction.atomic(),
        ):
            insert_identifier(visits, cs, accession=accession, value=value, key=key)
    assert not ExternalIdentifier.objects.exists()


@pytest.mark.django_db
def test_the_database_does_not_classify_text_the_application_does(cs, visits, accession):
    # By design: a key written without the application's rule is accepted (rule 19), as is a
    # value the services would refuse; only "given" is checked.
    insert_identifier(visits, cs, accession=accession, value="V​1", key="whatever")
    assert ExternalIdentifier.objects.get().key == "whatever"


@pytest.mark.django_db
def test_the_database_does_not_check_workflow_state(cs, visits, rex, accession):
    # By design (rule 16): a retired system and an inactive animal are accepted by raw SQL.
    ExternalSystem.objects.filter(pk=visits.pk).update(is_active=False)
    Animal.objects.filter(pk=rex.pk).update(is_active=False)
    insert_identifier(visits, cs, animal=rex)
    insert_identifier(visits, cs, accession=accession)


@pytest.mark.django_db
@pytest.mark.parametrize(
    "assignment",
    ["code = 'bad'", "code = ''", "code = '-A'", "name = '  '", "scheme = ''", "name = ''"],
)
def test_a_system_keeps_its_format_constraints(visits, assignment):
    refused(f"UPDATE external_ids_externalsystem SET {assignment} WHERE id = %s", [visits.pk])


@pytest.mark.django_db
def test_two_active_systems_cannot_share_a_name_and_scheme_but_a_retired_one_can(visits):
    insert = (
        "INSERT INTO external_ids_externalsystem (code, name, scheme, is_active, revision, "
        "created_at) VALUES (%s, %s, %s, %s, 1, now())"
    )
    refused(
        insert,
        ["DUP", visits.name.upper(), visits.scheme.lower(), True],
        match="externalsystem_active_name_scheme",
    )
    run(insert, ["OLD", visits.name.upper(), visits.scheme.lower(), False])
    run(insert, ["OLD2", visits.name.upper(), visits.scheme.lower(), False])
    refused(
        "UPDATE external_ids_externalsystem SET is_active = true WHERE code = 'OLD'",
        match="externalsystem_active_name_scheme",
    )
    refused(insert, ["RVC-VISIT", "Another", "Scheme", True], match="externalsystem_code_key")


# --- Triggers -------------------------------------------------------------------------------------


@pytest.fixture
def held(add, cs, accession, visits):
    return add(accession, visits, "V-1")


@pytest.mark.django_db
@pytest.mark.parametrize(
    "assignment",
    [
        "id = id + 1000",
        "system_id = {other_system}",
        "kind = 'animal'",
        "accession_id = {other_accession}",
        "accession_id = NULL",
        "animal_id = {animal}",
        "specimen_id = {specimen}",
        "created_by_id = {other_user}",
        "created_at = '2001-01-01T00:00:00Z'",
    ],
)
def test_an_identifier_keeps_its_system_kind_record_and_who_added_it_and_when(
    held, referral, receive, rex, specimen, make_user, assignment
):
    other = receive(animals=[rex])
    values = {
        "other_system": referral.pk,
        "other_accession": other.pk,
        "animal": rex.pk,
        "specimen": specimen.pk,
        "other_user": make_user("someone", "supervisor").pk,
    }
    refused(
        UPDATE.format(assignment.format(**values)),
        [held.pk],
        match="keeps its system, record and who added it",
    )
    assert fresh(held).value == "V-1"


@pytest.mark.django_db
def test_value_key_and_revision_of_a_current_identifier_may_change_in_the_database(held):
    run(UPDATE.format("value = 'V-2', key = 'v-2', revision = 2"), [held.pk])
    assert fresh(held).key == "v-2"


@pytest.mark.django_db
@pytest.mark.parametrize(
    "assignment",
    [
        "value = 'V-2'",
        "key = 'v-2'",
        "revision = revision + 1",
        "end_reason = 'Other reason'",
        "ended_by_id = {other}",
        "ended_at = now() + interval '1 day'",
    ],
)
def test_an_ended_identifier_is_not_changed_again(held, cs, make_user, assignment):
    ended = end(cs, held)
    other = make_user("someone", "supervisor")
    refused(
        UPDATE.format(assignment.format(other=other.pk)),
        [ended.pk],
        match="not changed again",
    )
    assert fresh(ended).value == "V-1" and fresh(ended).end_reason == "Wrong record"


@pytest.mark.django_db
def test_an_update_that_changes_nothing_in_an_ended_row_is_accepted(held, cs):
    ended = end(cs, held)
    run(UPDATE.format("value = value"), [ended.pk])


@pytest.mark.django_db
@pytest.mark.parametrize("kind", ["accession", "specimen"])
def test_a_cancelled_accession_and_its_specimens_take_no_new_or_corrected_identifier(
    add, cs, visits, accession, specimen, receive, rex, kind
):
    record = accession if kind == "accession" else specimen
    held = add(record, visits, "V-1")
    ended_later = add(record, visits, "V-2")
    other_kind = specimen if kind == "accession" else accession  # the same accession's other record
    cancel_accession(
        actor=cs, accession_id=accession.pk, expected_revision=accession.revision, reason="Twice"
    )
    for target in (accession, specimen):
        with pytest.raises(IntegrityError, match="cancelled accession"), transaction.atomic():
            insert_identifier(visits, cs, **{kind_of(target).value: target}, value="V-9")
    refused(UPDATE.format("value = 'V-1A', key = 'v-1a'"), [held.pk], match="cancelled accession")
    # ending is allowed, and so is any change that leaves the value alone
    run(UPDATE.format("revision = 5"), [held.pk])
    run(
        UPDATE.format("ended_at = now(), ended_by_id = %s, end_reason = 'Moved'"),
        [cs.pk, ended_later.pk],
    )
    assert fresh(ended_later).is_ended and other_kind is not None
    # an animal's identifier, and another accession's, are not affected
    insert_identifier(visits, cs, animal=rex, value="V-9")
    insert_identifier(visits, cs, accession=receive(animals=[rex]), value="V-9")


@pytest.mark.django_db
def test_a_cancelled_accession_closes_its_specimens_identifiers_through_the_accession(
    add, cs, visits, accession, specimen
):
    held = add(specimen, visits, "V-1")
    cancel_accession(
        actor=cs, accession_id=accession.pk, expected_revision=accession.revision, reason="Twice"
    )
    refused(UPDATE.format("value = 'V-1A'"), [held.pk], match="cancelled accession")
    end(cs, held)


@pytest.mark.django_db
def test_a_system_keeps_its_id_code_and_creation_time(visits):
    for assignment in ("id = id + 1000", "code = 'OTHER'", "created_at = '2001-01-01T00:00:00Z'"):
        refused(
            f"UPDATE external_ids_externalsystem SET {assignment} WHERE id = %s",
            [visits.pk],
            match="keeps its id and code",
        )
    run(
        "UPDATE external_ids_externalsystem SET name = 'Renamed', revision = 2 WHERE id = %s",
        [visits.pk],
    )
    run("UPDATE external_ids_externalsystem SET is_active = false WHERE id = %s", [visits.pk])


@pytest.mark.django_db
def test_systems_and_identifiers_are_never_deleted(held, visits):
    refused(
        "DELETE FROM external_ids_externalidentifier WHERE id = %s",
        [held.pk],
        match="never deleted",
    )
    refused(
        "DELETE FROM external_ids_externalsystem WHERE id = %s", [visits.pk], match="never deleted"
    )
    refused("DELETE FROM external_ids_externalidentifier", match="never deleted")
    with pytest.raises(IntegrityError, match="never deleted"), transaction.atomic():
        ExternalIdentifier.objects.all().delete()
    with pytest.raises((IntegrityError, ProtectedError)), transaction.atomic():
        ExternalSystem.objects.all().delete()
    assert ExternalIdentifier.objects.count() == 1 and ExternalSystem.objects.count() == 1


@pytest.fixture
def carried(add, visits, accession, rex, specimen):
    return {
        "accession": (accession, add(accession, visits, "V-1")),
        "animal": (rex, add(rex, visits, "V-1")),
        "specimen": (specimen, add(specimen, visits, "V-1")),
    }


def foreign_keys(table):
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT conname FROM pg_constraint WHERE contype = 'f' "
            "AND conrelid = 'external_ids_externalidentifier'::regclass "
            "AND confrelid = %s::regclass",
            [table],
        )
        return [row[0] for row in cursor.fetchall()]


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("kind", "table"),
    [
        ("accession", "accessions_accession"),
        ("animal", "animals_animal"),
        ("specimen", "accessions_specimen"),
    ],
)
def test_a_record_that_carries_an_identifier_is_not_deleted(carried, kind, table):
    record, _ = carried[kind]
    # through the ORM
    with pytest.raises((ProtectedError, IntegrityError)), transaction.atomic():
        type(record).objects.filter(pk=record.pk).delete()
    # through SQL, with the record's own app's rule out of the way, the foreign key itself holds
    names = foreign_keys(table)
    assert len(names) == 1
    with (
        pytest.raises(IntegrityError, match="external_ids_externalidentifier"),
        transaction.atomic(),
    ):
        run("SET CONSTRAINTS ALL IMMEDIATE")  # settle the checks pending from the fixtures
        run(f'ALTER TABLE "{table}" DISABLE TRIGGER USER')
        run("SET CONSTRAINTS ALL DEFERRED")
        run(f'SET CONSTRAINTS "{names[0]}" IMMEDIATE')
        run(f'DELETE FROM "{table}" WHERE id = %s', [record.pk])


@pytest.mark.django_db
def test_an_account_that_added_or_ended_an_identifier_is_not_deleted(held, cs):
    end(cs, held)
    names = foreign_keys("accounts_user")
    assert len(names) == 2  # added by, ended by
    with (
        pytest.raises(IntegrityError, match="external_ids_externalidentifier"),
        transaction.atomic(),
    ):
        run("SET CONSTRAINTS ALL IMMEDIATE")
        run("ALTER TABLE accounts_user DISABLE TRIGGER USER")
        run("SET CONSTRAINTS ALL DEFERRED")
        for name in names:
            run(f'SET CONSTRAINTS "{name}" IMMEDIATE')
        run("DELETE FROM accounts_user WHERE id = %s", [cs.pk])


# --- Selectors ------------------------------------------------------------------------------------


@pytest.mark.django_db
def test_carriers_are_the_current_identifiers_matching_by_key(
    add, cs, visits, referral, accession, rex, specimen, receive
):
    other = receive(animals=[rex])
    gone = end(cs, add(other, visits, "v - 1023"))
    current = add(accession, visits, "V-1023")
    add(rex, visits, "V-1023")
    add(accession, referral, "V-1023")
    add(specimen, visits, "V-1024")
    found = identifier_carriers(visits, "v 1 0 2 3".replace(" ", "").replace("v", "V-"))
    assert {i.pk for i in found} == {current.pk, ExternalIdentifier.objects.get(kind="animal").pk}
    assert gone.pk not in {i.pk for i in found}
    assert [i.kind for i in found] == ["accession", "animal"]  # by kind
    # a variant, a system given as an id or an instance
    for system in (visits, visits.pk):
        assert {i.pk for i in identifier_carriers(system, "  v - 1023 ")} == {i.pk for i in found}
    # of one kind
    assert [i.pk for i in identifier_carriers(visits, "V-1023", kind="accession")] == [current.pk]
    assert [i.kind for i in identifier_carriers(visits, "V-1023", kind="animal")] == ["animal"]
    assert not identifier_carriers(visits, "V-1023", kind="specimen")
    # containment is not matching: only the whole key
    assert not identifier_carriers(visits, "V-102")
    assert not identifier_carriers(visits, "V-10234")
    assert [i.system_id for i in identifier_carriers(referral, "v-1023")] == [referral.pk]


@pytest.mark.django_db
@pytest.mark.parametrize("value", ["", "   ", None, 5, ["V-1"], b"v"])
def test_carriers_of_a_value_with_nothing_to_compare_are_none(add, accession, visits, value):
    add(accession, visits, "V-1")
    assert list(identifier_carriers(visits, value)) == []


@pytest.mark.django_db
def test_carriers_come_with_their_records_read_along(add, accession, specimen, rex, visits):
    for record in (accession, rex, specimen):
        add(record, visits, "V-1")
    with CaptureQueriesContext(connection) as queries:
        carriers = list(identifier_carriers(visits, "V-1"))
        names = [(i.system.name, i.record_id, i.created_by.pk) for i in carriers]
        [i.record for i in carriers]
        [i.specimen.accession.number for i in carriers if i.kind == "specimen"]
    assert len(queries) == 1 and len(names) == 3


@pytest.mark.django_db
def test_a_records_identifiers_are_current_first_then_ended_most_recent_first(
    add, cs, visits, referral, accession, rex
):
    zeta = add(accession, visits, "ZETA")
    alpha = add(accession, referral, "ALPHA")  # system "Example Referral..." sorts first
    first_ended = end(cs, add(accession, visits, "E-1"))
    second_ended = end(cs, add(accession, referral, "E-2"))
    third_ended = end(cs, add(accession, visits, "E-3"))
    add(rex, visits, "ANIMAL-ONLY")
    assert [i.pk for i in record_identifiers(accession)] == [alpha.pk, zeta.pk]
    assert [i.pk for i in record_identifiers(accession, include_ended=True)] == [
        alpha.pk,
        zeta.pk,
        third_ended.pk,
        second_ended.pk,
        first_ended.pk,
    ]
    assert [i.value for i in record_identifiers(rex, include_ended=True)] == ["ANIMAL-ONLY"]


@pytest.mark.django_db
def test_a_record_does_not_read_another_kinds_identifiers_of_the_same_number(
    add, visits, accession, rex, cow
):
    # An animal whose id is the accession's: the identifiers of the other kind never show.
    animal = next(
        (a for a in (rex, cow) if a.pk == accession.pk),
        None,
    ) or Animal.objects.create(
        pk=accession.pk, number="AN-009999", client=rex.client, species=rex.species, sex="male"
    )
    assert animal.pk == accession.pk
    add(animal, visits, "ANIMAL-1")
    add(accession, visits, "ACCESSION-1")
    assert [i.value for i in record_identifiers(animal)] == ["ANIMAL-1"]
    assert [i.value for i in record_identifiers(accession)] == ["ACCESSION-1"]


@pytest.mark.django_db
def test_kind_of_names_the_three_records_and_refuses_anything_else(
    accession, rex, specimen, visits
):
    assert [kind_of(r).value for r in (accession, rex, specimen)] == [
        "accession",
        "animal",
        "specimen",
    ]
    for other in (visits, "x", None, accession.pk):
        with pytest.raises(TypeError):
            kind_of(other)
        with pytest.raises(TypeError):
            record_identifiers(other)


@pytest.mark.django_db
def test_offered_systems_are_the_active_ones_and_the_current_retired_one(visits, referral, sup):
    from external_ids.services import update_system

    update_system(
        actor=sup, system_id=referral.pk, expected_revision=1, reason="x", is_active=False
    )
    assert [s.pk for s in offered_systems()] == [visits.pk]
    assert {s.pk for s in offered_systems(current=referral)} == {visits.pk, referral.pk}
    assert {s.pk for s in offered_systems(current=referral.pk)} == {visits.pk, referral.pk}


@pytest.mark.django_db
def test_search_identifiers_finds_current_and_ended_by_the_key_contained(
    add, cs, visits, referral, accession, rex, specimen
):
    current = add(accession, visits, "VISIT-1023-A")
    ended = end(cs, add(rex, referral, "visit 1023 b"))
    add(specimen, visits, "OTHER-77")
    found = list(search_identifiers("1023"))
    assert [i.pk for i in found] == [current.pk, ended.pk]  # current first
    assert [i.pk for i in search_identifiers("  V I S I T - 1023 ")] == [current.pk]
    assert [i.pk for i in search_identifiers("visit1023")] == [ended.pk]
    assert [i.pk for i in search_identifiers("1023", system=referral)] == [ended.pk]
    assert [i.pk for i in search_identifiers("1023", system=visits.pk)] == [current.pk]
    assert [i.pk for i in search_identifiers("1023", kind="animal")] == [ended.pk]
    assert [i.pk for i in search_identifiers("1023", kind="animal", system=visits)] == []
    assert not search_identifiers("zzz")
    for nothing in ("", "   ", None, "V​1", "1\n2"):
        assert list(search_identifiers(nothing)) == []
    with CaptureQueriesContext(connection) as queries:
        [(i.system, i.record, i.created_by) for i in search_identifiers("1023")]
    assert len(queries) == 1


@pytest.mark.django_db
def test_search_specimens_finds_by_code_or_an_identifier_each_once(
    add, cs, visits, referral, accession, specimen, serum
):
    second = new_specimen(accession, serum, cs)
    third = new_specimen(accession, serum, cs)
    add(specimen, visits, "LAB-5-A")
    add(specimen, referral, "lab 5 b")  # two matches, one specimen
    end(cs, add(second, visits, "LAB-5-C"))  # an ended one is found
    add(third, visits, "OTHER")
    everyone = Specimen.objects.all()
    assert {s.pk for s in search_specimens(everyone, "lab-5")} == {specimen.pk, second.pk}
    assert search_specimens(everyone, "lab-5").count() == 2
    assert [s.pk for s in search_specimens(everyone, "LAB5B")] == [specimen.pk]
    assert {s.pk for s in search_specimens(everyone, third.code.lower())} == {third.pk}
    assert {s.pk for s in search_specimens(everyone, f"{accession.number}-")} == {
        specimen.pk,
        second.pk,
        third.pk,
    }
    assert list(search_specimens(everyone, "")) == list(everyone)
    assert list(search_specimens(everyone, "   ")) == list(everyone)
    assert list(search_specimens(everyone, None)) == list(everyone)
    assert not search_specimens(everyone, "absent")
    assert not search_specimens(everyone, "V​1")


# --- The lists' searches --------------------------------------------------------------------------


@pytest.fixture
def listed(add, cs, receive, rex, cow, clinic, visits, referral):
    """Two accessions (one of Rex, one of the cow) with identifiers of other systems."""
    mine = receive(animals=[rex], client_reference="CLIENT-REF-77")
    theirs = receive(animals=[rex])
    add(mine, visits, "ACC-0001-A")
    add(mine, referral, "acc 0001 b")
    end(cs, add(theirs, visits, "OLD-ACC-9"))
    add(rex, visits, "ANI-5150")
    end(cs, add(cow, referral, "OLD-ANI-3"))
    return mine, theirs


@pytest.mark.django_db
@pytest.mark.parametrize(
    "text", ["ACC-0001-A", "acc-0001-a", " Acc - 0001 - a ", "0001-A", "ACC 0001 B"]
)
def test_the_accession_list_finds_an_accession_by_its_identifier_and_its_variants(listed, text):
    mine, _ = listed
    found = search_accessions(Accession.objects.all(), text)
    assert [a.pk for a in found] == [mine.pk]
    assert found.count() == 1  # each once, though two identifiers match "ACC-0001"


@pytest.mark.django_db
@pytest.mark.parametrize("text", ["acc0001a", "ACC_0001_A", "ani5150"])
def test_punctuation_is_kept_so_a_variant_without_it_finds_nothing_of_another_system(listed, text):
    assert not search_accessions(Accession.objects.all(), text)
    assert not search_animals(Animal.objects.all(), text)


@pytest.mark.django_db
def test_the_accession_list_finds_an_accession_by_an_ended_identifier(listed):
    _, theirs = listed
    assert [a.pk for a in search_accessions(Accession.objects.all(), "old-acc-9")] == [theirs.pk]


@pytest.mark.django_db
@pytest.mark.parametrize("text", ["ANI-5150", "ani - 5150", "5150"])
def test_the_accession_list_finds_an_accession_through_an_animals_identifier(listed, text):
    mine, theirs = listed
    found = search_accessions(Accession.objects.all(), text)
    assert {a.pk for a in found} == {mine.pk, theirs.pk}  # both carry Rex
    assert found.count() == 2


@pytest.mark.django_db
def test_the_accession_list_finds_through_an_ended_identifier_of_an_animal(listed, receive, cow):
    on_cow = receive(animals=[cow], submitter=cow.client)
    assert [a.pk for a in search_accessions(Accession.objects.all(), "OLD-ANI-3")] == [on_cow.pk]


@pytest.mark.django_db
def test_the_accession_list_keeps_every_existing_result(listed, rex):
    mine, theirs = listed
    everyone = Accession.objects.all()
    for text, expected in (
        (mine.number, {mine.pk}),
        (mine.number.lower(), {mine.pk}),
        ("client-ref-77", {mine.pk}),
        (rex.name, {mine.pk, theirs.pk}),
        (rex.number, {mine.pk, theirs.pk}),
        (rex.number.lower(), {mine.pk, theirs.pk}),
    ):
        found = {a.pk for a in search_accessions(everyone, text)}
        assert (
            found == expected == {a.pk for a in _without_hooks(search_accessions, everyone, text)}
        )
    assert list(search_accessions(everyone, "")) == list(everyone)
    assert list(search_accessions(everyone, None)) == list(everyone)
    assert not search_accessions(everyone, "absent-entirely")


def _without_hooks(function, queryset, text):
    saved = (accession_selectors.ACCESSION_SEARCHES[:], animal_selectors.ANIMAL_SEARCHES[:])
    accession_selectors.ACCESSION_SEARCHES[:] = []
    animal_selectors.ANIMAL_SEARCHES[:] = []
    try:
        return list(function(queryset, text))
    finally:
        accession_selectors.ACCESSION_SEARCHES[:] = saved[0]
        animal_selectors.ANIMAL_SEARCHES[:] = saved[1]


@pytest.mark.django_db
@pytest.mark.parametrize("text", ["ANI-5150", "ani - 5150", "A N I - 5 1 5 0", "OLD-ANI-3", "5150"])
def test_the_animal_list_finds_an_animal_by_its_identifier_and_variants(listed, rex, cow, text):
    expected = {cow.pk} if "OLD" in text else {rex.pk}
    found = search_animals(Animal.objects.all(), text)
    assert {a.pk for a in found} == expected
    assert found.count() == 1


@pytest.mark.django_db
def test_the_animal_list_keeps_every_existing_result_and_lists_each_animal_once(
    listed, add, rex, cow, visits, referral
):
    add(rex, referral, "ANI-5150")  # a second identifier that matches the same text
    everyone = Animal.objects.all()
    for text, expected in (
        (rex.name, {rex.pk}),
        (rex.number, {rex.pk}),
        (rex.number.lower(), {rex.pk}),
        (cow.number, {cow.pk}),
        ("an-0009", {rex.pk, cow.pk}),
    ):
        assert {a.pk for a in search_animals(everyone, text)} == expected, text
    assert search_animals(everyone, "ani-5150").count() == 1
    assert list(search_animals(everyone, "")) == list(everyone)
    assert not search_animals(everyone, "absent-entirely")


@pytest.mark.django_db
def test_the_animals_own_identifiers_are_still_searched(listed, cs, rex, cow):
    from animals.services import add_identifier

    add_identifier(actor=cs, animal_id=cow.pk, scheme="microchip", value="985 112 000 123 456")
    assert [a.pk for a in search_animals(Animal.objects.all(), "985112000123456")] == [cow.pk]
    assert [a.pk for a in search_animals(Animal.objects.all(), "ANI-5150")] == [rex.pk]


@pytest.mark.django_db
def test_the_hooks_are_registered_once(listed):
    from external_ids import selectors

    before = (len(accession_selectors.ACCESSION_SEARCHES), len(animal_selectors.ANIMAL_SEARCHES))
    selectors.register_searches()
    selectors.register_searches()
    assert before == (
        len(accession_selectors.ACCESSION_SEARCHES),
        len(animal_selectors.ANIMAL_SEARCHES),
    )
    assert selectors._accessions in accession_selectors.ACCESSION_SEARCHES
    assert selectors._animals in animal_selectors.ANIMAL_SEARCHES


# --- What the hooks cost --------------------------------------------------------------------------


def evaluate(function, queryset, text):
    with CaptureQueriesContext(connection) as queries:
        rows = list(function(queryset, text))
    return len(queries), [q["sql"] for q in queries], rows


def subqueries(sql):
    return sql.count("IN (SELECT")


@pytest.mark.django_db
def test_the_accession_search_takes_the_same_queries_with_and_without_the_hooks(
    listed, monkeypatch, capsys
):
    mine, theirs = listed
    text = "ACC-0001"
    with_hooks, sql_with, found = evaluate(search_accessions, Accession.objects.all(), text)
    assert [a.pk for a in found] == [mine.pk]
    monkeypatch.setattr(accession_selectors, "ACCESSION_SEARCHES", [])
    monkeypatch.setattr(animal_selectors, "ANIMAL_SEARCHES", [])
    without, sql_without, found_without = evaluate(search_accessions, Accession.objects.all(), text)
    assert found_without == []
    assert with_hooks == without == 1
    # each registered hook adds exactly one subquery: the accession one, and the one inside the
    # animal subquery that finds an animal by its identifier
    assert subqueries(sql_with[0]) - subqueries(sql_without[0]) == 2
    monkeypatch.undo()
    monkeypatch.setattr(accession_selectors, "ACCESSION_SEARCHES", [])
    only_animals = evaluate(search_accessions, Accession.objects.all(), text)
    assert subqueries(only_animals[1][0]) - subqueries(sql_without[0]) == 1
    print(
        f"search_accessions queries with hooks: {with_hooks}, without: {without}; "
        f"IN (SELECT with: {subqueries(sql_with[0])}, without: {subqueries(sql_without[0])}"
    )


@pytest.mark.django_db
def test_the_animal_search_takes_the_same_queries_with_and_without_the_hook(
    listed, monkeypatch, rex
):
    text = "ANI-5150"
    with_hook, sql_with, found = evaluate(search_animals, Animal.objects.all(), text)
    assert [a.pk for a in found] == [rex.pk]
    monkeypatch.setattr(animal_selectors, "ANIMAL_SEARCHES", [])
    without, sql_without, found_without = evaluate(search_animals, Animal.objects.all(), text)
    assert found_without == []
    assert with_hook == without == 1
    assert subqueries(sql_with[0]) - subqueries(sql_without[0]) == 1
    print(
        f"search_animals queries with hook: {with_hook}, without: {without}; "
        f"IN (SELECT with: {subqueries(sql_with[0])}, without: {subqueries(sql_without[0])}"
    )


@pytest.mark.django_db
def test_text_with_nothing_to_compare_adds_no_subquery(listed, monkeypatch):
    for function, base in ((search_animals, Animal), (search_accessions, Accession)):
        with CaptureQueriesContext(connection) as queries:
            list(function(base.objects.all(), "V​1"))
        assert "external_ids" not in queries[0]["sql"]
