"""Ordering tests on an accession's specimens and cancelling an order, and the accession's status,
which follows its orders. Each change holds the acting account, checks its role on that reading,
refuses an isolation stricter than READ COMMITTED, locks what it decides from, rechecks the
record's revision and records an attributed audit event in the same transaction.

Lock order, fitted after the one accessions.specimens documents (the acting account, the accession
FOR UPDATE, then what belongs to it) and into the catalog's (catalog.lab_tests: account, test,
methods, components, intervals, reference records):

1. the acting account (accounts.acting.holding);
2. the accession FOR UPDATE: a cancellation or a correction of the accession, and every change to
   one of its specimens, take it too, so none runs while an order is placed or cancelled, and the
   orders of one accession change one transaction at a time;
3. the specimen FOR SHARE (ordering), or the order FOR UPDATE (cancelling);
3a. the panel ordered, FOR SHARE (order_panel; the catalog's panel step, catalog.panels): a change
   to a panel takes it FOR UPDATE, so it waits for the order or the order reads it as committed,
   and the tests it lists are read from its current revision under that lock;
4. the tests ordered, FOR SHARE, ascending id (the catalog's step 2): a change to a test, its
   species, specimen types or components takes the test FOR UPDATE, so it waits for the order or
   the order reads it as committed;
4a. their methods, FOR SHARE, ascending id (the catalog's step 2a). Creating or changing
    a method takes the test FOR UPDATE, even when it is the first method for that test;
5. their sections, FOR SHARE, ascending id (the catalog's step 5, section first): retiring a
   section takes it FOR UPDATE, so it waits for the order, or the order reads it retired; a test
   of a retired section takes no new order (it is moved to an active section first).
No component, interval or other reference record is locked: what an order decides (whether the
test applies, its current revision) changes only under the test's lock, and an order may be placed
on a specimen whose type or species was retired since.

An accession's orders are read under its lock: every service that adds or changes an order takes
that lock first, so the one-open-order rule, the accession's status and a specimen's open orders
are decided from a reading no other change can alter before the transaction ends. A change to a
specimen (accessions.specimens.correct_specimen) holds the same lock and asks
refuse_change_with_orders before it rejects the specimen or changes its type, animal or group.

The accession's status follows its orders and its released reports (follow_orders, the one
function that sets it), in the transaction of every order change, specimen change and release:
received while none of its orders has results (tests are being ordered), in progress once one has;
once a report version is released, preliminary or final as the released versions say (the rule the
reports app registers, REPORTED_STATUS) (docs/product.md, Life cycle of an accession). Ordering and
cancelling here never enter results, so they leave a received accession received; entering results
calls follow_orders in its own transaction to move it on. A status change is a change to the
accession: it takes a new revision (an open correction form becomes stale and is refused) and its
own audit event.

A form carries a claim of what it showed whose meaning the save depends on: the specimen's
revision (its type and animal decide which tests apply) and the revision number of each test it
offered (what is ordered is that revision). The claim is required for every test ordered, and the
change compares it under lock and saves nothing if it differs. For an explicit add-on, each
service also takes an AddOn with the signed page's state digest. The person placing all the
orders confirms sufficiency once for the entire request (accessions.add_ons).

Arguments are typed at this boundary: a number is a whole number, a record its whole-number id or
the record, text a string, a choice one of its values, and an iterable is read once. The reason
for ordering outside the catalog's rule and the reason for cancelling are narrative: the history
keeps them as written, and their help asks staff not to repeat a person's details there.
"""

from collections.abc import Mapping

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connection, transaction
from django.utils import timezone
from django.utils.translation import gettext_noop

from accounts.acting import holding
from catalog.methods import method_refusals
from catalog.models import Component, Panel, Section, Test
from catalog.selectors import orderable_tests
from core.audit import record_event
from core.constraints import save_unique
from core.preferences import WRITABLE_ISOLATION
from jobs.locks import share_lock

from .add_ons import checked_request
from .models import Accession, Priority, Status
from .official import for_placement
from .official_models import OfficialOrder
from .order_models import (
    CANCELLABLE_STATUSES,
    NARRATIVE_MAX,
    RESULTED_STATUSES,
    AddOnRequest,
    OrderedTest,
    OrderStatus,
    RequestedBy,
)
from .order_permissions import require_order_canceller, require_orderer
from .pool_rules import require_limits
from .registry import Registry
from .specimen_models import Specimen
from .specimen_selectors import orderable_specimens

ISOLATION = (
    "Orders are saved only at READ COMMITTED isolation: at a stricter level a reading under the "
    "accession's lock could come from before the lock."
)
NO_ACCESSION = "This accession is not available."
CANCELLED_ACCESSION = gettext_noop(
    "This accession is cancelled. It takes no new order, and its orders are kept as they were."
)
SPECIMEN_CHANGED = (
    "This specimen changed since the page was shown. Check it and save again; nothing was saved."
)
ORDER_CHANGED = "This order changed. Reload and review the current record."
NOT_TESTABLE = (
    "Tests are ordered only on an accepted specimen. This one is {decision}: nothing was saved."
)
NO_TESTS = "Choose at least one test."
TEST_NOT_OFFERED = "{name} is not offered for ordering: it is retired or reports nothing."
SECTION_RETIRED = (
    "{name} belongs to a retired section, which takes no new order. Move the test to an active "
    "section first."
)
TEST_CHANGED = (
    "{name} changed in the catalog since the page was shown. Check the choice and save again; "
    "nothing was saved."
)
SHOWN_MISSING = "Reload the page: it did not say what it showed for this choice."
ALREADY_ORDERED = "Already ordered on this specimen: {names}."
OUTSIDE_NEEDS_REASON = (
    "The catalog does not offer {names} for this species and specimen type. Say why it "
    "is ordered all the same."
)
ONLY_OUTSIDE = (
    "Only for a test the catalog does not offer for this species and specimen. Every test chosen "
    "is offered: leave this empty."
)
PANEL_NOT_OFFERED = (
    "{name} is not offered for ordering: it is retired, or not offered for this species. "
    "A panel is not ordered outside its species, even with a reason: order its tests one by one "
    "instead, giving the reason for any test outside the catalog's rule."
)
PANEL_CHANGED = (
    "{name} changed in the catalog since the page was shown. Check its tests and save again; "
    "nothing was saved."
)
PANEL_ALREADY_ORDERED = (
    "Already ordered on this specimen: {names}. A panel orders all its tests or none: cancel the "
    "open order first, or order the panel's other tests one by one."
)
ALREADY_CANCELLED = "This order is already cancelled."
HAS_RESULTS = "This order has results. An order is cancelled only before its results are entered."
SPECIMEN_HAS_ORDERS = gettext_noop(
    "Tests are ordered on this specimen (%(names)s). Cancel them before rejecting it or changing "
    "its type, animal or group."
)
# The independent review item: a reviewed order is never cancelled (its results change only
# through an amendment), so the specimen it was tested on is kept as it is.
SPECIMEN_HAS_REVIEWED = gettext_noop(
    "Results of tests on this specimen are reviewed (%(names)s): they change only through an "
    "amendment, so the specimen is not rejected and its type and subject stay as they are."
)
REVIEWED_FACTS_CHANGED = gettext_noop(
    "Results of %(names)s are reviewed: what they were judged against (the collection day, and the "
    "species and any individual breed, sex and age as the accession recorded them) changes only "
    "through an amendment. Nothing was saved."
)
OFFICIAL_ANIMAL_FIXED = gettext_noop(
    "This specimen keeps the animal named on its cancelled official order. Record a separate "
    "specimen for another animal."
)
CONFLICT = (
    "Another change to these records was being saved at the same moment. Nothing was saved; "
    "what you typed is kept. Save again."
)


# --- Typed arguments ----------------------------------------------------------------------------


def _reason(reason):
    if reason is not None and not isinstance(reason, str):
        raise ValidationError({"reason": "Write the reason as text."})
    reason = (reason or "").strip()
    if not reason:
        raise ValidationError({"reason": "A reason is required."})
    if len(reason) > NARRATIVE_MAX:
        raise ValidationError({"reason": f"Keep the reason to {NARRATIVE_MAX} characters."})
    return reason


def _whole(value, name):
    if type(value) is not int:
        raise ValidationError({name: "Give a whole number."})
    return value


def _key(value, name, model):
    """The id of `value`: an instance of `model` or its whole-number id."""
    if isinstance(value, model):
        value = value.pk
    if type(value) is not int:
        raise ValidationError({name: "Choose a record from the list."})
    return value


def _text(value, name):
    if value is not None and not isinstance(value, str):
        raise ValidationError({name: "Write this as text."})
    value = (value or "").strip()
    if len(value) > NARRATIVE_MAX:
        raise ValidationError({name: f"Keep this to {NARRATIVE_MAX} characters."})
    return value


def _choice(value, choices, name, message):
    if not isinstance(value, str) or value not in choices.values:
        raise ValidationError({name: message})
    return value


def _test_ids(tests):
    """Return the distinct test IDs in ascending order."""
    if not isinstance(tests, (list, tuple, set)) or isinstance(tests, Mapping):
        raise ValidationError({"tests": "Choose tests from the list."})
    ids = {_key(test, "tests", Test) for test in tests}
    if not ids:
        raise ValidationError({"tests": NO_TESTS})
    return sorted(ids)


def _revisions_shown(shown, test_ids):
    """The revision number the form showed for each test ordered, read once: a mapping of the
    test's id to a whole number, required for every test."""
    if not isinstance(shown, dict):
        raise ValidationError({"tests": SHOWN_MISSING})
    claims = {}
    for key, number in shown.items():
        if type(key) is not int or type(number) is not int:
            raise ValidationError({"tests": SHOWN_MISSING})
        claims[key] = number
    if any(pk not in claims for pk in test_ids):
        raise ValidationError({"tests": SHOWN_MISSING})
    return claims


def _require_read_committed():
    """Refuse the change at an isolation stricter than READ COMMITTED (core.preferences' rule):
    the accession's orders, the specimen and the tests are read under locks, which is sound only
    when each statement sees what the previous holder committed. The database refuses the same
    (migration 0006)."""
    with connection.cursor() as cursor:
        cursor.execute("SELECT current_setting('transaction_isolation')")
        if cursor.fetchone()[0] not in WRITABLE_ISOLATION:
            raise ValidationError(ISOLATION)


def _held(actor, require):
    """The acting account's reading, its role checked on it (inside accounts.acting.holding)."""
    if actor is None:
        raise PermissionDenied("Your role does not permit this action.")
    require(actor)
    return actor


# --- Reading under lock -------------------------------------------------------------------------


def _locked_accession(accession_id):
    """The accession FOR UPDATE (lock step 2), read under the lock; refused when cancelled."""
    accession = Accession.objects.select_for_update().filter(pk=accession_id).first()
    if accession is None:
        raise ValidationError(NO_ACCESSION)
    if accession.status == Status.CANCELLED:
        raise ValidationError(CANCELLED_ACCESSION)
    return accession


def _locked_specimen(specimen_id, expected_revision):
    """The specimen's accession FOR UPDATE, then the specimen FOR SHARE, each read under its
    lock; the revision the form showed rechecked."""
    accession_id = (
        Specimen.objects.filter(pk=specimen_id).values_list("accession_id", flat=True).first()
    )
    if accession_id is None:
        raise ValidationError(SPECIMEN_CHANGED)
    accession = _locked_accession(accession_id)
    share_lock(Specimen, [specimen_id])
    specimen = Specimen.objects.select_related("subject__animal", "specimen_type").get(
        pk=specimen_id
    )
    specimen.accession = accession
    if specimen.revision != expected_revision:
        raise ValidationError(SPECIMEN_CHANGED)
    return accession, specimen


def _names(tests):
    return ", ".join(test.name for test in tests)


# --- What the history keeps ---------------------------------------------------------------------


def _instant(moment):
    return moment.isoformat() if moment is not None else None


def audited(order):
    """What the history keeps of an order: what was ordered (the test and the revision frozen),
    on which specimen, how urgently, who asked, the reason for ordering outside the catalog's rule
    as written, and its status and cancellation, the instants to the microsecond. An order from a
    panel includes the panel's code and revision. An official order includes its declaration ID."""
    content = order.test_revision.content["test"]
    panel = (
        {"panel": order.panel_revision.code, "panel_revision": order.panel_revision.number}
        if getattr(order, "panel_revision_id", None) is not None
        else {}
    )
    # The requester's name stays only on the immutable, staff-only request.
    request = {}
    if order.is_add_on:
        request["add_on"] = {
            "channel": order.add_on.channel,
            "requested_at": _instant(order.add_on.requested_at),
            "sufficient": order.add_on.sufficient,
            "checked_by": order.ordered_by_id,
            "checked_at": _instant(order.ordered_at),
        }
    official = (
        {"official_declaration": order.official_order.declaration_id}
        if content.get("official_form") is not None
        else {}
    )
    return {
        **request,
        **panel,
        **official,
        "accession": order.accession.number,
        "specimen": order.specimen.code,
        "test": order.test_id,
        "test_code": content["code"],
        "test_name": content["name"],
        "test_revision": order.test_revision.number,
        "priority": order.priority,
        "requested_by": order.requested_by,
        "outside_rule": order.outside_rule,
        "outside_reason": order.outside_reason,
        "status": order.status,
        "ordered_at": _instant(order.ordered_at),
        "cancel_reason": order.cancel_reason,
        "cancelled_at": _instant(order.cancelled_at),
    }


# --- The accession's status ---------------------------------------------------------------------

# The statuses the accession's orders decide between while no report version is released. Once one
# is, the released versions decide (Preliminary or Final, REPORTED_STATUS); a cancelled accession is
# never changed.
FOLLOWS_ORDERS = (Status.RECEIVED, Status.IN_PROGRESS)

# What released report versions make of an accession's status, given by the app that releases them
# (reports registers reports.selectors.reported_status when it is ready: this app cannot import it,
# docs/architecture.md), each with that app. Each takes the accession's id and returns
# Status.PRELIMINARY or Status.FINAL, or None while no version of it is released. Called under the
# accession's lock. A rule is used only while its app is installed, decided each time it would be
# used (accessions.registry), as the judgement readers are.
REPORTED_STATUS = Registry()
AMENDMENT_ORDERS = Registry()

# Effects on later apps run before commit under the same accession lock.
BEFORE_PLACEMENT = Registry()
ORDERS_PLACED = Registry()
ORDER_CANCELLED = Registry()


def amendment_orders(accession_id):
    """Order IDs reopened on this accession, an empty set for a detail-only amendment,
    or None if no amendment is in progress."""
    for reader in AMENDMENT_ORDERS.values():
        found = reader(accession_id)
        if found is not None:
            return found
    return None


def register_reported_status(rule, *, app):
    """Let `rule` say what released reports make of an accession's status, for the installed app
    `app` (its name), once."""
    REPORTED_STATUS.register(rule, rule, app=app)


def reported_status(accession_id):
    """The status released report versions give the accession with this id, or None: asked of the
    rules whose app is installed now (none: the orders decide)."""
    for rule in REPORTED_STATUS.values():
        found = rule(accession_id)
        if found is not None:
            return found
    return None


def status_from_orders(statuses):
    """The status an accession takes from its orders' statuses (an iterable of OrderStatus
    values): received while none has results (none, only ordered or cancelled ones), in progress
    once one has (in progress, complete or reviewed)."""
    if any(status in RESULTED_STATUSES for status in statuses):
        return Status.IN_PROGRESS
    return Status.RECEIVED


# The statuses an accession has once a report version of it is released, and only then: the release
# sets one in its own transaction (follow_orders with released=True).
REPORTED = (Status.PRELIMINARY, Status.FINAL, Status.AMENDED)


def follow_orders(accession, *, actor, cause, released=False):
    """The accession's one status rule: make `accession`'s status follow its orders and its
    released report versions, in the transaction of the change that `cause` describes (text for
    the history): an order change, a specimen added, decided or corrected, or a release
    (`released`: a report version of it was released in this transaction). `accession` is the
    reading taken under its FOR UPDATE lock, which each of those holds; its orders and versions
    are read now, under that lock. A cancelled accession is left as it is; once a version is
    released (the accession is then Preliminary or Final, or `released`) the versions decide
    (REPORTED_STATUS); before, its orders (received or in progress, status_from_orders), and the
    reports app is not asked. Returns the status."""
    if accession.status == Status.CANCELLED:
        return accession.status
    status = None
    if released or accession.status in REPORTED:
        status = reported_status(accession.pk)
    if status is None:
        statuses = OrderedTest.objects.filter(accession_id=accession.pk).values_list(
            "status", flat=True
        )
        status = status_from_orders(statuses)
    if status != accession.status:
        before = {"status": accession.status, "number": accession.number}
        accession.status = status
        accession.revision += 1
        accession.save(update_fields=["status", "revision"])
        record_event(
            actor=actor,
            action="accession.status_followed",
            obj=accession,
            before=before,
            after={"status": accession.status, "number": accession.number, "cause": cause},
        )
    return accession.status


# --- Ordering -----------------------------------------------------------------------------------


def _held_tests(test_ids, shown, *, species, specimen_type):
    """The tests ordered, FOR SHARE in ascending id (lock step 4) and read under that lock, each
    active, with an approved method and still at the revision the form showed. Returns (tests in the
    order given, ids of those the catalog offers for this species and specimen type)."""
    share_lock(Test, test_ids)
    found = Test.objects.select_related("current_revision").in_bulk(test_ids)
    reporting = set(
        Component.objects.filter(test_id__in=test_ids, is_active=True).values_list(
            "test_id", flat=True
        )
    )
    tests, errors = [], []
    for pk in test_ids:
        test = found.get(pk)
        if test is None:
            raise ValidationError({"tests": "Choose tests from the list."})
        if not test.is_active or test.current_revision is None or pk not in reporting:
            errors.append(TEST_NOT_OFFERED.format(name=test.name))
        elif test.current_revision.number != shown[pk]:
            errors.append(TEST_CHANGED.format(name=test.name))
        tests.append(test)
    if errors:
        raise ValidationError({"tests": errors})
    # Every selected test must have its own approved method, including those in a panel
    # or outside the catalog's species and specimen rules. The whole order fails together.
    errors = list(method_refusals(tests, for_order=True).values())
    if errors:
        raise ValidationError({"tests": errors})
    # Their sections FOR SHARE, ascending id (the catalog's step 5, after the tests): retiring a
    # section takes it FOR UPDATE, so it waits for the order, or the order reads it retired.
    section_ids = sorted({test.section_id for test in tests})
    share_lock(Section, section_ids)
    retired = set(
        Section.objects.filter(pk__in=section_ids, is_active=False).values_list("pk", flat=True)
    )
    errors = [
        SECTION_RETIRED.format(name=test.name) for test in tests if test.section_id in retired
    ]
    if errors:
        raise ValidationError({"tests": errors})
    # The catalog's one question (catalog.selectors.orderable_tests), asked under the tests' lock.
    offered = set(
        orderable_tests(species=species, specimen_type=specimen_type)
        .filter(pk__in=test_ids)
        .values_list("pk", flat=True)
    )
    return tests, offered


def _place(
    current,
    accession,
    specimen,
    tests,
    offered,
    *,
    priority,
    requested_by,
    outside_reason,
    add_on,
    panel_revision=None,
    official_shown=None,
    already=ALREADY_ORDERED,
):
    """Under the locks order_tests and order_panel hold: refuse a test already ordered on the
    specimen and not cancelled, and the outside-the-rule reason given wrongly or missing; then
    order every test, each audited, and make the accession's status follow. Every test or none."""
    if specimen.subject.is_pool:
        membership = specimen.subject.pool.revisions.latest("number")
        require_limits(
            (test.current_revision for test in tests), membership.member_count, field="tests"
        )
    held = set(
        OrderedTest.objects.filter(specimen_id=specimen.pk)
        .exclude(status=OrderStatus.CANCELLED)
        .values_list("test_id", flat=True)
    )
    repeated = [test for test in tests if test.pk in held]
    if repeated:
        raise ValidationError({"tests": already.format(names=_names(repeated))})
    outside = [test for test in tests if test.pk not in offered]
    if outside and not outside_reason:
        raise ValidationError(
            {"outside_reason": OUTSIDE_NEEDS_REASON.format(names=_names(outside))}
        )
    if outside_reason and not outside:
        raise ValidationError({"outside_reason": ONLY_OUTSIDE})
    for prepare in BEFORE_PLACEMENT.values():
        prepare()
    ordered_at = timezone.now()
    request = checked_request(requested_by, add_on, specimen, ordered_at)
    forms = for_placement(accession, specimen, tests, official_shown)
    orders = []
    for test in tests:
        is_outside = test.pk not in offered
        order = OrderedTest(
            accession=accession,
            specimen=specimen,
            test=test,
            test_revision=test.current_revision,
            panel_revision=panel_revision,
            priority=priority,
            requested_by=requested_by,
            outside_rule=is_outside,
            outside_reason=outside_reason if is_outside else "",
            ordered_by=current,
            ordered_at=ordered_at,  # Respect the demonstration's dated receipt clock.
        )
        save_unique(order)
        if request:
            AddOnRequest.objects.create(
                order=order,
                requester=request.requester,
                channel=request.channel,
                requested_at=request.requested_at,
                sufficient=request.sufficient,
            )
        if test.pk in forms:
            OfficialOrder.objects.create(order=order, declaration=forms[test.pk])
        record_event(actor=current, action="orderedtest.ordered", obj=order, after=audited(order))
        orders.append(order)
    codes = ", ".join(order.test_code for order in orders)
    if panel_revision is not None:
        codes = f"panel {panel_revision.code} ({codes})"
    follow_orders(accession, actor=current, cause=f"Ordered {codes} on {specimen.code}")
    for record in ORDERS_PLACED.values():
        record(accession, orders)
    return orders


@transaction.atomic
def order_tests(
    *,
    actor,
    specimen_id,
    expected_revision,
    tests,
    revisions_shown,
    official_shown=None,
    priority=Priority.ROUTINE,
    requested_by=RequestedBy.SUBMITTER,
    add_on=None,
    outside_reason="",
):
    """Order a list, tuple or set of Tests or their ids on an accepted specimen of an open
    accession. Each order keeps the test's current revision. `expected_revision` is the specimen
    revision the form showed and `revisions_shown` maps each test's id to the revision
    number it showed. A test the catalog does not offer for the recorded species or the specimen's
    type is ordered only with `outside_reason`, which is refused when every test is offered. A
    test already ordered on the specimen and not cancelled is refused. Every test chosen is
    ordered, or none. Returns the orders, in the order of the tests' ids."""
    _held(actor, require_orderer)  # who asks, before anything is locked (None is refused too)
    specimen_id = _key(specimen_id, "specimen", Specimen)
    expected_revision = _whole(expected_revision, "expected_revision")
    test_ids = _test_ids(tests)
    shown = _revisions_shown(revisions_shown, test_ids)
    priority = _choice(priority, Priority, "priority", "Choose routine or STAT.")
    requested_by = _choice(
        requested_by, RequestedBy, "requested_by", "Choose who asked for the test."
    )
    outside_reason = _text(outside_reason, "outside_reason")
    with holding(actor) as current:
        current = _held(current, require_orderer)
        _require_read_committed()
        accession, specimen = _locked_specimen(specimen_id, expected_revision)
        # The specimens item's one answer to which specimens may take tests, read under the locks.
        if not orderable_specimens(accession).filter(pk=specimen.pk).exists():
            raise ValidationError(
                NOT_TESTABLE.format(decision=specimen.get_decision_display().lower())
            )
        tests, offered = _held_tests(
            test_ids,
            shown,
            species=specimen.subject.species_id,
            specimen_type=specimen.specimen_type_id,
        )
        return _place(
            current,
            accession,
            specimen,
            tests,
            offered,
            official_shown=official_shown,
            priority=priority,
            requested_by=requested_by,
            outside_reason=outside_reason,
            add_on=add_on,
        )


def _claims(shown):
    """The revision number shown for each test, read once: a mapping of whole-number ids to whole
    numbers (which tests it must cover is decided under lock)."""
    if not isinstance(shown, dict):
        raise ValidationError({"tests": SHOWN_MISSING})
    claims = {}
    for key, number in shown.items():
        if type(key) is not int or type(number) is not int:
            raise ValidationError({"tests": SHOWN_MISSING})
        claims[key] = number
    return claims


@transaction.atomic
def order_panel(
    *,
    actor,
    specimen_id,
    expected_revision,
    panel,
    panel_revision_shown,
    revisions_shown,
    official_shown=None,
    priority=Priority.ROUTINE,
    requested_by=RequestedBy.SUBMITTER,
    add_on=None,
    outside_reason="",
):
    """Order every test of `panel` (a Panel or its id) on an accepted specimen of an open
    accession, each order keeping the test's current revision and the panel's current revision
    (so it shows which panel it came from). `panel_revision_shown` is the panel revision number the
    form showed and `revisions_shown` maps each of its tests' ids to the revision number shown.

    The panel must be active and offered for the recorded species. Each of its tests is judged as
    order_tests judges it. A retired test, one without an approved method or a reportable
    component, or one of a retired section
    refuses the panel; a test the catalog does not offer for this species or specimen type is
    ordered only with `outside_reason`; a test already ordered on the specimen and not cancelled
    refuses the panel. Every test of the panel is ordered, or none. Returns the orders, in the
    order of the tests' ids."""
    _held(actor, require_orderer)  # who asks, before anything is locked (None is refused too)
    specimen_id = _key(specimen_id, "specimen", Specimen)
    expected_revision = _whole(expected_revision, "expected_revision")
    panel_id = _key(panel, "panel", Panel)
    panel_revision_shown = _whole(panel_revision_shown, "panel")
    shown = _claims(revisions_shown)
    priority = _choice(priority, Priority, "priority", "Choose routine or STAT.")
    requested_by = _choice(
        requested_by, RequestedBy, "requested_by", "Choose who asked for the test."
    )
    outside_reason = _text(outside_reason, "outside_reason")
    with holding(actor) as current:
        current = _held(current, require_orderer)
        _require_read_committed()
        accession, specimen = _locked_specimen(specimen_id, expected_revision)
        if not orderable_specimens(accession).filter(pk=specimen.pk).exists():
            raise ValidationError(
                NOT_TESTABLE.format(decision=specimen.get_decision_display().lower())
            )
        share_lock(Panel, [panel_id])  # step 3a, then read under the lock
        found = Panel.objects.select_related("current_revision").filter(pk=panel_id).first()
        if found is None:
            raise ValidationError({"panel": "Choose a panel from the list."})
        revision = found.current_revision
        species = {one["id"] for one in revision.content["species"]} if revision else set()
        if (
            not found.is_active
            or revision is None
            or (species and specimen.subject.species_id not in species)
        ):
            raise ValidationError({"panel": PANEL_NOT_OFFERED.format(name=found.name)})
        if revision.number != panel_revision_shown:
            raise ValidationError({"panel": PANEL_CHANGED.format(name=found.name)})
        test_ids = sorted(set(revision.test_ids))
        if any(pk not in shown for pk in test_ids):
            raise ValidationError({"tests": SHOWN_MISSING})
        tests, offered = _held_tests(
            test_ids,
            shown,
            species=specimen.subject.species_id,
            specimen_type=specimen.specimen_type_id,
        )
        return _place(
            current,
            accession,
            specimen,
            tests,
            offered,
            official_shown=official_shown,
            priority=priority,
            requested_by=requested_by,
            outside_reason=outside_reason,
            add_on=add_on,
            panel_revision=revision,
            already=PANEL_ALREADY_ORDERED,
        )


@transaction.atomic
def cancel_order(*, actor, order_id, expected_revision, reason):
    """Cancel an order before its results are entered, with a reason. It keeps what was ordered
    and is not changed after; the same test may be ordered again on the specimen."""
    _held(actor, require_order_canceller)  # who asks, before the reason and before any lock
    reason = _reason(reason)
    expected_revision = _whole(expected_revision, "expected_revision")
    order_id = _key(order_id, "order", OrderedTest)
    with holding(actor) as current:
        current = _held(current, require_order_canceller)
        _require_read_committed()
        accession_id = (
            OrderedTest.objects.filter(pk=order_id).values_list("accession_id", flat=True).first()
        )
        if accession_id is None:
            raise ValidationError(ORDER_CHANGED)
        accession = _locked_accession(accession_id)
        order = (
            OrderedTest.objects.select_for_update(of=("self",))
            .select_related("specimen", "test_revision")
            .get(pk=order_id)
        )
        order.accession = accession
        if order.revision != expected_revision:
            raise ValidationError(ORDER_CHANGED)
        if order.status == OrderStatus.CANCELLED:
            raise ValidationError(ALREADY_CANCELLED)
        if order.status not in CANCELLABLE_STATUSES:
            raise ValidationError(HAS_RESULTS)
        before = audited(order)
        order.status = OrderStatus.CANCELLED
        order.cancel_reason = reason
        order.cancelled_at = timezone.now()
        order.cancelled_by = current
        order.revision += 1
        order.save(
            update_fields=["status", "cancel_reason", "cancelled_at", "cancelled_by", "revision"]
        )
        record_event(
            actor=current,
            action="orderedtest.cancelled",
            obj=order,
            before=before,
            after=audited(order),
            reason=reason,
        )
        follow_orders(
            accession,
            actor=current,
            cause=f"Cancelled {order.test_code} on {order.specimen.code}",
        )
        for record in ORDER_CANCELLED.values():
            record(order)
        return order


# --- A change to a specimen that has orders ----------------------------------------------------


def refuse_change_with_orders(specimen, *, stored_subject, stored_type):
    """Called by accessions.specimens.correct_specimen under the accession's and the specimen's
    locks, with `specimen` as the correction leaves it: refuse rejecting it, or changing its type
    or animal, while a test is ordered on it and not cancelled, since whether each test applies
    was decided from them. The database refuses the rejection too (migration 0006)."""
    changed = (
        not specimen.is_testable
        or specimen.specimen_type_id != stored_type
        or specimen.subject_id != stored_subject
    )
    if not changed:
        return
    active = list(
        OrderedTest.objects.filter(specimen_id=specimen.pk)
        .exclude(status=OrderStatus.CANCELLED)
        .select_related("test_revision")
        .order_by("pk")
    )
    reviewed = [order for order in active if order.status == OrderStatus.REVIEWED]
    if reviewed:
        names = ", ".join(order.test_code for order in reviewed)
        raise ValidationError(SPECIMEN_HAS_REVIEWED, params={"names": names})
    if active:
        names = ", ".join(order.test_code for order in active)
        raise ValidationError(SPECIMEN_HAS_ORDERS, params={"names": names})
    if (
        specimen.subject_id != stored_subject
        and OfficialOrder.objects.filter(order__specimen_id=specimen.pk).exists()
    ):
        raise ValidationError({"subject": OFFICIAL_ANIMAL_FIXED})


# --- What a reviewed order's results were judged against ---------------------------------------

# Readers of what an order's results are judged from, each with the app that registered it
# (results.apps registers results.intervals.order_judgement_inputs): one source, the function
# result entry itself uses, so the rule below refuses exactly what would change a judgement. A
# reader is used only while its app is installed, decided each time it would be used
# (accessions.registry).
_JUDGEMENT_INPUTS = Registry()


def register_judgement_inputs(reader, *, app):
    """Add `reader(order) -> what its results are judged from` (an order with its specimen, its
    subject and its accession read along) for the installed app `app` (its name), once."""
    _JUDGEMENT_INPUTS.register(reader, reader, app=app)


def _readers():
    """The registered readers whose app is installed now."""
    return _JUDGEMENT_INPUTS.values()


def reviewed_facts(accession_id):
    """{order id: (test code, what its results were judged against)} for the reviewed orders of
    the accession, read now with the readers of installed apps (none: nothing to keep). Called
    under the accession's FOR UPDATE lock, which a review takes too (results.reviews), so no order
    becomes reviewed or stops being so while it holds."""
    readers = _readers()
    if not readers:
        return {}
    from django.db.models import Q

    protected = Q(status=OrderStatus.REVIEWED)
    if opened := amendment_orders(accession_id):
        protected |= Q(pk__in=opened)
    orders = (
        OrderedTest.objects.filter(protected, accession_id=accession_id)
        .select_related("test_revision", "specimen__subject", "specimen__accession")
        .order_by("pk")
    )
    return {
        order.pk: (order.test_code, tuple(reader(order) for reader in readers)) for order in orders
    }


def refuse_changing_what_was_reviewed(before, accession_id):
    """Called by a correction of the accession or of one of its specimens, under the accession's
    lock, once its changes are written (they are then rolled back with it): refuse it exactly when
    it changed an input of a reviewed order's judgement (`before`: reviewed_facts as read under the
    same lock before the change). Every other correction is accepted."""
    if not before:
        return
    after = reviewed_facts(accession_id)
    changed = [
        code for pk, (code, facts) in before.items() if after.get(pk, (code, None))[1] != facts
    ]
    if changed:
        raise ValidationError(REVIEWED_FACTS_CHANGED, params={"names": ", ".join(changed)})
