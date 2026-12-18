"""Export outbox pages. Administrators only, including every file request."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_GET, require_http_methods

from attachments.downloads import file_response
from core import access
from core.concurrency import one_reading, reading_account
from core.lists import list_response, return_list_params
from core.models import AccessKind, AuditEvent
from core.seeding import demonstration

from . import services
from .forms import DispatchFilter, ResendForm, SearchFilter, TargetForm
from .models import Dispatch, State, Target
from .selectors import current_targets, dispatches

TITLE = "Export outbox"
EVENTS = {
    "export.target_created": "Target created",
    "export.target_revised": "Target revised",
    "export.queued": "Queued at release",
    "export.resent": "Resend requested",
    "export.busy": "Busy, deferred for one minute",
    "export.retrying": "Attempt failed, waiting to retry",
    "export.failed": "Automatic retries ended",
    "export.stopped": "Handoff stopped",
    "export.handed_off": "Handed off locally",
}


def _history(model, ids):
    events = AuditEvent.objects.filter(
        object_type=model._meta.label_lower,
        object_id__in=[str(pk) for pk in ids],
        action__in=EVENTS,
    ).select_related("actor")
    for event in events:
        event.title = EVENTS[event.action]
        event.changes = []
        if model is Target:
            event.detail = f"Revision {event.after['revision']}"
            if event.before:
                for key, label in (("system", "Code system"), ("enabled", "Enabled")):
                    before, after = event.before[key], event.after[key]
                    if before != after:
                        if key == "enabled":
                            before, after = ("Yes" if value else "No" for value in (before, after))
                        event.changes.append((label, before, after))
        else:
            event.detail = event.after.get("last_error", "")
    return events


def _admin(request):
    actor = reading_account(request)
    services.require_admin(actor)
    return actor


@login_required
@require_GET
def outbox(request):
    with one_reading():
        _admin(request)
        return list_response(
            request,
            queryset=dispatches(),
            columns={
                "dispatch": "id",
                "status": "status",
                "report": "export__version__code",
                "replacement": "replaced_by_code",
                "target": "export__target__code",
                "requested": "requested_at",
                "attempts": "attempts",
                "next": "next_attempt_at",
            },
            default_sort="-requested",
            form_class=DispatchFilter,
            search_fields=("export__version__code", "export__target__code"),
            filter_fields={"status": "status"},
            template="exports/outbox.html",
            title=TITLE,
            inline=("status",),
            placeholder="Report number or target code",
            extra={"demo": demonstration()},
        )


@login_required
@require_GET
def targets(request):
    with one_reading():
        _admin(request)
        return list_response(
            request,
            queryset=current_targets(),
            columns={
                "code": "code",
                "enabled": "enabled",
                "system": "system",
                "revision": "revision",
                "saved": "created_at",
            },
            default_sort="code",
            form_class=SearchFilter,
            search_fields=("code", "system"),
            filter_fields={},
            template="exports/targets.html",
            title=TITLE,
            placeholder="Target code or code system",
            extra={"demo": demonstration()},
        )


@login_required
@require_GET
def target(request, pk):
    with one_reading():
        _admin(request)
        obj = get_object_or_404(Target, pk=pk)
        revisions = Target.objects.filter(code=obj.code)
        access.note(request, AccessKind.HISTORY, target=obj)
        return render(
            request,
            "exports/target.html",
            {
                "object": obj,
                "page_title": obj.code,
                "list_url": reverse(
                    "exports:targets", query=return_list_params(request, SearchFilter)
                ),
                "current": revisions.first(),
                "history": _history(Target, revisions.values_list("pk", flat=True)),
                "demo": demonstration(),
            },
        )


@login_required
@require_http_methods(["GET", "POST"])
def target_form(request, pk=None):
    with one_reading():
        actor = _admin(request)
        obj = get_object_or_404(Target, pk=pk) if pk is not None else None
        form = TargetForm(request.POST if request.method == "POST" else None, target=obj)
    if form.is_valid():
        data = form.cleaned_data
        try:
            if obj:
                saved = services.revise_target(
                    actor=actor,
                    pk=obj.pk,
                    system=data["system"],
                    enabled=data["enabled"],
                    reason=data["reason"],
                    original_state=data["original_state"],
                )
            else:
                saved = services.create_target(actor=actor, **data)
        except ValidationError as exc:
            form.add_error(None, exc)
        else:
            messages.success(request, "Export target saved.")
            return redirect("exports:target", pk=saved.pk)
    with one_reading():
        _admin(request)
        title = f"Edit {obj.code}" if obj else "New target"
        crumbs = [(TITLE, ""), ("Targets", reverse("exports:targets"))]
        if obj:
            crumbs.append((obj.code, reverse("exports:target", args=[pk])))
        return render(
            request,
            "exports/target_form.html",
            {
                "form": form,
                "page_title": title,
                "object": obj,
                "stale": obj and not current_targets().filter(pk=pk).exists(),
                "cancel_url": crumbs[-1][1],
                "crumbs": [*crumbs, (title, "")],
                "submit_label": "Save changes" if obj else "Create target",
                "demo": demonstration(),
            },
        )


def _dispatch(pk):
    return get_object_or_404(
        dispatches()
        .select_related("requested_by", "resend")
        .defer(None)
        .defer("export__version__pdf", "export__version__content", "export__version__release"),
        pk=pk,
    )


@login_required
@require_GET
def detail(request, pk):
    with one_reading():
        _admin(request)
        obj = _dispatch(pk)
        access.note(request, AccessKind.HISTORY, target=obj)
        return render(
            request,
            "exports/detail.html",
            {
                "page_title": str(obj),
                "object": obj,
                "list_url": reverse(
                    "exports:outbox", query=return_list_params(request, DispatchFilter)
                ),
                "history": _history(Dispatch, [pk]),
                "refusal": services.resend_refusal(obj),
                "downloadable": obj.status == State.HANDED_OFF and services.verified(obj.export),
            },
        )


@login_required
@require_http_methods(["GET", "POST"])
def resend(request, pk):
    form = None
    if request.method == "POST":
        with one_reading():
            actor = _admin(request)
            get_object_or_404(Dispatch.objects.only("pk"), pk=pk)
        form = ResendForm(request.POST)
        if form.is_valid():
            try:
                queued = services.resend(actor=actor, pk=pk, **form.cleaned_data)
            except ValidationError as exc:
                form.add_error(None, exc)
            else:
                messages.success(request, "Resend queued for local handoff.")
                return redirect("exports:detail", pk=queued.pk)
    with one_reading():
        actor = _admin(request)
        obj = _dispatch(pk)
        if form is None:
            latest_id = obj.replaced_by_id or obj.export.version_id
            form = ResendForm(initial={"shown": services.resend_token(actor, obj, latest_id)})
        cancel = reverse("exports:detail", args=[pk])
        return render(
            request,
            "exports/resend.html",
            {
                "form": form,
                "page_title": "Resend export",
                "object": obj,
                "cancel_url": cancel,
                "refusal": services.resend_refusal(obj),
                "list_url": reverse("exports:outbox"),
            },
        )


@login_required
@require_GET
def download(request, pk, maps=False):
    with one_reading():
        _admin(request)
        obj = get_object_or_404(
            Dispatch.objects.select_related("receipt", "export"),
            pk=pk,
            status=State.HANDED_OFF,
            receipt__isnull=False,
        )
        if not services.verified(obj.export):
            raise Http404
        data = obj.export.maps if maps else obj.export.payload
        part = "maps" if maps else "report"
        access.note(request, AccessKind.FILE, target=obj.receipt)
        return file_response(
            data,
            content_type="application/json",
            size=len(data),
            filename=f"dispatch-{obj.pk}-{part}.json",
        )
