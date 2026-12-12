"""The Results panels the accession's page and the order's page show (core.panels names these):
each order's lines with their values and flags, and links to enter them. Called inside the page's
one reading, so the panel agrees with the rest of the page."""

from django.urls import reverse

from accessions.order_models import OrderStatus

from . import display
from .bulk import available_columns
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
    demo = any(line.result is not None and line.result.is_demo for line in lines)
    return {"entered": entered, "total": len(lines), "flagged": flagged, "demo": demo}


def accession_panel(accession, roles):
    """Each order of the accession that is not cancelled, with how many of its lines have a
    result, its flags, and whether the reader may enter them."""
    enters = bool(roles["user_roles"].intersection(ENTRY_ROLES)) and not accession.is_cancelled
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
                if enters and order.status != OrderStatus.REVIEWED and order.specimen.is_testable
                else "",
                **_summary(lines),
            }
        )
    return {
        "result_orders": orders,
        "entry_columns": available_columns(accession, readings) if enters and orders else [],
    }


def order_panel(order, roles):
    """The order's lines with their values, flags and intervals, and the address of its results
    page."""
    lines = order_results(order)
    return {
        "result_rows": [
            {
                "line": line.component,
                "value": display.value_label(line.result),
                "flag": display.flag_label(line.result),
                "limits": display.limits_label(line.result),
                "note": display.judgement_note(line.result, order.specimen.subject),
            }
            for line in lines
        ],
        "results_url": reverse("results:order", kwargs={"pk": order.pk}),
        **_summary(lines),
    }
