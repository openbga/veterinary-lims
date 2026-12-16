"""Laboratory-wide staff reads and the supervisor's single audited action."""

import re
from datetime import date, timedelta

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db import OperationalError, transaction
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_safe

from accessions.days import laboratory_today, laboratory_zone
from accounts.roles import require_role
from animals.models import CODE_MAX, CODE_PATTERN
from catalog.contention import answer_contention
from core import access
from core.concurrency import one_reading, reading_account
from core.grids import GridRequest, shown
from core.models import AccessKind

from . import counting, presentation, services
from .forms import RecountForm
from .models import MonthlyRevision
from .months import following, parse_month, window


def _read(request):
    require_role(reading_account(request), "supervisor")


def _page(request, queryset):
    try:
        grid = GridRequest.parse(request.GET, {"record": "pk"}, "record")
    except ValueError as exc:
        raise Http404 from exc
    shown(request, grid)
    return Paginator(queryset, grid.per_page).get_page(grid.page_number)


def _revision(pk):
    if pk > 2**63 - 1:
        raise Http404
    return get_object_or_404(MonthlyRevision.objects.select_related("actor"), pk=pk)


def _display(request, columns, *, revision=None, **context):
    panels = presentation.tables(columns)
    toc = [(panel["anchor"], panel["title"]) for panel in panels]
    toc.append(("reasons", "Rejection reasons"))
    return render(
        request,
        "indicators/overview.html",
        {
            "columns": columns,
            "panels": panels,
            "toc": toc,
            "revision": revision,
            "zone": revision.zone if revision else laboratory_zone(),
            "reasons": list(reversed(columns[-2:])),
            **context,
        },
    )


@transaction.non_atomic_requests
@login_required
@require_safe
@never_cache
def overview(request):
    with one_reading():
        _read(request)
        today = laboratory_today()
        columns = presentation.periods(today)
        return _display(
            request,
            columns,
            page_title="Laboratory indicators",
            today=today,
            previews=[col.first for col in columns[:-1] if not col.revision],
        )


@transaction.non_atomic_requests
@login_required
@require_safe
@never_cache
def history(request):
    with one_reading():
        _read(request)
        rows = MonthlyRevision.objects.select_related("actor").defer("totals")
        return render(
            request,
            "indicators/history.html",
            {
                "page_title": "Count history",
                "page_obj": _page(request, rows),
            },
        )


@transaction.non_atomic_requests
@login_required
@require_safe
@never_cache
def revision(request, pk):
    with one_reading():
        _read(request)
        selected = _revision(pk)
        latest = MonthlyRevision.objects.filter(month=selected.month).defer("totals").first()
        access.note(request, AccessKind.HISTORY, target=selected)
        return _display(
            request,
            [presentation.Period.saved(selected)],
            revision=selected,
            latest=latest,
            page_title=f"{selected.month:%B %Y} · Count {selected.number}",
        )


def _code(request, field):
    value = request.GET.get(field, "")
    if field in request.GET and (len(value) > CODE_MAX or not re.fullmatch(CODE_PATTERN, value)):
        raise Http404
    return value


def _period(request, month):
    """The month's dates, any saved count and the laboratory day the rows are counted on."""
    try:
        first = parse_month(month)
    except ValueError as exc:
        raise Http404 from exc
    if "revision" in request.GET:
        number = request.GET["revision"]
        if not re.fullmatch("[1-9][0-9]{0,9}", number) or "through" in request.GET:
            raise Http404
        selected = get_object_or_404(MonthlyRevision, month=first, number=number)
        return first, following(first), selected, selected.counted_on
    today = laboratory_today()
    try:
        through = date.fromisoformat(request.GET.get("through", ""))
    except ValueError as exc:
        raise Http404 from exc
    if first not in window(today) or through.replace(day=1) != first or through > today:
        raise Http404
    # A bookmark to a preview must never silently recompute a now-closed month.
    selected = (
        MonthlyRevision.objects.filter(month=first).first()
        if first < today.replace(day=1)
        else None
    )
    if selected:
        return first, following(first), selected, selected.counted_on
    return first, through + timedelta(days=1), None, today


@transaction.non_atomic_requests
@login_required
@require_safe
@never_cache
def records(request, month, measure):
    with one_reading():
        _read(request)
        indicator = counting.MEASURES.get(measure)
        section = _code(request, "section")
        reason = _code(request, "reason")
        if (
            not indicator
            or (section and indicator.family not in counting.ORDER_FAMILIES)
            or (reason and measure != "rejected")
        ):
            raise Http404
        first, end, selected, counted_on = _period(request, month)
        if selected and "revision" not in request.GET:
            return redirect(
                presentation.Period.saved(selected).link(measure, section=section, reason=reason)
            )
        rows = counting.records(
            indicator, first, end, counted_on, revision=selected, section=section, reason=reason
        )
        page = _page(request, rows)
        page.object_list = [presentation.record(row, selected) for row in page]
        if selected:
            access.note(request, AccessKind.HISTORY, target=selected)
        return render(
            request,
            "indicators/records.html",
            {
                "page_title": indicator.label,
                "page_obj": page,
                "first": first,
                "last": end - timedelta(days=1),
                "revision": selected,
                "section": section,
                "reason": reason,
                "family": indicator.family,
                "counted_on": counted_on,
                "zone": selected.zone if selected else laboratory_zone(),
            },
        )


@transaction.non_atomic_requests
@login_required
@require_http_methods(["GET", "POST"])
@never_cache
def recount(request, pk):
    require_role(request.user, "supervisor")
    form = None
    if request.method == "POST":
        selected = _revision(pk)
        form = RecountForm(request.POST)
        if form.is_valid():
            try:
                if selected.number != form.cleaned_data["expected_revision"]:
                    raise ValidationError(services.STALE)
                saved = services.recount(
                    actor=request.user, month=selected.month, **form.cleaned_data
                )
            except ValidationError as exc:
                form.add_error(None, exc)
            except OperationalError as exc:
                answer_contention(form, exc)
            else:
                messages.success(
                    request, "New count saved. The earlier figures are in Count history."
                )
                return redirect("indicators:revision", pk=saved.pk)
    with one_reading():
        _read(request)
        selected = _revision(pk)
        if form is None:
            form = RecountForm(initial={"expected_revision": selected.number})
        url = reverse("indicators:revision", args=[pk])
        return render(
            request,
            "indicators/recount.html",
            {
                "page_title": "Count again",
                "form": form,
                "cancel_url": url,
                "revision": selected,
                "crumbs": [
                    ("Laboratory indicators", reverse("indicators:overview")),
                    (f"{selected.month:%B %Y} · Count {selected.number}", url),
                    ("Count again", None),
                ],
            },
        )
