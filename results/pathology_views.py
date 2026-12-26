"""Staff-only pathology queues, case assignments and the preliminary report deadline."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import OperationalError, transaction
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.translation import gettext
from django.views.decorators.cache import never_cache

from accessions.days import laboratory_today
from accessions.order_selectors import order_for_entry
from accessions.specimens import is_conflict
from accessions.wording import worded_cases
from accounts import kept
from accounts.roles import has_role, require_role
from core import access
from core.concurrency import one_reading, reading_account
from core.lab_profile_views import menu_reading
from core.lists import list_response
from core.models import AccessKind

from .case_selectors import BODY_CODE
from .pathology_assignments import (
    CLOSED,
    assign_case,
    assignment_claim,
    can_claim,
    original_assignment_claim,
    set_preliminary_deadline,
)
from .pathology_forms import AssignmentForm, PreliminaryDeadlineForm, pathology_case_query
from .pathology_models import CaseAssignment
from .pathology_selectors import (
    case_orders,
    eligible_pathologists,
    is_case_order,
    latest_assignment,
    open_cases,
    preliminary_deadline,
)
from .services import CONFLICT

TITLE = "Pathology cases"
SETTINGS = "Preliminary report deadline"
COLUMNS = {
    "queue": "queue",
    "accession": "accession__number",
    "test": "frozen_test",
    "received": "accession__received_at",
    "due": "due_day",
}


def assignment_context(user, order, components=(), case=False):
    pathology = case or is_case_order(order, components)
    # After cancellation, a correction can change the specimen type. Keep any saved
    # assignments with the original order even when its specimen is no longer a BODY.
    if not pathology and not order.is_cancelled and order.specimen.specimen_type.code != BODY_CODE:
        return {}
    revisions = list(
        CaseAssignment.objects.filter(order=order)
        .select_related("pathologist", "recorded_by")
        .order_by("-number")
    )
    if not pathology and not revisions:
        return {}
    current = revisions[0] if revisions else None
    open_ = open_cases(case_orders()).filter(pk=order.pk).exists()
    return {
        "assignment": current,
        "assignment_eligible": not current
        or not current.pathologist_id
        or eligible_pathologists().filter(pk=current.pathologist_id).exists(),
        "assignment_history": [
            {
                "title": "Case assigned" if entry.number == 1 else "Assignment changed",
                "action": "results.case_assignment_changed",
                "at": entry.recorded_at,
                "actor": entry.recorded_by,
                "reason": entry.reason,
                "detail": (
                    entry.pathologist.get_full_name() or entry.pathologist.username
                    if entry.pathologist_id
                    else "Unassigned"
                ),
                "changes": None,
            }
            for entry in revisions
        ],
        "can_assign": open_ and has_role(user, "supervisor"),
        "can_take_case": open_
        and (not current or current.pathologist_id is None)
        and can_claim(user),
        "shows_assignment": True,
        "assignment_open": open_,
    }


@transaction.non_atomic_requests
@login_required
@never_cache
def worklist(request):
    with one_reading():
        reader = reading_account(request)
        today = laboratory_today()
        query = pathology_case_query(today)
        query.require_reader(reader)
        return list_response(
            request,
            **query.list_kwargs(reader),
            columns=COLUMNS,
            default_sort="queue",
            template="results/pathology_cases.html",
            page_rows=worded_cases,
            title=gettext("Pathology cases"),
            placeholder=gettext("Accession, specimen, test, submitter or animal"),
            inline=("queue", "priority", "deadline"),
            more=("other_orders",),
            extra={
                "today": today,
                "can_manage": has_role(reader, "supervisor"),
                **menu_reading(request, reader),
            },
        )


def _add_errors(form, error):
    if hasattr(error, "error_dict"):
        for field, messages_ in error.error_dict.items():
            form.add_error(field if field in form.fields else None, messages_)
    else:
        form.add_error(None, error)


def _try_save(write, **values):
    try:
        write(**values)
    except ValidationError as error:
        return error
    except OperationalError as error:
        if not is_conflict(error):
            raise
        return ValidationError(CONFLICT)
    return None


def _current_order(reader, pk, claim, posted_claim):
    if claim:
        if not can_claim(reader):
            raise PermissionDenied("Your role does not permit taking this case.")
    else:
        require_role(reader, "supervisor")
    entry = order_for_entry(pk)
    if entry is None:
        raise Http404
    order = entry.order
    previous = latest_assignment(pk)
    pathology = is_case_order(order, entry.components)
    if (
        not pathology
        and previous is None
        and not original_assignment_claim(posted_claim, reader, order)
    ):
        raise Http404
    blocked = ""
    if not pathology or not open_cases(case_orders()).filter(pk=pk).exists():
        blocked = CLOSED
    elif claim and previous and previous.pathologist_id:
        blocked = "Someone has already taken this case."
    return order, previous, blocked


def _assignment_reading(request, pk, claim):
    reader = reading_account(request)
    posted = request.POST if request.method == "POST" else None
    posted_claim = posted.get("shown") if posted is not None else None
    order, previous, blocked = _current_order(reader, pk, claim, posted_claim)
    current = previous.pathologist if previous else None
    live_shown = assignment_claim(reader, order, previous)
    shown = original_assignment_claim(posted_claim, reader, order) or live_shown
    form = AssignmentForm(
        posted,
        previous=previous,
        claim=claim,
        current_shown=live_shown,
        initial={
            "shown": shown,
            "pathologist": current,
        },
    )
    case = hasattr(order, "necropsy_case")
    back = reverse("results:case" if case else "results:order", args=[pk])
    title = "Take case" if claim else "Assign pathologist"
    return reader, {
        "form": form,
        "order": order,
        "current_pathologist": current,
        "current_eligible": current and can_claim(current),
        "claim": claim,
        "blocked": blocked,
        "page_title": title,
        "cancel_url": back,
        "crumbs": [
            (TITLE, reverse("results:pathology-cases")),
            (order.test_name, back),
            (title, None),
        ],
    }


def _render_assignment(request, reader, context, refused=None):
    form = context["form"]
    if context["blocked"] and form.is_bound:
        form.add_error(None, context["blocked"])
    elif refused:
        _add_errors(form, refused)
    action = "take" if context["claim"] else "assign"
    key = f"results-case-{action}-{context['order'].pk}"
    draft = kept.prepare(request, form, key)
    if draft and draft.get("restored"):
        draft["changed"] = form.recovered_state
        # A later expiry keeps the claim actually drawn with the recovered fields.
        draft["token"] = kept.token(request, key, form)
    access.note(request, AccessKind.RECORD, target=context["order"])
    return render(
        request,
        "results/pathology_assignment_form.html",
        {
            **context,
            "draft": draft,
            **menu_reading(request, reader),
        },
    )


@transaction.non_atomic_requests
@login_required
@never_cache
def assignment_form(request, pk, claim=False):
    with one_reading():
        reader, context = _assignment_reading(request, pk, claim)
        form = context["form"]
        if context["blocked"] or not form.is_valid():
            return _render_assignment(request, reader, context)
    chosen = form.cleaned_data.get("pathologist")
    refused = _try_save(
        assign_case,
        actor=reader,
        order_id=pk,
        shown=form.cleaned_data["shown"],
        pathologist_id=chosen.pk if chosen else None,
        reason=form.cleaned_data.get("reason", ""),
        claim=claim,
    )
    if refused is None:
        messages.success(request, "Case taken." if claim else "Case assignment saved.")
        return redirect(context["cancel_url"])
    with one_reading():
        reader, context = _assignment_reading(request, pk, claim)
        return _render_assignment(request, reader, context, refused)


def _deadline_reading(request):
    reader = reading_account(request)
    require_role(reader, "supervisor")
    previous = preliminary_deadline()
    form = PreliminaryDeadlineForm(
        request.POST if request.method == "POST" else None,
        previous=previous,
        initial={
            "hours": previous.hours if previous else None,
            "expected_number": previous.number + 1 if previous else 1,
        },
    )
    return reader, form


def _render_deadline(request, reader, form, back, refused=None):
    if refused:
        _add_errors(form, refused)
    return render(
        request,
        "results/preliminary_deadline_form.html",
        {
            "page_title": SETTINGS,
            "form": form,
            "cancel_url": back,
            "crumbs": [(TITLE, back), (SETTINGS, None)],
            **menu_reading(request, reader),
        },
    )


@transaction.non_atomic_requests
@login_required
@never_cache
def deadline_form(request):
    back = reverse("results:pathology-cases")
    with one_reading():
        reader, form = _deadline_reading(request)
        if not form.is_valid():
            return _render_deadline(request, reader, form, back)
    refused = _try_save(
        set_preliminary_deadline,
        actor=reader,
        expected_number=form.cleaned_data["expected_number"],
        hours=form.cleaned_data["hours"],
        reason=form.cleaned_data.get("reason", ""),
    )
    if refused is None:
        messages.success(request, "Preliminary report deadline saved.")
        return redirect(back)
    with one_reading():
        reader, form = _deadline_reading(request)
        return _render_deadline(request, reader, form, back, refused)
