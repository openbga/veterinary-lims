"""Read the portal account, its grant and its payer's documents in one snapshot.

The page's words are in the person's language (core.language); documents stay as issued."""

from django import forms
from django.db import transaction
from django.http import Http404
from django.shortcuts import get_object_or_404
from django.utils.translation import gettext_lazy as _
from django.utils.translation import pgettext_lazy
from django.views.decorators.http import require_GET

from attachments.downloads import file_response
from clients.portal import client_required
from core import access
from core.concurrency import one_reading, reading_account
from core.lists import list_response
from core.models import AccessKind

from .invoice_forms import InvoiceFilter, _day
from .models import InvoiceKind
from .portal import portal_invoices
from .views import _id

# A document's type as the portal names it; staff pages keep the model's English labels.
KIND_NAMES = {
    InvoiceKind.INVOICE: pgettext_lazy("billing document", "Invoice"),
    InvoiceKind.CREDIT: pgettext_lazy("billing document", "Credit note"),
}


class PortalInvoiceFilter(InvoiceFilter):
    kind = forms.ChoiceField(
        label=_("Type"),
        required=False,
        choices=[("", _("All types")), *((value, KIND_NAMES[value]) for value in InvoiceKind)],
    )
    issued_from = _day(_("Issued from"), required=False)
    issued_to = _day(_("Issued through"), required=False)
    show = forms.ChoiceField(
        label=_("Show"),
        required=False,
        choices=[("", _("All documents")), ("new", _("New invoices"))],
    )


def _documents(request):
    documents = portal_invoices(reading_account(request))
    if documents is None:
        raise Http404
    return documents


def _refine(documents, filters):
    if filters["show"] == "new":
        return documents.filter(is_new=True)
    return documents


@transaction.non_atomic_requests
@client_required
@require_GET
def invoices(request):
    with one_reading():
        documents = (
            _documents(request)
            .select_related("original")
            .only("code", "kind", "issued_on", "currency", "total", "original__code")
        )
        return list_response(
            request,
            queryset=documents,
            columns={"code": "code", "issued": "issued_at", "total": "total"},
            default_sort="-issued",
            template="billing/portal/invoices.html",
            title=_("Invoices"),
            form_class=PortalInvoiceFilter,
            search_fields=("code", "original__code"),
            filter_fields={
                "kind": "kind",
                "issued_from": "issued_on__gte",
                "issued_to": "issued_on__lte",
            },
            refine=_refine,
            inline=("show", "kind"),
            more=("issued_from", "issued_to"),
            placeholder=_("Invoice or credit note number"),
            extra={"portal_billing_access": True},
        )


@transaction.non_atomic_requests
@client_required
@require_GET
def pdf(request, pk):
    with one_reading():
        document = get_object_or_404(
            _documents(request).defer(None).only("code", "pdf", "pdf_size"), pk=_id(pk)
        )
        response = file_response(
            document.pdf,
            content_type="application/pdf",
            size=document.pdf_size,
            filename=f"{document.code}.pdf",
        )
        access.note(request, AccessKind.FILE, target=document)
        return response
