"""The Results panels the accession's page and the order's page show (core.panels names these):
each order's lines with their values and flags, and links to enter them. Called inside the page's
one reading, so the panel agrees with the rest of the page."""

from django.urls import reverse

from accessions.order_models import OrderedTest, OrderStatus
from authorizations.permissions import covered

from . import display
from .bulk import available_columns
from .case_selectors import can_open
from .permissions import ENTRY_ROLES
from .selectors import accession_results, order_results


def _summary(lines):
    entered = sum(1 for line in lines if line.result is not None)
    flagged = [
        f"{line.component.code} {display.flag_label(line.result)[:1].lower()}"
        f"{display.flag_label(line.result)[1:]}"
        for line in lines
        if line.result is not None and line.result.flag
    ]
    critical = [
        f"{line.component.code} {display.critical_label(line.result)}"
        for line in lines
        if line.result is not None and line.result.critical_flag
    ]
    demo = any(line.result is not None and line.result.is_demo for line in lines)
    return {
        "entered": entered,
        "total": len(lines),
        "flagged": flagged,
        "critical": critical,
        "demo": demo,
    }


def accession_panel(accession, roles):
    """Each order of the accession that is not cancelled, with how many of its lines have a
    result, its flags, and whether the reader may enter them."""
    enters = bool(roles["user_roles"].intersection(ENTRY_ROLES)) and not accession.is_cancelled
    authorized = set()
    if enters and roles.get("reader"):
        authorized = set(
            OrderedTest.objects.filter(covered(roles["reader"], "entry"), accession=accession)
            .order_by()
            .values_list("pk", flat=True)
        )
    orders = []
    readings = accession_results(accession)
    for order, lines in readings:
        if order.status == OrderStatus.CANCELLED:
            continue
        orders.append(
            {
                "order": order,
                "url": reverse("results:order", kwargs={"pk": order.pk}),
                "enter_url": reverse("results:enter", kwargs={"pk": order.pk})
                if order.pk in authorized
                and not order.waiting_for_source
                and order.status != OrderStatus.REVIEWED
                and order.specimen.is_testable
                else "",
                **_summary(lines),
            }
        )
    return {
        "result_orders": orders,
        "entry_columns": available_columns(accession, readings) if enters and orders else [],
        "call_log_url": reverse("results:call-log", kwargs={"pk": accession.pk}),
    }


def order_panel(order, roles):
    """The order's lines with their values, flags and intervals, and the address of its results
    page."""
    lines = order_results(order)
    by_id = {line.component.component_id: line for line in lines}
    return {
        "result_rows": [display.value_row(line, by_id, order.specimen.subject) for line in lines],
        "case_open": can_open(order) and bool(roles["user_roles"].intersection(ENTRY_ROLES)),
        "results_url": reverse("results:order", kwargs={"pk": order.pk}),
        **_summary(lines),
    }
