"""Billing documents in the client portal. The payer on the issued copy owns it."""

from django.db.models import CharField, Exists, OuterRef
from django.db.models.functions import Cast
from django.urls import reverse

from clients.models import ClientSite, PortalAccess, Responsibility
from clients.portal import client_scope, current_access
from core.models import AccessCapacity, AccessKind, AccessRecord

from .models import Invoice


def has_invoice_access(user):
    """A PDF can cover several sites. Only a whole-organization grant qualifies.

    Sites served describe the linked contact's work. They neither grant access nor
    narrow a whole-organization grant. Reject inconsistent cross-organization links.
    """
    grant = current_access(user)
    if grant is None or not grant.whole_organization or not grant.contact_id:
        return False
    foreign_sites = ClientSite.objects.filter(contacts=grant.contact_id).exclude(
        client_id=user.client_id
    )
    return PortalAccess.objects.filter(
        ~Exists(foreign_sites),
        pk=grant.pk,
        user__is_active=True,
        user__client_id=user.client_id,
        client__is_active=True,
        sites__isnull=True,
        contact_id=grant.contact_id,
        contact__client_id=user.client_id,
        contact__is_active=True,
        contact__responsibilities__contains=[Responsibility.BILLING],
    ).exists()


def portal_invoices(user):
    """The account's issued invoices and notes, or None if it cannot use Invoices."""
    if not has_invoice_access(user):
        return None
    downloads = AccessRecord.objects.filter(
        account_id=user.pk,
        capacity=AccessCapacity.CLIENT,
        kind=AccessKind.FILE,
        object_type=Invoice._meta.label_lower,
        object_id=Cast(OuterRef("pk"), CharField()),
    )
    return client_scope(Invoice.objects.all(), user, field="payer_id").annotate(
        is_new=~Exists(downloads)
    )


def home_panel(user, roles):
    documents = portal_invoices(user)
    if documents is None:
        return {"portal_billing_access": False}
    return {
        "portal_billing_access": True,
        "new_invoices": documents.filter(is_new=True).count(),
        "new_invoices_url": reverse("portal_billing:invoices", query={"show": "new"}),
    }
