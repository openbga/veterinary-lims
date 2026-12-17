"""Restricted billing lists, history and action forms."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import OperationalError, transaction
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_GET, require_http_methods

from accessions.days import laboratory_today
from accessions.models import Accession
from accessions.specimens import CONFLICT, is_conflict
from core import access
from core.concurrency import one_reading, reading_account
from core.lab_profile_views import menu_reading
from core.lists import CountChip, list_response, return_list_params
from core.models import AccessKind

from . import charges as services
from . import forms, pricing, selectors
from .models import PriceList, account_reference
from .permissions import require_billing


def _reader(request):
    actor = reading_account(request)
    require_billing(actor)
    return actor


def _id(value):
    if not 0 < value < 2**63:
        raise Http404
    return value


def _save(form, service, **values):
    try:
        return service(**values)
    except ValidationError as exc:
        if hasattr(exc, "message_dict"):
            for key, errors in exc.message_dict.items():
                form.add_error(key if key in form.fields else None, errors)
        else:
            form.add_error(None, exc)
    except OperationalError as exc:
        if not is_conflict(exc):
            raise
        form.add_error(None, CONFLICT)
    return None


def _list_context(request, actor):
    today = laboratory_today()
    current = pricing._effective(today)
    return {"today": today, "current": current, **menu_reading(request, actor)}


@transaction.non_atomic_requests
@login_required
@require_GET
def prices(request):
    with one_reading():
        actor = _reader(request)
        return list_response(
            request,
            **selectors.PRICES.list_kwargs(actor),
            columns={k: k for k in ("number", "effective_on", "entry_count", "recorded_at")},
            default_sort="-number",
            template="billing/prices.html",
            title="Price lists",
            placeholder="List number, currency or reason",
            extra=_list_context(request, actor),
        )


@transaction.non_atomic_requests
@login_required
@require_GET
def price(request, pk):
    with one_reading():
        actor = _reader(request)
        row = get_object_or_404(selectors.price_lists(actor), pk=_id(pk))
        access.note(request, AccessKind.RECORD, target=row)
        return render(
            request,
            "billing/price.html",
            {
                "page_title": str(row),
                "row": row,
                "entries": row.prices.order_by("kind", "description"),
                "list_url": reverse(
                    "billing:prices", query=return_list_params(request, selectors.PRICES.form_class)
                ),
                "history": [row],
                **_list_context(request, actor),
            },
        )


def _form(request, form, title, crumbs, label, keep, keep_id=None, **context):
    return render(
        request,
        "billing/form.html",
        {
            "page_title": title,
            "form": form,
            "submit_label": label,
            "crumbs": [*crumbs, (title, None)],
            "cancel_url": crumbs[-1][1],
            "keep": keep,
            "keep_id": keep_id,
            **context,
        },
    )


@transaction.non_atomic_requests
@login_required
@require_http_methods(["GET", "POST"])
def publish(request):
    with one_reading():
        actor = _reader(request)
        form = forms.PublishForm(request.POST if request.method == "POST" else None, actor=actor)
    if form.is_valid():
        row = _save(form, pricing.publish, actor=actor, **form.values())
        if row:
            messages.success(request, f"{row} published.")
            if later := pricing.later_list(row.effective_on):
                messages.warning(
                    request,
                    f"{later} takes effect on {later.effective_on:%Y-%m-%d} and replaces "
                    f"{row} for new orders from that date.",
                )
            return redirect("billing:price", pk=row.pk)
    return _form(
        request,
        form,
        "New price list",
        [("Price lists", reverse("billing:prices"))],
        "Publish price list",
        "billing-publish",
        publication=True,
    )


@transaction.non_atomic_requests
@login_required
@require_GET
def charges(request):
    with one_reading():
        actor = _reader(request)
        return list_response(
            request,
            **selectors.CHARGES.list_kwargs(actor),
            columns={
                "accession": "accession__number",
                "item": "description",
                "payer": "bill_to_name",
                "amount": "signed_amount",
                "recorded": "recorded_at",
                "ready": "ready_at",
            },
            default_sort="-recorded",
            template="billing/charges.html",
            title="Charges",
            placeholder="Accession, bill-to organization or item",
            inline=("state", "kind"),
            more=("billing_contact",),
            count_chips=(
                CountChip("state", "missing", "Missing price", "warning"),
                CountChip("state", "ready", "Ready to invoice", "success"),
            ),
            noun="charges",
            extra=menu_reading(request, actor),
        )


def _accession(pk):
    return get_object_or_404(Accession.objects.select_related("bill_to"), pk=_id(pk))


@transaction.non_atomic_requests
@login_required
@require_GET
def accession(request, pk):
    with one_reading():
        actor = _reader(request)
        record = _accession(pk)
        lines = selectors.accession_charges(actor, record)
        for line in lines:
            access.note(request, AccessKind.RECORD, target=line)
        currency = PriceList.objects.order_by("number").values_list("currency", flat=True).first()
        return render(
            request,
            "billing/accession.html",
            {
                "page_title": f"Charges for {record.number}",
                "accession": record,
                "current_reference": account_reference(
                    record.bill_to.account_number, record.bill_to_id
                ),
                "lines": lines,
                "missing": sum(line.state == "missing" for line in lines),
                "total": selectors.priced_total(lines),
                "currency": currency,
                "list_url": reverse(
                    "billing:charges", query=return_list_params(request, forms.ChargeFilter)
                ),
                "history": selectors.history(lines, record),
                **menu_reading(request, actor),
            },
        )


@transaction.non_atomic_requests
@login_required
@require_http_methods(["GET", "POST"])
def entry(request, pk, charge_id=None):
    with one_reading():
        actor = _reader(request)
        record = _accession(pk)
        currency, price_list, shown = services.charge_form_state(actor, record, charge_id=charge_id)
        if request.method == "GET" and (record.is_cancelled or not currency):
            messages.error(
                request, services.CANCELLED if record.is_cancelled else services.NO_CURRENCY
            )
            return redirect("billing:accession", pk=pk)
        data = request.POST if request.method == "POST" else None
        line = None
        if charge_id is not None:
            line = get_object_or_404(
                selectors.charges(actor),
                pk=_id(charge_id),
                accession=record,
            )
            if line.state != "missing" and request.method == "GET":
                messages.error(request, services.STALE)
                return redirect("billing:accession", pk=pk)
            form = forms.ResolveForm(data, shown=shown)
        else:
            form = forms.AddForm(data, shown=shown, price_list=price_list)
    if form.is_valid():
        if line:
            saved = _save(
                form,
                services.assign_price,
                actor=actor,
                accession_id=pk,
                charge_id=line.pk,
                **form.cleaned_data,
            )
        else:
            saved = _save(
                form, services.add_charge, actor=actor, accession_id=pk, **form.cleaned_data
            )
        if saved:
            messages.success(request, "Price assigned." if line else "Charge recorded.")
            return redirect("billing:accession", pk=pk)
    title = "Assign price" if line else "Add charge or credit"
    return _form(
        request,
        form,
        title,
        [
            ("Charges", reverse("billing:charges")),
            (record.number, reverse("billing:accession", args=[record.pk])),
        ],
        title,
        "billing-resolve" if line else "billing-add",
        charge_id or pk,
        accession=record,
        line=line,
        currency=currency,
    )
