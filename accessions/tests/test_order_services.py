"""accessions.orders: ordering tests on specimens and cancelling an order, and the accession's
status following its orders; who may do each (and that the role is checked before anything else),
the typed arguments, the claims a form carries, the rule outside the catalog's offer, the frozen
revision, what the history keeps, and the refusal to reject, retype or move a specimen that has
open orders."""

import datetime
import json

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from accessions.models import Accession, Status
from accessions.order_models import RESULTED_STATUSES, OrderedTest, OrderStatus
from accessions.orders import (
    ALREADY_CANCELLED,
    ALREADY_ORDERED,
    CANCELLED_ACCESSION,
    HAS_RESULTS,
    NO_TESTS,
    NOT_TESTABLE,
    ONLY_OUTSIDE,
    ORDER_CHANGED,
    SHOWN_MISSING,
    SPECIMEN_CHANGED,
    audited,
    cancel_order,
    follow_orders,
    order_tests,
    status_from_orders,
)
from accessions.services import cancel_accession
from accessions.specimen_models import Decision, Specimen
from accessions.specimens import correct_specimen
from catalog.lab_tests import update_component, update_test
from core.models import AuditEvent

from .order_fixtures import (
    CANCELLERS,
    NOT_CANCELLERS,
    NOT_ORDERERS,
    ORDERERS,
    cancel,
    messages,
    place,
    shown,
)

pytest_plugins = ["accessions.tests.order_fixtures"]

# --- Who may do what ------------------------------------------------------------------------------


@pytest.mark.django_db
@pytest.mark.parametrize("role", ORDERERS)
def test_ordering_is_open_to_client_services_technologists_supervisors_and_admins(
    make_user, specimen, chem, role
):
    actor = make_user(f"o-{role}", role)
    (order,) = place(actor, specimen, chem)
    assert order.ordered_by_id == actor.pk
    assert AuditEvent.objects.get(action="orderedtest.ordered").actor_id == actor.pk


@pytest.mark.django_db
@pytest.mark.parametrize("role", NOT_ORDERERS)
def test_pathologists_and_billing_do_not_order(make_user, specimen, chem, role):
    actor = make_user(f"n-{role}", role)
    with pytest.raises(PermissionDenied):
        place(actor, specimen, chem)
    assert not OrderedTest.objects.exists()


@pytest.mark.django_db
def test_accounts_without_a_role_portal_inactive_and_nobody_do_not_order(
    make_user, specimen, chem, clinic
):
    refused = [
        make_user("norole"),
        make_user("portal", client=clinic),
        make_user("gone", "supervisor", is_active=False),
    ]
    for actor in refused:
        with pytest.raises(PermissionDenied):
            place(actor, specimen, chem)
    with pytest.raises(PermissionDenied):
        place(None, specimen, chem)
    assert not OrderedTest.objects.exists()
    assert not AuditEvent.objects.filter(action__startswith="orderedtest.").exists()


@pytest.mark.django_db
@pytest.mark.parametrize("role", CANCELLERS)
def test_cancelling_is_open_to_client_services_supervisors_and_admins(
    make_user, cs, specimen, chem, role
):
    (order,) = place(cs, specimen, chem)
    actor = make_user(f"c-{role}", role)
    cancelled = cancel(actor, order)
    assert cancelled.cancelled_by_id == actor.pk
    assert AuditEvent.objects.get(action="orderedtest.cancelled").actor_id == actor.pk


@pytest.mark.django_db
@pytest.mark.parametrize("role", NOT_CANCELLERS)
def test_technologists_pathologists_and_billing_do_not_cancel(make_user, cs, specimen, chem, role):
    (order,) = place(cs, specimen, chem)
    with pytest.raises(PermissionDenied):
        cancel(make_user(f"nc-{role}", role), order)
    assert OrderedTest.objects.get().status == OrderStatus.ORDERED


@pytest.mark.django_db
def test_portal_inactive_and_nobody_do_not_cancel(make_user, cs, specimen, chem, clinic):
    (order,) = place(cs, specimen, chem)
    for actor in (
        make_user("portal", client=clinic),
        make_user("gone", "supervisor", is_active=False),
        make_user("norole"),
        None,
    ):
        with pytest.raises(PermissionDenied):
            cancel(actor, order)
    assert OrderedTest.objects.get().status == OrderStatus.ORDERED


@pytest.mark.django_db
def test_the_role_is_checked_before_anything_is_validated_or_read(make_user, specimen, chem, cs):
    """A refused role gets PermissionDenied, never the ValidationError a bad argument would
    give, and learns nothing of whether the records exist."""
    billing = make_user("bill", "billing")
    with pytest.raises(PermissionDenied):
        order_tests(
            actor=billing,
            specimen_id="not a number",
            expected_revision=True,
            tests="abc",
            revisions_shown=None,
            priority="urgent",
            requested_by=None,
            outside_reason=7,
        )
    with pytest.raises(PermissionDenied):
        order_tests(
            actor=billing,
            specimen_id=999999,
            expected_revision=1,
            tests=[chem.pk],
            revisions_shown={chem.pk: 1},
        )
    technologist = make_user("tech2", "technologist")
    with pytest.raises(PermissionDenied):
        cancel_order(actor=technologist, order_id="x", expected_revision=None, reason="")
    with pytest.raises(PermissionDenied):
        cancel_order(actor=technologist, order_id=999999, expected_revision=1, reason="Why")


@pytest.mark.django_db
def test_a_role_taken_away_since_the_account_was_read_is_refused(make_user, specimen, chem):
    """The role is decided from the account as it stands when the change holds it, not from the
    object the caller read earlier."""
    actor = make_user("fading", "technologist")
    actor.groups.clear()
    with pytest.raises(PermissionDenied):
        place(actor, specimen, chem)
    keeper = make_user("fading2", "supervisor")
    (order,) = place(keeper, specimen, chem)
    keeper.groups.clear()
    with pytest.raises(PermissionDenied):
        cancel(keeper, order)
    assert OrderedTest.objects.get().status == OrderStatus.ORDERED


@pytest.mark.django_db
def test_an_account_deactivated_since_it_was_read_is_refused(make_user, specimen, chem):
    actor = make_user("leaving", "supervisor")
    type(actor).objects.filter(pk=actor.pk).update(is_active=False)
    assert actor.is_active  # the caller's object still says so
    with pytest.raises(PermissionDenied):
        place(actor, specimen, chem)


# --- Ordering -------------------------------------------------------------------------------------


@pytest.mark.django_db
def test_an_offered_test_is_ordered_against_its_current_revision(cs, specimen, chem):
    (order,) = place(cs, specimen, chem)
    order.refresh_from_db()
    assert order.status == OrderStatus.ORDERED
    assert order.accession_id == specimen.accession_id and order.specimen_id == specimen.pk
    assert order.test_id == chem.pk and order.test_revision_id == chem.current_revision_id
    assert (order.priority, order.requested_by) == ("routine", "submitter")
    assert order.outside_rule is False and order.outside_reason == ""
    assert order.revision == 1 and order.cancelled_at is None
    assert order.ordered_by_id == cs.pk
    assert order.test_code == "CHEM" and order.test_name == "Chemistry panel"


@pytest.mark.django_db
@pytest.mark.parametrize("collection", [list, tuple, set])
def test_several_tests_are_ordered_at_once_in_the_order_of_their_ids(
    cs, specimen, chem, titre, cow_pcr, make_user, collection
):
    ids = sorted([chem.pk, titre.pk])
    orders = order_tests(
        actor=cs,
        specimen_id=specimen.pk,
        expected_revision=specimen.revision,
        tests=collection([titre, chem.pk]),
        revisions_shown=shown(chem, titre),
    )
    assert [order.test_id for order in orders] == ids
    assert OrderedTest.objects.count() == 2
    assert AuditEvent.objects.filter(action="orderedtest.ordered").count() == 2


@pytest.mark.django_db
def test_a_test_given_twice_is_ordered_once(cs, specimen, chem):
    orders = place(cs, specimen, chem, chem)
    assert len(orders) == 1 and OrderedTest.objects.count() == 1


@pytest.mark.django_db
def test_priority_and_who_asked_are_kept(cs, specimen, chem):
    (order,) = place(cs, specimen, chem, priority="stat", requested_by="laboratory")
    order.refresh_from_db()
    assert (order.priority, order.requested_by) == ("stat", "laboratory")
    assert order.is_stat


@pytest.mark.django_db
def test_every_test_chosen_is_ordered_or_none(cs, specimen, chem, titre, sup):
    claim = shown(chem, titre)
    update_test(
        actor=sup,
        test_id=titre.pk,
        expected_revision=titre.revision,
        reason="Gone",
        is_active=False,
    )
    with pytest.raises(ValidationError):
        place(cs, specimen, chem, titre, revisions_shown=claim)
    assert not OrderedTest.objects.exists()
    assert not AuditEvent.objects.filter(action__startswith="orderedtest.").exists()


@pytest.mark.django_db
def test_the_same_test_may_be_ordered_on_another_specimen(cs, specimen, add, chem):
    place(cs, specimen, chem)
    second = add(decision="accepted")
    (order,) = place(cs, second, chem)
    assert order.specimen_id == second.pk and OrderedTest.objects.count() == 2


# --- Outside the catalog's rule -------------------------------------------------------------------


@pytest.mark.django_db
def test_a_test_the_catalog_does_not_offer_needs_a_reason(cs, specimen, cbc):
    """A whole-blood test ordered on serum."""
    with pytest.raises(ValidationError) as exc:
        place(cs, specimen, cbc)
    assert exc.value.message_dict["outside_reason"] and "Complete blood count" in messages(exc)[0]
    for blank in ("", "   ", None):
        with pytest.raises(ValidationError):
            place(cs, specimen, cbc, outside_reason=blank)
    assert not OrderedTest.objects.exists()
    (order,) = place(cs, specimen, cbc, outside_reason="  The lab asked for it on serum.  ")
    assert order.outside_rule is True
    assert order.outside_reason == "The lab asked for it on serum."


@pytest.mark.django_db
def test_a_test_for_another_species_is_outside_the_rule_too(cs, specimen, cow_pcr):
    with pytest.raises(ValidationError):
        place(cs, specimen, cow_pcr)
    (order,) = place(cs, specimen, cow_pcr, outside_reason="Cross-species check.")
    assert order.outside_rule is True


@pytest.mark.django_db
def test_a_reason_is_refused_when_every_test_is_offered(cs, specimen, chem, titre):
    with pytest.raises(ValidationError) as exc:
        place(cs, specimen, chem, titre, outside_reason="Because.")
    assert exc.value.message_dict["outside_reason"] == [ONLY_OUTSIDE]
    assert not OrderedTest.objects.exists()


@pytest.mark.django_db
def test_a_reason_given_with_a_mix_belongs_to_the_tests_outside_only(cs, specimen, chem, cbc):
    orders = place(cs, specimen, chem, cbc, outside_reason="The lab asked for the count.")
    by_test = {order.test_id: order for order in orders}
    assert by_test[chem.pk].outside_rule is False and by_test[chem.pk].outside_reason == ""
    assert by_test[cbc.pk].outside_rule is True
    assert by_test[cbc.pk].outside_reason == "The lab asked for the count."


@pytest.mark.django_db
def test_a_specimen_whose_type_was_retired_since_still_takes_the_tests_it_was_offered(
    cs, specimen, chem, sup, serum
):
    """What an order decides is the catalog's offer, matched as given (catalog.selectors)."""
    from catalog.models import SpecimenType

    SpecimenType.objects.filter(pk=serum.pk).update(is_active=False)
    (order,) = place(cs, specimen, chem)
    assert order.outside_rule is False


# --- One open order of a test on a specimen -------------------------------------------------------


@pytest.mark.django_db
def test_a_test_already_ordered_on_the_specimen_is_refused_with_a_message(
    cs, specimen, chem, titre
):
    place(cs, specimen, chem)
    with pytest.raises(ValidationError) as exc:
        place(cs, specimen, chem, titre)
    assert exc.value.message_dict["tests"] == [ALREADY_ORDERED.format(names="Chemistry panel")]
    assert OrderedTest.objects.count() == 1  # the new one beside it was not ordered either


@pytest.mark.django_db
def test_a_test_may_be_ordered_again_once_its_order_is_cancelled(cs, specimen, chem):
    (first,) = place(cs, specimen, chem)
    cancel(cs, first)
    (second,) = place(cs, specimen, chem)
    assert second.pk != first.pk and second.status == OrderStatus.ORDERED
    assert list(OrderedTest.objects.order_by("pk").values_list("status", flat=True)) == [
        "cancelled",
        "ordered",
    ]
    with pytest.raises(ValidationError):
        place(cs, specimen, chem)


@pytest.mark.django_db
def test_a_test_with_results_still_counts_as_ordered(cs, specimen, chem):
    (order,) = place(cs, specimen, chem)
    OrderedTest.objects.filter(pk=order.pk).update(status=OrderStatus.IN_PROGRESS)
    with pytest.raises(ValidationError) as exc:
        place(cs, specimen, chem)
    assert ALREADY_ORDERED.format(names="Chemistry panel") in messages(exc)


# --- The tests chosen must be orderable -----------------------------------------------------------


@pytest.mark.django_db
def test_a_retired_test_is_not_ordered(cs, sup, specimen, chem):
    claim = shown(chem)
    update_test(
        actor=sup, test_id=chem.pk, expected_revision=chem.revision, reason="Gone", is_active=False
    )
    with pytest.raises(ValidationError) as exc:
        place(cs, specimen, chem, revisions_shown=claim)
    assert "Chemistry panel is not offered for ordering" in messages(exc)[0]
    assert not OrderedTest.objects.exists()


@pytest.mark.django_db
def test_a_test_that_reports_nothing_is_not_ordered(
    cs, sup, specimen, make_test, clinpath, dog, serum
):
    empty = make_test("EMPTY", "Empty test", clinpath, [dog], [serum], components=())
    with pytest.raises(ValidationError) as exc:
        place(cs, specimen, empty)
    assert "not offered for ordering" in messages(exc)[0]


@pytest.mark.django_db
def test_a_test_whose_components_are_all_retired_is_not_ordered(
    cs, sup, specimen, make_test, clinpath, dog, serum
):
    one = make_test("ONE", "One line", clinpath, [dog], [serum], components=(("ONLY", None),))
    component = one.components.get()
    update_component(
        actor=sup,
        component_id=component.pk,
        expected_revision=component.revision,
        reason="Gone",
        is_active=False,
    )
    with pytest.raises(ValidationError) as exc:
        place(cs, specimen, one)
    assert "not offered for ordering" in messages(exc)[0]


@pytest.mark.django_db
def test_a_test_that_does_not_exist_is_refused(cs, specimen):
    with pytest.raises(ValidationError) as exc:
        order_tests(
            actor=cs,
            specimen_id=specimen.pk,
            expected_revision=specimen.revision,
            tests=[987654],
            revisions_shown={987654: 1},
        )
    assert exc.value.message_dict["tests"] == ["Choose tests from the list."]


@pytest.mark.django_db
def test_every_test_refused_is_named_at_once(cs, sup, specimen, chem, titre):
    for test in (chem, titre):
        update_test(
            actor=sup,
            test_id=test.pk,
            expected_revision=test.revision,
            reason="Gone",
            is_active=False,
        )
    with pytest.raises(ValidationError) as exc:
        place(cs, specimen, chem, titre, revisions_shown={chem.pk: 99, titre.pk: 99})
    text = " ".join(messages(exc))
    assert "Chemistry panel" in text and "Antibody titre" in text


# --- Claims ---------------------------------------------------------------------------------------


@pytest.mark.django_db
def test_a_specimen_changed_since_the_form_was_shown_is_refused(cs, specimen):
    claimed = specimen.revision
    correct_specimen(
        actor=cs,
        specimen_id=specimen.pk,
        expected_revision=claimed,
        reason="Recount",
        containers=2,
    )
    with pytest.raises(ValidationError) as exc:
        order_tests(
            actor=cs,
            specimen_id=specimen.pk,
            expected_revision=claimed,
            tests=[1],
            revisions_shown={1: 1},
        )
    assert messages(exc) == [SPECIMEN_CHANGED]


@pytest.mark.django_db
def test_a_specimen_that_does_not_exist_is_refused_with_the_changed_message(cs, chem):
    with pytest.raises(ValidationError) as exc:
        order_tests(
            actor=cs,
            specimen_id=987654,
            expected_revision=1,
            tests=[chem.pk],
            revisions_shown=shown(chem),
        )
    assert messages(exc) == [SPECIMEN_CHANGED]


@pytest.mark.django_db
def test_a_test_changed_in_the_catalog_since_the_form_was_shown_is_refused(cs, sup, specimen, chem):
    claim = shown(chem)
    update_test(
        actor=sup,
        test_id=chem.pk,
        expected_revision=chem.revision,
        reason="Rename",
        name="Chemistry panel, large",
    )
    with pytest.raises(ValidationError) as exc:
        place(cs, specimen, chem, revisions_shown=claim)
    assert "changed in the catalog since the page was shown" in messages(exc)[0]
    assert not OrderedTest.objects.exists()
    # Claiming the revision now in force orders it.
    (order,) = place(cs, specimen, chem)
    assert order.test_revision.number == claim[chem.pk] + 1


@pytest.mark.django_db
@pytest.mark.parametrize(
    "claim",
    [
        lambda pk, n: None,
        lambda pk, n: [],
        lambda pk, n: str(n),
        lambda pk, n: {},
        lambda pk, n: {"CHEM": n},  # not an id
        lambda pk, n: {True: n},
        lambda pk, n: {str(pk): n},
        lambda pk, n: {pk: True},
        lambda pk, n: {pk: str(n)},
        lambda pk, n: {pk: float(n)},
        lambda pk, n: {pk: None},
    ],
)
def test_the_claim_of_each_test_is_required_and_typed(cs, specimen, chem, claim):
    with pytest.raises(ValidationError) as exc:
        place(cs, specimen, chem, revisions_shown=claim(chem.pk, chem.current_revision.number))
    assert SHOWN_MISSING in messages(exc)
    assert not OrderedTest.objects.exists()


@pytest.mark.django_db
def test_a_claim_missing_for_one_of_several_tests_refuses_them_all(cs, specimen, chem, titre):
    number = chem.current_revision.number
    with pytest.raises(ValidationError) as exc:
        place(cs, specimen, chem, titre, revisions_shown={chem.pk: number})
    assert SHOWN_MISSING in messages(exc)
    assert not OrderedTest.objects.exists()
    # A claim for a test not ordered is ignored.
    place(cs, specimen, chem, revisions_shown={chem.pk: number, 987654: 4})


# --- The specimen must take tests -----------------------------------------------------------------


@pytest.mark.django_db
def test_a_pending_specimen_takes_no_test(cs, add, chem):
    pending = add()
    assert pending.decision == Decision.PENDING
    with pytest.raises(ValidationError) as exc:
        place(cs, pending, chem)
    assert messages(exc) == [NOT_TESTABLE.format(decision="not decided yet")]
    assert not OrderedTest.objects.exists()


@pytest.mark.django_db
def test_a_rejected_specimen_takes_no_test(cs, add, chem, leaked):
    rejected = add(decision="rejected", rejection_reason=leaked.pk, rejection_note="Empty")
    with pytest.raises(ValidationError) as exc:
        place(cs, rejected, chem)
    assert messages(exc) == [NOT_TESTABLE.format(decision="rejected")]


@pytest.mark.django_db
def test_a_specimen_accepted_with_a_deviation_takes_tests(cs, add, chem):
    deviant = add(
        decision="deviation",
        deviation="Slightly haemolysed.",
        client_consulted=True,
        client_asked=True,
        report_statement="Potassium may read high.",
    )
    (order,) = place(cs, deviant, chem)
    assert order.specimen_id == deviant.pk


@pytest.mark.django_db
def test_a_cancelled_accession_takes_no_order_and_has_none_cancelled(cs, specimen, chem, add):
    (kept,) = place(cs, specimen, chem)
    other = add(decision="accepted")
    cancel_accession(
        actor=cs, accession_id=specimen.accession_id, expected_revision=1, reason="Duplicate"
    )
    with pytest.raises(ValidationError) as exc:
        place(cs, other, chem)
    assert messages(exc) == [CANCELLED_ACCESSION]
    with pytest.raises(ValidationError) as exc:
        cancel(cs, kept)
    assert messages(exc) == [CANCELLED_ACCESSION]
    assert OrderedTest.objects.get().status == OrderStatus.ORDERED
    assert Accession.objects.get(pk=specimen.accession_id).status == Status.CANCELLED


# --- Typed arguments ------------------------------------------------------------------------------


@pytest.mark.django_db
@pytest.mark.parametrize("bad", ["1", 1.0, True, None, [1], {"id": 1}])
def test_the_specimen_is_an_id_or_a_specimen(cs, chem, specimen, bad):
    with pytest.raises(ValidationError):
        order_tests(
            actor=cs,
            specimen_id=bad,
            expected_revision=specimen.revision,
            tests=[chem.pk],
            revisions_shown=shown(chem),
        )
    assert not OrderedTest.objects.exists()


@pytest.mark.django_db
def test_the_specimen_may_be_given_as_a_record(cs, chem, specimen):
    (order,) = order_tests(
        actor=cs,
        specimen_id=specimen,
        expected_revision=specimen.revision,
        tests=[chem],
        revisions_shown=shown(chem),
    )
    assert order.specimen_id == specimen.pk


@pytest.mark.django_db
@pytest.mark.parametrize("bad", ["1", 1.0, True, None, -1.5])
def test_the_revisions_are_whole_numbers(cs, chem, specimen, bad):
    with pytest.raises(ValidationError):
        order_tests(
            actor=cs,
            specimen_id=specimen.pk,
            expected_revision=bad,
            tests=[chem.pk],
            revisions_shown=shown(chem),
        )
    (order,) = place(cs, specimen, chem)
    with pytest.raises(ValidationError):
        cancel_order(actor=cs, order_id=order.pk, expected_revision=bad, reason="Twice")
    assert OrderedTest.objects.get().status == OrderStatus.ORDERED


@pytest.mark.django_db
@pytest.mark.parametrize("bad", ["CHEM", b"CHEM", {"CHEM": 1}, [None], [1.5], [True], ["1"], [[1]]])
def test_invalid_selection_returns_a_tests_field_error(cs, chem, specimen, bad):
    if isinstance(bad, dict):
        bad = {chem.pk: 1}
    with pytest.raises(ValidationError) as exc:
        order_tests(
            actor=cs,
            specimen_id=specimen.pk,
            expected_revision=specimen.revision,
            tests=bad,
            revisions_shown=shown(chem),
        )
    assert set(exc.value.message_dict) == {"tests"}
    assert not OrderedTest.objects.exists()


@pytest.mark.django_db
def test_no_tests_is_a_message(cs, specimen):
    with pytest.raises(ValidationError) as exc:
        order_tests(
            actor=cs,
            specimen_id=specimen.pk,
            expected_revision=specimen.revision,
            tests=[],
            revisions_shown={},
        )
    assert messages(exc) == [NO_TESTS]


@pytest.mark.django_db
def test_generator_of_valid_ids_is_refused(cs, chem, titre, specimen):
    # Ruled (O-07): callers must pass a list, tuple or set.
    with pytest.raises(ValidationError) as exc:
        order_tests(
            actor=cs,
            specimen_id=specimen.pk,
            expected_revision=specimen.revision,
            tests=(test.pk for test in (chem, titre, chem)),
            revisions_shown=shown(chem, titre),
        )
    assert set(exc.value.message_dict) == {"tests"}
    assert not OrderedTest.objects.exists()
    assert not AuditEvent.objects.filter(action="orderedtest.ordered").exists()


@pytest.mark.django_db
@pytest.mark.parametrize("name", ["priority", "requested_by"])
@pytest.mark.parametrize("bad", ["urgent", "STAT", "Routine", "", None, 1, True, ["stat"]])
def test_priority_and_requested_by_are_one_of_their_choices(cs, chem, specimen, name, bad):
    with pytest.raises(ValidationError) as exc:
        place(cs, specimen, chem, **{name: bad})
    assert name in exc.value.message_dict
    assert not OrderedTest.objects.exists()


@pytest.mark.django_db
@pytest.mark.parametrize("bad", [5, ["why"], b"why", True])
def test_the_reason_for_ordering_outside_is_text(cs, cbc, specimen, bad):
    with pytest.raises(ValidationError) as exc:
        place(cs, specimen, cbc, outside_reason=bad)
    assert "outside_reason" in exc.value.message_dict


@pytest.mark.django_db
def test_the_reason_for_ordering_outside_has_a_limit(cs, cbc, specimen):
    from accessions.order_models import NARRATIVE_MAX

    with pytest.raises(ValidationError) as exc:
        place(cs, specimen, cbc, outside_reason="x" * (NARRATIVE_MAX + 1))
    assert "outside_reason" in exc.value.message_dict
    (order,) = place(cs, specimen, cbc, outside_reason="x" * NARRATIVE_MAX)
    assert len(order.outside_reason) == NARRATIVE_MAX


# --- Cancelling -----------------------------------------------------------------------------------


@pytest.mark.django_db
def test_cancelling_keeps_the_order_with_who_when_and_why(cs, specimen, chem):
    (order,) = place(cs, specimen, chem)
    before = timezone.now()
    cancelled = cancel(cs, order, reason="  Ordered on the wrong dog.  ")
    stored = OrderedTest.objects.get(pk=order.pk)
    assert stored.status == OrderStatus.CANCELLED and stored.is_cancelled and not stored.is_open
    assert stored.cancel_reason == "Ordered on the wrong dog."
    assert stored.cancelled_by_id == cs.pk and stored.cancelled_at >= before
    assert stored.revision == 2 and cancelled.revision == 2
    assert stored.test_revision_id == chem.current_revision_id  # what was ordered is kept


@pytest.mark.django_db
@pytest.mark.parametrize("bad", [None, "", "   ", 5, ["x"], b"x", True])
def test_cancelling_needs_a_reason_as_text(cs, specimen, chem, bad):
    (order,) = place(cs, specimen, chem)
    with pytest.raises(ValidationError) as exc:
        cancel(cs, order, reason=bad)
    assert "reason" in exc.value.message_dict
    assert OrderedTest.objects.get().status == OrderStatus.ORDERED


@pytest.mark.django_db
def test_the_reason_for_cancelling_has_a_limit(cs, specimen, chem):
    from accessions.order_models import NARRATIVE_MAX

    (order,) = place(cs, specimen, chem)
    with pytest.raises(ValidationError):
        cancel(cs, order, reason="x" * (NARRATIVE_MAX + 1))
    cancel(cs, order, reason="x" * NARRATIVE_MAX)


@pytest.mark.django_db
def test_an_order_cancelled_already_is_refused(cs, specimen, chem):
    (order,) = place(cs, specimen, chem)
    cancel(cs, order)
    with pytest.raises(ValidationError) as exc:
        cancel(cs, order, expected_revision=2)
    assert messages(exc) == [ALREADY_CANCELLED]
    assert AuditEvent.objects.filter(action="orderedtest.cancelled").count() == 1


@pytest.mark.django_db
def test_an_order_changed_since_the_form_was_shown_is_refused(cs, specimen, chem):
    (order,) = place(cs, specimen, chem)
    with pytest.raises(ValidationError) as exc:
        cancel(cs, order, expected_revision=7)
    assert messages(exc) == [ORDER_CHANGED]
    with pytest.raises(ValidationError) as exc:
        cancel_order(actor=cs, order_id=987654, expected_revision=1, reason="Gone")
    assert messages(exc) == [ORDER_CHANGED]


@pytest.mark.django_db
@pytest.mark.parametrize(
    "status", [OrderStatus.IN_PROGRESS, OrderStatus.COMPLETE, OrderStatus.REVIEWED]
)
@pytest.mark.usefixtures("without_review_rules")
def test_an_order_with_results_is_not_cancelled(cs, specimen, chem, status):
    (order,) = place(cs, specimen, chem)
    OrderedTest.objects.filter(pk=order.pk).update(status=status)
    with pytest.raises(ValidationError) as exc:
        cancel(cs, order)
    assert messages(exc) == [HAS_RESULTS]
    assert OrderedTest.objects.get().status == status


@pytest.mark.django_db
@pytest.mark.parametrize("bad", ["1", 1.0, True, None])
def test_the_order_to_cancel_is_an_id_or_an_order(cs, specimen, chem, bad):
    (order,) = place(cs, specimen, chem)
    with pytest.raises(ValidationError):
        cancel_order(actor=cs, order_id=bad, expected_revision=1, reason="Twice")
    cancel_order(actor=cs, order_id=order, expected_revision=1, reason="Twice")  # a record is fine


# --- The frozen revision --------------------------------------------------------------------------


@pytest.mark.django_db
def test_a_later_catalog_change_does_not_alter_an_order(cs, sup, specimen, chem):
    from catalog.lab_tests import add_component
    from catalog.models import ResultKind

    (order,) = place(cs, specimen, chem)
    frozen, number = order.test_revision_id, order.test_revision.number
    update_test(
        actor=sup, test_id=chem.pk, expected_revision=chem.revision, reason="Rename", name="Renamed"
    )
    add_component(
        actor=sup, test_id=chem.pk, code="CL", name="Chloride", kind=ResultKind.TEXT, order=9
    )
    chem.refresh_from_db()
    assert chem.current_revision.number == number + 2
    stored = OrderedTest.objects.select_related("test_revision").get(pk=order.pk)
    assert stored.test_revision_id == frozen and stored.test_revision.number == number
    assert stored.test_name == "Chemistry panel"
    lines = [line["code"] for line in stored.test_revision.content["components"]]
    assert lines == ["K", "NA"]
    # A new order of the retired-and-renamed test is against revision 3.
    cancel(cs, order)
    (again,) = place(cs, specimen, chem)
    assert again.test_revision.number == number + 2


# --- What the history keeps -----------------------------------------------------------------------


@pytest.mark.django_db
def test_ordering_is_audited_with_what_was_ordered_and_no_contact_details(
    cs, receive, rex, vet, chem, add
):
    accession = receive(
        animals=[rex],
        veterinarian=vet,
        veterinarian_licence="SYN-LIC-0001",
        owner_name="Pat Syntheticowner",
    )
    specimen = add(
        accession_id=accession.pk, subject=accession.subjects.get().pk, decision="accepted"
    )
    (order,) = place(cs, specimen, chem, priority="stat", requested_by="laboratory")
    event = AuditEvent.objects.get(action="orderedtest.ordered")
    assert event.object_type == "accessions.orderedtest" and event.object_id == str(order.pk)
    assert event.actor_id == cs.pk and event.before == {} and event.reason == ""
    assert event.after == {
        "accession": accession.number,
        "specimen": specimen.code,
        "test": chem.pk,
        "test_code": "CHEM",
        "test_name": "Chemistry panel",
        "test_revision": chem.current_revision.number,
        "priority": "stat",
        "requested_by": "laboratory",
        "outside_rule": False,
        "outside_reason": "",
        "status": "ordered",
        "ordered_at": order.ordered_at.isoformat(),
        "cancel_reason": "",
        "cancelled_at": None,
    }
    cancelled = cancel(cs, order, reason="Wrong tube drawn.")
    everything = json.dumps(
        [
            [event.before, event.after, event.reason]
            for event in AuditEvent.objects.filter(
                object_type__in=["accessions.orderedtest", "accessions.accession"],
                action__startswith="orderedtest.",
            )
        ]
    )
    for personal in ("Syntheticowner", "SYN-LIC-0001", "vet@clinic", "Synthetic Veterinarian"):
        assert personal not in everything
    assert audited(cancelled)["cancelled_at"] == cancelled.cancelled_at.isoformat()


@pytest.mark.django_db
def test_the_instants_are_kept_to_the_microsecond(cs, specimen, chem):
    (order,) = place(cs, specimen, chem)
    after = AuditEvent.objects.get(action="orderedtest.ordered").after
    assert datetime.datetime.fromisoformat(after["ordered_at"]) == order.ordered_at
    assert "." in after["ordered_at"] or order.ordered_at.microsecond == 0


@pytest.mark.django_db
def test_an_outside_reason_is_audited_as_written(cs, specimen, cbc):
    place(cs, specimen, cbc, outside_reason="  Run on serum by agreement.  ")
    after = AuditEvent.objects.get(action="orderedtest.ordered").after
    assert after["outside_rule"] is True and after["outside_reason"] == "Run on serum by agreement."


@pytest.mark.django_db
def test_cancelling_is_audited_with_before_after_and_the_reason(cs, specimen, chem):
    (order,) = place(cs, specimen, chem)
    cancel(cs, order, reason="Wrong tube drawn.")
    event = AuditEvent.objects.get(action="orderedtest.cancelled")
    assert event.reason == "Wrong tube drawn."
    assert event.before["status"] == "ordered" and event.before["cancel_reason"] == ""
    assert event.after["status"] == "cancelled"
    assert event.after["cancel_reason"] == "Wrong tube drawn."
    stored = OrderedTest.objects.get(pk=order.pk)
    assert event.after["cancelled_at"] == stored.cancelled_at.isoformat()
    assert event.after["test_code"] == "CHEM" and event.after["specimen"] == specimen.code


@pytest.mark.django_db
def test_a_refused_change_leaves_no_audit_event(cs, specimen, chem, cbc):
    with pytest.raises(ValidationError):
        place(cs, specimen, chem, cbc)  # cbc needs a reason
    (order,) = place(cs, specimen, chem)
    before = AuditEvent.objects.count()
    with pytest.raises(ValidationError):
        cancel(cs, order, reason="")
    with pytest.raises(ValidationError):
        place(cs, specimen, chem)
    assert AuditEvent.objects.count() == before


# --- The accession's status follows its orders ----------------------------------------------------


@pytest.mark.django_db
def test_ordering_and_cancelling_leave_a_received_accession_received(cs, specimen, chem, titre):
    accession = Accession.objects.get(pk=specimen.accession_id)
    assert accession.status == Status.RECEIVED
    orders = place(cs, specimen, chem, titre)
    cancel(cs, orders[0])
    after = Accession.objects.get(pk=accession.pk)
    assert after.status == Status.RECEIVED and after.revision == accession.revision
    assert not AuditEvent.objects.filter(action="accession.status_followed").exists()


@pytest.mark.django_db
def test_the_accession_becomes_in_progress_once_an_order_has_results(cs, specimen, chem, titre):
    accession = Accession.objects.get(pk=specimen.accession_id)
    first, _second = place(cs, specimen, chem, titre)
    OrderedTest.objects.filter(pk=first.pk).update(status=OrderStatus.IN_PROGRESS)
    with transaction.atomic():
        locked = Accession.objects.select_for_update().get(pk=accession.pk)
        assert follow_orders(locked, actor=cs, cause="Entered results") == Status.IN_PROGRESS
    stored = Accession.objects.get(pk=accession.pk)
    assert stored.status == Status.IN_PROGRESS and stored.revision == accession.revision + 1
    event = AuditEvent.objects.get(action="accession.status_followed")
    assert event.object_type == "accessions.accession" and event.actor_id == cs.pk
    assert event.before == {"status": "received", "number": accession.number}
    assert event.after == {
        "status": "in_progress",
        "number": accession.number,
        "cause": "Entered results",
    }


@pytest.mark.django_db
def test_a_status_followed_makes_an_open_correction_form_stale(cs, specimen, chem):
    from accessions.services import correct_accession

    accession = Accession.objects.get(pk=specimen.accession_id)
    (order,) = place(cs, specimen, chem)
    OrderedTest.objects.filter(pk=order.pk).update(status=OrderStatus.IN_PROGRESS)
    with transaction.atomic():
        follow_orders(
            Accession.objects.select_for_update().get(pk=accession.pk), actor=cs, cause="Results"
        )
    with pytest.raises(ValidationError):
        correct_accession(
            actor=cs,
            accession_id=accession.pk,
            expected_revision=accession.revision,
            reason="Reference",
            client_reference="REF-1",
        )


@pytest.mark.django_db
def test_the_accession_goes_back_to_received_when_no_order_has_results(cs, specimen, chem):
    accession = Accession.objects.get(pk=specimen.accession_id)
    (order,) = place(cs, specimen, chem)
    OrderedTest.objects.filter(pk=order.pk).update(status=OrderStatus.IN_PROGRESS)

    def follow():
        with transaction.atomic():
            locked = Accession.objects.select_for_update().get(pk=accession.pk)
            return follow_orders(locked, actor=cs, cause="Orders changed")

    assert follow() == Status.IN_PROGRESS
    assert follow() == Status.IN_PROGRESS  # nothing changed: no second event
    assert AuditEvent.objects.filter(action="accession.status_followed").count() == 1
    OrderedTest.objects.filter(pk=order.pk).update(status=OrderStatus.ORDERED)
    assert follow() == Status.RECEIVED
    assert AuditEvent.objects.filter(action="accession.status_followed").count() == 2


@pytest.mark.django_db
def test_an_in_progress_accession_stays_in_progress_when_another_test_is_ordered_or_cancelled(
    cs, specimen, chem, titre
):
    accession = Accession.objects.get(pk=specimen.accession_id)
    (first,) = place(cs, specimen, chem)
    OrderedTest.objects.filter(pk=first.pk).update(status=OrderStatus.IN_PROGRESS)
    Accession.objects.filter(pk=accession.pk).update(status=Status.IN_PROGRESS)
    (second,) = place(cs, specimen, titre)
    assert Accession.objects.get(pk=accession.pk).status == Status.IN_PROGRESS
    cancel(cs, second)
    stored = Accession.objects.get(pk=accession.pk)
    assert stored.status == Status.IN_PROGRESS and stored.revision == accession.revision
    assert not AuditEvent.objects.filter(action="accession.status_followed").exists()


@pytest.mark.django_db
def test_a_cancelled_accession_is_never_followed(cs, specimen, chem):
    (order,) = place(cs, specimen, chem)
    OrderedTest.objects.filter(pk=order.pk).update(status=OrderStatus.IN_PROGRESS)
    cancelled = cancel_accession(
        actor=cs, accession_id=specimen.accession_id, expected_revision=1, reason="Twice"
    )
    with transaction.atomic():
        assert follow_orders(cancelled, actor=cs, cause="x") == Status.CANCELLED
    assert Accession.objects.get(pk=cancelled.pk).status == Status.CANCELLED
    assert Accession.objects.get(pk=cancelled.pk).revision == cancelled.revision


@pytest.mark.parametrize(
    ("statuses", "expected"),
    [
        ([], Status.RECEIVED),
        (["ordered"], Status.RECEIVED),
        (["cancelled", "ordered"], Status.RECEIVED),
        (["in_progress"], Status.IN_PROGRESS),
        (["ordered", "complete"], Status.IN_PROGRESS),
        (["cancelled", "reviewed"], Status.IN_PROGRESS),
        (iter(["ordered", "in_progress"]), Status.IN_PROGRESS),
    ],
)
def test_status_from_orders(statuses, expected):
    assert status_from_orders(statuses) == expected


def test_the_resulted_statuses_are_the_ones_with_results_entered():
    assert set(RESULTED_STATUSES) == {"in_progress", "complete", "reviewed"}


# --- A specimen with open orders ------------------------------------------------------------------


def _correct(actor, specimen, **changes):
    return correct_specimen(
        actor=actor,
        specimen_id=specimen.pk,
        expected_revision=Specimen.objects.get(pk=specimen.pk).revision,
        reason=changes.pop("reason", "Bench check"),
        **changes,
    )


def _reject(reason):
    return {
        "decision": "rejected",
        "rejection_reason": reason.pk,
        "reason_shown": reason.label,
        "rejection_note": "Empty on arrival.",
    }


@pytest.mark.django_db
def test_a_specimen_with_an_open_order_is_not_rejected(cs, specimen, chem, titre, leaked):
    place(cs, specimen, chem, titre)
    with pytest.raises(ValidationError) as exc:
        _correct(cs, specimen, **_reject(leaked))
    assert messages(exc)[0].startswith("Tests are ordered on this specimen (CHEM, TITRE)")
    assert Specimen.objects.get(pk=specimen.pk).decision == Decision.ACCEPTED


@pytest.mark.django_db
def test_a_specimen_with_an_open_order_does_not_change_its_type(cs, specimen, chem, edta):
    place(cs, specimen, chem)
    with pytest.raises(ValidationError) as exc:
        _correct(cs, specimen, specimen_type=edta.pk, type_shown=edta.name)
    assert "Tests are ordered on this specimen (CHEM)" in messages(exc)[0]
    assert Specimen.objects.get(pk=specimen.pk).specimen_type_id == specimen.specimen_type_id


@pytest.mark.django_db
def test_a_specimen_with_an_open_order_does_not_change_its_animal(
    cs, receive, rex, rex2, chem, add
):
    accession = receive(animals=[rex, rex2])
    first, second = accession.subjects.order_by("sequence")
    specimen = add(accession_id=accession.pk, subject=first.pk, decision="accepted")
    place(cs, specimen, chem)
    with pytest.raises(ValidationError) as exc:
        _correct(cs, specimen, subject=second.pk)
    assert "Tests are ordered on this specimen" in messages(exc)[0]
    assert Specimen.objects.get(pk=specimen.pk).subject_id == first.pk


@pytest.mark.django_db
def test_other_corrections_of_a_specimen_with_orders_are_allowed(cs, specimen, chem, leaked):
    place(cs, specimen, chem)
    assert _correct(cs, specimen, containers=4).containers == 4
    # Accepted with a deviation still takes tests.
    changed = _correct(
        cs,
        specimen,
        decision="deviation",
        deviation="Slightly haemolysed.",
        client_consulted=True,
        client_asked=True,
        report_statement="Potassium may read high.",
    )
    assert changed.decision == Decision.DEVIATION


@pytest.mark.django_db
def test_a_cancelled_order_no_longer_holds_the_specimen(cs, specimen, chem, edta, leaked):
    (order,) = place(cs, specimen, chem)
    cancel(cs, order)
    assert _correct(cs, specimen, specimen_type=edta.pk, type_shown=edta.name).specimen_type == edta
    assert _correct(cs, specimen, **_reject(leaked)).decision == Decision.REJECTED


@pytest.mark.django_db
def test_an_order_on_one_specimen_does_not_hold_another(cs, specimen, add, chem, leaked):
    place(cs, specimen, chem)
    other = add(decision="accepted")
    assert _correct(cs, other, **_reject(leaked)).decision == Decision.REJECTED
