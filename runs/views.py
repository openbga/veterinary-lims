"""Staff pages for runs. Every staff role reads them; the roles that enter results change them
(results.permissions.ENTRY_ROLES). The services decide again under lock."""

from copy import deepcopy

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import OperationalError, transaction
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.templatetags.tz import do_timezone
from django.urls import reverse
from django.views.decorators.http import require_GET, require_http_methods, require_safe

from accessions.days import laboratory_zone
from accessions.specimens import CONFLICT, is_conflict
from accounts.roles import require_staff
from attachments.downloads import file_response
from core import access
from core.concurrency import one_reading, reading_account
from core.lab_profile_views import menu_reading
from core.lists import list_response, return_list_params
from core.models import AccessKind, AuditEvent
from core.panels import page_panels
from results.bulk import STALE as COLUMN_STALE
from results.bulk_views import ColumnForm
from results.permissions import ENTRY_ROLES, require_entrant

from . import entry, forms, services, sheet
from .models import Layout, Position, Run
from .selectors import RUNS, places, plate, removed, runs

COLUMNS = {
    "number": "number",
    "test": "test__name",
    "set_up_on": "set_up_on",
    "instrument": "instrument",
    "operator": "operator__username",
    "orders": "order_count",
}

EVENT_TITLES = {
    "run.created": "Run set up",
    "run.orders_added": "Orders added",
    "run.control_added": "Control added",
    "run.position_removed": "Removed from the run",
}


def _id(pk):
    if not 0 < pk < 2**63:
        raise Http404
    return pk


def _save(form, service, **values):
    try:
        return service(**values)
    except ValidationError as exc:
        if hasattr(exc, "message_dict"):
            for field, errors in exc.message_dict.items():
                form.add_error(field if field in form.fields else None, errors)
        else:
            form.add_error(None, exc)
    except OperationalError as exc:
        if not is_conflict(exc):
            raise
        form.add_error(None, CONFLICT)
    return None


def _orders(after, verb):
    count = len(after.get("orders") or [])
    return f"{count} order{'' if count == 1 else 's'} {verb}"


def _history(run):
    events = (
        AuditEvent.objects.filter(object_type=run._meta.label_lower, object_id=str(run.pk))
        .select_related("actor")
        .order_by("occurred_at", "pk")
    )
    entries = []
    for event in events:
        after = event.after or {}
        detail = ""
        if event.action == "run.created":
            detail = _orders(after, "gathered")
        elif event.action == "run.orders_added":
            detail = _orders(after, "added")
        elif event.action == "run.control_added":
            detail = f"{after.get('control', '')} at position {after.get('position')}"
        elif event.action == "run.position_removed":
            what = after.get("control") or "Order"
            detail = f"{what} at position {after.get('position')}"
        entries.append(
            {
                "title": EVENT_TITLES.get(event.action, event.action),
                "at": do_timezone(event.occurred_at, laboratory_zone()),
                "actor": event.actor,
                "reason": event.reason,
                "detail": detail,
            }
        )
    return entries


@transaction.non_atomic_requests
@login_required
@require_GET
def run_list(request):
    with one_reading():
        reader = reading_account(request)
        require_staff(reader)
        roles = menu_reading(request, reader)
        return list_response(
            request,
            **RUNS.list_kwargs(reader),
            columns=COLUMNS,
            default_sort="-set_up_on",
            template="runs/list.html",
            title="Runs",
            placeholder="Run, test, instrument or operator",
            inline=("test",),
            noun="runs",
            extra={
                "can_enter": bool(roles["user_roles"].intersection(ENTRY_ROLES)),
                **roles,
            },
        )


@transaction.non_atomic_requests
@login_required
@require_GET
def detail(request, pk):
    with one_reading():
        reader = reading_account(request)
        require_staff(reader)
        roles = menu_reading(request, reader)
        run = get_object_or_404(runs(reader), pk=_id(pk))
        current = places(run)
        can_enter = bool(roles["user_roles"].intersection(ENTRY_ROLES))
        return render(
            request,
            "runs/detail.html",
            {
                "page_title": run.number,
                "run": run,
                "layout": Layout(run.layout).label,
                "places": current,
                "plate": plate(run, current),
                "removed": removed(run),
                "columns": entry.available_columns(current) if can_enter else [],
                "free": run.capacity - len(current),
                "can_enter": can_enter,
                "history": _history(run),
                "list_url": reverse(
                    "runs:list", query=return_list_params(request, forms.RunFilter)
                ),
                **page_panels("runs.run", run, roles),  # later apps' panels
                **roles,
            },
        )


@login_required
@require_http_methods(["GET", "POST"])
def create(request):
    require_entrant(request.user)
    form = forms.RunForm(request.POST if request.method == "POST" else None, actor=request.user)
    if form.is_valid():
        run = _save(form, services.create_run, actor=request.user, **form.values())
        if run:
            messages.success(request, f"Run {run.number} set up.")
            return redirect("runs:detail", pk=run.pk)
    title = "New run"
    return render(
        request,
        "runs/form.html",
        {
            "page_title": title,
            "form": form,
            "cancel_url": reverse("runs:list"),
            "submit_label": "Set up run",
            "keep": "run-new",
            "crumbs": [("Runs", reverse("runs:list")), (title, None)],
        },
    )


def _change(request, pk, *, form_class, service, title, submit, done, extra_form=None, **kw):
    require_entrant(request.user)
    run = get_object_or_404(Run.objects.select_related("test"), pk=_id(pk))
    posted = request.POST if request.method == "POST" else None
    form = form_class(posted, run=run, **(extra_form or {}))
    if form.is_valid():
        if _save(form, service, actor=request.user, run_id=run.pk, **kw, **form.values()):
            messages.success(request, done)
            return redirect("runs:detail", pk=run.pk)
    back = reverse("runs:detail", args=[run.pk])
    return render(
        request,
        "runs/form.html",
        {
            "page_title": title,
            "form": form,
            "run": run,
            "cancel_url": back,
            "submit_label": submit,
            "destructive": kw.get("position_id") is not None,
            "keep": f"run-{form_class.__name__}",
            "keep_id": run.pk,
            "crumbs": [("Runs", reverse("runs:list")), (run.number, back), (title, None)],
        },
    )


@login_required
@require_http_methods(["GET", "POST"])
def add_orders(request, pk):
    require_entrant(request.user)
    run = get_object_or_404(Run, pk=_id(pk))
    eligible = list(services.eligible_orders(run.test_id)[:500])
    return _change(
        request,
        pk,
        form_class=forms.AddOrdersForm,
        service=services.add_orders,
        title="Add orders",
        submit="Add orders",
        done="Orders added to the run.",
        extra_form={"orders": eligible},
    )


@login_required
@require_http_methods(["GET", "POST"])
def add_control(request, pk):
    return _change(
        request,
        pk,
        form_class=forms.ControlForm,
        service=services.add_control,
        title="Add control",
        submit="Add control",
        done="Control added to the run.",
    )


@login_required
@require_http_methods(["GET", "POST"])
def remove(request, pk, position):
    require_entrant(request.user)
    row = get_object_or_404(
        Position.objects.select_related("order__specimen"),
        pk=_id(position),
        run_id=_id(pk),
        removed_at__isnull=True,
    )
    what = row.control or f"{row.order.test_code} on {row.order.specimen.display_code}"
    return _change(
        request,
        pk,
        form_class=forms.RemoveForm,
        service=services.remove_position,
        title=f"Remove {what}",
        submit="Remove from run",
        done="Removed from the run.",
        position_id=row.pk,
    )


class RunColumnForm(ColumnForm):
    salt = entry.SALT
    read_claim = staticmethod(entry.read_claim)


def _column_page(request, pk, revision, component):
    actor = reading_account(request)
    require_entrant(actor)
    run = get_object_or_404(Run.objects.select_related("test"), pk=_id(pk))
    page = entry.column(actor, run, revision, component, redisplay=request.method == "POST")
    if page is None:
        raise Http404
    return page, RunColumnForm(request.POST if request.method == "POST" else None, actor, page)


@transaction.non_atomic_requests
@login_required
@require_http_methods(["GET", "POST"])
def enter(request, pk, revision, component):
    back = reverse("runs:detail", args=[pk])
    error = None
    if request.method == "POST":
        with one_reading():
            page, form = _column_page(request, pk, revision, component)
            valid = form.is_valid()
        if valid:
            try:
                count = entry.save_column(
                    actor=request.user,
                    run_id=pk,
                    revision_id=revision,
                    component_id=component,
                    token=form.posted_token,
                    values=form.values(),
                )
            except ValidationError as exc:
                error = exc
            except OperationalError as exc:
                if not is_conflict(exc):
                    raise
                error = ValidationError(COLUMN_STALE)
            else:
                messages.success(request, f"Saved {count} result{'s' if count != 1 else ''}.")
                return redirect("runs:detail", pk=pk)
    with one_reading():
        page, form = _column_page(request, pk, revision, component)
        if error is not None:
            form.is_valid()
            if hasattr(error, "message_dict"):
                for name, problems in error.message_dict.items():
                    form.add_error(name if name in form.fields else None, problems)
            else:
                form.add_error(None, deepcopy(error))
        title = "Enter results by line"
        return render(
            request,
            "runs/entry.html",
            {
                "page_title": title,
                "form": form,
                "column": page,
                "cancel_url": back,
                "not_editable": not form.names,
                "keep": f"run-column-{pk}-{revision}-{component}",
                "crumbs": [
                    ("Runs", reverse("runs:list")),
                    (page.run.number, back),
                    (title, None),
                ],
            },
        )


def _sheet(request, pk):
    reader = reading_account(request)
    require_staff(reader)
    run = get_object_or_404(runs(reader), pk=_id(pk))
    return run, places(run)


@transaction.non_atomic_requests
@login_required
@require_safe
def sheet_csv(request, pk):
    with one_reading():
        run, current = _sheet(request, pk)
        data = sheet.csv_bytes(run, current)
        access.note(request, AccessKind.FILE, target=run)
        return file_response(
            data,
            content_type="text/csv; charset=utf-8",
            size=len(data),
            filename=f"{run.number}.csv",
        )


@transaction.non_atomic_requests
@login_required
@require_safe
def sheet_pdf(request, pk):
    with one_reading():
        run, current = _sheet(request, pk)
        try:
            data = sheet.pdf_bytes(run, current, plate(run, current))
        except sheet.Unavailable:
            messages.error(request, "The run sheet PDF could not be drawn. Download the CSV.")
            return redirect("runs:detail", pk=run.pk)
        access.note(request, AccessKind.FILE, target=run)
        return file_response(
            data, content_type="application/pdf", size=len(data), filename=f"{run.number}.pdf"
        )
