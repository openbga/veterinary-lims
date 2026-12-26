"""Staff turnaround worklists, monthly counts and the laboratory's calendar and targets."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import OperationalError, transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.translation import gettext

from accessions.days import laboratory_today
from catalog.contention import answer_contention
from catalog.models import Test
from core.concurrency import one_reading, reading_account
from core.lists import list_response
from core.models import AuditEvent

from . import selectors, services
from .forms import WEEKDAYS, HolidayForm, MonthFilter, TargetForm, WeekdaysForm, WorkFilter
from .models import Holiday, Target
from .permissions import can_manage, require_manager, require_reader

COLUMNS = {
    "queue": "queue",
    "accession": "accession__number",
    "specimen": "specimen_order",  # print order (accessions.order_selectors.open_orders)
    "test": "frozen_test",
    "section": "test__section__name",
    "due": "due_day",
}


@transaction.non_atomic_requests
@login_required
def worklist(request):
    with one_reading():
        actor = reading_account(request)
        require_reader(actor)
        today = laboratory_today()
        return list_response(
            request,
            queryset=selectors.scheduled_orders(actor, today=today),
            columns=COLUMNS,
            default_sort="queue",
            form_class=WorkFilter,
            search_fields=("accession__number", "specimen__code", "frozen_code", "frozen_name"),
            filter_fields={"section": "test__section"},
            refine=lambda qs, data: selectors.filter_deadline(qs, data["deadline"], today),
            template="turnaround/worklist.html",
            title=gettext("Turnaround"),
            inline=("section", "deadline"),
            placeholder=gettext("Accession, specimen or test"),
            extra={"today": today, "can_manage": can_manage(actor)},
        )


@transaction.non_atomic_requests
@login_required
def monthly(request):
    with one_reading():
        actor = reading_account(request)
        require_reader(actor)
        month = laboratory_today().replace(day=1)
        form = MonthFilter(
            request.GET if "month" in request.GET else None,
            initial={"month": month.strftime("%Y-%m")},
        )
        if form.is_bound:
            month = form.cleaned_data["month"] if form.is_valid() else None
        rows = selectors.monthly_counts(actor, month) if month else []
        return render(
            request,
            "turnaround/monthly.html",
            {
                "page_title": gettext("Monthly turnaround"),
                "rows": rows,
                "month": month,
                "form": form,
            },
        )


@transaction.non_atomic_requests
@login_required
def settings(request):
    with one_reading():
        actor = reading_account(request)
        require_manager(actor)
        week = services.working_week(actor)
        tests = Test.objects.select_related("turnaround_target").order_by("code")
        return render(
            request,
            "turnaround/settings.html",
            {
                "page_title": "Turnaround settings",
                "weekdays": ", ".join(WEEKDAYS[i][1] for i in week.weekdays),
                "holidays": Holiday.objects.order_by("day", "pk"),
                "tests": tests,
                "history": list(_history()),
            },
        )


def _history():
    events = (
        AuditEvent.objects.filter(
            object_type__in=[
                "turnaround.workingweek",
                "turnaround.holiday",
                "turnaround.target",
            ]
        )
        .select_related("actor")
        .order_by("occurred_at", "pk")
    )
    for event in events:
        before, after = event.before or {}, event.after or {}
        if event.object_type == "turnaround.holiday":
            title = f"Holiday · {after.get('name', '')}"
            fields = (("day", "Date"), ("name", "Holiday name"), ("active", "Active holiday"))
        elif event.object_type == "turnaround.target":
            title = f"Target · {after.get('test_code', '')}"
            fields = (("business_days", "Business days"),)
        else:
            title = "Working days"
            fields = (("weekdays", "Working days"),)
        if before.get("is_demo") or after.get("is_demo"):
            title += " · Demonstration value"
        changes = []
        for name, label in fields:
            old, new = before.get(name), after.get(name)
            if old != new:
                changes.append((label, _shown(name, old), _shown(name, new)))
        yield {
            "title": title,
            "action": event.action,
            "at": event.occurred_at,
            "actor": event.actor,
            "reason": event.reason,
            "changes": changes,
        }


def _shown(name, value):
    if value is None:
        return "No target" if name == "business_days" else ""
    if name == "weekdays":
        return ", ".join(WEEKDAYS[i][1] for i in value)
    if name == "active":
        return "Yes" if value else "No"
    return str(value)


def _save(form, service, **kwargs):
    """A refusal keeps the POST data. Audit writes and stale checks belong to the service."""
    if not form.is_valid():
        return False
    try:
        service(**kwargs, **form.cleaned_data)
    except ValidationError as exc:
        if hasattr(exc, "error_dict"):
            for key, errors in exc.error_dict.items():
                form.add_error(key if key in form.fields else None, errors)
        else:
            form.add_error(None, exc)
    except OperationalError as exc:
        answer_contention(form, exc)
    else:
        return True
    return False


def _form_page(request, form, title, key, *, pk=None, detail="", is_demo=False):
    url = reverse("turnaround:settings")
    return render(
        request,
        "turnaround/form.html",
        {
            "page_title": title,
            "submit_label": "Add holiday" if key == "holiday-create" else "Save changes",
            "form": form,
            "keep": "turnaround-" + key,
            "keep_id": pk,
            "cancel_url": url,
            "detail": detail,
            "is_demo": is_demo,
            "crumbs": [
                ("Turnaround", reverse("turnaround:worklist")),
                ("Turnaround settings", url),
                (title, None),
            ],
        },
    )


def _saved(request):
    messages.success(request, "Turnaround settings saved.")
    return redirect("turnaround:settings")


@transaction.non_atomic_requests
@login_required
def weekdays(request):
    require_manager(request.user)
    form = None
    if request.method == "POST":
        form = WeekdaysForm(request.POST)
        if _save(form, services.save_weekdays, actor=request.user):
            return _saved(request)
    with one_reading():
        actor = reading_account(request)
        require_manager(actor)
        week = services.working_week(actor)
        if form is None:
            form = WeekdaysForm(
                initial={"weekdays": week.weekdays, "expected_revision": week.revision + 1}
            )
        return _form_page(request, form, "Edit working days", "weekdays", pk=1)


@transaction.non_atomic_requests
@login_required
def holiday(request, pk=None):
    require_manager(request.user)
    creating = pk is None
    form = None
    if request.method == "POST":
        if not creating:
            get_object_or_404(Holiday, pk=pk)
        form = HolidayForm(request.POST, creating=creating)
        if _save(form, services.save_holiday, actor=request.user, holiday_id=pk):
            return _saved(request)
    with one_reading():
        require_manager(reading_account(request))
        row = None if creating else get_object_or_404(Holiday, pk=pk)
        if form is None:
            initial = (
                {}
                if creating
                else {
                    "name": row.name,
                    "day": row.day,
                    "active": row.active,
                    "expected_revision": row.revision + 1,
                }
            )
            form = HolidayForm(initial=initial, creating=creating)
        return _form_page(
            request,
            form,
            "Add holiday" if creating else "Edit holiday",
            "holiday-create" if creating else "holiday-edit",
            pk=pk,
            detail=row.name if row else "",
            is_demo=row and row.is_demo,
        )


@transaction.non_atomic_requests
@login_required
def target(request, pk):
    require_manager(request.user)
    form = None
    if request.method == "POST":
        test = get_object_or_404(Test, pk=pk)
        form = TargetForm(request.POST)
        if _save(form, services.save_target, actor=request.user, test_code=test.code):
            return _saved(request)
    with one_reading():
        require_manager(reading_account(request))
        test = get_object_or_404(Test, pk=pk)
        target = Target.objects.filter(test_id=test.code).first()
        if form is None:
            form = TargetForm(
                initial={
                    "business_days": target.business_days if target else None,
                    "expected_revision": target.revision + 1 if target else 1,
                }
            )
        return _form_page(
            request,
            form,
            "Edit target",
            "target-edit",
            pk=pk,
            detail=test.code,
            is_demo=target and target.is_demo,
        )
