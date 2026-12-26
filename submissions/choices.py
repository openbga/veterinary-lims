"""The same choices for drawing a page and checking it under the writer's locks.

A choice carries a digest of its wording and revision, including a panel's members.
A refreshed page cannot silently reinterpret an old selection. No animal lookup is
available to a portal account. Staff match declarations within the submitting client.
"""

import json
import re
from functools import cached_property

from django.core.exceptions import ValidationError
from django.utils.crypto import salted_hmac
from django.utils.translation import gettext_noop, pgettext

from accessions.permissions import require_receiver
from animals.selectors import offered_animals, offered_species, search_animals, with_identifiers
from catalog.selectors import offered_specimen_types, orderable_tests, panels_for_species
from clients.models import ClientSite
from clients.portal import current_access, portal_sites

from .selectors import require_portal

# Messages a portal request can show are marked here and translated where the portal shows them
# (submissions.views.portal_errors); staff pages keep them in English.
STALE = gettext_noop(
    "This choice changed or is no longer available. Check the current list and choose again."
)
SITE_REQUIRED = gettext_noop("Choose one of your sites. Your access covers its listed sites only.")


def token(row):
    """Stable across page redraws. Covers every field used in the copy."""
    if not row:
        return ""
    message = json.dumps(row, sort_keys=True)
    digest = salted_hmac("submissions.option", message, algorithm="sha256").hexdigest()
    return f"{row['kind']}-{row['id']}-{digest}"


def record_id(choice, kind):
    if isinstance(choice, str) and (
        match := re.fullmatch(rf"{kind}-([1-9][0-9]{{0,18}})-[0-9a-f]{{64}}", choice)
    ):
        number = int(match[1])
        if number < 2**63:
            return number
    raise ValidationError(STALE)


def selected(options, value):
    if not isinstance(value, str) or value not in options:
        raise ValidationError(STALE)
    return options[value]


def _record(kind, record, name=None):
    return {
        "kind": kind,
        "id": record.pk,
        "code": record.code,
        "name": name or record.name,
        "revision": record.revision,
    }


def _options(rows):
    return {token(row): row for row in rows}


def _match(animal):
    return {
        "kind": "animal",
        "id": animal.pk,
        "number": animal.number,
        "name": animal.name,
        "species": animal.species_id,
        "revision": animal.revision,
        "identifiers": [
            {"scheme": item.scheme, "value": item.value, "revision": item.revision}
            for item in animal.active_identifiers
        ],
    }


def _offer(species, specimen_type):
    tests = {
        test.pk: {
            **_record("test", test),
            "version": test.current_revision.number,
        }
        for test in orderable_tests(species=species, specimen_type=specimen_type)
        .filter(section__is_active=True)
        .order_by("name", "pk")
    }
    rows = list(tests.values())
    for panel in panels_for_species(species):
        members = panel.current_revision.test_ids
        if members and all(pk in tests for pk in members):
            rows.append(
                {
                    **_record("panel", panel),
                    "version": panel.current_revision.number,
                    "members": [tests[pk] for pk in members],
                }
            )
    return _options(rows)


class Choices:
    """Lives only for one authorized reading, or one mutation after its locks."""

    def __init__(self, user, submission=None):
        if submission is None:
            require_portal(user)
            self.client_id = user.client_id
        else:
            require_receiver(user)
            self.client_id = submission.client_id
        self.user = user
        self.receiving = submission is not None
        self._offers = {}

    @cached_property
    def sites(self):
        sites = (
            ClientSite.objects.filter(client_id=self.client_id, is_active=True)
            if self.receiving
            else portal_sites(self.user)
        )
        return _options(_record("site", site) for site in sites.order_by("name", "pk"))

    @cached_property
    def allows_no_site(self):
        """Staff receive with or without a site. A portal account sends without one only with
        whole-organization access: a site-limited grant covers its listed sites alone."""
        if self.receiving:
            return True
        access = current_access(self.user)
        return access is not None and access.whole_organization

    @cached_property
    def species(self):
        return _options(_record("species", row, row.common_name) for row in offered_species())

    @cached_property
    def types(self):
        return _options(_record("type", row) for row in offered_specimen_types())

    def offer(self, species, specimen_type):
        if species not in self.species or specimen_type not in self.types:
            return {}
        pair = (self.species[species]["id"], self.types[specimen_type]["id"])
        if pair not in self._offers:
            self._offers[pair] = _offer(*pair)
        return self._offers[pair]

    def matches(self, species, text="", chosen=""):
        """Narrow candidates by name, number or identifier, with any current choice."""
        require_receiver(self.user)
        if species not in self.species:
            return {}
        active = offered_animals(self.client_id).filter(species_id=self.species[species]["id"])
        rows = {}
        if chosen:
            try:
                pk = record_id(chosen, "animal")
            except ValidationError:
                return {}
            rows.update(_options(_match(row) for row in with_identifiers(active.filter(pk=pk))))
        if text.strip():
            found = search_animals(active, text[:100])
            rows.update(_options(_match(row) for row in with_identifiers(found)[:20]))
        return rows


def label(row):
    if not row:
        return ""
    if row["kind"] == "site" and not row["code"]:
        return f"{row['name']} (site #{row['id']})"
    return f"{row['name']} ({row['code']})" if row["code"] else row["name"]


def offered_label(row):
    """A test or panel as the form offers it and a receipt's differences name it, in the active
    language: a panel says so, and lists its members."""
    if row["kind"] == "panel":
        members = ", ".join(label(test) for test in row["members"])
        return pgettext("request line", "Panel · %(name)s · %(members)s") % {
            "name": label(row),
            "members": members,
        }
    return label(row)
