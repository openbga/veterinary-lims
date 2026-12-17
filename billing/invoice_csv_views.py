"""Choose an issue period and download the private accounting CSV."""

from django import forms
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.http import HttpResponseBadRequest
from django.shortcuts import render
from django.urls import reverse
from django.views.decorators.http import require_GET, require_safe

from accessions.days import laboratory_today
from attachments.downloads import file_response
from core import access
from core.concurrency import one_reading
from core.forms import StyledForm
from core.lab_profile_views import menu_reading
from core.models import AccessKind, AuditEvent

from . import invoice_csv
from .invoice_forms import _day
from .models import Invoice
from .views import _reader

TITLE = "Export accounting CSV"


class IssuePeriodForm(StyledForm, forms.Form):
    issued_from = _day("Issued from", input_formats=("%Y-%m-%d",))
    issued_to = _day("Issued through", input_formats=("%Y-%m-%d",))

    def clean(self):
        data = super().clean()
        for field in self.fields:
            if len(self.data.getlist(field)) > 1:
                self.add_error(field, "Enter one date.")
        start, end = data.get("issued_from"), data.get("issued_to")
        if start and end and end < start:
            self.add_error("issued_to", "End date must be on or after the start date.")
        return data


@transaction.non_atomic_requests
@login_required
@require_GET
def period(request):
    with one_reading():
        actor = _reader(request)
        today = laboratory_today()
        form = IssuePeriodForm(
            request.GET or None,
            initial={
                "issued_from": today.replace(day=1),
                "issued_to": today,
            },
        )
        list_url = reverse("billing:invoices")
        context = {
            "page_title": TITLE,
            "form": form,
            "list_url": list_url,
            "period_url": reverse("billing:invoice-export"),
            **menu_reading(request, actor),
        }
        if form.is_valid() and request.GET.get("edit") != "1":
            dates = form.cleaned_data
            context.update(
                checked_period=dates,
                has_documents=invoice_csv.issued_documents(actor, **dates).exists(),
                download_url=reverse("billing:invoice-csv", query=dates),
                change_url=reverse("billing:invoice-export", query={**dates, "edit": "1"}),
            )
        return render(request, "billing/invoice_export.html", context)


@transaction.non_atomic_requests
@login_required
@require_safe
def download(request):
    with one_reading():
        actor = _reader(request)
        form = IssuePeriodForm(request.GET)
        if not form.is_valid():
            return HttpResponseBadRequest("Choose a valid issue period.")
        start, end = (form.cleaned_data[key] for key in ("issued_from", "issued_to"))
        exported = invoice_csv.export(actor, start, end)
        response = file_response(
            exported.data,
            content_type="text/csv; charset=utf-8",
            size=len(exported.data),
            filename=f"accounting-{start}-to-{end}.csv",
        )
        for document_id in sorted(exported.document_ids):
            access.note(request, AccessKind.FILE, target=Invoice(pk=document_id))
        # A period may contain no documents. Keep one attributed event for the file itself too.
        access.keep(
            request,
            AuditEvent(
                actor=actor,
                action="billing.accounting_csv_downloaded",
                object_type="billing.invoice_export",
                object_id=f"{start}..{end}",
                after={
                    "issued_from": start.isoformat(),
                    "issued_to": end.isoformat(),
                    "documents": len(exported.document_ids),
                    "lines": exported.line_count,
                },
            ),
        )
        return response
