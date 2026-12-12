"""Staff-only group choices. Read authorization is checked by the caller."""

from django.db.models import F, Q

from clients.models import ClientSite

from .models import AnimalGroup


def group_premises(client_id=None, current=None):
    available = Q(kind=ClientSite.Kind.PREMISES, is_active=True, client__is_active=True)
    if current is not None:
        available |= Q(pk=current)
    sites = ClientSite.objects.filter(available).select_related("client")
    return sites if client_id is None else sites.filter(client_id=client_id)


def client_option(client):
    account = client.account_number or f"organization #{client.pk}"
    return f"{client.name} ({account})"


def site_option(site):
    code = site.code or f"site #{site.pk}"
    return f"{site.premises_label} ({code})"


def premises_option(site):
    return f"{client_option(site.client)} · {site_option(site)}"


def client_groups(client):
    return (
        AnimalGroup.objects.filter(client=client)
        .select_related("premises", "species")
        .order_by("-is_active", "name", "pk")
    )


def offered_groups(client_ids):
    """For receipt, only active groups of active clients at their own active premises."""
    return AnimalGroup.objects.filter(
        client_id__in=client_ids,
        client__is_active=True,
        is_active=True,
        species__is_active=True,
        premises__client_id=F("client_id"),
        premises__kind=ClientSite.Kind.PREMISES,
        premises__is_active=True,
    ).select_related("client", "premises", "species")
