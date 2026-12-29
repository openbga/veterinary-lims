"""Entering an order's results, writing its comment, and marking it complete.

Each change holds the acting account, checks its role on that reading, refuses an isolation
stricter than READ COMMITTED, locks what it decides from, rechecks the revision the page carried
and records an attributed audit event in the same transaction. The order's revision covers the
order and its results: every save of results and the completion take a new one, so a page drawn
before another person's save is refused as changed. The comment has its own form and its own
revision (save_comment): writing it changes neither the order's revision nor its status, so the
two forms never refuse each other, and results entry never writes the comment.

Lock order, fitted after accessions.orders' (the acting account, the accession FOR UPDATE, then
what belongs to it) and into the catalog's (catalog.lab_tests: account, test, components,
intervals, reference records), never going back up either:

1. the acting account (accounts.acting.holding);
2. the order's accession FOR UPDATE: ordering, cancelling an order, a correction or cancellation
   of the accession and every change to one of its specimens take it too, so none runs while
   results are saved, and the accession's status follows its orders under it;
3. the order's specimen FOR SHARE (a rejection or retyping holds it FOR UPDATE);
4. the order FOR UPDATE;
5. this app's rows of the order: its results FOR UPDATE, ascending id (save_results), or its
   comment FOR UPDATE (save_comment);
6. the catalog, from its step 3 on: the components of the lines being saved FOR SHARE, ascending
   id (an interval added or ended for one waits, as does a change to its test's components);
   reference intervals are read, not locked (their limits never change, and their end changes
   only under the component's lock); then the units and the choice values the save copies or
   compares, FOR SHARE, units before values, each ascending id (step 5). No catalog service
   locks a row of accessions or results, so none waits for this one while holding what it
   needs.

What the page showed. The entry form also claims what it showed whose meaning the save depends
on: the revision of the unit printed beside a numeric line and of each value it offered on a
choice line. The claim is required for every number given with a unit and every value chosen,
whether or not the line changes, and is compared under the records' locks whatever else is wrong
with the save, the order closed or a line of another test included: a refusal, for any reason,
names the order changed since and every unit and value that differs from what was shown, together
with every other error, and saves nothing. A page drawn again after a refusal says what changed
from its own reading only (from_reading: results.views).

Arguments are typed at this boundary: the actor an account, a number a whole number, a record its
whole-number id or the record, text a string PostgreSQL can store (no NUL), `lines` a dict read
once, and `shown` a ShownClaim. Reasons for not doing a line, for a change, and the comment are
narrative: the history keeps them as written, and their help asks staff not to repeat a person's
details there. The comment is stored with its line endings as LF (comment_text: a browser posts a
text box's as CR LF), and compared after the same normalization. Values are history, not audit
payload: an audit event names the result and its revision number, and ResultRevision keeps the
values.
"""

import re
from typing import NamedTuple

from django.contrib.auth import get_user_model
from django.core.exceptions import NON_FIELD_ERRORS, PermissionDenied, ValidationError
from django.db import connection, transaction
from django.utils import timezone
from django.utils.translation import gettext_noop

from accessions.models import Accession, Status
from accessions.order_models import OrderedTest, OrderStatus
from accessions.orders import follow_orders
from accessions.specimen_models import Specimen
from accounts.acting import holding
from authorizations.permissions import require_evidence
from catalog.models import ChoiceValue, Component, ResultKind, Unit
from catalog.revisions import revision_components
from core.audit import record_event
from core.preferences import WRITABLE_ISOLATION
from jobs.locks import share_lock

from . import calculations, corrections, findings, narrative, sources, susceptibility
from .intervals import judge
from .models import (
    TEXT_MAX,
    Judgement,
    OrderComment,
    OrderCompletion,
    Qualifier,
    Result,
    ResultRevision,
)
from .permissions import require_entrant
from .values import interpret_titre, read_number, read_text, read_titre, same_number, storable

ISOLATION = (
    "Results are saved only at READ COMMITTED isolation: at a stricter level a reading under the "
    "order's lock could come from before the lock."
)
NO_ORDER = "This order is not available."
CANCELLED_ACCESSION = "This accession is cancelled: its orders take no results."
NOT_TESTABLE = "This order's specimen is {decision}: results are not entered on it."
CANCELLED_ORDER = "This order is cancelled: it takes no results."
REVIEWED = "This order is reviewed: its results change only through an amendment."
ORDER_CHANGED = (
    "This order's results changed since the page was shown. Check them and save again; nothing "
    "was saved."
)
# Refusals marked for translation are worded where a run's entry page shows them (runs.views).
UNKNOWN_LINE = "Enter results only on the lines of this order."
CALCULATED = "A calculated result changes when you save its inputs. Enter only the inputs."
BOTH = "Give a value or say why the line was not done, not both."
KEEP_LINE = (
    "A saved line keeps a value or the reason it was not done: change it rather than empty it."
)
NOT_DONE_EMPTY = "Say why the line was not done."
CHOICE_NOT_OFFERED = gettext_noop("Choose a value from this line's list.")
UNIT_CHANGED = gettext_noop(
    "This line's unit was corrected in the catalog since the page was shown; it is now %(symbol)s. "
    "Check the value and save again; nothing was saved."
)
CHOICE_CHANGED = gettext_noop(
    "This value was corrected in its list since the page was shown; it is now %(label)s. Check the "
    "choice and save again; nothing was saved."
)
SHOWN_MISSING = "Reload the page: it did not say what it showed for this line."
NOTHING_CHANGED = "Nothing changed: no value differs from what is saved."
REASON_NEEDED = "Say why the saved values are changed."
REASON_UNUSED = "A reason is only for changing a saved value, and none is changed: leave it empty."
COMMENT_CHANGED = (
    "The comment was changed since the page was shown; it now reads as shown above the box. "
    "Check what you typed and save again; nothing was saved."
)
COMMENT_UNCHANGED = "Nothing changed: the comment reads as it is saved."
COMMENT_REASON_NEEDED = "Say why the comment is changed."
COMMENT_REASON_UNUSED = "A reason is only for changing a saved comment: leave it empty."
INCOMPLETE = (
    "Every line needs a value or the reason it was not done before the order is complete. Still "
    "to enter: {codes}."
)
MISSING_CALCULATION = "A calculated result is missing. Ask a supervisor to check the order."
ALREADY_COMPLETE = "This order is already complete."
CONFLICT = (
    "Another change to these records was being saved at the same moment. Nothing was saved; "
    "what you typed is kept. Save again."
)


def _shape(template):
    """A pattern matching every message `template` formats (one {field} or %(field)s in it)."""
    parts = re.split(r"\{\w+\}|%\(\w+\)s", template)
    return re.compile(".*".join(re.escape(part) for part in parts), re.DOTALL)


# What a refusal says from reading other records: the order's state and revision, a unit, a value
# of a list, the comment's revision. Each can read otherwise a moment later, so a page drawn again
# after a refusal leaves these out of it and says them from its own reading (results.views).
_READ = frozenset(
    {ORDER_CHANGED, CANCELLED_ACCESSION, CANCELLED_ORDER, REVIEWED, CHOICE_NOT_OFFERED}
    | {COMMENT_CHANGED, findings.NOT_OFFERED, findings.CHANGED}
    | {susceptibility.NOT_OFFERED, susceptibility.CHANGED}
)
_READ_SHAPES = tuple(_shape(template) for template in (UNIT_CHANGED, CHOICE_CHANGED, NOT_TESTABLE))


def from_reading(message):
    """Whether `message`, of a refusal, says what a reading of other records found."""
    return (
        message in _READ
        or sources.from_reading(message)
        or any(shape.fullmatch(message) for shape in _READ_SHAPES)
    )


# What a refusal says from the saved state of the order (its results, which lines have one, its
# status) or of its comment. That state changes only with the order's revision (every save of
# results and the completion take one) or the comment's own revision, so a page drawn again after
# a refusal keeps these only while its own reading is at the revision the page posted, and leaves
# them out otherwise; it then says the record changed (results.views).
_ORDER_STATE = frozenset(
    {NOTHING_CHANGED, REASON_NEEDED, REASON_UNUSED, ALREADY_COMPLETE, MISSING_CALCULATION}
)
_ORDER_STATE_SHAPES = (_shape(INCOMPLETE),)
_COMMENT_STATE = frozenset({COMMENT_UNCHANGED, COMMENT_REASON_NEEDED, COMMENT_REASON_UNUSED})


def from_saved(message):
    """Which saved state `message`, of a refusal, was decided from: "order", "comment" or None."""
    if message in _ORDER_STATE or any(shape.fullmatch(message) for shape in _ORDER_STATE_SHAPES):
        return "order"
    if message in _COMMENT_STATE:
        return "comment"
    return None


def comment_text(text):
    """The comment as it is stored and compared: its line endings as LF (a browser posts a text
    box's as CR LF; an old Mac's lone CR too), without whitespace around it."""
    return text.replace("\r\n", "\n").replace("\r", "\n").strip()


def closure(order, *, source=None):
    """Why `order` (with its accession and specimen) takes no results now, or None: decided the
    same way under the service's locks and in a page's reading."""
    if order.accession.status == Status.CANCELLED:
        return CANCELLED_ACCESSION
    if order.status == OrderStatus.CANCELLED:
        return CANCELLED_ORDER
    if order.status == OrderStatus.REVIEWED:
        return REVIEWED
    if not order.specimen.is_testable:
        return NOT_TESTABLE.format(decision=order.specimen.get_decision_display().lower())
    return (source or sources.source_of(order)).blocked or None


class Line(NamedTuple):
    """What is given for one line: `value` (text for a numeric or text line; a ChoiceValue or its
    whole-number id for a choice line; "" or None for none) or `not_done` (the reason the line
    was not done)."""

    value: object = ""
    not_done: str = ""
    findings: tuple[findings.Reference, ...] = ()
    susceptibility: tuple[susceptibility.Measurement, ...] = ()


class ShownClaim(NamedTuple):
    """What an entry form showed: the revision of each unit (by id) and of each choice value (by
    id) it drew."""

    units: dict
    values: dict


class Saved(NamedTuple):
    order: OrderedTest
    results: list  # the Results saved, in print order


# --- Typed arguments ----------------------------------------------------------------------------


def _whole(value, name):
    if type(value) is not int:
        raise ValidationError({name: "Give a whole number."})
    return value


def _key(value, name, model):
    if isinstance(value, model):
        value = value.pk
    if type(value) is not int:
        raise ValidationError({name: "Choose a record from the list."})
    return value


def _optional_text(value, name, errors):
    """`value` stripped; what is wrong with it (not storable, too long) goes into `errors`, so the
    claims are still compared under lock. Only a value that is not text is refused at once."""
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValidationError({name: "Write this as text."})
    try:
        storable(value)
    except ValidationError as exc:
        _add(errors, name, exc)
    value = value.strip()
    if len(value) > TEXT_MAX:
        _add(errors, name, f"Keep this to {TEXT_MAX} characters.")
    return value


def _lines(lines):
    """The lines given, read once: a dict of a component's whole-number id to a Line."""
    if not isinstance(lines, dict):
        raise ValidationError(UNKNOWN_LINE)
    given = {}
    for key, line in dict(lines).items():
        if (
            type(key) is not int
            or not isinstance(line, Line)
            or not isinstance(line.findings, tuple)
            or not isinstance(line.susceptibility, tuple)
        ):
            raise ValidationError(UNKNOWN_LINE)
        given[key] = line
    return given


def _claim(shown):
    if not isinstance(shown, ShownClaim):
        raise ValidationError(SHOWN_MISSING)
    claims = []
    for mapping in (shown.units, shown.values):
        if not isinstance(mapping, dict):
            raise ValidationError(SHOWN_MISSING)
        mapping = dict(mapping)
        if any(type(k) is not int or type(v) is not int for k, v in mapping.items()):
            raise ValidationError(SHOWN_MISSING)
        claims.append(mapping)
    return ShownClaim(*claims)


def _require_read_committed():
    with connection.cursor() as cursor:
        cursor.execute("SELECT current_setting('transaction_isolation')")
        if cursor.fetchone()[0] not in WRITABLE_ISOLATION:
            raise ValidationError(ISOLATION)


def _held(actor):
    if not isinstance(actor, get_user_model()):
        raise PermissionDenied("Your role does not permit this action.")
    require_entrant(actor)
    return actor


# --- Reading under lock -------------------------------------------------------------------------


def _locked_order(order_id, expected_revision=None, errors=None):
    """Steps 2 to 4: the order's accession FOR UPDATE, its specimen FOR SHARE and the order FOR
    UPDATE, each read under its lock; whether it takes results decided from these readings
    (closure), and the order's revision rechecked when `expected_revision` is given. With
    `errors`, an order that takes no results is said there and the caller goes on comparing what
    the page showed (save_results and compare_claims compare the revision themselves)."""
    accession_id = (
        OrderedTest.objects.filter(pk=order_id).values_list("accession_id", flat=True).first()
    )
    if accession_id is None:
        raise ValidationError(NO_ORDER)
    accession = Accession.objects.select_for_update().filter(pk=accession_id).first()
    specimen_id = OrderedTest.objects.filter(pk=order_id).values_list("specimen_id", flat=True)[0]
    share_lock(Specimen, [specimen_id])
    specimen = Specimen.objects.select_related("subject__species").get(pk=specimen_id)
    specimen.accession = accession
    order = (
        OrderedTest.objects.select_for_update(of=("self",))
        .select_related("test_revision")
        .get(pk=order_id)
    )
    order.accession, order.specimen = accession, specimen
    order.result_source = sources.source_of(order, locked=True)
    closed = closure(order, source=order.result_source)
    if closed is not None:
        if errors is None:
            raise ValidationError(closed)
        _add(errors, NON_FIELD_ERRORS, closed)
    if expected_revision is not None and order.revision != expected_revision:
        raise ValidationError(ORDER_CHANGED)
    return order


def _audited(order, line, result):
    """What the history keeps of a result's change: which line of which order and its revision
    number. The values are in its ResultRevision."""
    return {
        "accession": order.accession.number,
        "specimen": order.specimen.code,
        "order": order.pk,
        "test_code": order.test_code,
        "component": line.component_id,
        "component_code": line.code,
        "revision": result.revision,
        "not_done": bool(result.not_done_reason),
        "changed_at": result.changed_at.isoformat(),
    }


def _move_status(order, status, *, actor, action, cause, reason="", more=None):
    """Set the order's status (with its next revision), audit it (with `reason` and the facts in
    `more`) and make the accession's status follow its orders (accessions.orders.follow_orders),
    under the locks held."""
    before = {"status": order.status, "revision": order.revision}
    order.status = status
    order.revision += 1
    order.save(update_fields=["status", "revision"])
    record_event(
        actor=actor,
        action=action,
        obj=order,
        before=before,
        after={
            "status": order.status,
            "revision": order.revision,
            "test_code": order.test_code,
            **(more or {}),
        },
        reason=reason,
    )
    follow_orders(order.accession, actor=actor, cause=cause)


# --- What is given for each line ----------------------------------------------------------------


class _Wanted(NamedTuple):
    """A line's new state, read from what was given (not yet saved)."""

    line: object  # catalog.revisions.RevisionComponent
    reading: object  # results.values.Reading for a number, else None
    text: str  # the text of a text line
    choice_id: int | None
    not_done: str
    references: tuple[findings.Reference, ...] = ()
    narrative: dict | None = None
    measured: dict | None = None  # a susceptibility line's readings by drug id
    susceptibility: dict | None = None  # and the copy worked from them under lock


def _read_line(line, given, errors, *, gross=False):
    key = f"line-{line.component_id}"
    value, not_done = given.value, given.not_done
    if not_done is not None and not isinstance(not_done, str):
        raise ValidationError({key: "Write the reason as text."})
    try:
        not_done = storable(not_done or "").strip()
    except ValidationError as exc:
        _add(errors, key, exc)
        return None
    empty_value = (
        value is None or (isinstance(value, str) and not value.strip())
    ) and not given.susceptibility
    if not_done and not empty_value:
        _add(errors, key, BOTH)
        return None
    if not_done:
        if len(not_done) > TEXT_MAX:
            _add(errors, key, f"Keep the reason to {TEXT_MAX} characters.")
            return None
        return _Wanted(line, None, "", None, not_done)
    if empty_value:
        return None
    try:
        if line.kind == ResultKind.NUMERIC:
            if not isinstance(value, str):
                raise ValidationError("Enter the number as text.")
            return _Wanted(line, read_number(value, decimals=line.decimals or 0), "", None, "")
        if line.kind == ResultKind.TITRE:
            return _Wanted(line, read_titre(value, line.titre), "", None, "")
        if line.kind == ResultKind.NARRATIVE:
            sections = narrative.read_narrative(value)
            return _Wanted(
                line, None, "\n".join(sections["diagnoses"]), None, "", narrative=sections
            )
        if line.kind == ResultKind.CULTURE:
            return _Wanted(line, None, value, None, "", given.findings)
        if susceptibility.is_susceptibility(line.kind):
            if value not in ("", None):
                raise ValidationError(susceptibility.NEEDS_DRUG)
            measured = susceptibility.validate(line, given.susceptibility, errors)
            if len(measured) != len(given.susceptibility):
                _add(errors, key, "Check the drug values marked below.")
                return None
            return _Wanted(line, None, "", None, "", measured=measured)
        if line.kind == ResultKind.TEXT:
            if not isinstance(value, str):
                raise ValidationError("Enter the result as text.")
            if gross:
                value = narrative.normalize(value)
            return _Wanted(line, None, read_text(value), None, "")
        return _Wanted(line, None, "", _key(value, key, ChoiceValue), "")
    except ValidationError as exc:
        _add(errors, key, exc)
        return None


def _differs(wanted, result):
    """Whether `wanted` says something other than the saved `result` (normalized: 2.00 is 2)."""
    if result is None:
        return True
    if wanted.not_done or result.not_done_reason:
        return wanted.not_done != result.not_done_reason
    if wanted.reading is not None:
        number = (
            result.titre_reciprocal if result.kind == ResultKind.TITRE else result.value_decimal
        )
        saved = (result.qualifier, number)
        return not same_number(wanted.reading, _SavedNumber(*saved))
    if wanted.choice_id is not None:
        return wanted.choice_id != result.choice_id
    if wanted.line.kind == ResultKind.NARRATIVE:
        return wanted.narrative != result.narrative
    if susceptibility.is_susceptibility(wanted.line.kind):
        return wanted.susceptibility != result.susceptibility
    if wanted.line.kind == ResultKind.CULTURE and findings.changed(wanted.references, result):
        return True
    return wanted.text != result.value_text


class _SavedNumber(NamedTuple):
    qualifier: str
    number: object


# --- Saving -------------------------------------------------------------------------------------


def _with_calculations(components, manual, saved):
    """Write new inputs first, then each affected calculation, including rounded ties."""
    wanted = list(manual)
    changed = {w.line.component_id: w.reading for w in wanted if w.line.kind == ResultKind.NUMERIC}
    if changed:
        for line, answer in calculations.recalculated(components, changed, saved):
            wanted.append(_Wanted(line, answer.reading, "", None, answer.not_done))
    return wanted


def _judgements(order, wanted):
    return {
        w.line.component_id: judge(
            w.reading,
            component_id=w.line.component_id,
            unit_id=w.line.unit_id,
            subject=order.specimen.subject,
            collected_on=order.specimen.collection_date,
        )
        for w in wanted
        if w.line.kind == ResultKind.NUMERIC and w.reading is not None
    }


def _write_lines(
    order,
    components,
    wanted,
    saved,
    judged,
    units,
    choices,
    *,
    actor,
    authorization,
    at,
    reason,
    demo,
    references=None,
):
    """Save inputs ahead of dependants and return the written lines in print order.

    With demo=None an amendment is reassessing existing values. Keep their original
    wording and demonstration marks, including those on calculated results.
    """
    codes = {line.component_id: line.code for line in components}
    written = set()
    private_reason = any(
        w.line.kind in (ResultKind.CULTURE, ResultKind.NARRATIVE) for w in wanted
    ) or (bool(reason) and hasattr(order, "necropsy_case"))
    for w in wanted:
        pk = w.line.component_id
        original = saved.get(pk)
        values = _values(w, judged, units, choices, order.specimen.subject)
        if (
            demo is None
            and not susceptibility.is_susceptibility(w.line.kind)
            and (
                values["value_text"] != original.value_text
                or values["unit_symbol"] != original.unit_symbol
            )
        ):
            raise ValidationError(
                "Catalog wording or unit changed. Check the order before correcting its details."
            )
        values["is_demo"] = original.is_demo if demo is None else demo
        if w.line.kind == ResultKind.CULTURE:
            values["findings"] = (
                original.findings
                if demo is None
                else findings.snapshot(w.references, references, choices, original)
            )
        if w.line.calculation:
            copy = calculations.snapshot(w.line, saved, codes)
            values["calculation"] = copy
            values["is_demo"] |= any(row["is_demo"] for row in copy["inputs"])
        saved[pk] = _write(
            order,
            w,
            original,
            values,
            actor=actor,
            authorization=authorization,
            at=at,
            reason=reason,
            private_reason=private_reason,
        )
        written.add(pk)
    return [saved[pk] for pk in codes if pk in written]


@transaction.atomic
def save_results(*, actor, order_id, expected_revision, lines, shown, reason="", demo=False):
    """Save the lines given for an order (`lines`: a component's id to a Line). A line not given,
    or given empty, is left as it is; a saved line cannot be emptied. A change of a saved line
    needs `reason`. Each line saved gets its next revision; a numeric value is judged against the
    reference interval that applies (results.intervals). The first save moves the order from
    ordered to in progress. Every line given is saved, or none. `demo` (a bool) marks the values
    saved as invented by the demonstration seed. The comment is save_comment's. Returns Saved."""
    _held(actor)  # who asks, before anything is locked (None is refused too)
    order_id = _key(order_id, "order", OrderedTest)
    expected_revision = _whole(expected_revision, "expected_revision")
    given = _lines(lines)
    shown = _claim(shown)
    if type(demo) is not bool:
        raise ValidationError({"demo": "Say yes or no."})
    errors = {}  # every error is gathered, and the claims compared under lock whatever is wrong
    reason = _optional_text(reason, "reason", errors)
    with holding(actor) as current:
        current = _held(current)
        _require_read_committed()
        order, components, given_lines, saved = _locked_lines(order_id, given, errors)
        authorization = require_evidence(current, order, "entry")
        if order.revision != expected_revision:
            _add(errors, NON_FIELD_ERRORS, ORDER_CHANGED)
        references, by_line = findings.held_references(order, given_lines, given, errors)
        read = {}
        for line in given_lines:
            pk = line.component_id
            if f"line-{pk}" in errors:
                continue
            gross = line.kind == ResultKind.TEXT and hasattr(order, "necropsy_case")
            reading = _read_line(line, given[pk], errors, gross=gross)
            if reading and reading.not_done and gross:
                _add(errors, f"line-{pk}", "A case requires the supplied gross findings.")
                continue
            if reading is not None:
                read[pk] = reading
            elif pk in saved and f"line-{pk}" not in errors:
                _add(errors, f"line-{pk}", KEEP_LINE)
        # When the outside report changes, a line explicitly saved against it
        # needs a fresh revision even when its value is identical.
        manual = [
            w
            for w in read.values()
            if _differs(w, saved.get(w.line.component_id))
            or w.line.component_id in order.result_source.recheck
        ]
        wanted = _with_calculations(components, manual, saved)

        # Step 6: the catalog. Components of the lines that change first, then the units and the
        # values compared or copied, each FOR SHARE.
        share_lock(Component, [w.line.component_id for w in wanted])
        judged = _judgements(order, wanted) if not errors else {}
        interval_units = {
            j.interval.unit_id for j in judged.values() if j.interval and j.interval.unit_id
        }
        calculated = [w.line for w in wanted if w.line.calculation and w.reading is not None]
        units, choices = _compare_claims(
            given_lines,
            given,
            saved,
            shown,
            errors,
            interval_units,
            calculated,
            by_line,
            drugs=_drugs(given_lines, given),
        )
        if not errors:
            wanted = _interpreted(
                order, wanted, choices, saved, errors, order.result_source.recheck
            )
        if errors:
            raise ValidationError(errors)

        changes_saved = any(w.line.component_id in saved for w in wanted)
        if not wanted:
            raise ValidationError(NOTHING_CHANGED)
        if changes_saved and not reason:
            raise ValidationError({"reason": REASON_NEEDED})
        if reason and not changes_saved:
            raise ValidationError({"reason": REASON_UNUSED})

        results = _write_lines(
            order,
            components,
            wanted,
            saved,
            judged,
            units,
            choices,
            actor=current,
            at=timezone.now(),
            reason=reason,
            demo=demo,
            references=references,
            authorization=authorization,
        )
        if order.status == OrderStatus.ORDERED:
            _move_status(
                order,
                OrderStatus.IN_PROGRESS,
                actor=current,
                action="orderedtest.results_started",
                more=authorization,
                cause=f"Results entered for {order.test_code} on {order.specimen.code}",
            )
        else:
            order.revision += 1
            order.save(update_fields=["revision"])
        if order.status == OrderStatus.COMPLETE:
            # A complete order can still be edited while awaiting review. Do not let
            # that last edit remove the correction the reviewer is about to accept.
            correction = corrections.correction_of(order)
            if correction and not correction.changed:
                raise ValidationError(corrections.UNCHANGED)
        return Saved(order, results)


def _interpreted(order, wanted, choices, saved, errors, recheck=frozenset()):
    """Each susceptibility line given with its copy worked now (results.susceptibility), the
    breakpoints used held FOR SHARE; a line that reads as saved is left out, unless it is one a
    source asks to be saved again (`recheck`: component ids), which takes a new revision of the
    same readings as every other kind of line does."""
    if not any(w.measured is not None for w in wanted):
        return wanted
    try:
        isolate = susceptibility.isolate_of(order)
    except ValidationError as exc:
        for w in wanted:
            if w.measured is not None:
                _add(errors, f"line-{w.line.component_id}", exc)
        return wanted
    kept = []
    for w in wanted:
        if w.measured is not None:
            copy = susceptibility.work(w.line, w.measured, choices, isolate)
            w = w._replace(susceptibility=copy, text=susceptibility.summary(copy))
            pk = w.line.component_id
            if pk not in recheck and not _differs(w, saved.get(pk)):
                continue
        kept.append(w)
    return kept


def _locked_lines(order_id, given, errors):
    """Steps 2 to 5 for a save of lines: the order (_locked_order, its closure said in `errors`),
    its test revision's lines given (a line of another test is said in `errors` and left out, so
    the lines of this order are still compared) and its results FOR UPDATE, ascending id."""
    order = _locked_order(order_id, errors=errors)
    correction = corrections.correction_of(order)
    if correction and given.keys() - correction.components.keys():
        _add(errors, NON_FIELD_ERRORS, corrections.LOCKED)
    components = revision_components(order.test_revision)  # in print order
    known = {line.component_id for line in components}
    if any(pk not in known for pk in given):
        _add(errors, NON_FIELD_ERRORS, UNKNOWN_LINE)
    if any(line.calculation and line.component_id in given for line in components):
        _add(errors, NON_FIELD_ERRORS, CALCULATED)
    saved = {
        result.component_id: result
        for result in Result.objects.select_for_update().filter(order=order).order_by("pk")
    }
    manual = [line for line in components if line.component_id in given and not line.calculation]
    return order, components, manual, saved


def _typed(given):
    """Whether a line given has a value typed (what its unit claim is needed for)."""
    return isinstance(given.value, str) and bool(given.value.strip())


def refusals(error):
    """The errors of a ValidationError, those of its fields together, each with its message and
    params apart, so that a translated page can word it (core.language)."""
    if hasattr(error, "error_dict"):
        return [each for errors in error.error_dict.values() for each in errors]
    return error.error_list


def _add(errors, key, found):
    """Put `found`, a message or a ValidationError, under `key`."""
    errors.setdefault(key, []).extend([found] if isinstance(found, str) else refusals(found))


def _chosen(line, given):
    """The value chosen on a choice line as given (a ChoiceValue or its id), whatever else is
    wrong with the line (a reason for not doing it beside it, say), or None."""
    if line.kind != ResultKind.CHOICE:
        return None
    value = given.value
    if isinstance(value, ChoiceValue):
        return value.pk
    return value if type(value) is int else None


def _drugs(given_lines, given):
    """The drugs given on each susceptibility line: a component's id to (line, drug ids)."""
    return {
        line.component_id: (line, {item.drug for item in given[line.component_id].susceptibility})
        for line in given_lines
        if susceptibility.is_susceptibility(line.kind)
        and all(
            isinstance(item, susceptibility.Measurement) and type(item.drug) is int
            for item in given[line.component_id].susceptibility
        )
    }


def _drug_errors(drugs, choices, saved, shown, errors):
    """Each drug given is a value of the line's list, active or already on the line, and reads as
    the page showed it."""
    for pk, (line, ids) in drugs.items():
        kept = susceptibility.saved_values(saved.get(pk))
        for drug_id in sorted(ids):
            key, value = susceptibility.field_name(pk, drug_id), choices.get(drug_id)
            if value is None or value.choice_list_id != line.choice_list_id:
                _add(errors, key, susceptibility.NOT_OFFERED)
                continue
            if not value.is_active and drug_id not in kept:
                _add(errors, key, susceptibility.NOT_OFFERED)
            claimed = shown.values.get(drug_id)
            if claimed is None:
                _add(errors, key, SHOWN_MISSING)
            elif claimed != value.revision:
                _add(errors, key, susceptibility.CHANGED)


def _compare_claims(
    given_lines,
    given,
    saved,
    shown,
    errors,
    more_units=(),
    calculated=(),
    by_line=None,
    drugs=None,
):
    """Step 6's catalog step 5 and the comparison of what the form showed, independent of every
    other error: the units of the numbers given (and `more_units`, the intervals' units) FOR
    SHARE, then the values chosen FOR SHARE, each ascending id; the unit beside each number given,
    changed or not, and each value chosen of the line's list, offered or retired since, compared
    with the claim. Returns (units, choices)."""
    claimed_units = {
        line.component_id: line.unit_id
        for line in given_lines
        if line.kind == ResultKind.NUMERIC and line.unit_id and _typed(given[line.component_id])
    }
    claimed_units.update({line.component_id: line.unit_id for line in calculated if line.unit_id})
    unit_ids = set(claimed_units.values()) | set(more_units)
    share_lock(Unit, unit_ids)
    units = Unit.objects.in_bulk(unit_ids)
    chosen = {
        line.component_id: (line, value)
        for line in given_lines
        if (value := _chosen(line, given[line.component_id])) is not None
    }
    choice_ids = {value for _, value in chosen.values()} | findings.choice_ids(by_line or {})
    choice_ids |= {pk for _, ids in (drugs or {}).values() for pk in ids}
    share_lock(ChoiceValue, choice_ids)
    choices = ChoiceValue.objects.in_bulk(choice_ids)
    for pk, unit_id in claimed_units.items():
        unit, claimed = units.get(unit_id), shown.units.get(unit_id)
        if claimed is None:
            _add(errors, f"line-{pk}", SHOWN_MISSING)
        elif unit is None or unit.revision != claimed:
            symbol = unit.symbol if unit else "removed"
            error = ValidationError(UNIT_CHANGED, params={"symbol": symbol})
            _add(errors, f"line-{pk}", error)
    for pk, (line, value_id) in chosen.items():
        key, value, held = f"line-{pk}", choices.get(value_id), saved.get(pk)
        if value is None or value.choice_list_id != line.choice_list_id:
            _add(errors, key, CHOICE_NOT_OFFERED)
            continue
        if not (value.is_active or (held is not None and held.choice_id == value.pk)):
            _add(errors, key, CHOICE_NOT_OFFERED)  # retired since; its claim is compared too
        claimed = shown.values.get(value.pk)
        if claimed is None:
            _add(errors, key, SHOWN_MISSING)
        elif claimed != value.revision:
            _add(errors, key, ValidationError(CHOICE_CHANGED, params={"label": value.label}))
    if by_line:
        for line in given_lines:
            pk = line.component_id
            if pk in by_line:
                for name, error in findings.choice_errors(
                    line, by_line[pk], choices, saved.get(pk), shown
                ):
                    _add(errors, name, error)
    _drug_errors(drugs or {}, choices, saved, shown, errors)
    return units, choices


@transaction.atomic
def compare_claims(*, actor, order_id, expected_revision, lines, shown):
    """What a form that cannot be saved as posted (a field the form itself refuses) showed and
    another person has changed since: the order's revision, and the claims of save_results,
    compared under the same locks in the same order, with the order's closure and a line of
    another test said beside them. Saves nothing. Returns the errors as save_results gives them
    ({} when nothing changed), or raises what save_results raises before it locks (an actor who
    may not enter, an order that does not exist)."""
    _held(actor)
    order_id = _key(order_id, "order", OrderedTest)
    given = _lines(lines)
    shown = _claim(shown)
    errors = {}
    with holding(actor) as current:
        _held(current)
        _require_read_committed()
        order, components, given_lines, saved = _locked_lines(order_id, given, errors)
        require_evidence(current, order, "entry")
        if type(expected_revision) is int and expected_revision != order.revision:
            _add(errors, NON_FIELD_ERRORS, ORDER_CHANGED)
        affected = calculations.descendants(
            components, (pk for pk, line in given.items() if _typed(line))
        )
        _, by_line = findings.held_references(order, given_lines, given, errors, claims_only=True)
        _compare_claims(
            given_lines,
            given,
            saved,
            shown,
            errors,
            calculated=affected,
            by_line=by_line,
            drugs=_drugs(given_lines, given),
        )
        return errors


@transaction.atomic
def save_comment(*, actor, order_id, expected_revision, text, reason=""):
    """Write the comment on an order that takes results, or change it with `reason`; the earlier
    text stays in the order's history. `expected_revision` is the comment's revision as the page
    showed it (0: none yet): a comment changed since is refused as changed and nothing is saved.
    The text is stored with its line endings as LF (comment_text), and a text that reads as the
    saved one after that normalization is refused as nothing changed. Neither the order's revision
    nor its status changes. Returns the OrderComment."""
    _held(actor)
    order_id = _key(order_id, "order", OrderedTest)
    expected_revision = _whole(expected_revision, "expected_revision")
    if not isinstance(text, str):
        raise ValidationError({"text": "Write this as text."})
    errors = {}
    text = _optional_text(comment_text(text), "text", errors)
    reason = _optional_text(reason, "reason", errors)
    with holding(actor) as current:
        current = _held(current)
        _require_read_committed()
        order = _locked_order(order_id, errors=errors)
        authorization = require_evidence(current, order, "entry")
        if corrections.correction_of(order):
            _add(errors, NON_FIELD_ERRORS, corrections.LOCKED)
        held = OrderComment.objects.select_for_update().filter(order=order).first()  # step 5
        if expected_revision != (held.revision if held else 0):
            _add(errors, NON_FIELD_ERRORS, COMMENT_CHANGED)
        if errors:
            raise ValidationError(errors)
        if text == (held.text if held else ""):
            raise ValidationError(COMMENT_UNCHANGED)
        if held is not None and not reason:
            raise ValidationError({"reason": COMMENT_REASON_NEEDED})
        if held is None and reason:
            raise ValidationError({"reason": COMMENT_REASON_UNUSED})
        return _write_comment(
            order,
            held,
            text,
            actor=current,
            authorization=authorization,
            at=timezone.now(),
            reason=reason,
        )


def _values(w, judged, units, choices, subject):
    """The value fields of the line's new state, as results.models.ValueFields names them."""
    values = {
        "value_text": "",
        "narrative": w.narrative,
        "susceptibility": None,
        "qualifier": Qualifier.NONE,
        "value_decimal": None,
        "titre_reciprocal": None,
        "titre_species": "",
        "titre_interpretation": "",
        "titre_is_demo": False,
        "choice_id": None,
        "not_done_reason": w.not_done,
        "unit_id": None,
        "unit_symbol": "",
        "collected_on": None,
        "age_days": None,
        "judgement": Judgement.NOT_JUDGED,
        "interval_id": None,
        "interval_revision": None,
        "interval_low": None,
        "interval_high": None,
        "critical_low": None,
        "critical_high": None,
        "critical_flag": "",
        "interval_unit_symbol": "",
        "interval_is_demo": False,
        "flag": "",
    }
    if w.reading is not None and w.line.kind == ResultKind.TITRE:
        code = subject.species.code
        values.update(
            value_text=w.reading.text,
            qualifier=w.reading.qualifier,
            titre_reciprocal=w.reading.number,
            titre_species=code,
            titre_interpretation=interpret_titre(w.reading, w.line.titre, code),
            titre_is_demo=w.line.titre["is_demo"],
        )
    elif w.reading is not None:
        found = judged[w.line.component_id]
        unit = units.get(w.line.unit_id) if w.line.unit_id else None
        values.update(
            value_text=w.reading.text,
            qualifier=w.reading.qualifier,
            value_decimal=w.reading.number,
            unit_id=unit.pk if unit else None,
            unit_symbol=unit.symbol if unit else "",
            collected_on=found.collected_on,
            age_days=found.age_days,
            judgement=found.judgement,
            flag=found.flag,
        )
        interval = found.interval
        if interval is not None:
            interval_unit = units.get(interval.unit_id) if interval.unit_id else None
            values.update(
                interval_id=interval.pk,
                interval_revision=interval.revision,
                interval_low=interval.low,
                interval_high=interval.high,
                critical_low=interval.critical_low,
                critical_high=interval.critical_high,
                critical_flag=found.critical_flag,
                interval_unit_symbol=interval_unit.symbol if interval_unit else "",
                interval_is_demo=interval.is_demo,
            )
    elif w.choice_id is not None:
        values.update(value_text=choices[w.choice_id].label, choice_id=w.choice_id)
    elif not w.not_done:
        values.update(value_text=w.text, susceptibility=w.susceptibility)
    return values


def rejudge_locked(*, actor, lines, reason):
    """Copy the named values to new revisions when an amendment changes their inputs.

    The amendment holds the acting account, accession, specimens, orders and results.
    Hold all catalog rows in the same order as a save, across the entire selection.
    Use the exact stored text and the test revision on the order. The author of these
    revisions cannot review the order, even where the interval and flag stay the same.
    """
    require_entrant(actor)
    grouped = {}
    for order, result, _ in lines:
        grouped.setdefault(order, {})[result.component_id] = result
    pending = []
    errors = {}
    for order, saved in grouped.items():
        components = revision_components(order.test_revision)
        manual = []
        for line in components:
            if line.component_id not in saved or line.calculation:
                continue
            result = saved[line.component_id]
            if line.kind == ResultKind.NARRATIVE and result.narrative is not None:
                # The saved text contains only diagnoses. Keep all approved sections
                # and the print choice when copying a value for a new collection day.
                manual.append(
                    _Wanted(line, None, result.value_text, None, "", narrative=result.narrative)
                )
                continue
            if susceptibility.is_susceptibility(line.kind) and result.susceptibility is not None:
                # Worked again from the values as typed for the corrected subject.
                measured = {
                    row["drug"]["id"]: susceptibility.read_value(row["value"], line.kind)
                    for row in result.susceptibility["rows"]
                }
                manual.append(_Wanted(line, None, "", None, "", measured=measured))
                continue
            given = Line(result.choice_id or result.value_text, result.not_done_reason)
            manual.append(_read_line(line, given, errors))
        if errors:
            raise ValidationError(errors)
        wanted = _with_calculations(components, manual, saved)
        if {w.line.component_id for w in wanted} != saved.keys():
            raise ValidationError("Select every affected input before correcting these details.")
        pending.append((order, components, wanted, saved))

    share_lock(Component, [result.component_id for _, result, _ in lines])
    units, choices = set(), set()
    judgements = {}
    for order, _, wanted, _ in pending:
        judged = judgements[order] = _judgements(order, wanted)
        units.update(w.line.unit_id for w in wanted if w.line.unit_id and w.reading is not None)
        units.update(
            j.interval.unit_id for j in judged.values() if j.interval and j.interval.unit_id
        )
        choices.update(w.choice_id for w in wanted if w.choice_id)
        choices.update(pk for w in wanted if w.measured for pk in w.measured)
    share_lock(Unit, units)
    share_lock(ChoiceValue, choices)
    units = Unit.objects.in_bulk(units)
    choices = ChoiceValue.objects.in_bulk(choices)
    worked = []
    for order, components, wanted, saved in pending:
        errors = {}
        wanted = _interpreted(order, wanted, choices, {}, errors)
        if errors:
            raise ValidationError(errors)
        worked.append((order, components, wanted, saved))
    pending = worked
    now = timezone.now()
    for order, components, wanted, saved in pending:
        _write_lines(
            order,
            components,
            wanted,
            saved,
            judgements[order],
            units,
            choices,
            actor=actor,
            at=now,
            reason=reason,
            demo=None,
            authorization={},
        )


def _write(order, w, result, values, *, actor, authorization, at, reason, private_reason):
    if result is None:
        result = Result(
            order=order,
            component_id=w.line.component_id,
            kind=w.line.kind,
            entered_at=at,
            entered_by=actor,
            changed_at=at,
            changed_by=actor,
            **values,
        )
        result.save()
        action, reason = "result.entered", ""
    else:
        for name, value in values.items():
            setattr(result, name, value)
        result.revision += 1
        result.changed_at, result.changed_by = at, actor
        result.save()
        action = "result.changed"
    ResultRevision.objects.create(
        result=result,
        number=result.revision,
        kind=result.kind,
        reason=reason,
        changed_at=at,
        changed_by=actor,
        **values,
    )
    record_event(
        actor=actor,
        action=action,
        obj=result,
        after={**_audited(order, w.line, result), **authorization},
        reason="" if private_reason else reason,
    )
    return result


def _write_comment(order, held, text, *, actor, authorization, at, reason):
    before = {"text": held.text, "revision": held.revision} if held else {}
    if held is None:
        held = OrderComment.objects.create(order=order, text=text, written_at=at, written_by=actor)
        action = "ordercomment.written"
    else:
        held.text, held.written_at, held.written_by = text, at, actor
        held.revision += 1
        held.save()
        action = "ordercomment.changed"
    record_event(
        actor=actor,
        action=action,
        obj=held,
        before=before,
        after={
            "text": held.text,
            "revision": held.revision,
            "order": order.pk,
            "accession": order.accession.number,
            "test_code": order.test_code,
            "written_at": at.isoformat(),
            **authorization,
        },
        reason=reason if before else "",
    )
    return held


@transaction.atomic
def complete_order(*, actor, order_id, expected_revision):
    """Mark an order complete: every line of its test revision has a value or the reason it was
    not done. Its results can still be changed, with a reason, until it is reviewed. An order
    returned by its reviewer (results.reviews) is marked complete again the same way. Each
    completion is recorded (OrderCompletion: who and when), with its number in the audit event."""
    _held(actor)
    order_id = _key(order_id, "order", OrderedTest)
    expected_revision = _whole(expected_revision, "expected_revision")
    with holding(actor) as current:
        current = _held(current)
        _require_read_committed()
        order = _locked_order(order_id, expected_revision)
        authorization = require_evidence(current, order, "entry")
        if order.status == OrderStatus.COMPLETE:
            raise ValidationError(ALREADY_COMPLETE)
        if order.result_source.recheck:
            raise ValidationError(order.result_source.recheck_message)
        correction = corrections.correction_of(order)
        if correction and not correction.changed:
            raise ValidationError(corrections.UNCHANGED)
        entered = set(
            Result.objects.select_for_update()
            .filter(order=order)
            .order_by("pk")
            .values_list("component_id", flat=True)
        )
        missing = [
            line
            for line in revision_components(order.test_revision)
            if line.component_id not in entered
        ]
        if missing:
            manual = [line.code for line in missing if not line.calculation]
            if not manual:
                raise ValidationError(MISSING_CALCULATION)
            raise ValidationError(INCOMPLETE.format(codes=", ".join(manual)))
        now = timezone.now()
        last = order.completions.order_by("-number").values_list("number", flat=True).first()
        _move_status(
            order,
            OrderStatus.COMPLETE,
            actor=current,
            action="orderedtest.completed",
            cause=f"{order.test_code} on {order.specimen.code} complete",
            more={"completion": 1 + (last or 0), "completed_at": now.isoformat(), **authorization},
        )
        # Since when it waits for review (results.review_models.OrderCompletion).
        OrderCompletion.objects.create(
            order=order, number=1 + (last or 0), completed_at=now, completed_by=current
        )
        return order
