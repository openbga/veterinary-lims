"""Ordering a panel (accessions.orders.order_panel): every test of the panel ordered at once, each
order keeping the test's current revision and the panel's, what the history records, every refusal
saving nothing, who may order, a test cancelled on its own, an order from a derived specimen, and
what later changes to the panel leave alone; the database's rule for an order's panel (migration
0032); orders and panel changes racing on PostgreSQL; and the way down of migrations 0032 and
0031 while an order names a panel revision."""

import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import DatabaseError, IntegrityError, connection, connections, transaction
from django.db.migrations.executor import MigrationExecutor
from django.test import modify_settings

from accessions.days import laboratory_today
from accessions.derived import add_derived_specimen
from accessions.models import Accession, Status
from accessions.order_models import OrderedTest, OrderStatus
from accessions.orders import (
    CANCELLED_ACCESSION,
    NOT_TESTABLE,
    ONLY_OUTSIDE,
    OUTSIDE_NEEDS_REASON,
    PANEL_ALREADY_ORDERED,
    PANEL_CHANGED,
    PANEL_NOT_OFFERED,
    SECTION_RETIRED,
    SHOWN_MISSING,
    SPECIMEN_CHANGED,
    TEST_CHANGED,
    TEST_NOT_OFFERED,
    audited,
    order_panel,
)
from accessions.services import cancel_accession
from accessions.specimen_models import DerivedKind, Specimen
from catalog.lab_tests import update_component, update_test
from catalog.models import Panel, Test
from catalog.panels import create_panel, update_panel
from catalog.services import update_section
from core.models import AuditEvent

from .migration_helpers import current_subject_columns
from .order_fixtures import NOT_ORDERERS, ORDERERS, cancel, messages, place, shown

pytest_plugins = ["accessions.tests.order_fixtures"]

WAIT = 30


# --- Helpers ------------------------------------------------------------------------------------


def order_from(actor, specimen, panel, **values):
    """Order `panel` on `specimen` as a form loaded just now would: the specimen's revision, the
    panel's current revision and each of its tests' current revisions read from the database."""
    current = Panel.objects.select_related("current_revision").get(pk=panel.pk)
    revision = current.current_revision
    values.setdefault("panel_revision_shown", revision.number)
    values.setdefault("revisions_shown", shown(*Test.objects.filter(pk__in=revision.test_ids)))
    values.setdefault("expected_revision", Specimen.objects.get(pk=specimen.pk).revision)
    return order_panel(actor=actor, specimen_id=specimen.pk, panel=panel.pk, **values)


def world():
    """Everything an order writes: the orders, the audit events and each accession's revision."""
    return (
        OrderedTest.objects.count(),
        AuditEvent.objects.count(),
        list(Accession.objects.order_by("pk").values_list("pk", "revision", "status")),
    )


def refusal(call):
    """Run `call`, which must be refused with a ValidationError, and show that nothing was saved
    (no order, no audit event, no change to the accession). Returns the exception info."""
    before = world()
    with pytest.raises(ValidationError) as exc:
        call()
    assert world() == before
    return exc


def panel_events(order):
    return AuditEvent.objects.filter(object_type="accessions.orderedtest", object_id=str(order.pk))


@pytest.fixture
def make_panel(sup):
    def make(code, name, tests, species=(), actor=None):
        return create_panel(
            actor=actor or sup, code=code, name=name, tests=list(tests), species=list(species)
        )

    return make


@pytest.fixture
def screen(make_panel, chem, titre):
    """A panel of the chemistry test (dogs, serum or whole blood) and the titre (every species)."""
    return make_panel("SCREEN", "Screening panel", [chem, titre])


@pytest.fixture
def derive(cs, serum):
    def make(parent, kind=DerivedKind.ALIQUOT):
        return add_derived_specimen(
            actor=cs,
            parent_id=parent.pk,
            expected_revision=Specimen.objects.get(pk=parent.pk).revision,
            kind=kind,
            made_on=laboratory_today(),
            specimen_type=serum,
            type_shown=serum.name,
        )

    return make


def rename_test(sup, test, name):
    return update_test(
        actor=sup,
        test_id=test.pk,
        expected_revision=Test.objects.get(pk=test.pk).revision,
        reason="Renamed",
        name=name,
    )


def change_panel(sup, panel, reason="Reviewed", **data):
    return update_panel(
        actor=sup,
        panel_id=panel.pk,
        expected_revision=Panel.objects.get(pk=panel.pk).revision,
        reason=reason,
        **data,
    )


# --- Ordering a panel ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_every_test_of_the_panel_is_ordered_with_its_own_revision_and_the_panels(
    cs, specimen, screen, chem, titre
):
    orders = order_from(cs, specimen, screen)
    assert [order.test_id for order in orders] == sorted([chem.pk, titre.pk])
    revision = Panel.objects.get(pk=screen.pk).current_revision
    for order in orders:
        order.refresh_from_db()
        test = Test.objects.get(pk=order.test_id)
        assert order.test_revision_id == test.current_revision_id
        assert order.panel_revision_id == revision.pk
        assert (order.panel_code, order.panel_name) == ("SCREEN", "Screening panel")
        assert (order.status, order.revision, order.ordered_by_id) == (
            OrderStatus.ORDERED,
            1,
            cs.pk,
        )
        assert order.specimen_id == specimen.pk and order.accession_id == specimen.accession_id
        assert (order.priority, order.requested_by) == ("routine", "submitter")
        assert order.outside_rule is False and order.outside_reason == ""
    assert OrderedTest.objects.count() == 2
    assert Accession.objects.get(pk=specimen.accession_id).status == Status.RECEIVED


@pytest.mark.django_db
def test_each_order_is_audited_with_the_panel_code_and_revision(cs, specimen, screen):
    orders = order_from(cs, specimen, screen)
    events = AuditEvent.objects.filter(action="orderedtest.ordered")
    assert events.count() == 2
    for order in orders:
        (event,) = events.filter(object_id=str(order.pk))
        assert event.actor_id == cs.pk and event.after == audited(order)
        assert (event.after["panel"], event.after["panel_revision"]) == ("SCREEN", 1)
        assert event.after["test_revision"] == order.test_revision.number
        assert event.after["specimen"] == specimen.code


@pytest.mark.django_db
def test_an_order_of_a_test_on_its_own_names_no_panel(cs, specimen, chem):
    (order,) = place(cs, specimen, chem)
    assert order.panel_revision_id is None and (order.panel_code, order.panel_name) == ("", "")
    (event,) = panel_events(order)
    assert "panel" not in event.after and "panel_revision" not in event.after


@pytest.mark.django_db
def test_priority_and_who_asked_apply_to_every_order_of_the_panel(cs, specimen, screen):
    orders = order_from(cs, specimen, screen, priority="stat", requested_by="laboratory")
    assert len(orders) == 2
    for order in OrderedTest.objects.all():
        assert (order.priority, order.requested_by) == ("stat", "laboratory")
        assert order.is_stat
    assert {
        e.after["priority"] for e in AuditEvent.objects.filter(action="orderedtest.ordered")
    } == {"stat"}


@pytest.mark.django_db
def test_the_accession_follows_its_orders_and_the_history_says_which_panel_caused_it(
    cs, specimen, screen
):
    Accession.objects.filter(pk=specimen.accession_id).update(status=Status.IN_PROGRESS)
    order_from(cs, specimen, screen)
    assert Accession.objects.get(pk=specimen.accession_id).status == Status.RECEIVED
    event = AuditEvent.objects.get(action="accession.status_followed")
    assert event.after["cause"].startswith("Ordered panel SCREEN (")
    assert event.after["cause"].endswith(f") on {specimen.code}")
    assert "CHEM" in event.after["cause"] and "TITRE" in event.after["cause"]


@pytest.mark.django_db
def test_a_panel_may_be_given_as_a_record_and_the_panel_is_ordered_on_each_specimen(
    cs, specimen, add, screen, chem, titre
):
    orders = order_panel(
        actor=cs,
        specimen_id=specimen.pk,
        expected_revision=specimen.revision,
        panel=screen,
        panel_revision_shown=1,
        revisions_shown=shown(chem, titre),
    )
    assert len(orders) == 2
    second = add(decision="accepted")
    again = order_from(cs, second, screen)
    assert len(again) == 2 and OrderedTest.objects.count() == 4


# --- Refusals save nothing ----------------------------------------------------------------------


@pytest.mark.django_db
def test_a_retired_panel_is_not_ordered(cs, sup, specimen, screen):
    claim = shown(*Test.objects.all())
    change_panel(sup, screen, is_active=False)
    exc = refusal(lambda: order_from(cs, specimen, screen, revisions_shown=claim))
    assert exc.value.message_dict["panel"] == [PANEL_NOT_OFFERED.format(name="Screening panel")]


@pytest.mark.django_db
def test_a_panel_not_offered_for_the_animals_species_is_not_ordered(
    cs, specimen, make_panel, titre, cattle
):
    cattle_only = make_panel("CATTLE-ONLY", "Cattle screen", [titre], species=[cattle])
    exc = refusal(lambda: order_from(cs, specimen, cattle_only))
    assert exc.value.message_dict["panel"] == [PANEL_NOT_OFFERED.format(name="Cattle screen")]


@pytest.mark.django_db
def test_a_panel_offered_for_the_species_among_others_is_ordered(
    cs, specimen, make_panel, titre, dog, cattle
):
    mixed = make_panel("MIXED", "Mixed screen", [titre], species=[cattle, dog])
    (order,) = order_from(cs, specimen, mixed)
    assert order.panel_code == "MIXED"


@pytest.mark.django_db
def test_a_panel_revision_shown_stale_is_refused(cs, sup, specimen, screen, chem, titre):
    claim = shown(chem, titre)
    change_panel(sup, screen, name="Renamed screen")
    exc = refusal(
        lambda: order_from(cs, specimen, screen, panel_revision_shown=1, revisions_shown=claim)
    )
    assert exc.value.message_dict["panel"] == [PANEL_CHANGED.format(name="Renamed screen")]
    # Shown from the future is as stale.
    refusal(lambda: order_from(cs, specimen, screen, panel_revision_shown=3, revisions_shown=claim))
    (order, _other) = order_from(cs, specimen, screen, panel_revision_shown=2)
    assert order.panel_revision.number == 2


@pytest.mark.django_db
def test_a_panel_whose_tests_changed_is_refused_as_changed_and_ordered_after_a_reload(
    cs, sup, specimen, screen, chem, titre
):
    claim = shown(chem, titre)
    change_panel(sup, screen, tests=[titre])
    exc = refusal(
        lambda: order_from(cs, specimen, screen, panel_revision_shown=1, revisions_shown=claim)
    )
    assert "panel" in exc.value.message_dict
    (order,) = order_from(cs, specimen, screen)
    assert order.test_id == titre.pk and order.panel_revision.number == 2


@pytest.mark.django_db
def test_a_test_revision_shown_stale_is_refused(cs, sup, specimen, screen, chem, titre):
    claim = shown(chem, titre)
    rename_test(sup, chem, "Chemistry panel, large")
    exc = refusal(lambda: order_from(cs, specimen, screen, revisions_shown=claim))
    assert exc.value.message_dict["tests"] == [TEST_CHANGED.format(name="Chemistry panel, large")]
    # The panel itself did not change: shown again from the catalog, it is ordered.
    orders = order_from(cs, specimen, screen)
    assert {order.test_id: order.test_revision.number for order in orders} == shown(chem, titre)
    assert Test.objects.get(pk=chem.pk).current_revision.content["test"]["name"].endswith("large")


@pytest.mark.django_db
def test_revisions_shown_that_leave_out_a_test_of_the_panel_are_refused(
    cs, specimen, screen, chem, titre
):
    for claim in (
        {chem.pk: 1},
        {titre.pk: 1},
        {},
        {chem.pk: 1, 987654: 1},
    ):
        exc = refusal(lambda claim=claim: order_from(cs, specimen, screen, revisions_shown=claim))
        assert exc.value.message_dict["tests"] == [SHOWN_MISSING]
    # A claim for a test the panel does not order is ignored.
    orders = order_from(cs, specimen, screen, revisions_shown={**shown(chem, titre), 987654: 4})
    assert len(orders) == 2


@pytest.mark.django_db
@pytest.mark.parametrize("claim", [None, "x", [1], {"a": 1}, {1: "a"}, {1: True}, {True: 1}])
def test_revisions_shown_must_be_a_mapping_of_whole_numbers(cs, specimen, screen, claim):
    exc = refusal(lambda: order_from(cs, specimen, screen, revisions_shown=claim))
    assert exc.value.message_dict["tests"] == [SHOWN_MISSING]


@pytest.mark.django_db
def test_a_retired_test_of_the_panel_refuses_the_whole_panel(
    cs, sup, specimen, screen, chem, titre
):
    claim = shown(chem, titre)
    update_test(
        actor=sup,
        test_id=titre.pk,
        expected_revision=titre.revision,
        reason="Gone",
        is_active=False,
    )
    exc = refusal(lambda: order_from(cs, specimen, screen, revisions_shown=claim))
    assert exc.value.message_dict["tests"] == [TEST_NOT_OFFERED.format(name="Antibody titre")]
    assert not OrderedTest.objects.filter(test=chem).exists()


@pytest.mark.django_db
def test_a_test_of_the_panel_that_reports_nothing_refuses_the_whole_panel(
    cs, specimen, make_panel, make_test, chem, clinpath, dog, serum
):
    empty = make_test("EMPTY", "Empty test", clinpath, [dog], [serum], components=())
    mixed = make_panel("EMPTYONE", "With an empty test", [chem, empty])
    exc = refusal(lambda: order_from(cs, specimen, mixed))
    assert exc.value.message_dict["tests"] == [TEST_NOT_OFFERED.format(name="Empty test")]


@pytest.mark.django_db
def test_a_test_whose_components_were_all_retired_since_refuses_the_panel(
    cs, sup, specimen, screen, titre
):
    claim = shown(Test.objects.get(code="CHEM"), titre)
    for component in titre.components.all():
        update_component(
            actor=sup,
            component_id=component.pk,
            expected_revision=component.revision,
            reason="Gone",
            is_active=False,
        )
    exc = refusal(lambda: order_from(cs, specimen, screen, revisions_shown=claim))
    assert "tests" in exc.value.message_dict


@pytest.mark.django_db
def test_a_test_of_a_retired_section_refuses_the_whole_panel(
    cs, sup, specimen, screen, clinpath, chem, titre
):
    update_section(
        actor=sup,
        section_id=clinpath.pk,
        expected_revision=clinpath.revision,
        reason="Closed",
        is_active=False,
    )
    exc = refusal(lambda: order_from(cs, specimen, screen))
    assert exc.value.message_dict["tests"] == [SECTION_RETIRED.format(name="Chemistry panel")]


@pytest.mark.django_db
def test_a_test_of_the_panel_already_open_on_the_specimen_refuses_the_whole_panel(
    cs, specimen, screen, chem, titre
):
    (open_order,) = place(cs, specimen, titre)
    exc = refusal(lambda: order_from(cs, specimen, screen))
    assert exc.value.message_dict["tests"] == [PANEL_ALREADY_ORDERED.format(names="Antibody titre")]
    assert list(OrderedTest.objects.values_list("pk", flat=True)) == [open_order.pk]


@pytest.mark.django_db
def test_the_panel_is_allowed_again_once_the_open_order_is_cancelled(
    cs, specimen, screen, chem, titre
):
    (open_order,) = place(cs, specimen, titre)
    refusal(lambda: order_from(cs, specimen, screen))
    cancel(cs, open_order)
    orders = order_from(cs, specimen, screen)
    assert {order.test_id for order in orders} == {chem.pk, titre.pk}
    assert OrderedTest.objects.filter(test=titre).count() == 2
    kept = OrderedTest.objects.get(pk=open_order.pk)
    assert kept.status == OrderStatus.CANCELLED and kept.panel_revision_id is None


@pytest.mark.django_db
def test_a_panel_already_ordered_is_refused_a_second_time(cs, specimen, screen):
    order_from(cs, specimen, screen)
    exc = refusal(lambda: order_from(cs, specimen, screen))
    assert "Chemistry panel" in messages(exc)[0] and "Antibody titre" in messages(exc)[0]
    assert OrderedTest.objects.count() == 2


@pytest.mark.django_db
def test_a_test_outside_the_catalogs_rule_needs_a_reason(cs, specimen, make_panel, cbc, titre):
    mixed = make_panel("MIXED", "Count and titre", [cbc, titre])
    exc = refusal(lambda: order_from(cs, specimen, mixed))
    assert exc.value.message_dict["outside_reason"] == [
        OUTSIDE_NEEDS_REASON.format(names="Complete blood count")
    ]
    for blank in ("", "   ", "\u3000", None):
        refusal(lambda blank=blank: order_from(cs, specimen, mixed, outside_reason=blank))


@pytest.mark.django_db
def test_a_reason_with_no_test_outside_the_rule_is_refused(cs, specimen, screen):
    exc = refusal(lambda: order_from(cs, specimen, screen, outside_reason="Because."))
    assert exc.value.message_dict["outside_reason"] == [ONLY_OUTSIDE]


@pytest.mark.django_db
def test_a_reason_is_kept_on_the_tests_outside_the_rule_only(cs, specimen, make_panel, cbc, titre):
    mixed = make_panel("MIXED", "Count and titre", [cbc, titre])
    orders = order_from(cs, specimen, mixed, outside_reason="  The lab asked for the count.  ")
    by_test = {order.test_id: order for order in orders}
    assert by_test[cbc.pk].outside_rule is True
    assert by_test[cbc.pk].outside_reason == "The lab asked for the count."
    assert by_test[titre.pk].outside_rule is False and by_test[titre.pk].outside_reason == ""
    assert {order.panel_code for order in orders} == {"MIXED"}
    (event,) = panel_events(by_test[cbc.pk])
    assert event.after["outside_rule"] is True and event.after["panel"] == "MIXED"
    (other,) = panel_events(by_test[titre.pk])
    assert other.after["outside_rule"] is False and other.after["outside_reason"] == ""


@pytest.mark.django_db
def test_a_test_for_another_species_in_a_panel_is_outside_the_rule_too(
    cs, specimen, make_panel, cow_pcr, titre
):
    mixed = make_panel("MIXED", "Cattle PCR and titre", [cow_pcr, titre])
    refusal(lambda: order_from(cs, specimen, mixed))
    orders = order_from(cs, specimen, mixed, outside_reason="Cross-species check.")
    assert {order.test_id: order.outside_rule for order in orders} == {
        cow_pcr.pk: True,
        titre.pk: False,
    }


@pytest.mark.django_db
def test_a_pending_or_rejected_specimen_takes_no_panel(cs, add, screen, leaked):
    pending = add()
    exc = refusal(lambda: order_from(cs, pending, screen))
    assert messages(exc) == [NOT_TESTABLE.format(decision="not decided yet")]
    rejected = add(decision="rejected", rejection_reason=leaked.pk, rejection_note="Empty")
    exc = refusal(lambda: order_from(cs, rejected, screen))
    assert messages(exc) == [NOT_TESTABLE.format(decision="rejected")]


@pytest.mark.django_db
def test_a_cancelled_accession_takes_no_panel(cs, specimen, screen):
    cancel_accession(
        actor=cs, accession_id=specimen.accession_id, expected_revision=1, reason="Duplicate"
    )
    exc = refusal(lambda: order_from(cs, specimen, screen))
    assert messages(exc) == [CANCELLED_ACCESSION]


@pytest.mark.django_db
def test_a_specimen_changed_since_the_form_was_shown_is_refused(cs, specimen, screen):
    from accessions.specimens import correct_specimen

    claimed = specimen.revision
    correct_specimen(
        actor=cs, specimen_id=specimen.pk, expected_revision=claimed, reason="Recount", containers=2
    )
    exc = refusal(lambda: order_from(cs, specimen, screen, expected_revision=claimed))
    assert messages(exc) == [SPECIMEN_CHANGED]
    refusal(lambda: order_from(cs, specimen, screen, expected_revision=claimed + 5))
    assert len(order_from(cs, specimen, screen)) == 2


@pytest.mark.django_db
def test_a_panel_that_does_not_exist_is_refused(cs, specimen, chem):
    exc = refusal(
        lambda: order_panel(
            actor=cs,
            specimen_id=specimen.pk,
            expected_revision=specimen.revision,
            panel=987654,
            panel_revision_shown=1,
            revisions_shown=shown(chem),
        )
    )
    assert exc.value.message_dict["panel"] == ["Choose a panel from the list."]


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("name", "bad", "field"),
    [
        ("panel", "1", "panel"),
        ("panel", None, "panel"),
        ("panel", True, "panel"),
        ("panel_revision_shown", "1", "panel"),
        ("panel_revision_shown", True, "panel"),
        ("panel_revision_shown", None, "panel"),
        ("specimen_id", "1", "specimen"),
        ("expected_revision", "1", "expected_revision"),
        ("expected_revision", True, "expected_revision"),
        ("priority", "urgent", "priority"),
        ("priority", None, "priority"),
        ("requested_by", "nobody", "requested_by"),
        ("outside_reason", 5, "outside_reason"),
        ("outside_reason", ["a"], "outside_reason"),
        ("outside_reason", "x" * 5000, "outside_reason"),
    ],
)
def test_arguments_are_typed_and_a_wrong_one_is_a_validation_error(
    cs, specimen, screen, name, bad, field
):
    values = {
        "actor": cs,
        "specimen_id": specimen.pk,
        "expected_revision": specimen.revision,
        "panel": screen.pk,
        "panel_revision_shown": 1,
        "revisions_shown": shown(*Test.objects.all()),
        name: bad,
    }
    exc = refusal(lambda: order_panel(**values))
    assert field in exc.value.message_dict


# --- Who may order ------------------------------------------------------------------------------


@pytest.mark.django_db
@pytest.mark.parametrize("role", ORDERERS)
def test_client_services_technologists_supervisors_and_admins_order_a_panel(
    make_user, specimen, screen, role
):
    actor = make_user(f"o-{role}", role)
    orders = order_from(actor, specimen, screen)
    assert {order.ordered_by_id for order in orders} == {actor.pk}
    assert {e.actor_id for e in AuditEvent.objects.filter(action="orderedtest.ordered")} == {
        actor.pk
    }


@pytest.mark.django_db
@pytest.mark.parametrize("role", NOT_ORDERERS)
def test_pathologists_and_billing_do_not_order_a_panel(make_user, specimen, screen, role):
    actor = make_user(f"n-{role}", role)
    before = world()
    with pytest.raises(PermissionDenied):
        order_from(actor, specimen, screen)
    assert world() == before


@pytest.mark.django_db
def test_accounts_without_a_role_portal_inactive_and_nobody_do_not_order_a_panel(
    make_user, specimen, screen, clinic
):
    refused = [
        make_user("norole"),
        make_user("portal", client=clinic),
        make_user("gone", "supervisor", is_active=False),
        None,
    ]
    before = world()
    for actor in refused:
        with pytest.raises(PermissionDenied):
            order_from(actor, specimen, screen)
    assert world() == before


@pytest.mark.django_db
def test_the_role_is_decided_before_the_arguments_are_looked_at(make_user, specimen):
    actor = make_user("billing", "billing")
    with pytest.raises(PermissionDenied):
        order_panel(
            actor=actor,
            specimen_id="x",
            expected_revision="y",
            panel="z",
            panel_revision_shown=None,
            revisions_shown=None,
            priority="urgent",
        )


@pytest.mark.django_db
def test_a_role_taken_away_since_the_account_was_read_is_refused(make_user, specimen, screen):
    actor = make_user("fading", "technologist")
    actor.groups.clear()
    before = world()
    with pytest.raises(PermissionDenied):
        order_from(actor, specimen, screen)
    assert world() == before


# --- A test of a panel cancelled on its own -----------------------------------------------------


@pytest.mark.django_db
def test_a_test_of_a_panel_cancelled_on_its_own_leaves_the_others_open_and_keeps_its_panel(
    cs, specimen, screen, chem, titre
):
    orders = order_from(cs, specimen, screen)
    target = next(order for order in orders if order.test_id == chem.pk)
    cancelled = cancel(cs, target, reason="The dog was fasting.")
    assert cancelled.status == OrderStatus.CANCELLED
    stored = OrderedTest.objects.get(pk=target.pk)
    assert stored.panel_revision_id == target.panel_revision_id
    assert (stored.panel_code, stored.cancel_reason) == ("SCREEN", "The dog was fasting.")
    other = OrderedTest.objects.get(test=titre)
    assert (
        other.status == OrderStatus.ORDERED and other.panel_revision_id == target.panel_revision_id
    )
    event = AuditEvent.objects.get(action="orderedtest.cancelled")
    assert event.before["panel"] == event.after["panel"] == "SCREEN"
    assert event.before["panel_revision"] == event.after["panel_revision"] == 1
    assert event.reason == "The dog was fasting."
    # The cancelled test may be ordered on its own again; it names no panel.
    (again,) = place(cs, specimen, chem)
    assert again.panel_revision_id is None
    assert OrderedTest.objects.filter(test=chem).count() == 2


@pytest.mark.django_db
def test_every_test_of_a_panel_cancelled_one_by_one_allows_the_panel_again(cs, specimen, screen):
    for order in order_from(cs, specimen, screen):
        cancel(cs, order)
    assert not OrderedTest.objects.exclude(status=OrderStatus.CANCELLED).exists()
    again = order_from(cs, specimen, screen)
    assert len(again) == 2 and OrderedTest.objects.count() == 4


# --- An order from a derived specimen -----------------------------------------------------------


@pytest.mark.django_db
def test_a_panel_is_ordered_on_a_specimen_made_from_another(cs, specimen, derive, screen):
    child = derive(specimen)
    grandchild = derive(child)
    for target in (child, grandchild):
        orders = order_from(cs, target, screen)
        assert len(orders) == 2
        assert {order.specimen_id for order in orders} == {target.pk}
        assert {order.panel_code for order in orders} == {"SCREEN"}
    # The parent has no order of its own: they were placed on the specimens made from it.
    assert not OrderedTest.objects.filter(specimen=specimen).exists()
    assert {
        e.after["specimen"] for e in AuditEvent.objects.filter(action="orderedtest.ordered")
    } == {
        child.code,
        grandchild.code,
    }


# --- Later changes to the panel leave existing orders as they were ------------------------------


@pytest.mark.django_db
def test_later_changes_to_the_panel_leave_an_existing_orders_panel_revision_as_it_was(
    cs, sup, specimen, add, screen, chem, titre
):
    orders = order_from(cs, specimen, screen)
    revision = orders[0].panel_revision_id
    before = {order.pk: audited(OrderedTest.objects.get(pk=order.pk)) for order in orders}
    change_panel(sup, screen, name="Renamed screen")
    change_panel(sup, screen, tests=[titre])
    change_panel(sup, screen, is_active=False)
    for order in orders:
        stored = OrderedTest.objects.get(pk=order.pk)
        assert stored.panel_revision_id == revision
        assert (stored.panel_revision.number, stored.panel_code, stored.panel_name) == (
            1,
            "SCREEN",
            "Screening panel",
        )
        assert audited(stored) == before[order.pk]
        assert stored.panel_revision.test_ids == sorted([chem.pk, titre.pk])
    # A new order of the changed panel shows the revision that is current now.
    change_panel(sup, screen, is_active=True)
    second = add(decision="accepted")
    (newer,) = order_from(cs, second, screen)
    assert newer.panel_revision.number == 3 and newer.panel_name == "Renamed screen"
    assert newer.test_id == titre.pk


# --- The database's rule for an order's panel ---------------------------------------------------


def run(sql, params=()):
    with connection.cursor() as cursor:
        cursor.execute(sql, params)


def refused_sql(sql, params=(), match="keeps the panel it was ordered from"):
    with pytest.raises(IntegrityError, match=match), transaction.atomic():
        run(sql, params)


def insert(specimen, test, actor, **values):
    """INSERT an order row of `test` on `specimen` straight into the table."""
    row = {
        "accession_id": specimen.accession_id,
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
        "ordered_at": "2026-01-05T09:00:00Z",
        "ordered_by_id": actor.pk,
        **values,
    }
    run(
        f"INSERT INTO accessions_orderedtest ({', '.join(row)}) "
        f"VALUES ({', '.join(['%s'] * len(row))})",
        list(row.values()),
    )


@pytest.mark.django_db
def test_an_orders_panel_revision_cannot_be_changed_set_later_or_cleared(
    cs, specimen, add, make_panel, screen, chem, titre
):
    other_panel = make_panel("OTHERSCREEN", "Another screen", [chem])
    (alone,) = place(cs, add(decision="accepted"), titre)
    orders = {order.test_id: order for order in order_from(cs, specimen, screen)}
    ordered = orders[chem.pk]
    elsewhere = other_panel.current_revision_id
    # Another revision (one that lists the test as well), none, and from none to one.
    refused_sql(
        "UPDATE accessions_orderedtest SET panel_revision_id = %s WHERE id = %s",
        [elsewhere, ordered.pk],
    )
    refused_sql(
        "UPDATE accessions_orderedtest SET panel_revision_id = NULL WHERE id = %s", [ordered.pk]
    )
    refused_sql(
        "UPDATE accessions_orderedtest SET panel_revision_id = %s WHERE id = %s",
        [screen.current_revision_id, alone.pk],
    )
    refused_sql(
        "UPDATE accessions_orderedtest SET panel_revision_id = %s",
        [elsewhere],
    )
    stored = OrderedTest.objects.get(pk=ordered.pk)
    assert stored.panel_revision_id == orders[chem.pk].panel_revision_id != elsewhere
    assert OrderedTest.objects.get(pk=alone.pk).panel_revision_id is None


@pytest.mark.django_db
def test_the_columns_that_may_change_still_change_on_an_order_from_a_panel(
    cs, specimen, screen, chem
):
    ordered = next(o for o in order_from(cs, specimen, screen) if o.test_id == chem.pk)
    run(
        "UPDATE accessions_orderedtest SET status = 'in_progress', priority = 'stat', "
        "revision = 5, panel_revision_id = panel_revision_id WHERE id = %s",
        [ordered.pk],
    )
    stored = OrderedTest.objects.get(pk=ordered.pk)
    assert (stored.status, stored.priority, stored.revision) == ("in_progress", "stat", 5)
    assert stored.panel_revision_id == ordered.panel_revision_id


@pytest.mark.django_db
def test_an_insert_naming_a_panel_revision_that_lists_the_test_is_accepted(
    cs, specimen, screen, chem
):
    insert(specimen, chem, cs, panel_revision_id=screen.current_revision_id)
    stored = OrderedTest.objects.get()
    assert stored.panel_revision_id == screen.current_revision_id and stored.test_id == chem.pk


@pytest.mark.django_db
def test_an_insert_naming_a_panel_revision_that_does_not_list_the_test_is_refused(
    cs, specimen, make_panel, screen, chem, titre, cbc
):
    only_titre = make_panel("TITRE-ONLY", "Titre only", [titre])
    for revision in (only_titre.current_revision_id, screen.current_revision_id):
        with pytest.raises(IntegrityError, match="lists"), transaction.atomic():
            insert(specimen, cbc, cs, panel_revision_id=revision)
    with pytest.raises(IntegrityError, match="lists"), transaction.atomic():
        insert(specimen, chem, cs, panel_revision_id=only_titre.current_revision_id)
    with pytest.raises(IntegrityError), transaction.atomic():
        insert(specimen, chem, cs, panel_revision_id=987654321)  # no such revision
    assert not OrderedTest.objects.exists()
    # The same row without a panel is an ordinary order.
    insert(specimen, chem, cs)
    assert OrderedTest.objects.get().panel_revision_id is None


@pytest.mark.django_db
def test_an_insert_listing_the_test_by_the_revision_frozen_not_by_the_panels_present_tests(
    cs, sup, specimen, screen, chem, titre
):
    first = screen.current_revision_id
    change_panel(sup, screen, tests=[titre])
    # Revision 2 no longer lists the chemistry test; revision 1, still, does.
    with pytest.raises(IntegrityError, match="lists"), transaction.atomic():
        insert(
            specimen,
            chem,
            cs,
            panel_revision_id=Panel.objects.get(pk=screen.pk).current_revision_id,
        )
    insert(specimen, chem, cs, panel_revision_id=first)
    assert OrderedTest.objects.get().panel_revision_id == first


# --- Orders racing on PostgreSQL ----------------------------------------------------------------


def in_thread(pool, work):
    def run_it():
        try:
            return work()
        finally:
            connections.close_all()

    return pool.submit(run_it)


def backend_pid():
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_backend_pid()")
        return cursor.fetchone()[0]


def waiting_on_a_lock(pid, seconds=WAIT):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        with connection.cursor() as cursor:
            cursor.execute("SELECT wait_event_type FROM pg_stat_activity WHERE pid = %s", [pid])
            row = cursor.fetchone()
        if row and row[0] == "Lock":
            return True
        time.sleep(0.02)
    return False


def refusal_of(work):
    """Run `work`; return what it returned, or the ValidationError or PermissionDenied it raised."""

    def run_it():
        try:
            return work()
        except (ValidationError, PermissionDenied) as error:
            return error

    return run_it


def race(first, second):
    """Run `first` in a transaction kept open, `second` meanwhile in another until it is seen
    waiting on a lock, then let `first` commit. Returns (first's result, second's result); a
    ValidationError or PermissionDenied raised by either is returned in its place."""
    held, release = threading.Event(), threading.Event()
    pids, failed = {}, []

    def hold():
        try:
            with transaction.atomic():
                result = first()
                held.set()
                assert release.wait(WAIT), "the first change was never released"
            return result
        except (ValidationError, PermissionDenied) as error:
            failed.append(error)
            return error
        finally:
            held.set()

    def next_in_line():
        pids["second"] = backend_pid()
        return refusal_of(second)()

    with ThreadPoolExecutor(2) as pool:
        opener = in_thread(pool, hold)
        assert held.wait(WAIT)
        assert not failed, f"the first change was refused: {failed}"
        follower = in_thread(pool, next_in_line)
        deadline = time.monotonic() + WAIT
        while "second" not in pids and time.monotonic() < deadline:
            time.sleep(0.01)
        try:
            assert waiting_on_a_lock(pids["second"]), "the second change did not wait"
        finally:
            release.set()
        return opener.result(WAIT), follower.result(WAIT)


def ordering(actor, specimen, panel, claim, revision_shown=1):
    return lambda: order_panel(
        actor=actor,
        specimen_id=specimen.pk,
        expected_revision=specimen.revision,
        panel=panel.pk,
        panel_revision_shown=revision_shown,
        revisions_shown=claim,
    )


def removing_a_test(sup, panel, keep):
    return lambda: update_panel(
        actor=sup,
        panel_id=panel.pk,
        expected_revision=panel.revision,
        reason="Dropped a test",
        tests=[keep],
    )


def consistent(order):
    """An order from a panel orders a test its panel revision lists."""
    return order.test_id in order.panel_revision.test_ids


@pytest.mark.django_db(transaction=True)
def test_an_order_placed_first_keeps_the_old_panel_revision_and_the_change_waits(
    cs, sup, specimen, screen, chem, titre
):
    claim = shown(chem, titre)
    first, second = race(
        ordering(cs, specimen, screen, claim), removing_a_test(sup, screen, keep=titre.pk)
    )
    assert len(first) == 2
    assert second.revision == 2 and second.current_revision.number == 2
    orders = OrderedTest.objects.select_related("panel_revision")
    assert {order.test_id for order in orders} == {chem.pk, titre.pk}
    assert {order.panel_revision.number for order in orders} == {1}
    assert all(consistent(order) for order in orders)
    assert Panel.objects.get(pk=screen.pk).current_revision.number == 2


@pytest.mark.django_db(transaction=True)
def test_a_change_made_first_makes_the_order_wait_and_be_refused_as_changed(
    cs, sup, specimen, screen, chem, titre
):
    claim = shown(chem, titre)
    first, second = race(
        removing_a_test(sup, screen, keep=titre.pk), ordering(cs, specimen, screen, claim)
    )
    assert first.current_revision.number == 2
    assert isinstance(second, ValidationError)
    assert second.message_dict["panel"] == [PANEL_CHANGED.format(name="Screening panel")]
    assert not OrderedTest.objects.exists()
    assert not AuditEvent.objects.filter(action="orderedtest.ordered").exists()


@pytest.mark.django_db(transaction=True)
def test_an_order_and_a_change_started_together_are_one_or_the_other_never_a_mix(
    cs, sup, add, make_panel, chem, titre
):
    for number in range(4):
        target = add(decision="accepted")
        panel = make_panel(f"RACE{number}", f"Race panel {number}", [chem, titre])
        claim = shown(chem, titre)
        start = threading.Barrier(2)

        def order(target=target, panel=panel, claim=claim, start=start):
            start.wait(WAIT)
            return refusal_of(ordering(cs, target, panel, claim))()

        def change(panel=panel, start=start):
            start.wait(WAIT)
            return removing_a_test(sup, panel, keep=titre.pk)()

        with ThreadPoolExecutor(2) as pool:
            ordered = in_thread(pool, order)
            changed = in_thread(pool, change)
            result, update = ordered.result(WAIT * 2), changed.result(WAIT * 2)
        assert update.current_revision.number == 2
        orders = list(OrderedTest.objects.filter(specimen=target).select_related("panel_revision"))
        if isinstance(result, ValidationError):
            assert result.message_dict["panel"] and orders == []
        else:
            assert len(result) == 2 and len(orders) == 2
            assert {order.panel_revision.number for order in orders} == {1}
            assert {order.test_id for order in orders} == {chem.pk, titre.pk}
        assert all(consistent(order) for order in orders)


@pytest.mark.django_db(transaction=True)
def test_a_second_order_of_the_panel_on_the_specimen_waits_and_is_refused(
    cs, tech, specimen, screen, chem, titre
):
    claim = shown(chem, titre)
    first, second = race(
        ordering(cs, specimen, screen, claim), ordering(tech, specimen, screen, claim)
    )
    assert len(first) == 2
    assert isinstance(second, ValidationError)
    names = ", ".join(test.name for test in sorted([chem, titre], key=lambda test: test.pk))
    assert second.message_dict["tests"] == [PANEL_ALREADY_ORDERED.format(names=names)]
    assert OrderedTest.objects.count() == 2


@pytest.mark.django_db(transaction=True)
def test_orders_of_one_panel_on_one_specimen_started_together_give_exactly_one_success(
    make_user, add, screen, chem, titre
):
    actors = [make_user(f"o{n}", "technologist") for n in range(4)]
    for _round in range(3):
        target = add(decision="accepted")
        claim = shown(chem, titre)
        start = threading.Barrier(len(actors))

        def worker(actor, target=target, claim=claim, start=start):
            start.wait(WAIT)
            return refusal_of(ordering(actor, target, screen, claim))()

        with ThreadPoolExecutor(len(actors)) as pool:
            results = [in_thread(pool, lambda a=a: worker(a)) for a in actors]
            outcomes = [result.result(WAIT * 2) for result in results]
        won = [outcome for outcome in outcomes if not isinstance(outcome, Exception)]
        lost = [outcome for outcome in outcomes if isinstance(outcome, ValidationError)]
        assert len(won) == 1 and len(lost) == len(actors) - 1, outcomes
        assert len(won[0]) == 2
        assert all("tests" in error.message_dict for error in lost)
        assert OrderedTest.objects.filter(specimen=target).count() == 2


# --- Reversing accessions 0032 and 0031 ---------------------------------------------------------

BEFORE_RULES = [("accessions", "0031_order_panel")]
BEFORE_COLUMN = [("accessions", "0030_derived_specimens")]
RULE = "accessions_orderedtest_panel_rules"


def migrate(targets=None):
    executor = MigrationExecutor(connection)
    executor.loader.build_graph()
    executor.migrate(targets or executor.loader.graph.leaf_nodes())


def applied():
    with connection.cursor() as cursor:
        cursor.execute("SELECT name FROM django_migrations WHERE app = 'accessions' ORDER BY name")
        return [row[0] for row in cursor.fetchall()]


def columns():
    with connection.cursor() as cursor:
        return {
            column.name
            for column in connection.introspection.get_table_description(
                cursor, "accessions_orderedtest"
            )
        }


def rule_present():
    with connection.cursor() as cursor:
        cursor.execute("SELECT 1 FROM pg_trigger WHERE tgname = %s", [RULE])
        return cursor.fetchone() is not None


@pytest.fixture
def restore():
    yield
    migrate()


KEPT = "Accession records or their history exist"


@pytest.mark.django_db(transaction=True)
def test_reversing_is_refused_while_an_accession_record_exists(restore, cs, specimen, screen):
    # The app's own guard, as for 0030: a way down never leaves the app part-applied.
    # Exercise the accession guard with orders kept from before charging began.
    with modify_settings(INSTALLED_APPS={"remove": "billing"}):
        order_from(cs, specimen, screen)
    before = applied()
    # Ruled (26): the release reports item's 0050 follows them. The tip (0062, merging the pooled
    # specimens item's 0054 with 0061), 0061 (merging the many animals item's 0053 with 0060), 0060
    # (merging the group subjects item's 0052 with 0059), 0059 (merging 0058 with the add-on tests
    # item's 0053) and 0058 (merging 0052 and 0057) have the same whole-app guard; the tip refuses
    # first. The tests below also target the earlier rules.
    assert before[-15:] == [
        "0031_order_panel",
        "0032_order_panel_rules",
        "0050_report_statuses",
        "0051_specimen_decided_at_index",
        "0052_amended_reports",
        "0052_group_subjects",
        "0053_add_on_tests",
        "0053_many_animals",
        "0054_pool_records",
        "0057_official_forms",
        "0058_merge_0052_amended_reports_0057_official_forms",
        "0059_merge_0053_add_on_tests_0058_merge",
        "0060_merge_0052_group_subjects_0059_merge",
        "0061_merge_0053_many_animals_0060_merge",
        "0062_merge_0054_pool_records_0061_merge",
    ]
    with pytest.raises(DatabaseError, match=KEPT):
        migrate(BEFORE_RULES)
    assert applied() == before
    with pytest.raises(DatabaseError, match="manage.py migrate"):
        migrate(BEFORE_COLUMN)
    assert applied() == before
    # Nothing was left part-way down: the column, the rule and the orders are all there.
    assert "panel_revision_id" in columns() and rule_present()
    assert OrderedTest.objects.filter(panel_revision__isnull=False).count() == 2


@pytest.mark.django_db(transaction=True)
def test_a_cancelled_order_from_a_panel_still_keeps_the_migrations(restore, cs, specimen, screen):
    with modify_settings(INSTALLED_APPS={"remove": "billing"}):
        for order in order_from(cs, specimen, screen):
            cancel(cs, order)
    with pytest.raises(DatabaseError, match=KEPT):
        migrate(BEFORE_COLUMN)
    assert "panel_revision_id" in columns()


@pytest.mark.django_db(transaction=True)
def test_the_guard_of_0031_refuses_too_when_0032_is_already_down(restore, request):
    migrate(BEFORE_RULES)  # an empty accessions app: 0032 goes, the column stays
    assert "panel_revision_id" in columns() and not rule_present()
    with current_subject_columns(), modify_settings(INSTALLED_APPS={"remove": "billing"}):
        cs, specimen = request.getfixturevalue("cs"), request.getfixturevalue("specimen")
        order_from(cs, specimen, request.getfixturevalue("screen"))  # the service writes the column
    before = applied()
    with pytest.raises(DatabaseError, match=KEPT):
        migrate(BEFORE_COLUMN)
    assert applied() == before and "panel_revision_id" in columns()


@pytest.mark.django_db(transaction=True)
def test_an_empty_database_reverses_both_and_applies_them_again(restore, request):
    assert "panel_revision_id" in columns() and rule_present()
    migrate(BEFORE_COLUMN)
    assert applied()[-1] == "0030_derived_specimens"
    assert "panel_revision_id" not in columns() and not rule_present()

    migrate()
    # Ruled (26): the release reports item's 0050 follows them.
    assert applied()[-15:] == [
        "0031_order_panel",
        "0032_order_panel_rules",
        "0050_report_statuses",
        "0051_specimen_decided_at_index",
        "0052_amended_reports",
        "0052_group_subjects",
        "0053_add_on_tests",
        "0053_many_animals",
        "0054_pool_records",
        "0057_official_forms",
        "0058_merge_0052_amended_reports_0057_official_forms",
        "0059_merge_0053_add_on_tests_0058_merge",
        "0060_merge_0052_group_subjects_0059_merge",
        "0061_merge_0053_many_animals_0060_merge",
        "0062_merge_0054_pool_records_0061_merge",
    ]
    assert "panel_revision_id" in columns() and rule_present()
    # A panel is ordered again, under the rule; an ordinary order names none.
    cs, tech = request.getfixturevalue("cs"), request.getfixturevalue("tech")
    specimen, screen = request.getfixturevalue("specimen"), request.getfixturevalue("screen")
    (ordinary,) = place(cs, specimen, request.getfixturevalue("titre"))
    assert OrderedTest.objects.get(pk=ordinary.pk).panel_revision_id is None
    other = request.getfixturevalue("add")(decision="accepted")
    orders = order_from(tech, other, screen)
    assert len(orders) == 2 and all(order.panel_revision_id for order in orders)
    refused_sql(
        "UPDATE accessions_orderedtest SET panel_revision_id = NULL WHERE id = %s",
        [orders[0].pk],
    )


@pytest.mark.django_db
def test_each_panel_choice_names_its_tests_and_notes_as_its_description(
    client, cs, specimen, screen
):
    import re

    from django.urls import reverse

    client.force_login(cs)
    page = client.get(reverse("accessions:order-panel", args=[specimen.pk])).content.decode()
    radios = re.findall(r'<input[^>]*name="panel"[^>]*>', page)
    assert radios
    for radio in radios:
        (described,) = re.findall(r'aria-describedby="([^"]+)"', radio)
        assert f'id="{described}"' in page
