"""Where a result line's current value came from, when an installed app brought it in.

A later app (imports) registers a reader `reader(order) -> {component id: (label, url)}` for the
lines whose current value it wrote; the order's results page shows the label beside the value.
The results app imports none of them (accessions.registry).
"""

from accessions.registry import Registry

ORIGINS = Registry()


def origins_of(order):
    found = {}
    for reader in ORIGINS.values():
        found.update(reader(order))
    return found
