"""Staff pages of antimicrobial susceptibility breakpoints and organism groups: the lists, a
record's page with its history, and the forms that add a breakpoint, end one, and add or change a
group. Every staff role reads; KEEPER_ROLES change (catalog.breakpoints checks again, on the
account as it holds it). Every page that shows a demonstration breakpoint says so."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import DatabaseError, transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse

from accounts.roles import require_staff
from core.concurrency import one_reading, reading_account
from core.lab_profile_views import menu_reading
from core.lists import list_response, return_list_params
from core.models import AuditEvent

from . import breakpoints
from .breakpoint_forms import (
    BreakpointFilter,
    BreakpointForm,
    EndBreakpointForm,
    GroupFilter,
    OrganismGroupEditForm,
    OrganismGroupForm,
)
from .breakpoint_models import Breakpoint, OrganismGroup
from .contention import answer_contention
from .permissions import KEEPER_ROLES, can_keep_catalog, require_catalog_keeper

DEMO_NOTICE = (
    "Demonstration values: invented for the public demonstration. They are not the breakpoints "
    "of any published table and must not be used to interpret results."
)
TITLE = "Breakpoints"
GROUPS_TITLE = "Organism groups"


def _errors(form, exc):
    if hasattr(exc, "message_dict"):
        for name, errors in exc.message_dict.items():
            form.add_error(name if name in form.fields else None, errors)
    else:
        form.add_error(None, exc)


def _history(obj, titles):
    events = (
        AuditEvent.objects.filter(object_type=obj._meta.label_lower, object_id=str(obj.pk))
        .select_related("actor")
        .order_by("occurred_at", "pk")
    )
    return [
        {
            "title": titles.get(event.action.rpartition(".")[2], "Changed"),
            "action": event.action,
            "at": event.occurred_at,
            "actor": event.actor,
            "reason": event.reason,
            "changes": [],
        }
        for event in events
    ]


# --- Breakpoints ---------------------------------------------------------------------------------


def _refine(queryset, cleaned):
    status = cleaned.get("status")
    if status == "ended":
        queryset = queryset.filter(is_active=False)
    elif status != "all":
        queryset = queryset.filter(is_active=True)
    return queryset


@login_required
def breakpoint_list(request):
    require_staff(request.user)
    return list_response(
        request,
        queryset=Breakpoint.objects.select_related(
            "drug", "species", "organism_group", "body_site"
        ),
        columns={
            "drug": "drug__label",
            "measure": "measure",
            "species": "species__common_name",
            "group": "organism_group__name",
            "site": "body_site__name",
            "document": "document",
        },
        default_sort="drug",
        form_class=BreakpointFilter,
        search_fields=(
            "drug__label",
            "drug__code",
            "organism_group__name",
            "document",
            "edition",
        ),
        filter_fields={"species": "species", "measure": "measure"},
        template="catalog/breakpoint_list.html",
        title=TITLE,
        placeholder="Drug, organism group, document or edition",
        inline=("status", "species", "measure"),
        extra={"can_keep_catalog": can_keep_catalog(request.user), "demo_notice": DEMO_NOTICE},
        refine=_refine,
    )


@transaction.non_atomic_requests
@login_required
def breakpoint_detail(request, pk):
    with one_reading():
        reader = reading_account(request)
        require_staff(reader)
        roles = menu_reading(request, reader)
        row = get_object_or_404(
            Breakpoint.objects.select_related(
                "drug__choice_list",
                "species",
                "organism_group",
                "body_site",
                "created_by",
                "ended_by",
            ),
            pk=pk,
        )
        context = {
            "page_title": f"{row.drug.label} · {row.species.common_name}",
            "row": row,
            "list_url": reverse(
                "catalog:breakpoint-list", query=return_list_params(request, BreakpointFilter)
            ),
            "can_keep_catalog": bool(roles["user_roles"].intersection(KEEPER_ROLES)),
            "demo_notice": DEMO_NOTICE,
            "history": _history(row, {"created": "Breakpoint added", "ended": "Breakpoint ended"}),
            **roles,
        }
    return render(request, "catalog/breakpoint_detail.html", context)


@login_required
def breakpoint_create(request):
    require_catalog_keeper(request.user)
    form = BreakpointForm(request.POST if request.method == "POST" else None)
    list_url = reverse("catalog:breakpoint-list")
    if request.method == "POST" and form.is_valid():
        try:
            row = breakpoints.create_breakpoint(actor=request.user, **form.cleaned_data)
        except ValidationError as exc:
            _errors(form, exc)
        except DatabaseError as exc:
            answer_contention(form, exc)
        else:
            messages.success(request, "Breakpoint added.")
            return redirect("catalog:breakpoint-detail", pk=row.pk)
    title = "New breakpoint"
    return render(
        request,
        "core/record_form.html",
        {
            "page_title": title,
            "submit_label": "Create breakpoint",
            "form": form,
            "keep": "breakpoint-new",
            "crumbs": [(TITLE, list_url), (title, None)],
            "cancel_url": list_url,
        },
    )


@login_required
def breakpoint_end(request, pk):
    require_catalog_keeper(request.user)
    row = get_object_or_404(Breakpoint.objects.select_related("drug", "species"), pk=pk)
    record_url = reverse("catalog:breakpoint-detail", kwargs={"pk": row.pk})
    if not row.is_active:
        messages.error(request, breakpoints.ALREADY_ENDED)
        return redirect(record_url)
    form = EndBreakpointForm(
        request.POST if request.method == "POST" else None,
        initial={"expected_revision": row.revision},
    )
    if request.method == "POST" and form.is_valid():
        try:
            breakpoints.end_breakpoint(
                actor=request.user, breakpoint_id=row.pk, **form.cleaned_data
            )
        except ValidationError as exc:
            _errors(form, exc)
        except DatabaseError as exc:
            answer_contention(form, exc)
        else:
            messages.success(request, "Breakpoint ended. Results already saved keep their copy.")
            return redirect(record_url)
    name = f"{row.drug.label} · {row.species.common_name}"
    return render(
        request,
        "catalog/breakpoint_end.html",
        {
            "page_title": "End breakpoint",
            "submit_label": "End breakpoint",
            "form": form,
            "row": row,
            "crumbs": [
                (TITLE, reverse("catalog:breakpoint-list")),
                (name, record_url),
                ("End breakpoint", None),
            ],
            "cancel_url": record_url,
        },
    )


# --- Organism groups -----------------------------------------------------------------------------


@login_required
def group_list(request):
    require_staff(request.user)
    return list_response(
        request,
        queryset=OrganismGroup.objects.prefetch_related("members"),
        columns={"name": "name", "code": "code", "is_active": "is_active"},
        default_sort="name",
        form_class=GroupFilter,
        search_fields=("name", "code", "members__label"),
        filter_fields={},
        template="catalog/organism_group_list.html",
        title=GROUPS_TITLE,
        placeholder="Name, code or member",
        inline=("active",),
        extra={"can_keep_catalog": can_keep_catalog(request.user)},
    )


@transaction.non_atomic_requests
@login_required
def group_detail(request, pk):
    with one_reading():
        reader = reading_account(request)
        require_staff(reader)
        roles = menu_reading(request, reader)
        group = get_object_or_404(OrganismGroup.objects.select_related("created_by"), pk=pk)
        context = {
            "page_title": group.name,
            "group": group,
            "members": list(group.members.select_related("choice_list").order_by("label", "pk")),
            "breakpoints": list(
                group.breakpoints.filter(is_active=True).select_related("drug", "species")
            ),
            "list_url": reverse(
                "catalog:organism-group-list", query=return_list_params(request, GroupFilter)
            ),
            "can_keep_catalog": bool(roles["user_roles"].intersection(KEEPER_ROLES)),
            "history": _history(group, {"created": "Group added", "updated": "Group changed"}),
            **roles,
        }
    return render(request, "catalog/organism_group_detail.html", context)


@login_required
def group_create(request):
    require_catalog_keeper(request.user)
    form = OrganismGroupForm(request.POST if request.method == "POST" else None)
    list_url = reverse("catalog:organism-group-list")
    if request.method == "POST" and form.is_valid():
        try:
            group = breakpoints.create_group(
                actor=request.user,
                code=form.cleaned_data["code"],
                name=form.cleaned_data["name"],
                members=form.cleaned_data["members"],
                reason=form.cleaned_data["reason"],
            )
        except ValidationError as exc:
            _errors(form, exc)
        except DatabaseError as exc:
            answer_contention(form, exc)
        else:
            messages.success(request, f"{group.name} added.")
            return redirect("catalog:organism-group-detail", pk=group.pk)
    title = "New organism group"
    return render(
        request,
        "core/record_form.html",
        {
            "page_title": title,
            "submit_label": "Create organism group",
            "form": form,
            "keep": "organism-group-new",
            "crumbs": [(GROUPS_TITLE, list_url), (title, None)],
            "cancel_url": list_url,
        },
    )


@login_required
def group_edit(request, pk):
    require_catalog_keeper(request.user)
    group = get_object_or_404(OrganismGroup, pk=pk)
    name = group.name
    record_url = reverse("catalog:organism-group-detail", kwargs={"pk": group.pk})
    form = OrganismGroupEditForm(
        request.POST if request.method == "POST" else None,
        instance=group,
        initial={"expected_revision": group.revision},
    )
    if request.method == "POST" and form.is_valid():
        try:
            breakpoints.update_group(
                actor=request.user,
                group_id=group.pk,
                expected_revision=form.cleaned_data["expected_revision"],
                reason=form.cleaned_data["reason"],
                name=form.cleaned_data["name"],
                members=form.cleaned_data["members"],
                is_active=form.cleaned_data["is_active"],
            )
        except ValidationError as exc:
            _errors(form, exc)
        except DatabaseError as exc:
            answer_contention(form, exc)
        else:
            messages.success(request, "Changes recorded with their reason.")
            return redirect(record_url)
    return render(
        request,
        "core/record_form.html",
        {
            "page_title": f"Edit {name}",
            "submit_label": "Save changes",
            "form": form,
            "object": group,
            "keep": "organism-group-edit",
            "keep_id": group.pk,
            "inactive_notice": "This group is retired. Its breakpoints apply to no new result.",
            "crumbs": [
                (GROUPS_TITLE, reverse("catalog:organism-group-list")),
                (name, record_url),
                ("Edit", None),
            ],
            "cancel_url": record_url,
        },
    )
