"""Every page reads the account and its financial records in one snapshot."""

from datetime import date

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import transaction
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_GET, require_http_methods, require_safe

from attachments.downloads import file_response
from core import access
from core.concurrency import one_reading
from core.lab_profile_views import menu_reading
from core.lists import list_response, return_list_params
from core.models import AccessKind

from . import invoice_forms as forms
from . import invoices as services
from . import selectors
from .models import Charge
from .views import _id, _reader, _save


@transaction.non_atomic_requests
@login_required
@require_GET
def invoices(request):
    with one_reading():
        actor = _reader(request)
        return list_response(
            request,
            **selectors.INVOICES.list_kwargs(actor),
            columns={
                "code": "code",
                "payer": "payer_name",
                "issued": "issued_at",
                "total": "total",
                "lines": "line_count",
            },
            default_sort="-issued",
            template="billing/invoices.html",
            title="Invoices",
            placeholder="Number, bill-to organization or account code",
            inline=("kind",),
            more=("issued_from", "issued_to"),
            noun="documents",
            extra=menu_reading(request, actor),
        )


def _list_url(request):
    return reverse("billing:invoices", query=return_list_params(request, forms.InvoiceFilter))


@transaction.non_atomic_requests
@login_required
@require_http_methods(["GET", "POST"])
def new_invoice(request):
    with one_reading():
        actor = _reader(request)
        initial = {k: request.GET[k] for k in forms.PeriodForm.base_fields if k in request.GET}
        form = forms.PeriodForm(request.POST if request.method == "POST" else None, initial=initial)
        if form.is_valid():
            values = form.cleaned_data
            return redirect(
                "billing:invoice-preview",
                values["payer"].pk,
                values["ready_from"],
                values["ready_to"],
            )
        return render(
            request,
            "billing/new_invoice.html",
            {
                "page_title": "New invoice",
                "form": form,
                "list_url": _list_url(request),
                **menu_reading(request, actor),
            },
        )


def _period(payer_id, ready_from, ready_to):
    try:
        start, end = date.fromisoformat(ready_from), date.fromisoformat(ready_to)
    except ValueError as exc:
        raise Http404 from exc
    if ready_from != start.isoformat() or ready_to != end.isoformat() or end < start:
        raise Http404
    return dict(payer_id=_id(payer_id), ready_from=start, ready_to=end)


@transaction.non_atomic_requests
@login_required
@require_http_methods(["GET", "POST"])
def preview(request, payer_id, ready_from, ready_to):
    form = None
    if request.method == "POST":
        with one_reading():
            actor = _reader(request)
        period = _period(payer_id, ready_from, ready_to)
        form = forms.IssueForm(request.POST, shown="")
        if form.is_valid():
            row = _save(form, services.issue_invoice, actor=actor, **period, **form.cleaned_data)
            if row:
                messages.success(request, f"Invoice {row.code} issued.")
                return redirect("billing:invoice", pk=row.pk)
    with one_reading():
        actor = _reader(request)
        period = _period(payer_id, ready_from, ready_to)
        try:
            current = services.preview_invoice(actor=actor, **period)
        except ValidationError as exc:
            raise Http404 from exc
        for line in current.lines:
            access.note(request, AccessKind.RECORD, target=Charge(pk=line.charge_id))
        return render(
            request,
            "billing/invoice_preview.html",
            {
                "page_title": "Preview invoice",
                "list_url": _list_url(request),
                "change_url": reverse(
                    "billing:new-invoice",
                    query={
                        "payer": payer_id,
                        "ready_from": ready_from,
                        "ready_to": ready_to,
                    },
                ),
                "form": form or forms.IssueForm(shown=current.shown),
                "preview": current,
                "document": current.document,
                "lines": current.lines,
                **menu_reading(request, actor),
            },
        )


def _credit_preview(actor, pk):
    try:
        return services.preview_credit(actor=actor, invoice_id=_id(pk))
    except ValidationError as exc:
        raise Http404 from exc


@transaction.non_atomic_requests
@login_required
@require_GET
def invoice(request, pk):
    with one_reading():
        actor = _reader(request)
        document = get_object_or_404(
            selectors.invoices(actor).select_related("original").defer("original__pdf"), pk=_id(pk)
        )
        access.note(request, AccessKind.RECORD, target=document)
        if document.is_credit:
            lines = document.lines.select_related("original")
            remaining = None
            notes = []
        else:
            state = _credit_preview(actor, pk)
            lines, remaining = state.lines, state.remaining
            notes = list(document.credits.order_by("number"))
        return render(
            request,
            "billing/invoice.html",
            {
                "page_title": document.code,
                "document": document,
                "lines": lines,
                "notes": notes,
                "remaining": remaining,
                "list_url": _list_url(request),
                "history": [document, *notes],
                **menu_reading(request, actor),
            },
        )


@transaction.non_atomic_requests
@login_required
@require_safe
def pdf(request, pk):
    with one_reading():
        actor = _reader(request)
        document = get_object_or_404(selectors.invoices(actor).defer(None), pk=_id(pk))
        access.note(request, AccessKind.FILE, target=document)
        return file_response(
            document.pdf,
            content_type="application/pdf",
            size=document.pdf_size,
            filename=f"{document.code}.pdf",
        )


@transaction.non_atomic_requests
@login_required
@require_http_methods(["GET", "POST"])
def credit(request, pk):
    form = None
    if request.method == "POST":
        with one_reading():
            actor = _reader(request)
            form = forms.CreditForm(request.POST, preview=_credit_preview(actor, pk))
        if form.is_valid():
            note = _save(form, services.issue_credit, actor=actor, invoice_id=pk, **form.values())
            if note:
                messages.success(request, f"Credit note {note.code} issued.")
                return redirect("billing:invoice", pk=note.pk)
    with one_reading():
        actor = _reader(request)
        preview = _credit_preview(actor, pk)
        access.note(request, AccessKind.RECORD, target=preview.document)
        return render(
            request,
            "billing/credit.html",
            {
                "page_title": "Issue credit note",
                "form": form or forms.CreditForm(preview=preview),
                "preview": preview,
                "document": preview.document,
                "cancel_url": reverse("billing:invoice", args=[pk]),
                "list_url": _list_url(request),
                **menu_reading(request, actor),
            },
        )
