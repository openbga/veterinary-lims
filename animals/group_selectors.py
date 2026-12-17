"""Staff-only group choices. Read authorization is checked by the caller."""

import unicodedata

from django.db.models import F, Q
from django.db.models.functions import Length

from clients.models import ClientSite

from .models import AnimalGroup


def name_key(name):
    """A group name as the duplicate check compares it: Unicode NFKC normalization, case folding
    (normalized again), and runs of spaces read as one space, none at either end. So "Ivy herd",
    " ivy  HERD " and "IVY HERD" match; punctuation and every other character still count."""
    text = unicodedata.normalize("NFKC", name or "")
    text = unicodedata.normalize("NFKC", text.casefold())
    return " ".join(text.split())


def same_name_groups(client_id, premises_id, name, *, exclude=None):
    """The other active groups of organization `client_id` at premises `premises_id` whose name
    matches `name` (name_key), by number. `exclude` is the group being changed."""
    key = name_key(name)
    groups = AnimalGroup.objects.filter(
        client_id=client_id, premises_id=premises_id, is_active=True
    ).order_by(Length("number"), "number")
    if exclude is not None:
        groups = groups.exclude(pk=exclude)
    return [group for group in groups if name_key(group.name) == key]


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
