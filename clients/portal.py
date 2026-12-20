"""The client portal: the pages a client portal account sees.

Every query starts from the signed-in account's own client organization (`user.client_id`); a
record of another organization is indistinguishable from a missing one (404). Staff accounts are
refused (403). Feature apps add portal pages with `client_required` and the same scoping.
"""

from functools import wraps

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Q
from django.shortcuts import render
from django.utils.translation import pgettext_lazy

from core.concurrency import one_reading, reading_account
from core.lab_profile import logo_facts
from core.models import Lab
from core.panels import page_panels

from .models import ClientContact, ClientSite, PortalAccess


def client_required(view):
    @login_required
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if request.user.client_id is None or not request.user.is_active:
            raise PermissionDenied("The client portal is for client accounts.")
        return view(request, *args, **kwargs)

    return wrapper


def client_scope(queryset, user, field="client_id"):
    """`queryset` narrowed to the account's own organization; never broadened."""
    return queryset.filter(**{field: user.client_id})


def current_access(user):
    """The account's effective portal grant, or None.

    None for an account that is not an active portal account, has no access record, holds
    access granted for another organization (it was moved: PortalAccess.applies_to), holds an
    access that has ended (its end, PortalAccess.ends_at, has passed by the database's clock at the
    start of the transaction: accounts.grant_ends), or holds an access that grants nothing
    (neither the whole organization nor any site, as after a reset). Every portal read that
    depends on scope (portal_sites, portal_contacts, and the portal pages feature work adds) uses
    this, so "no grant" means the same everywhere: only what the account sent itself, no site,
    and only the contacts who serve the whole organization.
    """
    from accounts.grant_ends import in_force

    if not user.is_authenticated or user.client_id is None or not user.is_active:
        return None
    access = (
        PortalAccess.objects.filter(user=user, client_id=user.client_id).filter(in_force()).first()
    )
    if access is None or not access.applies_to(user):
        return None
    if not access.whole_organization and not access.sites.exists():
        return None
    return access


def portal_sites(user):
    """Active sites of the account's organization that it may see: all of them with a
    whole-organization grant, the listed ones with a site grant, none without a grant."""
    sites = client_scope(ClientSite.objects.filter(is_active=True), user)
    access = current_access(user)
    if access is None:
        return sites.none()
    if access.whole_organization:
        return sites
    return sites.filter(pk__in=access.sites.values("pk"))


def portal_contacts(user):
    """Active contacts of the account's organization that it may see: all of them with a
    whole-organization grant; otherwise the contacts who serve the whole organization (no sites
    listed) and, with listed sites, those who serve one of them."""
    contacts = client_scope(ClientContact.objects.filter(is_active=True), user)
    access = current_access(user)
    if access is not None and access.whole_organization:
        return contacts
    serves = Q(sites__isnull=True)
    if access is not None:
        serves |= Q(sites__in=access.sites.values("pk"))
    return contacts.filter(serves).distinct()


# A site's kind as the portal home names it in the person's language (core.language). Staff pages
# keep the model's English labels, since their content is not translated yet.
SITE_KINDS = {
    ClientSite.Kind.CLINIC: pgettext_lazy("site kind", "Clinic or hospital"),
    ClientSite.Kind.PREMISES: pgettext_lazy("site kind", "Farm, ranch or premises"),
    ClientSite.Kind.OFFICE: pgettext_lazy("site kind", "Office"),
    ClientSite.Kind.FACILITY: pgettext_lazy("site kind", "Facility or department"),
    ClientSite.Kind.COLLECTION_SITE: pgettext_lazy("site kind", "Field or collection site"),
    ClientSite.Kind.OTHER: pgettext_lazy("site kind", "Other"),
}


def _with_kind_shown(sites):
    sites = list(sites)
    for site in sites:
        site.kind_shown = SITE_KINDS.get(site.kind) or site.get_kind_display()
    return sites


@transaction.non_atomic_requests  # one_reading opens its own transaction
@client_required
def home(request):
    """Drawn in one reading (core.concurrency.one_reading), with the account as it stands in it:
    the access, sites, contacts and the later apps' panels agree."""
    with one_reading():
        reader = reading_account(request)
        if reader.client_id is None or not reader.is_active:
            raise PermissionDenied("The client portal is for client accounts.")
        client = reader.client
        return render(
            request,
            "clients/portal/home.html",
            {
                "page_title": client.name,
                "client": client,
                "sites": _with_kind_shown(portal_sites(reader).order_by("name", "pk")),
                "access": current_access(reader),
                "contacts": portal_contacts(reader).order_by("name", "pk"),
                "logo": logo_facts(Lab.objects.filter(pk=1).first()),
                # Later apps' panels (core.panels): the reports app's work and reports.
                **page_panels("portal.home", reader, None),
            },
        )
