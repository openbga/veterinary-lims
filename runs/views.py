"""Staff pages for runs. Every staff role reads them; the roles that enter results change them
(results.permissions.ENTRY_ROLES). The services decide again under lock. The Runs and Control
materials lists, a run's own page and its forms (runs.wording) and those of a control material are
in the person's language (core.language), with what a list or the page says after a save or when a
form cannot be opened; the run sheet is in English."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import OperationalError, transaction
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.templatetags.tz import do_timezone
from django.urls import reverse
from django.utils.functional import Promise
from django.utils.html import format_html
from django.utils.translation import gettext, gettext_noop, ngettext, pgettext
from django.utils.translation import gettext_lazy as _
from django.views.decorators.http import require_GET, require_http_methods, require_safe

from accessions.days import laboratory_zone
from accessions.order_models import OrderStatus
from accessions.specimens import CONFLICT, is_conflict
from accounts.roles import require_staff
from attachments.downloads import file_response
from authorizations.permissions import evidence
from catalog.models import ResultKind
from catalog.permissions import KEEPER_ROLES, require_catalog_keeper
from core import access
from core.concurrency import one_reading, reading_account
from core.lab_profile_views import menu_reading
from core.lists import list_response, return_list_params
from core.models import AccessKind, AuditEvent
from core.panels import page_panels
from core.templatetags.interface_language import in_order
from results.bulk import STALE as COLUMN_STALE
from results.bulk_views import ColumnForm
from results.permissions import ENTRY_ROLES, require_entrant

from . import acceptance, entry, forms, materials, services, sheet, wording
from .models import ControlMaterial, Position, Run
from .selectors import MATERIALS, RUNS, places, plate, removed, runs

COLUMNS = {
    "number": "number",
    "test": "test__name",
    "set_up_on": "set_up_on",
    "instrument": "instrument",
    "operator": "operator__username",
    "orders": "order_count",
    "decision": "decision",
}


def _id(pk):
    if not 0 < pk < 2**63:
        raise Http404
    return pk


def _refusal(error):
    """One leaf ValidationError in the person's language. A lazy message (Django's own) is in it
    already, and a plural one has no words before its number is filled in."""
    if isinstance(error.message, Promise):
        return error.messages[0]
    text = gettext(error.message)
    return text % error.params if error.params else text


def _refuse(form, error):
    """Put each refusal of a service's ValidationError on `form`, in the person's language."""
    found = error.error_dict if hasattr(error, "error_dict") else {None: error.error_list}
    for field, errors in found.items():
        form.add_error(field if field in form.fields else None, [_refusal(e) for e in errors])


def _save(form, service, **values):
    """What `service` returns, or None with each refusal on the form, in the person's language."""
    try:
        return service(**values)
    except ValidationError as exc:
        _refuse(form, exc)
    except OperationalError as exc:
        if not is_conflict(exc):
            raise
        form.add_error(None, gettext(CONFLICT))
    return None


def _history(run):
    events = (
        AuditEvent.objects.filter(object_type=run._meta.label_lower, object_id=str(run.pk))
        .select_related("actor")
        .order_by("occurred_at", "pk")
    )
    entries = []
    for event in events:
        entries.append(
            {
                "title": wording.EVENT_NAMES.get(event.action, event.action),
                "action": event.action,
                "at": do_timezone(event.occurred_at, laboratory_zone()),
                "actor": event.actor,
                "reason": event.reason,
                "detail": wording.event_detail(event.action, event.after or {}),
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
            title=_("Runs"),
            placeholder=_("Run, test, instrument or operator"),
            inline=("test", "decision"),
            noun="runs",
            extra={
                "can_enter": bool(roles["user_roles"].intersection(ENTRY_ROLES)),
                "can_keep": bool(roles["user_roles"].intersection(KEEPER_ROLES)),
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
        rows = acceptance.controls(run)
        readings = acceptance.current_readings([row.pk for row in rows])
        ranges = materials.ranges_of({row.material_id for row in rows})
        refusal = None if run.decision else acceptance.refusal(run, rows, readings, ranges)
        return render(
            request,
            "runs/detail.html",
            {
                "page_title": run.number,
                "run": run,
                "layout": wording.layout_name(run.layout),
                "places": current,
                "plate": plate(run, current),
                "removed": wording.worded_removals(run, removed(run)),
                "columns": (
                    entry.available_columns(current) if can_enter and not run.decision else []
                ),
                "controls": _control_table(run, rows, readings, ranges),
                "can_change": can_enter and not run.decision,
                "can_decide": can_enter and not run.decision and run.operator_id != reader.pk,
                "refusal": gettext(refusal) if refusal else None,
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


def _control_table(run, rows, readings, ranges):
    """Each control naming a material with its lines that have a range or a value: (line, the
    material's range now, current reading, and whether that reading kept another range than the
    one now: `changed`). The page shows a reading beside the range it was judged against: `range`,
    in words, or without a reading the range now; `range_now` and `outcome` are in words too."""
    if not rows:
        return []
    lines = acceptance.value_lines(run, readings)
    table = []
    for row in rows:
        cells = []
        for line in lines:
            limit = ranges.get(row.material_id, {}).get(line.pk)
            reading = readings.get((row.pk, line.pk))
            # A line shows once it has a value, or a range while it is active; the form offers
            # every active line.
            if reading or (limit and line.is_active):
                now = wording.range_name(limit.low, limit.high, line.unit) if limit else ""
                cells.append(
                    {
                        "line": line,
                        "limit": limit,
                        "reading": reading,
                        "range": (
                            wording.range_name(reading.low, reading.high, line.unit)
                            if reading
                            else now
                        ),
                        "range_now": now,
                        "outcome": wording.OUTCOME_NAMES[reading.outcome] if reading else "",
                        "changed": reading is not None and not reading.judged_against(limit),
                    }
                )
        table.append({"control": row, "cells": cells})
    return table


@login_required
@require_http_methods(["GET", "POST"])
def create(request):
    require_entrant(request.user)
    form = forms.RunForm(request.POST if request.method == "POST" else None, actor=request.user)
    if form.is_valid():
        run = _save(form, services.create_run, actor=request.user, **form.values())
        if run:
            text = gettext("Run {run} set up.")
            messages.success(request, format_html(text, run=in_order(run.number)))
            return redirect("runs:detail", pk=run.pk)
    title = gettext("New run")
    return render(
        request,
        "runs/form.html",
        {
            "page_title": title,
            "heading": title,
            "form": form,
            "cancel_url": reverse("runs:list"),
            "submit_label": gettext("Set up run"),
            "keep": "run-new",
            "crumbs": [(_("Runs"), reverse("runs:list")), (title, None)],
        },
    )


def _change(
    request, pk, *, form_class, service, title, submit, done, heading=None, extra_form=None, **kw
):
    """A form that changes a run. `heading` is `title` with the records in it set apart."""
    heading = heading or title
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
            "heading": heading,
            "form": form,
            "run": run,
            "cancel_url": back,
            "submit_label": submit,
            "destructive": kw.get("position_id") is not None,
            "keep": f"run-{form_class.__name__}",
            "keep_id": run.pk,
            "crumbs": [(_("Runs"), reverse("runs:list")), (run.number, back), (heading, None)],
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
        title=gettext("Add orders"),
        submit=gettext("Add orders"),
        done=gettext("Orders added to the run."),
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
        title=gettext("Add control"),
        submit=gettext("Add control"),
        done=gettext("Control added to the run."),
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
    if row.order_id and row.order.status == OrderStatus.REVIEWED:
        messages.error(request, gettext(services.REVIEWED_STAYS))
        return redirect("runs:detail", pk=row.run_id)
    title, heading = wording.removal_titles(row)
    return _change(
        request,
        pk,
        form_class=forms.RemoveForm,
        service=services.remove_position,
        title=title,
        heading=heading,
        submit=gettext("Remove from run"),
        done=gettext("Removed from the run."),
        position_id=row.pk,
    )


class RunColumnForm(ColumnForm):
    """A run's column, with its words in the person's language."""

    salt = entry.SALT
    read_claim = staticmethod(entry.read_claim)
    word = staticmethod(gettext)

    def hint_text(self, help_text):
        numeric = self.component.kind == ResultKind.NUMERIC
        return wording.line_help(self.component) if numeric else help_text

    def spoken_name(self, cell):
        return wording.cell_name(self.component, cell)

    def saved_text(self, cell):
        if cell.withdrawn:
            return pgettext("order status", "Cancelled")
        return wording.value_name(cell.result) if cell.result else ""


class _RunDecided(Exception):
    """The run is decided: it takes no more values and has no column to draw."""


class _NotAuthorized(Exception):
    """The reader holds no entry authorization for the column's orders, so no value of it would
    be saved (results.services.save_results): the run says so instead of drawing the column."""


# Shown on the run's page, which translates it (gettext).
NOT_AUTHORIZED = gettext_noop(
    "The orders on this line need your current personal authorization to enter results and, for "
    "an official test, your current certification for that test. Nothing was saved."
)


def _column_page(request, pk, revision, component):
    actor = reading_account(request)
    require_entrant(actor)
    run = get_object_or_404(Run.objects.select_related("test"), pk=_id(pk))
    if run.decision:
        raise _RunDecided
    page = entry.column(actor, run, revision, component, redisplay=request.method == "POST")
    if page is None:
        raise Http404
    # A column is one frozen test revision, so one of its orders decides for them all.
    if page.cells and evidence(actor, page.cells[0].order, "entry") is None:
        raise _NotAuthorized
    return page, RunColumnForm(request.POST if request.method == "POST" else None, actor, page)


@transaction.non_atomic_requests
@login_required
@require_http_methods(["GET", "POST"])
def enter(request, pk, revision, component):
    # The role first, so a refused account learns nothing of the run.
    require_entrant(request.user)
    try:
        return _enter(request, pk, revision, component)
    except _RunDecided:
        # Decided before the page was asked for, while it was open or while it was being saved:
        # the run says so, as it has no column to draw again.
        messages.error(request, gettext(services.DECIDED))
        return redirect("runs:detail", pk=pk)
    except _NotAuthorized:
        # Before the page is drawn, and again before a save: nobody types into a column the
        # service would refuse, and a grant ended while the page was open is said on the run.
        messages.error(request, gettext(NOT_AUTHORIZED))
        return redirect("runs:detail", pk=pk)


def _enter(request, pk, revision, component):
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
                text = ngettext("Saved %(count)d result.", "Saved %(count)d results.", count)
                messages.success(request, text % {"count": count})
                return redirect("runs:detail", pk=pk)
    with one_reading():
        page, form = _column_page(request, pk, revision, component)
        if error is not None:
            form.is_valid()
            _refuse(form, error)
        title = gettext("Enter results by line")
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
                    (_("Runs"), reverse("runs:list")),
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
            text = gettext("The run sheet PDF could not be drawn. Download the CSV.")
            messages.error(request, text)
            return redirect("runs:detail", pk=run.pk)
        access.note(request, AccessKind.FILE, target=run)
        return file_response(
            data, content_type="application/pdf", size=len(data), filename=f"{run.number}.pdf"
        )


@login_required
@require_http_methods(["GET", "POST"])
def record_controls(request, pk):
    require_entrant(request.user)
    run = get_object_or_404(Run.objects.select_related("test"), pk=_id(pk))
    rows = acceptance.controls(run)
    if run.decision or not rows:
        text = (
            gettext(services.DECIDED)
            if run.decision
            else gettext("No control on this run names a material.")
        )
        messages.error(request, text)
        return redirect("runs:detail", pk=run.pk)
    readings = acceptance.current_readings([row.pk for row in rows])
    lines = acceptance.value_lines(run, readings)
    form = forms.ControlValuesForm(
        request.POST if request.method == "POST" else None,
        run=run,
        controls=rows,
        lines=lines,
        ranges=materials.ranges_of({row.material_id for row in rows}),
        readings=readings,
    )
    if form.is_valid():
        if _save(
            form, acceptance.record_controls, actor=request.user, run_id=run.pk, **form.values()
        ):
            messages.success(request, gettext("Control values recorded."))
            return redirect("runs:detail", pk=run.pk)
    back = reverse("runs:detail", args=[run.pk])
    title = gettext("Record control values")
    return render(
        request,
        "runs/controls.html",
        {
            "page_title": title,
            "form": form,
            "run": run,
            "cancel_url": back,
            "keep": "run-controls",
            "keep_id": run.pk,
            "crumbs": [(_("Runs"), reverse("runs:list")), (run.number, back), (title, None)],
        },
    )


@login_required
@require_http_methods(["GET", "POST"])
def decide(request, pk):
    require_entrant(request.user)
    run = get_object_or_404(Run, pk=_id(pk))
    if run.decision:
        messages.error(request, gettext(services.DECIDED))
        return redirect("runs:detail", pk=run.pk)
    if run.operator_id == request.user.pk:
        messages.error(request, gettext(acceptance.OPERATOR_DECIDES))
        return redirect("runs:detail", pk=run.pk)
    return _change(
        request,
        pk,
        form_class=forms.DecisionForm,
        service=acceptance.decide_run,
        title=gettext("Accept or reject run"),
        submit=gettext("Record decision"),
        done=gettext("Decision recorded."),
    )


MATERIAL_COLUMNS = {"name": "name", "test": "test__name"}


@transaction.non_atomic_requests
@login_required
@require_GET
def material_list(request):
    with one_reading():
        reader = reading_account(request)
        require_staff(reader)
        roles = menu_reading(request, reader)
        return list_response(
            request,
            **MATERIALS.list_kwargs(reader),
            columns=MATERIAL_COLUMNS,
            default_sort="name",
            template="runs/materials.html",
            title=gettext("Control materials"),
            placeholder=gettext("Material or test"),
            inline=("test", "active"),
            noun="control materials",
            extra={
                "can_keep": bool(roles["user_roles"].intersection(KEEPER_ROLES)),
                "runs_url": reverse("runs:list"),
                **roles,
            },
        )


def _material_saved(request, text, material):
    """What the list says after `material` is saved, in the person's language like the list."""
    messages.success(
        request, format_html(text, material=format_html("<bdi>{}</bdi>", material.name))
    )


def _material_page(request, form, *, submit, material=None):
    """The form that adds a material or changes `material`, in the person's language."""
    back = reverse("runs:materials")
    if material:
        # A name in a sentence is set apart, so that both keep their order right to left.
        text = gettext("Change {material}")
        title = text.format(material=material.name)
        heading = format_html(text, material=in_order(material.name))
    else:
        title = heading = gettext("New control material")
    crumbs = [(_("Runs"), reverse("runs:list")), (_("Control materials"), back), (heading, None)]
    return render(
        request,
        "runs/material_form.html",
        {
            "page_title": title,
            "heading": heading,
            "form": form,
            "material": material,
            "cancel_url": back,
            "submit_label": submit,
            "keep": "run-material",
            "keep_id": material.pk if material else None,
            "crumbs": crumbs,
        },
    )


@login_required
@require_http_methods(["GET", "POST"])
def material_create(request):
    require_catalog_keeper(request.user)
    chooser = forms.MaterialTestForm(request.GET or None)
    if not chooser.is_valid():
        return _material_page(request, chooser, submit=_("Continue"))
    test = chooser.cleaned_data["test"]
    lines = list(materials.numeric_lines(test.pk).select_related("unit"))
    form = forms.MaterialForm(
        request.POST if request.method == "POST" else None, test=test, lines=lines
    )
    if request.method == "POST" and form.is_valid():
        material = _save(form, materials.create_material, actor=request.user, **form.values())
        if material:
            _material_saved(request, gettext("Control material {material} added."), material)
            return redirect("runs:materials")
    return _material_page(request, form, submit=_("Add material"))


@login_required
@require_http_methods(["GET", "POST"])
def material_edit(request, pk):
    require_catalog_keeper(request.user)
    material = get_object_or_404(ControlMaterial.objects.select_related("test"), pk=_id(pk))
    lines = list(materials.numeric_lines(material.test_id).select_related("unit"))
    form = forms.MaterialForm(
        request.POST if request.method == "POST" else None,
        test=material.test,
        lines=lines,
        material=material,
        ranges=materials.ranges_of([material.pk]).get(material.pk, {}),
    )
    if request.method == "POST" and form.is_valid():
        if _save(form, materials.change_material, actor=request.user, **form.values()):
            _material_saved(request, gettext("Control material {material} changed."), material)
            return redirect("runs:materials")
    return _material_page(request, form, submit=_("Save changes"), material=material)
