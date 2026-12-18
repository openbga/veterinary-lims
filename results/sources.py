"""Additional evidence for results, supplied by installed apps.

A provider reads under the order lock or in the page's snapshot. Its writers
take the same accession and order locks, and advance the order revision. A
provider may also hold an order from review while its results are still entered
and completed (Source.unreviewable, with held_from_review in SQL).
"""

from dataclasses import dataclass, replace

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
    # Why the order cannot be reviewed yet although its results can be entered and completed.
    unreviewable: str = ""
    # Another laboratory performed the work (a referral): readers that compare this laboratory's
    # own results leave the order out. `record` is the provider's own and says nothing of this.
    performed_elsewhere: bool = False


def source_of(order, *, locked=False):
    """The first provider's Source for the order, with what every other provider found merged
    in: a block, the lines to check again, a hold from review and work performed elsewhere are
    never lost."""
    found = [
        source for provider in PROVIDERS.values() if (source := provider.read(order, locked=locked))
    ]
    if not found:
        return Source()
    merged = found[0]
    for other in found[1:]:
        merged = replace(
            merged,
            blocked=merged.blocked or other.blocked,
            recheck=merged.recheck | other.recheck,
            recheck_message=merged.recheck_message if merged.recheck else other.recheck_message,
            unreviewable=merged.unreviewable or other.unreviewable,
            performed_elsewhere=merged.performed_elsewhere or other.performed_elsewhere,
        )
    return merged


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


def held_from_review():
    """Orders (OuterRef pk) a provider holds from review for now (a Source's unreviewable), or
    None when no installed provider holds any."""
    held = Q()
    for provider in PROVIDERS.values():
        if hasattr(provider, "held_from_review"):
            held |= Q(provider.held_from_review())
    return held or None


def sources_checked():
    checked = ~Q(waiting_for_source())
    for provider in PROVIDERS.values():
        checked &= ~Q(provider.needs_recheck())
    return checked
