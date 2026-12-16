"""Each read includes the account and roles. Writes run outside the page snapshot."""

from contextlib import contextmanager
from functools import wraps

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import OperationalError, transaction
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_GET, require_http_methods

from catalog.contention import answer_contention
from catalog.models import Component
from core import access
from core.concurrency import one_reading, reading_account
from core.lists import CountChip, list_response
from core.models import AccessKind
from results.display import value_label

from . import selectors, services
from .forms import NotificationForm, PolicyForm, RetireForm
from .models import Action
from .permissions import require_manager

MATCHES = "Notification records"
POLICIES = "Reportable conditions"
NEW = "New condition"
TITLES = {
    Action.RECORD: "Record notification",
    Action.CORRECT: "Correct notification",
    Action.WITHDRAW: "Withdraw notification record",
}


@contextmanager
def _reading(request):
    with one_reading():
        actor = reading_account(request)
        require_manager(actor)
        yield actor


def _read_page(view):
    @transaction.non_atomic_requests
    @login_required
    @require_GET
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        with _reading(request):
            return view(request, *args, **kwargs)

    return wrapped


@_read_page
def match_list(request):
    return list_response(
        request,
        **selectors.MATCHES.list_kwargs(request.user),
        columns={
            "condition": "rule__condition__name",
            "accession": "review__order__accession__number",
            "test": "frozen_test",
            "review": "review__reviewed_at",
            "due": "due_at",
            "authority": "rule__condition__authority",
        },
        default_sort="review",
        title=MATCHES,
        inline=("status",),
        placeholder="Condition, office, accession, specimen or test code",
        count_chips=(
            CountChip("status", "pending", "Pending", "warning"),
            CountChip("status", "overdue", "Overdue", "danger"),
        ),
        noun="matches",
        template="conditions/match_list.html",
    )


@_read_page
def condition_list(request):
    return list_response(
        request,
        **selectors.POLICIES.list_kwargs(request.user),
        columns={
            "name": "name",
            "authority": "authority",
            "category": "category",
            "version": "list_version",
            "target": "target_minutes",
            "test": "frozen_test",
        },
        default_sort="name",
        title=POLICIES,
        inline=("active",),
        placeholder="Condition, authority, category, version or test code",
        template="conditions/condition_list.html",
    )


@_read_page
def component_list(request):
    return list_response(
        request,
        **selectors.COMPONENTS.list_kwargs(request.user),
        columns={"test": "test__name", "line": "name", "kind": "kind"},
        default_sort="test",
        title=NEW,
        placeholder="Test or component name or code",
        template="conditions/component_list.html",
    )


def _policy(actor, pk):
    return get_object_or_404(selectors.policies(actor).prefetch_related("rules__choice"), pk=pk)


def _match(actor, pk):
    return get_object_or_404(
        selectors.matches(actor).select_related(
            "result_revision",
            "review__reviewed_by",
            "review__order__test_revision",
        ),
        pk=pk,
    )


@_read_page
def match_detail(request, pk):
    match = _match(request.user, pk)
    entries = list(match.entries.select_related("recorded_by").order_by("recorded_at", "pk"))
    access.note(request, AccessKind.RECORD, target=match)
    if entries:
        access.note(request, AccessKind.HISTORY, target=match)
    return render(
        request,
        "conditions/match_detail.html",
        {
            "page_title": f"{match.code} · {match.review.order.specimen.display_code} · {match.pk}",
            "match": match,
            "condition": match.condition,
            "value": value_label(match.result_revision),
            "history": entries,
            "latest": entries[-1] if entries and match.has_notification else None,
        },
    )


@_read_page
def condition_detail(request, pk):
    policy = _policy(request.user, pk)
    history = list(
        selectors.policies(request.user)
        .filter(code=policy.code)
        .select_related("published_by")
        .order_by("revision")
    )
    return render(
        request,
        "conditions/condition_detail.html",
        {
            "page_title": str(policy),
            "policy": policy,
            "history": history,
            "current": history[-1],
            "available": services.catalog_line(request.user, policy.component_id).active,
        },
    )


def _save(form, service, **kwargs):
    if not form.is_valid():
        return None
    try:
        return service(**kwargs, **form.cleaned_data)
    except ValidationError as exc:
        if hasattr(exc, "error_dict"):
            for key, errors in exc.error_dict.items():
                if key == "values" and "choices" in form.fields:
                    key = "choices"
                form.add_error(key if key in form.fields else None, errors)
        else:
            form.add_error(None, exc)
    except OperationalError as exc:
        answer_contention(form, exc)
    return None


def _form_page(request, form, title, submit, note, *, policy=None, match=None, destructive=False):
    if match:
        crumbs = [
            (MATCHES, reverse("conditions:match-list")),
            (match.code, reverse("conditions:match-detail", args=[match.pk])),
        ]
    else:
        crumbs = [(POLICIES, reverse("conditions:condition-list"))]
        crumbs.append(
            (policy.code, reverse("conditions:condition-detail", args=[policy.pk]))
            if policy
            else (NEW, reverse("conditions:component-list"))
        )
    return render(
        request,
        "conditions/form.html",
        {
            "form": form,
            "page_title": title,
            "submit_label": submit,
            "note": note,
            "crumbs": [*crumbs, (title, None)],
            "cancel_url": crumbs[-1][1],
            "destructive": destructive,
            "times": bool(match),
        },
    )


def _catalog_line(actor, component_id):
    try:
        return services.catalog_line(actor, component_id)
    except (Component.DoesNotExist, ValidationError) as exc:
        raise Http404 from exc


@transaction.non_atomic_requests
@login_required
@require_http_methods(["GET", "POST"])
def publish(request, pk=None, component_id=None):
    with _reading(request) as actor:
        policy = _policy(actor, pk) if pk else None
        line = _catalog_line(actor, policy.component_id if policy else component_id)
        if request.method == "GET" and (not line.active or (policy and not policy.latest)):
            raise Http404
        form = PolicyForm(
            request.POST if request.method == "POST" else None, line=line, policy=policy
        )
    if request.method == "POST":
        saved = _save(
            form,
            services.publish,
            actor=actor,
            component_id=line.component.pk,
            **({"code": policy.code} if policy else {}),
        )
        if saved:
            messages.success(request, "Condition published for future reviews.")
            return redirect("conditions:condition-detail", pk=saved.pk)
    with _reading(request) as actor:
        component = line.component
        unit = f" · {component.unit.symbol}" if component.unit_id else ""
        description = f"{component.test.code} · {component.code} · {component.name}{unit}"
        if policy:
            description = f"{policy.code} revision {policy.revision} · {description}"
        return _form_page(
            request,
            form,
            "Revise condition" if policy else "Define condition",
            "Publish condition",
            f"{description}. Applies to future accepted reviews only.",
            policy=policy,
        )


@transaction.non_atomic_requests
@login_required
@require_http_methods(["GET", "POST"])
def retire(request, pk):
    with _reading(request) as actor:
        policy = _policy(actor, pk)
        if request.method == "GET" and not (policy.latest and policy.is_active):
            raise Http404
        form = RetireForm(
            request.POST if request.method == "POST" else None,
            initial={"expected_revision": policy.revision},
        )
    if request.method == "POST":
        saved = _save(form, services.retire, actor=actor, code=policy.code)
        if saved:
            messages.success(request, "Condition retired. Existing matches are unchanged.")
            return redirect("conditions:condition-detail", pk=saved.pk)
    with _reading(request):
        return _form_page(
            request,
            form,
            "Retire condition",
            "Retire condition",
            f"{policy} will stop matching future reviews. Earlier matches stay on record.",
            policy=policy,
            destructive=True,
        )


@transaction.non_atomic_requests
@login_required
@require_http_methods(["GET", "POST"])
def notification(request, pk, action):
    with _reading(request) as actor:
        match = _match(actor, pk)
        latest = match.entries.filter(successor__isnull=True).first()
        if request.method == "GET" and (
            not match.is_current or match.has_notification == (action == Action.RECORD)
        ):
            raise Http404
        form = NotificationForm(
            request.POST if request.method == "POST" else None,
            match=match,
            latest=latest,
            action=action,
        )
    if request.method == "POST":
        saved = _save(form, services.document, actor=actor, match_id=pk, action=action)
        if saved:
            messages.success(request, f"Notification {saved.get_action_display().lower()}.")
            return redirect("conditions:match-detail", pk=pk)
    with _reading(request):
        if action == Action.CORRECT and latest is not None:
            access.note(request, AccessKind.RECORD, target=latest)
        note = (
            "Withdrawal returns this match to Pending. The earlier entry stays in history."
            if action == Action.WITHDRAW
            else "Record only a notification already made. Saving sends nothing."
        )
        return _form_page(
            request,
            form,
            TITLES[action],
            TITLES[action],
            f"{match.condition} · {match.review.order.specimen.display_code}. {note}",
            match=match,
            destructive=action == Action.WITHDRAW,
        )
