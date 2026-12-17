"""Additional evidence for results, supplied by installed apps.

A provider reads under the order lock or in the page's snapshot. Its writers
take the same accession and order locks, and advance the order revision.
"""

from dataclasses import dataclass

from django.db.models import Q, Value

from accessions.registry import Registry

PROVIDERS = Registry()


@dataclass(frozen=True)
class Source:
    template: str = ""
    record: object = None
    document: object = None
    blocked: str = ""
    recheck: frozenset = frozenset()
    recheck_message: str = ""


def source_of(order, *, locked=False):
    for provider in PROVIDERS.values():
        if found := provider.read(order, locked=locked):
            return found
    return Source()


def performing_laboratories(accepted):
    """Map accepting review IDs to names, in one query per provider."""
    return {
        key: name
        for provider in PROVIDERS.values()
        for key, name in provider.names([review.pk for review in accepted.values()])
    }


def changed(original):
    return any(provider.changed(original) for provider in PROVIDERS.values())


def from_reading(message):
    return any(message in provider.REFUSALS for provider in PROVIDERS.values())


def waiting_for_source():
    waiting = Q()
    for provider in PROVIDERS.values():
        waiting |= Q(provider.waiting())
    return waiting if waiting else Value(False)


def sources_checked():
    checked = ~Q(waiting_for_source())
    for provider in PROVIDERS.values():
        checked &= ~Q(provider.needs_recheck())
    return checked
