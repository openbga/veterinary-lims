"""Lists, detail and dialogs for the laboratory's retention records."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import OperationalError, transaction
from django.db.models import F, Prefetch
from django.db.models.fields.json import KeyTextTransform, KeyTransform
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_GET, require_http_methods

from accessions.days import laboratory_today, laboratory_zone
from accounts.roles import has_role
from catalog.contention import answer_contention
from catalog.models import Test
from core import access
from core.concurrency import one_reading, reading_account
from core.lists import CountChip, list_response
from core.models import AccessKind

from . import forms, selectors, services
from .lists import queue
from .models import AppliedClass, Event, Kind, RetentionClass, Schedule
from .permissions import REVIEW_ROLES, require

AUTHOR = ("recorded_by__first_name", "recorded_by__last_name", "recorded_by__username")
TITLES = {
    "set-class": "Set retention class",
    "review": "Review retention",
    Kind.LOCATION: "Record location",
    Kind.CORRECTION: "Correct location",
    Kind.DISPOSAL: "Record disposal",
    Kind.WITHDRAWAL: "Withdraw disposal entry",
}


@transaction.non_atomic_requests
@login_required
@require_GET
def specimen_list(request):
    with one_reading():
        actor = reading_account(request)
        today = laboratory_today()
        query = queue(today)
        query.require_reader(actor)
        return list_response(
            request,
            **query.list_kwargs(actor),
            columns={
                "specimen": "code",
                "accession": "accession__number",
                "due": "due_day",
                "location": "location_ref",
            },
            default_sort="due",
            inline=("state",),
            title="Specimen retention",
            template="retention/queue.html",
            placeholder="Specimen, accession or location",
            extra={"today": today},
            noun="specimens",
            count_chips=(
                CountChip("state", "due", "Due for disposal", "warning"),
                CountChip("state", "review", "Needs review", "hold"),
            ),
        )


def _class_filter(rows, data):
    if data["configured"]:
        return rows.filter(version__isnull=data["configured"] == "no")
    return rows


@transaction.non_atomic_requests
@login_required
@require_GET
def class_list(request):
    with one_reading():
        require(reading_account(request))
        return list_response(
            request,
            queryset=selectors.tests_with_class(),
            form_class=forms.ClassFilter,
            columns={
                "test": "code",
                "name": "name",
                "class": "class_name",
                "days": "days",
                "positive": "positive_days",
            },
            default_sort="test",
            inline=("configured",),
            title="Retention classes",
            template="retention/classes.html",
            placeholder="Test code, test name or class",
            search_fields=("code", "name", "class_name"),
            filter_fields={},
            refine=_class_filter,
        )


def _crumbs(label, *, policy=False, action=None, link=None):
    name, route = (
        ("Retention classes", "retention:classes") if policy else ("Specimens", "retention:queue")
    )
    trail = [("Specimen retention", None), (name, reverse(route)), (label, link)]
    if action:
        trail.append((TITLES[action], None))
    return trail


@transaction.non_atomic_requests
@login_required
@require_GET
def class_detail(request, pk):
    with one_reading():
        actor = reading_account(request)
        require(actor)
        test = get_object_or_404(Test.objects.only("code", "name", "revision", "is_active"), pk=pk)
        history = list(
            RetentionClass.objects.filter(test=test)
            .select_related("recorded_by")
            .only("name", "number", "days", "positive_days", "recorded_at", "reason", *AUTHOR)
            .order_by("number")
        )
        access.note(request, AccessKind.RECORD, target=test)
        access.note(request, AccessKind.HISTORY, target=test)
        return render(
            request,
            "retention/class_detail.html",
            {
                "page_title": test.code,
                "crumbs": _crumbs(test.code, policy=True),
                "test": test,
                "current": history[-1] if history else None,
                "history": history,
                "supervisor": has_role(actor, *REVIEW_ROLES),
            },
        )


def _history(specimen):
    entries = list(
        Event.objects.filter(specimen=specimen)
        .select_related("recorded_by")
        .only("kind", "occurred_at", "location", "recorded_at", "reason", *AUTHOR)
    )
    for event in entries:
        event.title = event.get_kind_display()
        if event.location:
            event.title += f" · {event.location}"
        event.detail = ""
        if event.occurred_at:
            local = event.occurred_at.astimezone(laboratory_zone())
            event.detail = f"Event time {local:%Y-%m-%d %H:%M %Z}"
    bindings = (
        AppliedClass.objects.select_related("policy")
        .only(
            "schedule_id",
            "positive",
            "policy__number",
            "policy__name",
            "policy__days",
            "policy__positive_days",
        )
        .annotate(
            code=KeyTextTransform(
                "code", KeyTransform("test", "reported_order__order__test_revision__content")
            )
        )
    )
    schedules = (
        Schedule.objects.filter(specimen=specimen)
        .select_related("recorded_by")
        .only("released_on", "due_on", "zone", "recorded_at", "reason", *AUTHOR)
        .annotate(report_code=F("report__code"))
        .prefetch_related(Prefetch("bindings", queryset=bindings.order_by("pk")))
    )
    for schedule in schedules:
        schedule.title = f"Retention reviewed · first due {schedule.due_on}"
        details = [f"{schedule.report_code} released {schedule.released_on} ({schedule.zone})"]
        for bound in schedule.bindings.all():
            label = {True: "positive", False: "standard", None: "single period"}[bound.positive]
            details.append(f"{bound.code} · {bound.policy} · {label} · {bound.days} days")
        schedule.detail = " / ".join(details)
        entries.append(schedule)
    return sorted(entries, key=lambda entry: (entry.recorded_at, entry.pk))


@transaction.non_atomic_requests
@login_required
@require_GET
def detail(request, pk):
    with one_reading():
        actor = reading_account(request)
        require(actor)
        specimen = get_object_or_404(selectors.specimens(), pk=pk)
        reading = selectors.read(specimen)
        today = laboratory_today()
        history = _history(specimen)
        access.note(request, AccessKind.RECORD, target=specimen)
        access.note(request, AccessKind.HISTORY, target=specimen)
        return render(
            request,
            "retention/detail.html",
            {
                "page_title": specimen.display_code,
                "crumbs": _crumbs(specimen.display_code),
                "specimen": specimen,
                "reading": reading,
                "today": today,
                "supervisor": has_role(actor, *REVIEW_ROLES),
                "history": history,
                "disposal_block": reading.disposal_block(today),
            },
        )


def _blocked(reading, action):
    if action == "review":
        return reading.review_block
    if action == Kind.DISPOSAL:
        return reading.disposal_block(laboratory_today())
    if action == Kind.WITHDRAWAL:
        return "" if reading.specimen.recorded else "No current disposal entry to withdraw."
    if action == Kind.CORRECTION and not reading.location:
        return "No location entry to correct."
    return reading.blocked


def _class_context(pk, data):
    test = get_object_or_404(Test.objects.only("code", "name", "revision", "is_active"), pk=pk)
    policy = RetentionClass.objects.filter(test=test).order_by("-number").first()
    url = reverse("retention:class-detail", args=[pk])
    initial = {"claim": selectors.class_claim(test, policy)}
    if policy:
        initial.update(name=policy.name, days=policy.days, positive_days=policy.positive_days)
    return {
        "form": forms.ClassForm(data, initial=initial),
        "test": test,
        "cancel_url": url,
        "crumbs": _crumbs(test.code, policy=True, action="set-class", link=url),
    }


def _record_context(pk, data, action):
    specimen = get_object_or_404(selectors.specimens(), pk=pk)
    reading = selectors.read(specimen)
    url = reverse("retention:detail", args=[pk])
    initial = {"claim": reading.claim(action)}
    if action == "review":
        form = forms.ReviewForm(data, initial=initial, reading=reading)
    else:
        if action == Kind.CORRECTION and reading.location:
            initial.update(
                location=reading.location.location, occurred_at=reading.location.occurred_at
            )
        form = forms.EventForm(data, initial=initial, kind=action)
    return {
        "form": form,
        "specimen": specimen,
        "reading": reading,
        "cancel_url": url,
        "crumbs": _crumbs(specimen.display_code, action=action, link=url),
        "blocked": _blocked(reading, action),
    }


def _save(form, actor, pk, action):
    if action == "set-class":
        return services.set_class(actor=actor, test_id=pk, **form.cleaned_data)
    if action == "review":
        return services.review(actor=actor, specimen_id=pk, **form.values())
    return services.record(actor=actor, specimen_id=pk, kind=action, **form.cleaned_data)


@transaction.non_atomic_requests
@login_required
@require_http_methods(["GET", "POST"])
def change(request, pk, action):
    """Validate against a reading. Write outside it. A refusal draws the current authorized page."""
    posted = request.POST if request.method == "POST" else None
    supervisor = action not in (Kind.LOCATION, Kind.DISPOSAL)

    def context():
        require(reading_account(request), supervisor=supervisor)
        page = (
            _class_context(pk, posted)
            if action == "set-class"
            else _record_context(pk, posted, action)
        )
        return dict(
            page,
            page_title=TITLES[action],
            action=action,
            withdrawal=action == Kind.WITHDRAWAL,
            keep=f"retention-{action}",
            keep_id=pk,
        )

    with one_reading():
        page = context()
        form = page["form"]
        if posted is None or not form.is_valid():
            access.note(request, AccessKind.RECORD, target=page.get("test") or page["specimen"])
            return render(request, "retention/form.html", page)
    try:
        _save(form, request.user, pk, action)
    except (ValidationError, OperationalError) as exc:
        with one_reading():
            page = context()
            form = page["form"]
            form.is_valid()
            if isinstance(exc, OperationalError):
                answer_contention(form, exc)
            elif hasattr(exc, "error_dict"):
                for key, errors in exc.error_dict.items():
                    form.add_error(key if key in form.fields else None, errors)
            else:
                form.add_error(None, exc)
            access.note(request, AccessKind.RECORD, target=page.get("test") or page["specimen"])
            return render(request, "retention/form.html", page)
    messages.success(request, "Retention history updated.")
    return redirect(page["cancel_url"])
