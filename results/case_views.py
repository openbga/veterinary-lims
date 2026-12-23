"""Staff-only case records and forms. Each answer uses one reading, including after refusal."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import OperationalError, transaction
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters

from accessions.order_models import OrderStatus
from accessions.specimens import is_conflict
from accounts.roles import require_staff
from authorizations.permissions import NOT_AUTHORIZED, evidence
from core import access
from core.concurrency import one_reading, reading_account
from core.lab_profile_views import menu_reading
from core.models import AccessKind

from . import cases, signout
from .case_forms import CaseForm
from .case_models import CaseApproval, CaseDisposition, CaseSummary
from .case_selectors import LOCKED, UNAVAILABLE, can_open, case_reading
from .clinical_history import clinical_history
from .pathology_views import assignment_context
from .permissions import can_enter, can_review, require_entrant, require_reviewer
from .selectors import order_results, value_authors
from .services import CONFLICT
from .views import _crumbs, _errors, _order, _subject_facts

TITLE = "Necropsy case"
ACTIONS = {
    "open": ("Record necropsy case", cases.open_case, "Case opened and gross findings recorded."),
    "disposition": ("Record disposition", cases.save_disposition, "Disposition recorded."),
    "summary": ("Record summary", cases.save_summary, "Summary recorded for sign-out."),
    "sign": ("Sign case summary", cases.sign_summary, "Case summary signed."),
}
# The personal authorization each form's save checks under the order's lock (results.cases; the
# first findings are saved through result entry). The body's disposition is not a result.
GRANTS = {"open": "entry", "summary": "entry", "sign": "review"}
TOC = (
    ("findings-heading", "Gross findings"),
    ("case-assignment-heading", "Case assignment"),
    ("summary-heading", "Case summary"),
    ("disposition-heading", "Body disposition"),
    ("sections-heading", "Section results"),
    ("case-history", "History"),
)


def _submission(order, lines):
    """The first panel's facts: the subject as the accession copied it (the Results page's subject
    facts), whom the accession came from, its owner or producer when it names one, and the
    clinical history the submitter gave. All of it is the case's own accession, read in the
    caller's reading."""
    facts = _subject_facts(order, lines)
    return {
        "subject": facts["subject"],
        "pool_revision": facts["pool_revision"],
        "collected_on": facts["collected_on"],
        "age_text": facts["age_text"],
        "owner": order.accession.owner_shown,
        "clinical_history": clinical_history(order.accession_id),
    }


def _history(case):
    entries = []
    for entry in (
        CaseDisposition.objects.filter(case=case)
        .select_related("recorded_by")
        .order_by("recorded_at", "pk")
    ):
        entries.append(
            {
                "title": "Disposition recorded" if entry.number == 1 else "Disposition corrected",
                "action": "casedisposition.recorded",
                "correction": entry.number > 1,
                "at": entry.recorded_at,
                "actor": entry.recorded_by,
                "reason": entry.reason,
                "detail": f"{entry.disposition} · {entry.date}",
            }
        )
    for entry in (
        CaseSummary.objects.filter(case=case)
        .select_related("recorded_by")
        .order_by("recorded_at", "pk")
    ):
        entries.append(
            {
                "title": f"Summary {entry.number} recorded",
                "action": "casesummary.recorded",
                "at": entry.recorded_at,
                "actor": entry.recorded_by,
                "reason": entry.reason,
                "detail": entry.text,
            }
        )
    for approval in (
        CaseApproval.objects.filter(summary__case=case)
        .select_related("summary", "sign_off")
        .order_by("sign_off__signed_at", "pk")
    ):
        signature = approval.sign_off
        entries.append(
            {
                "title": f"Summary {approval.summary.number} signed",
                "action": "casesummary.signed",
                "at": signature.signed_at,
                "detail": f"{signature.signer_name} ({signature.signer_roles})",
            }
        )
    # A stable sort: entries at the same moment keep the order each query gave them (by pk).
    return sorted(entries, key=lambda entry: entry["at"])


def _read(pk, opening=False):
    order = _order(pk)
    if order is None:
        raise Http404
    if opening:
        return order, None
    page = case_reading(order)
    if not page:
        raise Http404
    return order, page


@transaction.non_atomic_requests
@login_required
@never_cache
def case_detail(request, pk):
    with one_reading():
        reader = reading_account(request)
        require_staff(reader)
        order, page = _read(pk)
        active = not order.accession.is_cancelled and not order.is_cancelled
        reviewer = active and can_review(reader)
        # Review and sign-out both need the reader's review authorization for this order.
        granted = reviewer and evidence(reader, order, "review") is not None
        access.note(request, AccessKind.HISTORY, target=page.case)
        assignment = assignment_context(reader, order, case=True)
        history = sorted(
            [*_history(page.case), *assignment["assignment_history"]], key=lambda entry: entry["at"]
        )
        lines = order_results(order)
        submission = _submission(order, lines)
        toc = TOC
        if page.specimens:
            toc = (*TOC[:-1], ("case-specimens", "Derived specimens"), TOC[-1])
        # The first panel's title names the subject's kind: Animal, Group or Pool and submission.
        title = f"{submission['subject'].get_kind_display()} and submission"
        return render(
            request,
            "results/case_detail.html",
            {
                "page_title": f"{TITLE} · {order.specimen.display_code}",
                "crumbs": _crumbs(order, TITLE),
                "order": order,
                "page": page,
                "gross": lines[0].result,
                "history": history,
                **assignment,
                **submission,
                "submission_title": title,
                "toc": (("submission-heading", title), *toc),
                "enters": active and can_enter(reader),
                # The body's disposition is still recorded after a cancellation.
                "disposes": can_enter(reader),
                "reviews": granted
                and order.status == OrderStatus.COMPLETE
                and reader.pk not in value_authors(order),
                "signer": reviewer and signout.is_pathologist(reader),
                "releaser": reviewer and order.status == OrderStatus.REVIEWED,
                "blocked": NOT_AUTHORIZED if reviewer and not granted else page.refusal(reader),
                "active": active,
                **menu_reading(request, reader),
            },
        )


def _form(request, pk, action):
    reader = reading_account(request)
    if action == "sign":
        signout.require_pathologist(reader)
        require_reviewer(reader)
    else:
        require_entrant(reader)
    order, page = _read(pk, opening=action == "open")
    blocked = ""
    if action != "disposition" and (order.is_cancelled or order.accession.is_cancelled):
        blocked = "This order or its accession is cancelled."
    elif action == "open" and not can_open(order):
        blocked = UNAVAILABLE
    elif action in GRANTS and evidence(reader, order, GRANTS[action]) is None:
        blocked = NOT_AUTHORIZED  # as the service will refuse: say so instead of the form
    elif action == "summary" and page.locked:
        blocked = LOCKED
    elif action == "sign":
        blocked = page.refusal(reader)
    form = CaseForm(
        request.POST if request.method == "POST" else None,
        action=action,
        reader=reader,
        order=order,
        page=page,
    )
    return reader, order, page, form, blocked


@transaction.non_atomic_requests
@login_required
@never_cache
@sensitive_post_parameters(signout.FIELD, signout.CODE_FIELD)
def case_form(request, pk, action):
    title, save, done = ACTIONS[action]
    refused = None
    if request.method == "POST":
        with one_reading():
            reader, order, page, form, blocked = _form(request, pk, action)
            valid = form.is_valid() and not blocked
        if valid:
            values = {"signing_request": request} if action == "sign" else form.cleaned_data
            try:
                save(actor=reader, order_id=order.pk, **values)
            except ValidationError as exc:
                refused = exc
            except OperationalError as exc:
                if not is_conflict(exc):
                    raise
                refused = ValidationError(CONFLICT)
            else:
                messages.success(request, done)
                return redirect("results:case", pk=pk)
    with one_reading():
        reader, order, page, form, blocked = _form(request, pk, action)
        back = reverse("results:case" if page else "results:order", args=[pk])
        if blocked and not form.is_bound:
            messages.error(request, blocked)
            return redirect(back)
        if form.is_bound:
            form.is_valid()
            if blocked:
                form.add_error(None, blocked)
            elif refused:
                _errors(form, refused)
        if page:
            access.note(request, AccessKind.RECORD, target=page.case)
        crumbs = _crumbs(order, title)
        if page:
            crumbs.insert(-1, (TITLE, back))
        return render(
            request,
            "results/case_form.html",
            {
                "page_title": title,
                "submit_label": title,
                "form": form,
                "action": action,
                "order": order,
                "page": page,
                "blocked": blocked,
                "crumbs": crumbs,
                "cancel_url": back,
                **menu_reading(request, reader),
            },
        )
