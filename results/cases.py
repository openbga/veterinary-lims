"""Case changes use the same account, accession, specimen and order locks as result entry.

All writers of section orders take the same accession lock. Leave password checks outside
this transaction, so a refused sign-out still counts toward the account's attempt limit.
Recording the summary needs the person's entry authorization for the case's order and
signing it their review authorization, read under the order's lock and kept in the audit
event. The first findings are saved through result entry, which checks the same.
"""

import datetime

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils.crypto import constant_time_compare

from accessions.days import laboratory_date, laboratory_today
from accessions.order_models import OrderedTest
from accounts.acting import holding
from accounts.models import User
from authorizations.permissions import require_evidence
from catalog.revisions import revision_components
from core import signoffs
from core.audit import record_event
from core.models import SignOffMeaning

from . import services, signout
from .case_models import DISPOSITION_MAX, CaseApproval, CaseDisposition, CaseSummary, NecropsyCase
from .case_selectors import LOCKED, STALE, UNAVAILABLE, can_open, case_reading, opening_claim
from .narrative import normalize
from .permissions import require_entrant, require_reviewer


def _check(actor, signing=False):
    if not isinstance(actor, User):
        raise PermissionDenied
    if signing:
        signout.require_pathologist(actor)
        require_reviewer(actor)
    else:
        require_entrant(actor)


def _compare(shown, expected):
    if not isinstance(shown, str) or not constant_time_compare(shown, expected):
        raise ValidationError(STALE)


def _audit(current, record, action, case, **extra):
    record_event(
        actor=current,
        action=action,
        obj=record,
        after={"case": case.pk, "order": case.order_id, **extra},
    )


@transaction.atomic
def open_case(*, actor, order_id, shown, gross, demo=False):
    """Record the supplied findings and open the case in a single transaction."""
    _check(actor)
    order_id = services._key(order_id, "order", OrderedTest)
    with holding(actor) as current:
        _check(current)
        services._require_read_committed()
        order = services._locked_order(order_id)
        if not can_open(order):
            raise ValidationError(UNAVAILABLE)
        _compare(shown, opening_claim(current, order))
        if not (text := normalize(gross)):
            raise ValidationError({"gross": "Enter the supplied gross findings."})
        component = revision_components(order.test_revision)[0]
        saved = services.save_results(
            actor=current,
            order_id=order_id,
            expected_revision=order.revision,
            lines={component.component_id: services.Line(text)},
            shown=services.ShownClaim({}, {}),
            demo=demo,
        )
        first = saved.results[0].revisions.get(number=1)
        case = NecropsyCase.objects.create(order=saved.order, first_finding=first)
        _audit(current, case, "necropsycase.opened", case, finding=first.pk)
        return case


def _locked(order_id, *, cancelled=False):
    services._require_read_committed()
    order = services._locked_order(services._key(order_id, "order", OrderedTest), errors={})
    # A reviewed order is closed to result entry, but its summary and disposition are separate.
    # The body is still disposed of after a cancellation, so its disposition stays open then.
    open_to = {None, services.REVIEWED}
    if cancelled:
        open_to |= {services.CANCELLED_ORDER, services.CANCELLED_ACCESSION}
    if services.closure(order) not in open_to:
        raise ValidationError(UNAVAILABLE)
    page = case_reading(order)
    if not page:
        raise ValidationError(UNAVAILABLE)
    return page


def _revision(previous, reason):
    reason = normalize(reason)
    if previous and not reason:
        raise ValidationError({"reason": "Give a reason for the change."})
    if not previous and reason:
        raise ValidationError({"reason": "A reason is only needed for a correction."})
    return {"number": previous.number + 1 if previous else 1, "reason": reason}


@transaction.atomic
def save_disposition(*, actor, order_id, shown, disposition, date, reason=""):
    _check(actor)
    with holding(actor) as current:
        _check(current)
        page = _locked(order_id, cancelled=True)
        _compare(shown, page.claim(current, "disposition"))
        previous = page.disposition
        disposition = disposition.strip() if isinstance(disposition, str) else ""
        if not disposition or len(disposition) > DISPOSITION_MAX or "\n" in disposition:
            raise ValidationError(
                {
                    "disposition": "Choose the disposition, or choose Other and describe it on one "
                    f"line of up to {DISPOSITION_MAX} characters."
                }
            )
        if type(date) is not datetime.date or not (
            laboratory_date(page.order.accession.received_at) <= date <= laboratory_today()
        ):
            raise ValidationError({"date": "Use a date from the day of receipt through today."})
        if previous and (previous.date, previous.disposition) == (date, disposition):
            raise ValidationError("The disposition and date are unchanged.")
        entry = CaseDisposition.objects.create(
            case=page.case,
            recorded_by=current,
            date=date,
            disposition=disposition,
            **_revision(previous, reason),
        )
        _audit(current, entry, "casedisposition.recorded", page.case, number=entry.number)
        return entry


@transaction.atomic
def save_summary(*, actor, order_id, shown, text, reason=""):
    _check(actor)
    with holding(actor) as current:
        _check(current)
        page = _locked(order_id)
        authorization = require_evidence(current, page.order, "entry")
        _compare(shown, page.claim(current, "summary"))
        if page.locked:
            raise ValidationError(LOCKED)
        if not (text := normalize(text)):
            raise ValidationError({"text": "Enter the supplied summary."})
        if page.summary and page.summary.text == text:
            raise ValidationError("The summary is unchanged.")
        entry = CaseSummary.objects.create(
            case=page.case, recorded_by=current, text=text, **_revision(page.summary, reason)
        )
        _audit(
            current, entry, "casesummary.recorded", page.case, number=entry.number, **authorization
        )
        return entry


def sign_summary(*, actor, order_id, signing_request):
    """Sign the shown summary against exactly the current accepted reviews."""
    _check(actor, signing=True)
    order_id = services._key(order_id, "order", OrderedTest)
    checked = signout.confirm(actor, order_id, signing_request)
    with transaction.atomic(), holding(actor) as current:
        _check(current, signing=True)
        signout.hold_signer(current)
        page = _locked(order_id)
        authorization = require_evidence(current, page.order, "review")
        if message := page.refusal(current):
            raise ValidationError(message)
        signout.verify(current=current, order=page.order, checked=checked)
        _compare(checked.shown, page.claim(current, "sign"))
        signature = signoffs.sign(
            signer=current,
            meaning=SignOffMeaning.APPROVED,
            record_type=page.summary._meta.label_lower,
            record_id=page.summary.pk,
            facts=page.facts(),
            request_ref=getattr(signing_request, "request_id", ""),
        )
        approval = CaseApproval.objects.create(summary=page.summary, sign_off=signature)
        _audit(
            current,
            approval,
            "casesummary.signed",
            page.case,
            summary=page.summary.pk,
            sign_off=signature.pk,
            **authorization,
        )
        return approval
