"""Compare stable row identities, even when a row has been removed or a match is new."""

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
        "Site": (site["id"] if site else None, label(site)),
        "Reference": (copy["reference"], copy["reference"]),
        "Collection date": (copy["collected_on"], copy["collected_on"]),
    }
    for animal in copy["animals"]:
        prefix = f"Animal {animal['key'][1:]}"
        facts[prefix] = (
            (animal["name"], animal["species"]["id"], animal["scheme"], animal["identifier"]),
            _identity(animal),
        )
        for item in animal["specimens"]:
            name = f"{prefix}, specimen {item['key'][1:]}"
            facts[name] = (
                (item["type"]["id"], item["containers"]),
                f"{label(item['type'])} × {item['containers']}",
            )
            facts[f"{name}, requests"] = (item["requested"], _offering(item))
    return facts


def differences(original, actual):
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
        prefix = f"Animal {animal['key'][1:]}"
        if animal["name"] and animal["name"] != match["name"]:
            changes.append([f"{prefix}, name on matched record", animal["name"], match["name"]])
        if animal["identifier"] and not any(
            item["scheme"] == animal["scheme"]
            and identifier_key(item["value"]) == identifier_key(animal["identifier"])
            for item in match["identifiers"]
        ):
            changes.append(
                [f"{prefix}, identifier on matched record", animal["identifier"], "No match"]
            )
    return changes
