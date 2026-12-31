"""Staff pages for ordered tests: the Orders panel on an accession's page and on a specimen's page,
ordering tests on a specimen, ordering a panel on one, an order's page with its history, cancelling
an order, and the sections' worklists.

Every staff role reads; ORDER_ROLES order tests on an accepted specimen of an open accession and
CANCEL_ROLES cancel an order before it has results (accessions.orders checks again, on the account
as it holds it). A client portal account is refused every page here.
"""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import OperationalError, transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext, gettext_noop

from accounts.roles import require_staff
from catalog.models import Section
from core.concurrency import one_reading, reading_account
from core.ids import whole_number
from core.lab_profile_views import menu_reading
from core.lists import list_response
from core.models import AuditEvent
from core.panels import page_panels
from turnaround.selectors import order_deadline

from .models import Priority, Status
from .official import report_forms
from .order_forms import CancelOrderForm, OrderPanelForm, OrderTestsForm, WorklistFilter
from .order_models import OrderedTest
from .order_permissions import (
    CANCEL_ROLES,
    ORDER_ROLES,
    require_order_canceller,
    require_orderer,
)
from .order_selectors import (
    accession_orders,
    days_since_receipt,
    order_for_entry,
    section_worklist,
    specimen_orders,
    worklist_sections,
)
from .orders import (
    ALREADY_CANCELLED,
    CANCELLED_ACCESSION,
    CONFLICT,
    HAS_RESULTS,
    ORDER_CHANGED,
    cancel_order,
    order_tests,
)
from .orders import order_panel as order_panel_tests
from .specimen_models import Specimen
from .specimen_selectors import orderable_specimens
from .specimens import is_conflict
from .wording import worded_open_orders

# Said on a specimen's page, which is translated (core.language).
NOT_TESTABLE = gettext_noop("Tests are ordered only on an accepted specimen.")


def _errors(form, exc, rename=None):
    if hasattr(exc, "message_dict"):
        for name, errors in exc.message_dict.items():
            name = (rename or {}).get(name, name)
            form.add_error(name if name in form.fields else None, errors)
    else:
        form.add_error(None, exc)


def _call(form, service, rename=None, **kwargs):
    """Run `service`; a refusal goes on `form` with what was typed kept (on the field `rename`
    maps the service's key to, if any), and so does a deadlock or serialization failure
    PostgreSQL raised (nothing was saved). Returns the result or None."""
    try:
        return service(**kwargs)
    except ValidationError as exc:
        _errors(form, exc, rename)
    except OperationalError as exc:
        if not is_conflict(exc):
            raise
        form.add_error(None, CONFLICT)
    return None


def _render_kept(request, template, context):
    """Render a form page that gives back recovered typing (accounts.kept, `keep`) in one
    transaction with taking the copy."""
    with transaction.atomic():
        return render(request, template, context)


def _stale(form, model, pk, message):
    """A form refused by its own checks, on a page drawn before another change to the record:
    say so first (read now, after the form's checks)."""
    current = model.objects.filter(pk=pk).values_list("revision", flat=True).first()
    posted = whole_number(form.data.get("expected_revision"))
    if posted is not None and posted != current:
        form.add_error(None, message)


def _accession_url(accession):
    return reverse("accessions:detail", kwargs={"pk": accession.pk}) + "#orders-heading"


# --- Panels on the accession's and the specimen's pages ----------------------------------------


def order_panel(accession, roles):
    """The accession page's Orders panel, read in the page's reading (accessions.views calls this
    inside its one_reading): every order by specimen, the specimens that may take tests, and
    whether the reader may order or cancel."""
    held = roles["user_roles"]
    open_ = not accession.is_cancelled
    return {
        "orders": list(accession_orders(accession)),
        "orderable_specimens": list(orderable_specimens(accession)) if open_ else [],
        "can_order": open_ and bool(held.intersection(ORDER_ROLES)),
        "can_cancel_orders": open_ and bool(held.intersection(CANCEL_ROLES)),
    }


def specimen_order_panel(specimen, roles):
    """The specimen page's Orders panel, read in the page's reading: the specimen's orders, and
    whether the reader may order on it."""
    held = roles["user_roles"]
    testable = (
        not specimen.accession.is_cancelled
        and orderable_specimens(specimen.accession).filter(pk=specimen.pk).exists()
    )
    return {
        "orders": list(specimen_orders(specimen)),
        "can_order": testable and bool(held.intersection(ORDER_ROLES)),
        "can_cancel_orders": not specimen.accession.is_cancelled
        and bool(held.intersection(CANCEL_ROLES)),
    }


# --- History ------------------------------------------------------------------------------------


def status_followed(before, after, marked=()):
    """The accession history's changes and detail for an accession.status_followed event.

    The stored cause names the specimen by its plain identifier, always as its last words ("... on
    26-000123-1.2": accessions.orders and results.services write it so). When that identifier is
    one of `marked`, the accession's demonstration specimens, the page shows it with its label;
    the stored text is not changed."""
    shown = [
        Status(state["status"]).label if state.get("status") else "" for state in (before, after)
    ]
    detail = after.get("cause") or None
    if detail:
        named = next((code for code in marked if detail.endswith(f" on {code}")), None)
        if named is not None:
            detail = f"{detail} (demonstration)"
    return [("Status", *shown)], detail


TITLES = {
    "orderedtest.source_changed": "Reopened to check a changed report",
    "orderedtest.run_rejected": "Taken off a rejected run",
    "orderedtest.run_removed": "Taken off a run before its acceptance",
    "orderedtest.ordered": "Test ordered",
    "orderedtest.cancelled": "Order cancelled",
}


def _order_history(order):
    events = list(
        AuditEvent.objects.filter(object_type="accessions.orderedtest", object_id=str(order.pk))
        .select_related("actor")
        .order_by("occurred_at", "pk")
    )
    entries = []
    for event in events:
        after = event.after or {}
        detail = None
        if event.action == "orderedtest.ordered":
            priority = Priority(after["priority"]).label if after.get("priority") else ""
            detail = (
                f"{after.get('test_name')} ({after.get('test_code')}), revision "
                f"{after.get('test_revision')}, on {order.specimen.display_code}: {priority}."
            )
            if order.is_add_on:
                local = timezone.localtime(order.add_on.requested_at)
                detail += (
                    f" Add-on requested by {order.add_on.requester} via "
                    f"{order.add_on.get_channel_display().lower()} on {local:%Y-%m-%d %H:%M:%S %Z}."
                    " The person placing the order confirmed enough specimen remained."
                )
            if after.get("outside_rule"):
                detail += f" Outside the catalog's rule: {after.get('outside_reason')}"
        entries.append(
            {
                "title": TITLES.get(event.action, event.action),
                "action": event.action,
                "at": event.occurred_at,
                "actor": event.actor,
                "reason": event.reason,
                "changes": [],
                "detail": detail,
            }
        )
    return entries


# --- Order pages --------------------------------------------------------------------------------


def _order_specimen(pk):
    return get_object_or_404(
        Specimen.objects.select_related(
            "accession", "subject__animal", "subject__species", "specimen_type"
        ),
        pk=pk,
    )


@transaction.non_atomic_requests  # the page is drawn in its own reading (one_reading)
@login_required
def order_add(request, pk):
    require_orderer(request.user)
    form = None
    if request.method == "POST":
        specimen = _order_specimen(pk)
        if specimen.accession.is_cancelled:
            messages.error(request, gettext(CANCELLED_ACCESSION))
            return redirect("accessions:specimen-detail", pk=specimen.pk)
        form = OrderTestsForm(request.POST, specimen=specimen)
        if form.is_valid():
            orders = _call(
                form, order_tests, actor=request.user, specimen_id=specimen.pk, **form.values()
            )
            if orders is not None:
                codes = ", ".join(order.test_code for order in orders)
                messages.success(request, f"Ordered on {specimen.display_code}: {codes}.")
                return redirect("accessions:detail", pk=specimen.accession_id)
    # What the page shows and what its claim vouches for come from this one reading (rule 30),
    # and recovered typing is taken in it (accounts.kept).
    with one_reading():
        require_orderer(reading_account(request))
        specimen = _order_specimen(pk)
        accession = specimen.accession
        specimen_url = reverse("accessions:specimen-detail", kwargs={"pk": specimen.pk})
        if form is None:
            if accession.is_cancelled:
                messages.error(request, gettext(CANCELLED_ACCESSION))
                return redirect(specimen_url)
            if not specimen.is_testable:
                messages.error(request, gettext(NOT_TESTABLE))
                return redirect(specimen_url)
            form = OrderTestsForm(specimen=specimen)
        form.offer(specimen)
        return render(
            request,
            "accessions/order_form.html",
            {
                "page_title": f"Order tests on {specimen.display_code}",
                "submit_label": "Order tests",
                "form": form,
                "accession": accession,
                "specimen": specimen,
                "keep": "order-add",
                "keep_id": specimen.pk,
                "crumbs": [
                    ("Accessions", reverse("accessions:list")),
                    (accession.number, _accession_url(accession)),
                    (specimen.display_code, specimen_url),
                    ("Order tests", None),
                ],
                "cancel_url": specimen_url,
            },
        )


@transaction.non_atomic_requests  # the page is drawn in its own reading (one_reading)
@login_required
def order_panel_add(request, pk):
    """Order every test of one panel on a specimen, as order_add orders tests."""
    require_orderer(request.user)
    form = None
    if request.method == "POST":
        specimen = _order_specimen(pk)
        if specimen.accession.is_cancelled:
            messages.error(request, gettext(CANCELLED_ACCESSION))
            return redirect("accessions:specimen-detail", pk=specimen.pk)
        form = OrderPanelForm(request.POST, specimen=specimen)
        if form.is_valid():
            orders = _call(
                form,
                order_panel_tests,
                rename={"tests": "panel"},
                actor=request.user,
                specimen_id=specimen.pk,
                **form.values(),
            )
            if orders is not None:
                codes = ", ".join(order.test_code for order in orders)
                first = orders[0]
                messages.success(
                    request,
                    f"Ordered {first.panel_name} ({first.panel_code}) on "
                    f"{specimen.display_code}: {codes}.",
                )
                return redirect("accessions:detail", pk=specimen.accession_id)
    # What the page shows and what its claim vouches for come from this one reading (rule 30),
    # and recovered typing is taken in it (accounts.kept).
    with one_reading():
        require_orderer(reading_account(request))
        specimen = _order_specimen(pk)
        accession = specimen.accession
        specimen_url = reverse("accessions:specimen-detail", kwargs={"pk": specimen.pk})
        if form is None:
            if accession.is_cancelled:
                messages.error(request, gettext(CANCELLED_ACCESSION))
                return redirect(specimen_url)
            if not specimen.is_testable:
                messages.error(request, gettext(NOT_TESTABLE))
                return redirect(specimen_url)
            form = OrderPanelForm(specimen=specimen)
        form.offer(specimen)
        return render(
            request,
            "accessions/order_panel_form.html",
            {
                "page_title": f"Order a panel on {specimen.display_code}",
                "submit_label": "Order panel",
                "form": form,
                "accession": accession,
                "specimen": specimen,
                "keep": "order-panel",
                "keep_id": specimen.pk,
                "crumbs": [
                    ("Accessions", reverse("accessions:list")),
                    (accession.number, _accession_url(accession)),
                    (specimen.display_code, specimen_url),
                    ("Order a panel", None),
                ],
                "cancel_url": specimen_url,
            },
        )


@transaction.non_atomic_requests  # one_reading opens its own transaction
@login_required
def order_detail(request, pk):
    # One reading for the access check and the whole page: the facts and the history agree.
    with one_reading():
        reader = reading_account(request)
        require_staff(reader)
        roles = menu_reading(request, reader)
        entry = order_for_entry(pk)
        if entry is None:
            return render(request, "404.html", status=404)
        order = entry.order
        accession = order.accession
        held = roles["user_roles"]
        context = {
            "page_title": f"{order.test_name} on {order.specimen.display_code}",
            "order": order,
            "official": report_forms([order]).get(order.pk),
            "ordered_method": order.test_revision.method,
            "components": entry.components,
            "accession": accession,
            "accession_url": _accession_url(accession),
            "days_waiting": days_since_receipt(accession),
            "deadline": order_deadline(reader, order),
            "crumbs": [
                ("Accessions", reverse("accessions:list")),
                (accession.number, _accession_url(accession)),
                (
                    order.specimen.display_code,
                    reverse("accessions:specimen-detail", kwargs={"pk": order.specimen_id}),
                ),
                (order.test_code, None),
            ],
            "can_cancel": not accession.is_cancelled
            and order.is_cancellable
            and bool(held.intersection(CANCEL_ROLES)),
            "cancelled_notice": CANCELLED_ACCESSION,
            "history": _order_history(order),
            **page_panels("accessions.order", order, roles),  # later apps' panels
            **roles,
        }
    return render(request, "accessions/order_detail.html", context)


@login_required
def order_cancel(request, pk):
    require_order_canceller(request.user)
    order = get_object_or_404(
        OrderedTest.objects.select_related("accession", "specimen", "test_revision"), pk=pk
    )
    record_url = reverse("accessions:order-detail", kwargs={"pk": order.pk})
    if order.accession.is_cancelled:
        messages.error(request, CANCELLED_ACCESSION)
        return redirect(record_url)
    if request.method != "POST" and not order.is_cancellable:
        messages.error(request, ALREADY_CANCELLED if order.is_cancelled else HAS_RESULTS)
        return redirect(record_url)
    form = CancelOrderForm(request.POST if request.method == "POST" else None, order=order)
    if request.method == "POST" and form.is_valid():
        done = _call(
            form,
            cancel_order,
            actor=request.user,
            order_id=order.pk,
            expected_revision=form.cleaned_data["expected_revision"],
            reason=form.cleaned_data["reason"],
        )
        if done is not None:
            messages.success(
                request, f"{done.test_code} on {done.specimen.display_code} cancelled."
            )
            return redirect(record_url)
    elif form.is_bound:
        _stale(form, OrderedTest, order.pk, ORDER_CHANGED)
    return _render_kept(
        request,
        "accessions/order_cancel_form.html",
        {
            "page_title": f"Cancel {order.test_code} on {order.specimen.display_code}",
            "submit_label": "Cancel order",
            "form": form,
            "order": order,
            "keep": "order-cancel",
            "keep_id": order.pk,
            "crumbs": [
                ("Accessions", reverse("accessions:list")),
                (order.accession.number, _accession_url(order.accession)),
                (order.test_code, record_url),
                ("Cancel", None),
            ],
            "cancel_url": record_url,
        },
    )


# --- Worklists ----------------------------------------------------------------------------------


@login_required
def worklist_index(request):
    require_staff(request.user)
    return render(
        request,
        "accessions/worklist_index.html",
        {"page_title": gettext("Worklists"), "sections": worklist_sections()},
    )


WORKLIST_COLUMNS = {
    "queue": "queue",
    "accession": "accession__number",
    "received": "accession__received_at",
    "specimen": "specimen_order",
    "test": "frozen_test",  # the name and code ordered, as the column shows them
    "priority": "priority",
}


def _refine_worklist(queryset, cleaned):
    text = (cleaned.get("q") or "").strip()
    if text:
        queryset = queryset.filter(
            Q(accession__number__icontains=text)
            | Q(specimen__code__icontains=text)
            | Q(specimen__subject__animal__number__icontains=text)
            | Q(specimen__subject__animal__name__icontains=text)
            | Q(specimen__subject__amended_name__icontains=text)
            | Q(specimen__subject__group_snapshot__name__icontains=text)
            | Q(specimen__subject__group_snapshot__number__icontains=text)
            | Q(specimen__subject__pool__reference__icontains=text)
            | Q(frozen_code__icontains=text)
            | Q(frozen_name__icontains=text)
            | Q(test__code__icontains=text)
            | Q(test__name__icontains=text)
        )
    if cleaned.get("outside") == "yes":
        queryset = queryset.filter(outside_rule=True)
    return queryset


@login_required
def worklist(request, pk):
    require_staff(request.user)
    section = get_object_or_404(Section, pk=pk)
    return list_response(
        request,
        queryset=section_worklist(section),
        columns=WORKLIST_COLUMNS,
        default_sort="queue",
        form_class=WorklistFilter,
        search_fields=(),  # _refine_worklist: accession, specimen, animal and test
        filter_fields={"priority": "priority"},
        template="accessions/worklist.html",
        title=gettext("%(section)s worklist") % {"section": section.name},
        placeholder=gettext("Accession, specimen, animal, group, pool or test"),
        inline=("priority", "outside"),
        extra={"section": section},
        refine=_refine_worklist,
        page_rows=worded_open_orders,
    )
