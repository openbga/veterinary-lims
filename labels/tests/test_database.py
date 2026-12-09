"""The database's own rules for label prints and the label size (labels migrations 0001 and 0002 and
the model constraints), tried with SQL that skips labels.services. Workflow state (a rejected
specimen, a cancelled accession) is a service rule, not the database's: raw SQL naming one is
accepted, by design."""

import pytest
from django.db import IntegrityError, connection, transaction

from accessions.services import cancel_accession
from labels.models import LabelPrint, LabelSettings, PrintedSpecimen

pytestmark = pytest.mark.django_db


def run(sql, params=()):
    with connection.cursor() as cursor:
        cursor.execute(sql, params)
        return cursor.fetchone() if cursor.description else None


def refused(sql, params=(), match=None):
    """Run `sql` in its own savepoint and expect the database to refuse it."""
    with pytest.raises(IntegrityError, match=match), transaction.atomic():
        run(sql, params)


INSERT_PRINT = (
    "INSERT INTO labels_labelprint (accession_id, printed_by_id, printed_at, copies, "
    "specimen_count, width_mm, height_mm) VALUES (%s, %s, now(), %s, %s, %s, %s) RETURNING id"
)
INSERT_ITEM = (
    "INSERT INTO labels_printedspecimen (label_print_id, position, specimen_id, code) "
    "VALUES (%s, %s, %s, %s)"
)
INSERT_SIZE = (
    "INSERT INTO labels_labelsettings (id, width_mm, height_mm, revision) VALUES (%s, %s, %s, 1)"
)


def insert_print(accession, user, copies=1, width="50.8", height="25.4", count=1):
    """A print naming `count` specimens (Ruled (L03): a print names how many it has); its items
    must follow in the same transaction, which the test's own transaction is."""
    return run(INSERT_PRINT, [accession.pk, user.pk, copies, count, width, height])[0]


def insert_item(print_id, position, specimen, code=None):
    run(INSERT_ITEM, [print_id, position, specimen.pk, code or specimen.code])


@pytest.fixture
def specimen(add):
    return add(decision="accepted")


@pytest.fixture
def printed(specimen, accession, cs):
    """A print of the specimen written with SQL: (the print's id, the specimen). One transaction:
    a print commits only with its specimens (Ruled (L03))."""
    with transaction.atomic():
        print_id = insert_print(accession, cs)
        insert_item(print_id, 1, specimen)
    return print_id, specimen


# --- Prints are kept as recorded ---------------------------------------------------------------


def test_a_consistent_print_is_accepted(printed, cs):
    print_id, specimen = printed
    stored = LabelPrint.objects.get(pk=print_id)
    assert stored.printed_by == cs and stored.copies == 1
    assert PrintedSpecimen.objects.get().code == specimen.code


@pytest.mark.parametrize(
    "assignment",
    [
        "copies = 2",
        "width_mm = 60",
        "height_mm = 20",
        "printed_at = now()",
        "accession_id = accession_id",  # even a write that changes nothing
    ],
)
def test_a_print_is_never_changed(printed, assignment):
    print_id, _ = printed
    refused(
        f"UPDATE labels_labelprint SET {assignment} WHERE id = %s",
        [print_id],
        match="never changed or deleted",
    )


def test_a_print_changes_by_no_orm_path_either(printed):
    print_id, _ = printed
    with pytest.raises(IntegrityError, match="never changed or deleted"), transaction.atomic():
        LabelPrint.objects.filter(pk=print_id).update(copies=3)
    with pytest.raises(IntegrityError), transaction.atomic():  # protected by its items
        LabelPrint.objects.get(pk=print_id).delete()
    assert LabelPrint.objects.get(pk=print_id).copies == 1


def test_a_print_is_never_deleted(printed):
    print_id, _ = printed
    refused("DELETE FROM labels_labelprint WHERE id = %s", [print_id], match="never changed")
    refused("DELETE FROM labels_labelprint", match="never changed")
    assert LabelPrint.objects.count() == 1


@pytest.mark.parametrize(
    "assignment", ["position = 2", "code = 'OTHER'", "label_print_id = label_print_id"]
)
def test_a_printed_specimen_is_never_changed(printed, assignment):
    refused(
        f"UPDATE labels_printedspecimen SET {assignment}",
        match="never changed or deleted",
    )


def test_a_printed_specimen_is_never_deleted(printed):
    refused("DELETE FROM labels_printedspecimen", match="never changed or deleted")
    with pytest.raises(IntegrityError), transaction.atomic():
        PrintedSpecimen.objects.all().delete()
    assert PrintedSpecimen.objects.count() == 1


def test_a_print_names_an_accession_that_exists(accession, cs):
    refused(
        INSERT_PRINT,
        [accession.pk + 10**6, cs.pk, 1, 1, "50.8", "25.4"],
        match="accession that exists",
    )
    assert not LabelPrint.objects.exists()


def test_a_print_names_who_printed_it(accession):
    with pytest.raises(IntegrityError), transaction.atomic():
        run(INSERT_PRINT, [accession.pk, 10**9, 1, 1, "50.8", "25.4"])
        connection.check_constraints()
    assert not LabelPrint.objects.exists()


# --- A printed specimen is a specimen of its print's accession ---------------------------------


def test_a_printed_specimen_of_another_accession_is_refused(
    printed, receive, rex, add, accession, cs
):
    print_id, _ = printed
    other = receive(animals=[rex])
    foreign = add(accession_id=other.pk, subject=other.subjects.get().pk)
    refused(
        INSERT_ITEM,
        [print_id, 2, foreign.pk, foreign.code],
        match="specimen of its print's accession",
    )
    assert PrintedSpecimen.objects.count() == 1


def test_a_printed_specimen_that_does_not_exist_is_refused(printed):
    print_id, specimen = printed
    refused(
        INSERT_ITEM,
        [print_id, 2, specimen.pk + 10**6, specimen.code],
        match="specimen of its print's accession",
    )
    assert PrintedSpecimen.objects.count() == 1


def test_a_printed_specimen_of_a_print_that_does_not_exist_is_refused(specimen):
    refused(INSERT_ITEM, [10**9, 1, specimen.pk, specimen.code])
    assert not PrintedSpecimen.objects.exists()


@pytest.mark.parametrize("code", ["OTHER-1", "", " ", "x"])
def test_a_printed_specimen_carries_the_specimens_own_identifier(accession, cs, add, code):
    first, second = add(), add()
    print_id = insert_print(accession, cs)
    insert_item(print_id, 1, first)
    refused(
        INSERT_ITEM,
        [print_id, 2, second.pk, code],
        match="specimen's own identifier",
    )
    refused(
        INSERT_ITEM,
        [print_id, 2, second.pk, first.code],  # another specimen's identifier
        match="specimen's own identifier",
    )
    assert PrintedSpecimen.objects.count() == 1


def test_a_specimen_is_once_in_a_print_and_each_place_is_taken_once(accession, cs, add):
    first, second = add(), add()
    print_id = insert_print(accession, cs, count=2)  # Ruled (L03): a print names its count
    insert_item(print_id, 1, first)
    refused(INSERT_ITEM, [print_id, 2, first.pk, first.code], match="printedspecimen_once")
    refused(INSERT_ITEM, [print_id, 1, second.pk, second.code], match="printedspecimen_position")
    refused(
        INSERT_ITEM,
        [print_id, 0, second.pk, second.code],
        match="printedspecimen_position_positive",
    )
    insert_item(print_id, 2, second)


# --- A print's specimens are fixed when it is recorded (L03) -----------------------------------


def test_nothing_is_added_to_a_print_beyond_the_specimens_it_names(printed, add):
    print_id, _specimen = printed
    another = add()
    refused(INSERT_ITEM, [print_id, 2, another.pk, another.code], match="fixed when it is recorded")
    assert PrintedSpecimen.objects.count() == 1


def test_a_printed_specimen_takes_the_place_after_one_taken(accession, cs, add):
    first, second, third = add(), add(), add()
    print_id = insert_print(accession, cs, count=3)
    insert_item(print_id, 1, first)
    refused(INSERT_ITEM, [print_id, 3, third.pk, third.code], match="fixed when it is recorded")
    insert_item(print_id, 2, second)
    insert_item(print_id, 3, third)
    connection.check_constraints()  # complete: the deferred check passes


@pytest.mark.parametrize("items", [0, 1])
def test_a_print_is_committed_only_with_every_specimen_it_names(accession, cs, add, items):
    specimens = [add(), add()]
    with pytest.raises(IntegrityError, match="labelprint_items_complete"), transaction.atomic():
        print_id = insert_print(accession, cs, count=2)
        for position in range(1, items + 1):
            insert_item(print_id, position, specimens[position - 1])
        connection.check_constraints()  # what COMMIT checks
    assert not LabelPrint.objects.exists()


# --- Check constraints --------------------------------------------------------------------------


@pytest.mark.parametrize("copies", [0, 11, -1, 100])
def test_copies_are_from_one_to_ten(accession, cs, specimen, copies):
    refused(
        INSERT_PRINT,
        [accession.pk, cs.pk, copies, 1, "50.8", "25.4"],
        match="labelprint_copies_range",
    )
    for good in (1, 10):
        # Ruled (L03): a print commits only with its specimens.
        insert_item(insert_print(accession, cs, copies=good), 1, specimen)


@pytest.mark.parametrize(
    ("width", "height"),
    [
        ("29.9", "25.4"),
        ("150.1", "25.4"),
        ("50.8", "14.9"),
        ("99.9", "100.1"),
        ("40", "45"),  # portrait
        ("30", "30.1"),
    ],
)
def test_a_print_size_is_in_range_and_landscape(accession, cs, width, height):
    refused(
        INSERT_PRINT,
        [accession.pk, cs.pk, 1, 1, width, height],
        match="labelprint_size_range",
    )
    assert not LabelPrint.objects.exists()


@pytest.mark.parametrize(("width", "height"), [("30", "15"), ("150", "100"), ("50", "50")])
def test_the_edges_of_the_size_range_are_accepted(accession, cs, specimen, width, height):
    # Ruled (L03): a print commits only with its specimens.
    insert_item(insert_print(accession, cs, width=width, height=height), 1, specimen)
    run(INSERT_SIZE, [1, width, height])


# --- The label size row -------------------------------------------------------------------------


def test_the_label_size_is_one_row_with_id_one(sup):
    run(INSERT_SIZE, [1, "57", "25.4"])
    refused(INSERT_SIZE, [2, "57", "25.4"], match="labelsettings_single_row")
    refused(INSERT_SIZE, [1, "58", "25.4"], match="labelsettings_pkey|duplicate key")
    assert LabelSettings.objects.count() == 1


def test_the_label_size_row_keeps_its_id(sup):
    run(INSERT_SIZE, [1, "57", "25.4"])
    refused("UPDATE labels_labelsettings SET id = 2", match="labelsettings_single_row")
    run("UPDATE labels_labelsettings SET width_mm = 60, revision = 2")  # its size may change
    assert LabelSettings.objects.get().width_mm == 60


def test_the_label_size_row_is_never_deleted(sup):
    run(INSERT_SIZE, [1, "57", "25.4"])
    refused("DELETE FROM labels_labelsettings", match="kept, never deleted")
    with pytest.raises(IntegrityError, match="kept, never deleted"), transaction.atomic():
        LabelSettings.objects.all().delete()
    assert LabelSettings.objects.count() == 1


@pytest.mark.parametrize(
    ("width", "height", "constraint"),
    [
        ("29.9", "25.4", "labelsettings_size_range"),
        ("150.1", "25.4", "labelsettings_size_range"),
        ("57", "14.9", "labelsettings_size_range"),
        ("150", "100.1", "labelsettings_size_range"),
        ("40", "45", "labelsettings_landscape"),
        ("30", "30.1", "labelsettings_landscape"),
    ],
)
def test_the_label_size_is_in_range_and_landscape(sup, width, height, constraint):
    refused(INSERT_SIZE, [1, width, height], match=constraint)
    assert not LabelSettings.objects.exists()
    run(INSERT_SIZE, [1, "57", "25.4"])
    refused(
        "UPDATE labels_labelsettings SET width_mm = %s, height_mm = %s",
        [width, height],
        match=constraint,
    )


# --- Isolation ----------------------------------------------------------------------------------


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("isolation", ["REPEATABLE READ", "SERIALIZABLE"])
def test_a_print_inserted_at_a_stricter_isolation_is_refused_by_the_trigger(
    isolation, printed, accession, cs, add
):
    print_id, _ = printed
    second = add()
    with pytest.raises(IntegrityError, match="READ COMMITTED"), transaction.atomic():
        run(f"SET TRANSACTION ISOLATION LEVEL {isolation}")
        insert_print(accession, cs)
    with pytest.raises(IntegrityError, match="READ COMMITTED"), transaction.atomic():
        run(f"SET TRANSACTION ISOLATION LEVEL {isolation}")
        insert_item(print_id, 2, second)
    assert LabelPrint.objects.count() == 1 and PrintedSpecimen.objects.count() == 1
    # At READ COMMITTED it goes ahead. Ruled (L03): a print's specimens are fixed when it commits,
    # so the second specimen goes on a print of its own (it was added to the first before).
    with transaction.atomic():
        insert_item(insert_print(accession, cs), 1, second)
    assert LabelPrint.objects.count() == 2 and PrintedSpecimen.objects.count() == 2


# --- What the database does not decide: workflow state (rule 16) ---------------------------------


def test_a_raw_print_naming_a_rejected_specimen_is_accepted(accession, cs, add, leaked):
    # The database holds identity and consistency, not workflow: whether a specimen takes a label
    # is labels.services' rule.
    rejected = add(decision="rejected", rejection_reason=leaked, rejection_note="Empty")
    print_id = insert_print(accession, cs)
    insert_item(print_id, 1, rejected)
    assert PrintedSpecimen.objects.get().specimen_id == rejected.pk


def test_a_raw_print_naming_a_cancelled_accession_is_accepted(accession, cs, add):
    specimen = add()
    cancel_accession(
        actor=cs, accession_id=accession.pk, expected_revision=1, reason="Entered twice"
    )
    print_id = insert_print(accession, cs)
    insert_item(print_id, 1, specimen)
    assert LabelPrint.objects.get().accession_id == accession.pk


# --- TRUNCATE (reset_demo, and the test runner's flush) ------------------------------------------


@pytest.mark.django_db(transaction=True)
def test_truncate_still_empties_the_tables(printed, sup):
    run(INSERT_SIZE, [1, "57", "25.4"])
    run("TRUNCATE labels_printedspecimen, labels_labelprint, labels_labelsettings RESTART IDENTITY")
    assert not LabelPrint.objects.exists()
    assert not PrintedSpecimen.objects.exists()
    assert not LabelSettings.objects.exists()
