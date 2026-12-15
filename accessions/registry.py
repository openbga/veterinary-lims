"""What later apps register with the accessions app, each registration with the app that made it.

The accessions app imports no later app (docs/architecture.md): a later app registers here what it
adds (a list filter, a refinement of a dashboard figure, the status released reports give, what an
order's results are judged against). A registration is used only while the app that made it is
installed: an app switched off in an installation's settings, at start, adds nothing. Every such
registration goes through a Registry, so none can outlive its app.

Registrations are kept per key and app: another app registering the same key never displaces an
installed app's, and the ones of installed apps are used. Keys and values are compared, never
hashed, so a reader may be any callable.
"""

from django.apps import apps


def installed(app):
    """Whether the app named `app` is installed, named by its module ("django.contrib.admin") or
    its label ("admin"): a registration names its app once, either way."""
    return apps.is_installed(app) or app in apps.app_configs


def _same(one, other):
    return one is other or one == other


class Registry:
    """Registrations by key, each with the name of the app that made it."""

    def __init__(self):
        # {number: (key, app, value)}, numbered in the order first registered.
        self._entries = {}

    def register(self, key, value, *, app):
        """Keep `value` under `key` for the app named `app`. The same key registered again by the
        same app replaces its value; other apps' registrations under the key are kept."""
        for number, (known, owner, _value) in self._entries.items():
            if owner == app and _same(known, key):
                self._entries[number] = (key, app, value)
                return
        self._entries[len(self._entries)] = (key, app, value)

    def items(self):
        """(key, value) for each key an installed app registered: the latest of those apps'
        registrations under it, the keys in the order first registered."""
        chosen = []
        for key, app, value in self._entries.values():
            if not installed(app):
                continue
            for index, (known, _value) in enumerate(chosen):
                if _same(known, key):
                    chosen[index] = (known, value)
                    break
            else:
                chosen.append((key, value))
        return chosen

    def registered(self):
        """(key, app) of every registration, installed or not, in the order first registered:
        for a check made when something registers."""
        return [(key, app) for key, app, _value in self._entries.values()]

    def keys(self):
        return [key for key, _value in self.items()]

    def values(self):
        return [value for _key, value in self.items()]

    def switched_off(self):
        """Keys registered only by apps that are not installed."""
        active = self.keys()
        off = []
        for key, _app, _value in self._entries.values():
            if not any(_same(key, known) for known in active + off):
                off.append(key)
        return off

    def form_fields(self, base_fields):
        """`base_fields` of a list's filter form (a copy) with the fields registered here as the
        installed apps registered them, and without those only switched-off apps registered."""
        fields = dict(base_fields)
        for name in self.switched_off():
            fields.pop(name, None)
        for name, (field, _apply) in self.items():
            fields[name] = field
        return fields
