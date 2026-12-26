"""Compare stable row identities, even when a row has been removed or a match is new.

A receipt stores its differences in English, as a record. The request's staff page words the same
rows in the person's language (core.language) from the two copies kept with it (in_words)."""

from django.utils import translation
from django.utils.translation import gettext as _

from animals.models import identifier_key

from .choices import label, offered_label


def _identity(animal):
    return " · ".join(
        value
        for value in (
            animal["name"],
            label(animal["species"]),
            animal["scheme_label"],
            animal["identifier"],
        )
        if value
    )


def _offering(item):
    return ", ".join(
        f"{offered_label(row)} v{row['version']}"
        + (
            " (" + ", ".join(f"{m['code']} v{m['version']}" for m in row["members"]) + ")"
            if row.get("members")
            else ""
        )
        for row in item["requested"]
    )


def _facts(copy):
    """Compare the structured values independently of their human-readable labels."""
    site = copy["site"]
    facts = {
        _("Site"): (site["id"] if site else None, label(site)),
        _("Reference"): (copy["reference"], copy["reference"]),
        _("Collection date"): (copy["collected_on"], copy["collected_on"]),
    }
    for animal in copy["animals"]:
        number = animal["key"][1:]
        facts[_("Animal %(number)s") % {"number": number}] = (
            (animal["name"], animal["species"]["id"], animal["scheme"], animal["identifier"]),
            _identity(animal),
        )
        for item in animal["specimens"]:
            keys = {"animal": number, "specimen": item["key"][1:]}
            facts[_("Animal %(animal)s, specimen %(specimen)s") % keys] = (
                (item["type"]["id"], item["containers"]),
                f"{label(item['type'])} × {item['containers']}",
            )
            facts[_("Animal %(animal)s, specimen %(specimen)s, requests") % keys] = (
                item["requested"],
                _offering(item),
            )
    return facts


def _changes(original, actual):
    """The rows in the active language: [what, before, after]."""
    before, after = _facts(original), _facts(actual)
    changes = []
    for field in before | after:
        old, old_label = before.get(field, (None, ""))
        new, new_label = after.get(field, (None, ""))
        if old != new:
            changes.append([field, old_label, new_label])
    for animal in actual["animals"]:
        if not (match := animal.get("match")):
            continue
        number = {"number": animal["key"][1:]}
        if animal["name"] and animal["name"] != match["name"]:
            changes.append(
                [
                    _("Animal %(number)s, name on matched record") % number,
                    animal["name"],
                    match["name"],
                ]
            )
        if animal["identifier"] and not any(
            item["scheme"] == animal["scheme"]
            and identifier_key(item["value"]) == identifier_key(animal["identifier"])
            for item in match["identifiers"]
        ):
            changes.append(
                [
                    _("Animal %(number)s, identifier on matched record") % number,
                    animal["identifier"],
                    _("No match"),
                ]
            )
    return changes


def differences(original, actual):
    """The rows a receipt stores: English whatever language the person receiving it reads."""
    with translation.override("en"):
        return _changes(original, actual)


def in_words(stored, original, actual, named):
    """A receipt's `stored` differences for the active language, compared again from its two
    copies as `named` words them. Rows the comparison no longer gives as they were stored are
    shown as stored: the page never states a difference the receipt did not record."""
    if differences(original, actual) != stored:
        return stored
    return _changes(named(original), named(actual))
