"""What later apps register with the accessions app, each entry with the app that registered it.

The accessions app imports no later app (docs/architecture.md): a later app registers here what it
adds (a list filter, a refinement of a dashboard figure, the status released reports give, what an
order's results are judged against). An entry is used only while the app that registered it is
installed, decided each time the registry is read, so an app switched off in a running process
takes its entries with it, as in a process started without it. Every such registration goes
through a Registry, so none can outlive its app.
"""

from django.apps import apps


class Registry:
    """Entries by key, each with the name of the app that registered it."""

    def __init__(self):
        self._entries = {}

    def register(self, key, value, *, app):
        """Add `key` as `value` for the app named `app` (registering the key again replaces it)."""
        self._entries[key] = (app, value)

    def items(self):
        """(key, value) of the entries whose app is installed now, in the order registered."""
        return [
            (key, value) for key, (app, value) in self._entries.items() if apps.is_installed(app)
        ]

    def keys(self):
        return [key for key, _value in self.items()]

    def values(self):
        return [value for _key, value in self.items()]

    def switched_off(self):
        """Keys of the entries whose app is not installed now."""
        return [key for key, (app, _value) in self._entries.items() if not apps.is_installed(app)]
