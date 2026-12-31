"""Staff pages of reference intervals: the list, an interval's page with its history, the forms that
add one and correct its source or give its end, and the preview that answers which interval
applies to a subject. Every staff role reads; KEEPER_ROLES change (catalog.intervals checks again,
on the account as it holds it). Every page that shows a demonstration interval says so."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import DatabaseError, transaction
from django.db.models import Case, DecimalField, F, IntegerField, Q, Value, When
from django.db.models.functions import Coalesce
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.http import urlencode
from django.utils.translation import gettext_noop

from accounts.roles import require_staff
from animals.vocabulary import age_in_days
from core.concurrency import one_reading, reading_account
from core.lab_profile_views import menu_reading
from core.lists import list_response, return_list_params
from core.models import AuditEvent

from . import intervals
from .interval_forms import (
    IntervalEditForm,
    IntervalFilter,
    IntervalForm,
    IntervalPreviewForm,
    component_label,
    component_value,
    numeric_components,
    whole_number,
)
from .interval_models import IntervalSex, ReferenceInterval
from .models import Component, ResultKind
from .permissions import KEEPER_ROLES, can_keep_catalog, require_catalog_keeper

COLUMNS = {
    "component": "component__name",
    "test": "component__test__name",
    # Who the interval is for (catalog.intervals.subject_label): by species, then sex, age and
    # breed, each with the interval that does not set it first (_for_order); intervals for the
    # same subject then by component.
    "for": (
        "species__common_name",
        "for_sex",
        "for_age_from",
        "for_age_under",
        "for_breed",
        "component__name",
    ),
    "low": "low",
    "high": "high",
    "valid_from": "valid_from",
    "valid_to": "valid_to",
}
DEMO_NOTICE = gettext_noop(  # worded on a species' page (animals.views)
    "Demonstration values: invented for the public demonstration. They are not reference "
    "intervals for any population and must not be used to interpret results."
)
LABELS = {"source": "Source", "valid_to": "Ends on"}
# A deadlock or serialization failure PostgreSQL may still raise (raw SQL or a migration running
# beside the page): never a server error. The page keeps what was typed and asks for a new save.
RETRYABLE = {"40P01", "40001"}
SAVED_MEANWHILE = (
    "Something this change depends on was changed while it was being saved. Your input has been "
    "kept; check the page and save again."
)


def _retryable(exc):
    return getattr(exc.__cause__, "sqlstate", None) in RETRYABLE


EMPTY = {"source": "Not recorded", "valid_to": "No end"}


def _errors(form, exc):
    """The service's refusal on the form, field by field, keeping each error's code."""
    if hasattr(exc, "error_dict"):
        for name, errors in exc.error_dict.items():
            form.add_error(name if name in form.fields else None, errors)
    else:
        form.add_error(None, exc)


def _refine(queryset, cleaned):
    if cleaned.get("test"):
        queryset = queryset.filter(component__test=cleaned["test"])
    day = intervals.today()
    never = Q(valid_to__isnull=False, valid_to__lte=F("valid_from"))
    chosen = cleaned.get("status")
    if chosen == "in_use":
        queryset = queryset.filter(valid_from__lte=day).exclude(valid_to__lte=day)
    elif chosen == "scheduled":
        queryset = queryset.filter(valid_from__gt=day).exclude(never)
    elif chosen == "ended":
        queryset = queryset.filter(Q(valid_to__lte=day) | never)
    return queryset


# Above any age an interval can hold (14 digits, 6 after the point): an open upper age sorts last.
NO_UPPER_AGE = 10**8


def _for_order(queryset):
    """The For column's sort keys: the sex in IntervalSex's order with Every sex first; Every age
    first, then by the lower age (from birth when open) and the upper; Every breed first."""
    sexes = [When(sex=value, then=Value(rank)) for rank, value in enumerate(IntervalSex.values, 1)]
    days = DecimalField(max_digits=15, decimal_places=6)
    every_age = Q(age_from_days__isnull=True, age_under_days__isnull=True)
    return queryset.annotate(
        for_sex=Case(*sexes, default=Value(0), output_field=IntegerField()),
        for_age_from=Case(
            When(every_age, then=Value(-1)),
            default=Coalesce("age_from_days", Value(0), output_field=days),
            output_field=days,
        ),
        for_age_under=Coalesce("age_under_days", Value(NO_UPPER_AGE), output_field=days),
        for_breed=Coalesce("breed__name", Value("")),
    )


@login_required
def interval_list(request):
    require_staff(request.user)
    queryset = _for_order(
        ReferenceInterval.objects.select_related("component__test", "species", "breed", "unit")
    )
    return list_response(
        request,
        queryset=queryset,
        columns=COLUMNS,
        default_sort="component",
        form_class=IntervalFilter,
        search_fields=(
            "component__name",
            "component__code",
            "component__test__name",
            "component__test__code",
            "breed__name",
            "source",
        ),
        filter_fields={"species": "species", "component": "component"},
        template="catalog/interval_list.html",
        title="Reference intervals",
        placeholder="Component, test, breed or source",
        inline=("test", "species", "status"),
        extra={"can_keep_catalog": can_keep_catalog(request.user), "demo_notice": DEMO_NOTICE},
        refine=_refine,
    )


def _history(interval):
    events = list(
        AuditEvent.objects.filter(
            object_type="catalog.referenceinterval", object_id=str(interval.pk)
        )
        .select_related("actor")
        .order_by("occurred_at", "pk")
    )
    entries = []
    for event in events:
        before, after = event.before or {}, event.after or {}
        changes = [
            (label, before.get(name) or EMPTY[name], after.get(name) or EMPTY[name])
            for name, label in LABELS.items()
            if event.action.endswith(".updated") and before.get(name) != after.get(name)
        ]
        if event.action.endswith(".created"):
            title = "Interval added"
        elif [name for name in LABELS if before.get(name) != after.get(name)] == ["valid_to"]:
            title = "End given" if before.get("valid_to") is None else "End moved"
        else:
            title = "Interval changed"
        entries.append(
            {
                "title": title,
                "action": event.action,
                "at": event.occurred_at,
                "actor": event.actor,
                "reason": event.reason,
                "changes": changes,
            }
        )
    return entries


def _identifier(interval):
    """An interval's title: its component and the animals it is for, "Hematocrit · Dog · Under 6
    months", the label the Which interval applies page prints."""
    return f"{interval.component.name} · {intervals.subject_label(interval)}"


def _band_order(band):
    """Alike subjects together, the widest first (catalog.intervals.specificity), then the
    narrower by age, sex and breed; within a subject, by first day."""
    return (
        intervals.specificity(band),
        band.age_from_days is not None,
        band.age_from_days or 0,
        band.age_under_days is None,
        band.age_under_days or 0,
        band.sex,
        band.breed.name if band.breed_id else "",
        band.valid_from,
        band.pk,
    )


def _bands(interval, day):
    """The intervals of `interval`'s component and species that are in use on `day` or not yet
    in use, `interval` among them when it has not ended, and the number that have ended (never
    in use included), all from one query. Each band: interval, subject (subject_label), label
    and tone of its status, current (it is `interval`)."""
    siblings = ReferenceInterval.objects.filter(
        component_id=interval.component_id, species_id=interval.species_id
    ).select_related("species", "breed", "unit")
    bands, ended = [], 0
    for band in sorted(siblings, key=_band_order):
        state, label = intervals.status(band, day)
        if state == "ended":
            ended += 1
            continue
        bands.append(
            {
                "interval": band,
                "subject": intervals.subject_label(band),
                "label": label,
                "tone": "success" if state == "in_use" else "info",
                "current": band.pk == interval.pk,
            }
        )
    return bands, ended


@transaction.non_atomic_requests  # one_reading opens its own transaction
@login_required
def interval_detail(request, pk):
    with one_reading():
        reader = reading_account(request)
        require_staff(reader)
        roles = menu_reading(request, reader)
        interval = get_object_or_404(
            ReferenceInterval.objects.select_related(
                "component__test", "species", "breed", "unit", "created_by"
            ),
            pk=pk,
        )
        day = intervals.today()
        bands, ended = _bands(interval, day)
        state, state_label = intervals.status(interval, day)
        list_params = return_list_params(request, IntervalFilter)
        context = {
            "page_title": _identifier(interval),
            "list_url": reverse("catalog:interval-list", query=list_params),
            # The list's filters travel on to the other bands, so their breadcrumb returns there.
            "list_query": urlencode(list_params),
            "interval": interval,
            "bands": bands,
            # The species as stored ("Dog"), as the facts and the title print it.
            "bands_title": (
                f"{interval.component.name} intervals for {interval.species.common_name}"
            ),
            "ended_count": ended,
            "interval_ended": state == "ended",
            "interval_never_in_use": state_label == "Never in use",
            "ended_url": reverse(
                "catalog:interval-list",
                query={
                    "component": interval.component_id,
                    "test": interval.component.test_id,
                    "species": interval.species_id,
                    "status": "ended",
                },
            ),
            "can_keep_catalog": bool(roles["user_roles"].intersection(KEEPER_ROLES)),
            "demo_notice": DEMO_NOTICE,
            "history": _history(interval),
            **roles,
        }
    return render(request, "catalog/interval_detail.html", context)


@login_required
def interval_create(request):
    require_catalog_keeper(request.user)
    initial = {}
    chosen = whole_number(request.GET.get("component"))
    prefilled = numeric_components().filter(pk=chosen).first() if chosen is not None else None
    if prefilled is not None:
        initial["component"] = component_value(prefilled)
    form = IntervalForm(
        request.POST if request.method == "POST" else None,
        initial=initial,
    )
    list_url = reverse("catalog:interval-list")
    if request.method == "POST" and form.is_valid():
        try:
            interval = intervals.create_interval(actor=request.user, **form.cleaned_data)
        except ValidationError as exc:
            _errors(form, exc)
        except DatabaseError as exc:
            if not _retryable(exc):
                raise
            form.add_error(None, SAVED_MEANWHILE)
        else:
            messages.success(request, "Reference interval added.")
            return redirect("catalog:interval-detail", pk=interval.pk)
    if form.is_bound and (
        form.claim_outdated or form.has_error("component", code=intervals.UNIT_CHANGED_CODE)
    ):
        # The person has now been told what the unit is (the form's check, or the service's
        # under its lock): the page draws the options and the claim again from one reading made
        # now (a unit may have changed during the save), so each label shows the wording its
        # claim names and the next save of the same numbers claims what was shown. Drawn again
        # for any other error, the page keeps the posted claim: a redraw never replaces a claim
        # silently.
        form.data = form.data.copy()
        form.data["units_shown"] = form.draw_offer()
    return render(
        request,
        "catalog/interval_form.html",
        {
            "page_title": "New reference interval",
            "submit_label": "Add interval",
            "form": form,
            "keep": "interval-new",
            "crumbs": [("Reference intervals", list_url), ("New reference interval", None)],
            "cancel_url": list_url,
        },
    )


@login_required
def interval_edit(request, pk):
    require_catalog_keeper(request.user)
    interval = get_object_or_404(
        ReferenceInterval.objects.select_related("component__test", "species", "breed", "unit"),
        pk=pk,
    )
    record_url = reverse("catalog:interval-detail", kwargs={"pk": interval.pk})
    form = IntervalEditForm(request.POST if request.method == "POST" else None, interval=interval)
    if request.method == "POST" and form.is_valid():
        data = {
            name: value
            for name, value in form.cleaned_data.items()
            if name in ("source", "valid_to") and not form.fields[name].disabled
        }
        try:
            intervals.update_interval(
                actor=request.user,
                interval_id=interval.pk,
                expected_revision=form.cleaned_data["expected_revision"],
                reason=form.cleaned_data["reason"],
                **data,
            )
        except ValidationError as exc:
            _errors(form, exc)
        except DatabaseError as exc:
            if not _retryable(exc):
                raise
            form.add_error(None, SAVED_MEANWHILE)
        else:
            messages.success(request, "Changes recorded with their reason.")
            return redirect(record_url)
    elif form.is_bound:
        current = ReferenceInterval.objects.filter(pk=interval.pk).values_list(
            "revision", flat=True
        )
        posted = whole_number(form.data.get("expected_revision"))
        if posted is not None and posted != current.first():
            form.add_error(None, intervals.INTERVAL_CHANGED)
    title = f"Edit interval: {interval.component.name}"
    return render(
        request,
        "catalog/interval_form.html",
        {
            "page_title": title,
            "submit_label": "Save changes",
            "form": form,
            "object": interval,
            "interval": interval,
            "demo_notice": DEMO_NOTICE,
            "crumbs": [
                ("Reference intervals", reverse("catalog:interval-list")),
                (_identifier(interval), record_url),
                ("Edit", None),
            ],
            "cancel_url": record_url,
        },
    )


@transaction.non_atomic_requests
@login_required
def interval_preview(request):
    with one_reading():
        reader = reading_account(request)
        require_staff(reader)
        roles = menu_reading(request, reader)
        asked = bool(request.GET)
        form = IntervalPreviewForm(request.GET if asked else None)
        rows, subject = [], None
        if asked and form.is_valid():
            data = form.cleaned_data
            age_days = (
                age_in_days(data["age"], data["age_unit"]) if data.get("age") is not None else None
            )
            subject = {
                "test": data["test"],
                "species": data["species"],
                "sex": data["sex"],
                "age_days": age_days,
                "breed": data["breed"],
                "on": data["on"],
            }
            # Retired components too, marked: the selector still answers for them on a past day.
            components = (
                Component.objects.filter(test=data["test"], kind=ResultKind.NUMERIC)
                .select_related("unit")
                .order_by("-is_active", "order", "code", "pk")
            )
            for component in components:
                found = intervals.applicable_intervals(
                    component,
                    species=data["species"],
                    sex=data["sex"] or None,
                    age_days=age_days,
                    breed=data["breed"],
                    on=data["on"],
                )
                rows.append(
                    {
                        "component": component,
                        "label": component_label(component)
                        + ("" if component.is_active else " (retired)"),
                        "applies": found[0] if found else None,
                        "passed_over": found[1:],
                    }
                )
        context = {
            "page_title": "Which interval applies",
            "form": form,
            "asked": asked,
            "subject": subject,
            "rows": rows,
            "any_demo": any(
                shown.is_demo
                for row in rows
                for shown in ([row["applies"]] if row["applies"] else []) + list(row["passed_over"])
            ),
            "demo_notice": DEMO_NOTICE,
            "list_url": reverse("catalog:interval-list"),
            **roles,
        }
    return render(request, "catalog/interval_preview.html", context)
