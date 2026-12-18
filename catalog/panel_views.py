"""Staff pages of panels: the Panels list, a panel's page with its tests, revisions and history, a
revision as it was frozen, and the forms that add and change a panel. Every staff role reads;
KEEPER_ROLES change (catalog.panels checks again, on the account as it holds it)."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import DatabaseError, transaction
from django.db.models import Count, Exists, IntegerField, OuterRef, Subquery
from django.db.models.functions import Coalesce
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse

from accounts.roles import require_staff
from animals.models import Species
from core.concurrency import one_reading, reading_account
from core.lab_profile_views import menu_reading
from core.lists import list_response, return_list_params
from core.models import AuditEvent

from . import panels
from .contention import answer_contention
from .lab_test_views import _entries, _errors, _Names, _render_kept, _stale
from .methods import method_refusals
from .models import Component, Test
from .panel_forms import PanelEditForm, PanelFilter, PanelForm
from .panel_models import Panel
from .permissions import KEEPER_ROLES, can_keep_catalog, require_catalog_keeper

RETIRED_PANEL = (
    "This panel is retired. Orders already made from it keep it, and it is not offered for new "
    "orders."
)
# Why a test of the panel takes no new order (accessions.orders refuses the whole panel).
REFUSED = "orders of this panel are refused until it is removed or reactivated"
PANEL_COLUMNS = {
    "name": "name",
    "code": "code",
    "tests": "test_count",
    "is_active": "is_active",
}
# How the history names a recorded field, in the order shown.
PANEL_LABELS = {
    "name": "Name",
    "tests": "Tests it orders",
    "species": "Offered for species",
    "is_active": "Active",
}


class _PanelNames(_Names):
    """What a panel's history shows for a recorded id: a test's or a species' name, read once for
    every id the history names."""

    def __init__(self, events):
        wanted = {"tests": set(), "species": set()}
        for event in events:
            for state in (event.before or {}, event.after or {}):
                for name, ids in wanted.items():
                    if isinstance(state.get(name), list):
                        ids.update(state[name])
        self.records = {
            "tests": Test.objects.in_bulk(wanted["tests"]),
            "species": Species.objects.in_bulk(wanted["species"]),
        }


def _panel_history(panel):
    events = list(
        AuditEvent.objects.filter(object_type="catalog.panel", object_id=str(panel.pk))
        .select_related("actor")
        .order_by("occurred_at", "pk")
    )

    def title(event):
        made = (event.after or {}).get("panel_revision")
        suffix = f" (revision {made})" if made else ""
        return {"panel.created": "Panel added", "panel.updated": "Panel changed"}.get(
            event.action, event.action
        ) + suffix

    return _entries(events, lambda event: PANEL_LABELS, title, names_for=_PanelNames)


def _test_count():
    count = (
        Panel.tests.through.objects.filter(panel_id=OuterRef("pk"))
        .order_by()
        .values("panel_id")
        .annotate(total=Count("pk"))
        .values("total")
    )
    return Coalesce(Subquery(count, output_field=IntegerField()), 0)


def _refine_panels(queryset, cleaned):
    if cleaned.get("species"):
        named = Panel.species.through.objects.filter(panel_id=OuterRef("pk"))
        queryset = queryset.filter(
            ~Exists(named) | Exists(named.filter(species_id=cleaned["species"].pk))
        )
    # A search that matches several tests of one panel lists the panel once.
    return queryset.distinct()


@login_required
def panel_list(request):
    require_staff(request.user)
    queryset = Panel.objects.prefetch_related("species").annotate(test_count=_test_count())
    return list_response(
        request,
        queryset=queryset,
        columns=PANEL_COLUMNS,
        default_sort="name",
        form_class=PanelFilter,
        search_fields=("name", "code", "tests__name", "tests__code"),
        filter_fields={},
        template="catalog/panel_list.html",
        title="Panels",
        placeholder="Name, code or test",
        inline=("species", "active"),
        extra={"can_keep_catalog": can_keep_catalog(request.user)},
        refine=_refine_panels,
    )


def _held_back(test):
    """Why `test` (with its section read along and `reporting` annotated) takes no new order, or
    ""."""
    if not test.is_active:
        return "Retired"
    if not test.reporting:
        return "Reports nothing"
    if not test.section.is_active:
        return "Its section is retired"
    return ""


@transaction.non_atomic_requests  # one_reading opens its own transaction
@login_required
def panel_detail(request, pk):
    # One reading for the access check and the whole page: the facts, the tests, the revisions and
    # the history agree.
    with one_reading():
        reader = reading_account(request)
        require_staff(reader)
        roles = menu_reading(request, reader)
        panel = get_object_or_404(Panel.objects.select_related("current_revision"), pk=pk)
        tests = list(
            panel.tests.select_related("section", "current_revision")
            .annotate(
                reporting=Exists(Component.objects.filter(test_id=OuterRef("pk"), is_active=True))
            )
            .order_by("name", "pk")
        )
        blocked = method_refusals(tests)
        for test in tests:
            test.held_back = _held_back(test)
            test.method_refusal = blocked.get(test.pk, "")
        context = {
            "page_title": panel.name,
            "list_url": reverse(
                "catalog:panel-list", query=return_list_params(request, PanelFilter)
            ),
            "panel": panel,
            "species": list(panel.species.order_by("common_name")),
            "tests": tests,
            "refused": REFUSED,
            "revisions": list(panel.revisions.select_related("created_by").order_by("-number")),
            "can_keep_catalog": bool(roles["user_roles"].intersection(KEEPER_ROLES)),
            "retired_notice": RETIRED_PANEL,
            "history": _panel_history(panel),
            **roles,
        }
    return render(request, "catalog/panel_detail.html", context)


@transaction.non_atomic_requests
@login_required
def panel_revision(request, pk, number):
    with one_reading():
        reader = reading_account(request)
        require_staff(reader)
        roles = menu_reading(request, reader)
        panel = get_object_or_404(Panel, pk=pk)
        revision = panel.revisions.select_related("created_by").filter(number=number).first()
        if revision is None:
            raise Http404("No such revision.")
        context = {
            "page_title": f"{panel.name}, revision {revision.number}",
            "panel": panel,
            "revision": revision,
            "frozen": revision.content,
            "in_force": panel.current_revision_id == revision.pk,
            "revision_label": f"Revision {revision.number}",
            "panel_url": reverse("catalog:panel-detail", kwargs={"pk": panel.pk}),
            **roles,
        }
    return render(request, "catalog/panel_revision.html", context)


@login_required
def panel_create(request):
    require_catalog_keeper(request.user)
    form = PanelForm(request.POST if request.method == "POST" else None)
    list_url = reverse("catalog:panel-list")
    if request.method == "POST" and form.is_valid():
        try:
            panel = panels.create_panel(actor=request.user, **form.values())
        except ValidationError as exc:
            _errors(form, exc)
        except DatabaseError as exc:
            answer_contention(form, exc)
        else:
            messages.success(request, f"{panel.name} added.")
            return redirect("catalog:panel-detail", pk=panel.pk)
    return _render_kept(
        request,
        "catalog/record_form.html",
        {
            "page_title": "New panel",
            "submit_label": "Create panel",
            "form": form,
            "keep": "panel-new",
            "crumbs": [("Panels", list_url), ("New panel", None)],
            "cancel_url": list_url,
        },
    )


@login_required
def panel_edit(request, pk):
    require_catalog_keeper(request.user)
    panel = get_object_or_404(Panel, pk=pk)
    # Read before validation, which copies the input onto the instance.
    name, code = panel.name, panel.code
    record_url = reverse("catalog:panel-detail", kwargs={"pk": panel.pk})
    form = PanelEditForm(
        request.POST if request.method == "POST" else None,
        instance=panel,
        initial={"expected_revision": panel.revision},
    )
    if request.method == "POST" and form.is_valid():
        try:
            panels.update_panel(actor=request.user, panel_id=panel.pk, **form.values())
        except ValidationError as exc:
            _errors(form, exc)
        except DatabaseError as exc:
            answer_contention(form, exc)
        else:
            messages.success(request, "Changes recorded with their reason.")
            return redirect(record_url)
    elif form.is_bound:
        _stale(form, Panel, panel.pk, panels.PANEL_CHANGED)
    return _render_kept(
        request,
        "catalog/record_form.html",
        {
            "page_title": f"Edit {name}",
            "submit_label": "Save changes",
            "form": form,
            "object": panel,
            "code": code,
            "noun": "panel",
            "inactive_notice": RETIRED_PANEL,
            "keep": "panel-edit",
            "keep_id": panel.pk,
            "crumbs": [
                ("Panels", reverse("catalog:panel-list")),
                (name, record_url),
                ("Edit", None),
            ],
            "cancel_url": record_url,
        },
    )
