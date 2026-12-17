"""The database's own rules for ordered tests (migrations 0005 and 0006 and the model's
constraints), tried with SQL and queryset writes that skip accessions.orders; and the refusal of a
save at an isolation stricter than READ COMMITTED, by the service and by the database."""

import datetime

import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError, connection, transaction

from accessions.order_models import OrderedTest, OrderStatus
from accessions.orders import ISOLATION, cancel_order, order_tests
from accessions.services import cancel_accession
from accessions.specimen_models import Specimen
from core.blank_text import WHITESPACE_CODE_POINTS

from .order_fixtures import (
    cancel,
    place,
    shown,
)

pytest_plugins = ["accessions.tests.order_fixtures"]


def refused(sql, params=(), match=None):
    """Run `sql` in its own savepoint and expect the database to refuse it."""
    with pytest.raises(IntegrityError, match=match), transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute(sql, params)


def run(sql, params=()):
    with connection.cursor() as cursor:
        cursor.execute(sql, params)


def insert(specimen, test, actor, *, accession_id=None, **values):
    """INSERT an order row of `test` on `specimen` straight into the table."""
    row = {
        "accession_id": accession_id or specimen.accession_id,
        "specimen_id": specimen.pk,
        "test_id": test.pk,
        "test_revision_id": test.current_revision_id,
        "priority": "routine",
        "requested_by": "submitter",
        "outside_rule": False,
        "outside_reason": "",
        "status": "ordered",
        "cancel_reason": "",
        "cancelled_at": None,
        "cancelled_by_id": None,
        "revision": 1,
        "ordered_at": datetime.datetime(2026, 1, 5, 9, 0, tzinfo=datetime.UTC),
        "ordered_by_id": actor.pk,
        **values,
    }
    run(
        f"INSERT INTO accessions_orderedtest ({', '.join(row)}) "
        f"VALUES ({', '.join(['%s'] * len(row))})",
        list(row.values()),
    )


@pytest.fixture
def order(cs, specimen, chem):
    (placed,) = place(cs, specimen, chem)
    return placed


@pytest.fixture
def elsewhere(receive, rex, add):
    """A second accession of the clinic with an accepted specimen: (accession, specimen)."""
    other = receive(animals=[rex])
    return other, add(accession_id=other.pk, subject=other.subjects.get().pk, decision="accepted")


# --- Identity -------------------------------------------------------------------------------------


@pytest.mark.django_db
@pytest.mark.parametrize(
    "assignment",
    [
        "id = id + 1000",
        "accession_id = %(other_accession)s",
        "specimen_id = %(other_specimen)s",
        "test_id = %(other_test)s",
        "test_revision_id = %(other_revision)s",
        "outside_rule = true, outside_reason = 'Because'",
        "ordered_at = '2001-01-01T00:00:00Z'",
        "ordered_by_id = %(other_user)s",
    ],
)
def test_an_order_keeps_what_was_ordered_on_which_specimen_and_by_whom(
    order, elsewhere, titre, sup, assignment
):
    other_accession, other_specimen = elsewhere
    names = {
        "other_accession": other_accession.pk,
        "other_specimen": other_specimen.pk,
        "other_test": titre.pk,
        "other_revision": titre.current_revision_id,
        "other_user": sup.pk,
    }
    refused(
        f"UPDATE accessions_orderedtest SET {assignment} WHERE id = %(id)s",
        {**names, "id": order.pk},
        match="keeps what was ordered",
    )


@pytest.mark.django_db
def test_the_columns_that_may_change_do_change(order, sup):
    run(
        "UPDATE accessions_orderedtest SET status = 'in_progress', priority = 'stat', "
        "requested_by = 'laboratory', revision = 5 WHERE id = %s",
        [order.pk],
    )
    stored = OrderedTest.objects.get(pk=order.pk)
    assert (stored.status, stored.priority, stored.requested_by, stored.revision) == (
        "in_progress",
        "stat",
        "laboratory",
        5,
    )


@pytest.mark.django_db
def test_a_queryset_update_of_identity_is_refused_too(order, titre):
    with pytest.raises(IntegrityError, match="keeps what was ordered"), transaction.atomic():
        OrderedTest.objects.filter(pk=order.pk).update(test=titre)


# --- A cancelled order ----------------------------------------------------------------------------


@pytest.mark.django_db
@pytest.mark.parametrize(
    "assignment",
    [
        "revision = 9",
        "cancel_reason = 'Another reason'",
        "status = 'ordered'",
        "priority = 'stat'",
        "requested_by = 'laboratory'",
        "cancelled_at = now()",
    ],
)
def test_a_cancelled_order_is_kept_as_it_was_cancelled(cs, order, assignment):
    cancel(cs, order)
    refused(
        f"UPDATE accessions_orderedtest SET {assignment} WHERE id = %s",
        [order.pk],
        match="kept as it was cancelled",
    )
    with pytest.raises(IntegrityError, match="kept as it was cancelled"), transaction.atomic():
        OrderedTest.objects.filter(pk=order.pk).update(revision=7)


# --- The accession and the specimen ---------------------------------------------------------------


@pytest.mark.django_db
def test_a_cancelled_accession_takes_no_order_and_changes_none(cs, specimen, chem, titre, order):
    cancel_accession(
        actor=cs, accession_id=specimen.accession_id, expected_revision=1, reason="Twice"
    )
    refused(
        "UPDATE accessions_orderedtest SET status = 'in_progress' WHERE id = %s",
        [order.pk],
        match="cancelled accession",
    )
    refused(
        "UPDATE accessions_orderedtest SET priority = 'stat' WHERE id = %s",
        [order.pk],
        match="cancelled accession",
    )
    with transaction.atomic():
        with pytest.raises(IntegrityError, match="cancelled accession"):
            with transaction.atomic():
                insert(specimen, titre, cs)


@pytest.mark.django_db
def test_an_order_is_on_a_specimen_of_its_accession(cs, specimen, elsewhere, chem, titre):
    other_accession, other_specimen = elsewhere
    refused(
        "INSERT INTO accessions_orderedtest (accession_id, specimen_id, test_id, "
        "test_revision_id, priority, requested_by, outside_rule, outside_reason, status, "
        "cancel_reason, revision, ordered_at, ordered_by_id) "
        "VALUES (%s, %s, %s, %s, 'routine', 'submitter', false, '', 'ordered', '', 1, now(), %s)",
        [other_accession.pk, specimen.pk, titre.pk, titre.current_revision_id, cs.pk],
        match="specimen of its accession",
    )


@pytest.mark.django_db
def test_an_order_not_cancelled_is_on_an_accepted_specimen(cs, add, chem, titre, leaked):
    pending = add()
    rejected = add(decision="rejected", rejection_reason=leaked.pk, rejection_note="Empty")
    for specimen in (pending, rejected):
        with pytest.raises(IntegrityError, match="accepted specimen"), transaction.atomic():
            insert(specimen, chem, cs)
        with pytest.raises(IntegrityError, match="accepted specimen"), transaction.atomic():
            insert(specimen, chem, cs, status="in_progress")
    # A row already cancelled may be kept for a specimen that takes no test.
    insert(
        rejected,
        chem,
        cs,
        status="cancelled",
        cancel_reason="Rejected after all.",
        cancelled_at=datetime.datetime(2026, 1, 6, tzinfo=datetime.UTC),
        cancelled_by_id=cs.pk,
    )
    assert OrderedTest.objects.get().is_cancelled


@pytest.mark.django_db
def test_an_order_keeps_a_revision_of_the_test_it_orders(cs, specimen, chem, titre):
    with pytest.raises(IntegrityError, match="revision of the test"), transaction.atomic():
        insert(specimen, chem, cs, test_revision_id=titre.current_revision_id)


@pytest.mark.django_db
def test_a_specimen_with_an_open_order_is_not_rejected_or_put_back_by_sql(
    cs, specimen, order, leaked
):
    refused(
        "UPDATE accessions_specimen SET decision = 'rejected', rejection_reason_id = %s, "
        "rejection_note = 'Empty' WHERE id = %s",
        [leaked.pk, specimen.pk],
        match="Tests are ordered on this specimen",
    )
    refused(
        "UPDATE accessions_specimen SET decision = 'pending', decided_at = NULL, "
        "decided_by_id = NULL WHERE id = %s",
        [specimen.pk],
        match="Tests are ordered on this specimen",
    )
    with pytest.raises(IntegrityError, match="Tests are ordered"), transaction.atomic():
        Specimen.objects.filter(pk=specimen.pk).update(
            decision="rejected", rejection_reason=leaked, rejection_note="Empty"
        )
    assert Specimen.objects.get(pk=specimen.pk).decision == "accepted"


@pytest.mark.django_db
def test_a_specimen_with_an_open_order_may_change_otherwise(cs, specimen, order):
    run("UPDATE accessions_specimen SET containers = 3 WHERE id = %s", [specimen.pk])
    run(
        "UPDATE accessions_specimen SET decision = 'deviation', deviation = 'Haemolysed', "
        "client_consulted = true, client_asked = true, report_statement = 'Potassium may read "
        "high.' WHERE id = %s",
        [specimen.pk],
    )
    assert Specimen.objects.get(pk=specimen.pk).decision == "deviation"


@pytest.mark.django_db
def test_a_specimen_may_be_rejected_once_its_orders_are_cancelled_or_were_never_open(
    cs, specimen, order, add, leaked
):
    cancel(cs, order)
    reject = (
        "UPDATE accessions_specimen SET decision = 'rejected', rejection_reason_id = %s, "
        "rejection_note = 'Empty' WHERE id = %s"
    )
    run(reject, [leaked.pk, specimen.pk])
    assert Specimen.objects.get(pk=specimen.pk).decision == "rejected"
    run(reject, [leaked.pk, add(decision="accepted").pk])


# --- Deleting -------------------------------------------------------------------------------------


@pytest.mark.django_db
def test_an_order_is_never_deleted(order, cs):
    refused("DELETE FROM accessions_orderedtest WHERE id = %s", [order.pk], match="never deleted")
    # An order's charges protect it before the delete reaches the database's refusal.
    refusal = "never deleted|referenced through protected foreign keys"
    with pytest.raises(IntegrityError, match=refusal), transaction.atomic():
        OrderedTest.objects.all().delete()
    cancel(cs, order)
    refused("DELETE FROM accessions_orderedtest WHERE id = %s", [order.pk], match="never deleted")
    assert OrderedTest.objects.count() == 1


# --- The index and the constraints ----------------------------------------------------------------


@pytest.mark.django_db
def test_a_specimen_has_one_open_order_of_a_test(cs, specimen, order, chem, titre):
    with pytest.raises(IntegrityError, match="orderedtest_one_open_per_specimen"):
        with transaction.atomic():
            insert(specimen, chem, cs)
    with pytest.raises(IntegrityError, match="orderedtest_one_open_per_specimen"):
        with transaction.atomic():
            insert(specimen, chem, cs, status="in_progress")
    insert(specimen, titre, cs)  # another test: fine
    cancelled = {
        "status": "cancelled",
        "cancel_reason": "Again",
        "cancelled_at": datetime.datetime(2026, 1, 6, tzinfo=datetime.UTC),
        "cancelled_by_id": cs.pk,
    }
    insert(specimen, chem, cs, **cancelled)  # cancelled ones are not held to the rule
    insert(specimen, chem, cs, **cancelled)
    assert OrderedTest.objects.filter(test=chem).count() == 3


@pytest.mark.django_db
def test_the_index_refuses_the_same_through_the_orm(cs, specimen, order, chem):
    clone = OrderedTest(
        accession_id=specimen.accession_id,
        specimen=specimen,
        test=chem,
        test_revision_id=chem.current_revision_id,
        ordered_by=cs,
    )
    with pytest.raises(IntegrityError), transaction.atomic():
        clone.save()
    with pytest.raises(ValidationError) as exc:
        clone.validate_constraints()
    assert "already ordered on this specimen" in str(exc.value)


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("assignment", "constraint"),
    [
        ("status = 'finished'", "orderedtest_status_value"),
        ("priority = 'urgent'", "orderedtest_priority_value"),
        ("requested_by = 'owner'", "orderedtest_requested_by_value"),
        ("status = 'cancelled'", "orderedtest_cancelled_with_reason"),  # no who, when, why
        (
            "status = 'cancelled', cancel_reason = '  ', cancelled_at = now(), "
            "cancelled_by_id = %(user)s",
            "orderedtest_cancelled_with_reason",
        ),
        (
            "status = 'cancelled', cancel_reason = 'x', cancelled_by_id = %(user)s",
            "orderedtest_cancelled_with_reason",
        ),
        ("cancel_reason = 'Reason on an open order'", "orderedtest_cancelled_with_reason"),
        ("cancelled_at = now()", "orderedtest_cancelled_with_reason"),
        ("cancelled_by_id = %(user)s", "orderedtest_cancelled_with_reason"),
    ],
)
def test_the_constraints_hold_against_sql(cs, order, assignment, constraint):
    refused(
        f"UPDATE accessions_orderedtest SET {assignment} WHERE id = %(id)s",
        {"id": order.pk, "user": cs.pk},
        match=constraint,
    )


@pytest.mark.django_db
@pytest.mark.parametrize(
    "values",
    [
        {"outside_rule": True, "outside_reason": ""},
        {"outside_rule": True, "outside_reason": "   "},
        {"outside_rule": False, "outside_reason": "A reason inside the rule"},
    ],
)
def test_an_order_outside_the_rule_records_why_and_one_inside_does_not(cs, specimen, titre, values):
    with pytest.raises(IntegrityError, match="orderedtest_outside_with_reason"):
        with transaction.atomic():
            insert(specimen, titre, cs, **values)
    insert(specimen, titre, cs, outside_rule=True, outside_reason="Asked for it.")


@pytest.mark.django_db
def test_raw_sql_refuses_whitespace_only_order_reasons(cs, specimen, titre, order):
    for point in WHITESPACE_CODE_POINTS:
        blank = chr(point)
        with (
            pytest.raises(IntegrityError, match="orderedtest_outside_with_reason"),
            transaction.atomic(),
        ):
            insert(specimen, titre, cs, outside_rule=True, outside_reason=blank)
        refused(
            "UPDATE accessions_orderedtest SET status = 'cancelled', cancel_reason = %s, "
            "cancelled_at = now(), cancelled_by_id = %s WHERE id = %s",
            [blank, cs.pk, order.pk],
            match="orderedtest_cancelled_with_reason",
        )


@pytest.mark.django_db
@pytest.mark.usefixtures("without_review_rules")
def test_the_database_holds_consistency_not_workflow(cs, specimen, chem, sup):
    """A raw write naming a retired test or a status out of sequence is accepted (by design):
    whether a test may be ordered is the service's rule."""
    from catalog.lab_tests import update_test

    update_test(
        actor=sup, test_id=chem.pk, expected_revision=chem.revision, reason="Gone", is_active=False
    )
    insert(specimen, chem, cs, status="reviewed")
    assert OrderedTest.objects.get().status == OrderStatus.REVIEWED


# --- Isolation ------------------------------------------------------------------------------------


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("isolation", ["REPEATABLE READ", "SERIALIZABLE"])
def test_saving_at_a_stricter_isolation_is_refused_by_service_and_database(
    cs, specimen, chem, titre, leaked, isolation
):
    (order,) = place(cs, specimen, chem)
    with transaction.atomic():
        run(f"SET TRANSACTION ISOLATION LEVEL {isolation}")
        with pytest.raises(ValidationError) as exc:
            place(cs, specimen, titre)
        assert ISOLATION in exc.value.messages
    with transaction.atomic():
        run(f"SET TRANSACTION ISOLATION LEVEL {isolation}")
        with pytest.raises(ValidationError) as exc:
            cancel_order(actor=cs, order_id=order.pk, expected_revision=1, reason="Twice")
        assert ISOLATION in exc.value.messages
    assert OrderedTest.objects.count() == 1 and OrderedTest.objects.get().status == "ordered"

    # The database refuses an insert, an update and the rejection of a specimen with an order.
    with pytest.raises(IntegrityError, match="READ COMMITTED"), transaction.atomic():
        run(f"SET TRANSACTION ISOLATION LEVEL {isolation}")
        insert(specimen, titre, cs)
    with pytest.raises(IntegrityError, match="READ COMMITTED"), transaction.atomic():
        run(f"SET TRANSACTION ISOLATION LEVEL {isolation}")
        run("UPDATE accessions_orderedtest SET priority = 'stat' WHERE id = %s", [order.pk])
    with pytest.raises(IntegrityError, match="READ COMMITTED"), transaction.atomic():
        run(f"SET TRANSACTION ISOLATION LEVEL {isolation}")
        run(
            "UPDATE accessions_specimen SET decision = 'rejected', rejection_reason_id = %s, "
            "rejection_note = 'Empty' WHERE id = %s",
            [leaked.pk, specimen.pk],
        )
    assert Specimen.objects.get(pk=specimen.pk).decision == "accepted"
    assert OrderedTest.objects.get().priority == "routine"
    # At READ COMMITTED it goes ahead.
    assert place(cs, specimen, titre)[0].status == OrderStatus.ORDERED
    cancel(cs, order)


@pytest.mark.django_db(transaction=True)
def test_ordering_at_a_stricter_isolation_is_refused_with_the_one_message(cs, specimen, chem):
    with transaction.atomic():
        run("SET TRANSACTION ISOLATION LEVEL SERIALIZABLE")
        with pytest.raises(ValidationError) as exc:
            order_tests(
                actor=cs,
                specimen_id=specimen.pk,
                expected_revision=specimen.revision,
                tests=[chem.pk],
                revisions_shown=shown(chem),
            )
        assert exc.value.messages == [ISOLATION]
