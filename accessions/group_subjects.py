"""The group facts shown when receiving, and the copy kept by a subject.

The receipt holds the organizations and collection premises before the species and group.
A later correction works from the subject and never rereads the group's current details.
"""

import json
from decimal import Decimal

from django.core import signing
from django.core.exceptions import ValidationError
from django.utils.crypto import constant_time_compare

from animals.group_selectors import client_option, offered_groups, site_option
from animals.models import AnimalGroup, Species
from jobs.locks import share_lock

COUNT_LABELS = {
    "group_total": "Number in group",
    "group_affected": "Number affected",
    "group_dead": "Number dead",
}
MAX_DIGITS = 19
GROUP_NOT_OFFERED = "Choose an active group of the submitting or owner organization."
GROUP_CHANGED = "This group changed. Choose it again and check its details and counts."
GROUP_PREMISES = "Choose the group's premises as the collection premises."
KEEP_PREMISES = "Keep the collection premises recorded for this group at receipt."
GROUP_REQUIRED = "Choose the group these counts describe, or clear all three counts."


def group_copy(group):
    site = group.premises
    return {
        "number": group.number,
        "name": group.name,
        "kind": group.kind,
        "species": group.species.common_name,
        "production_class": group.production_class,
        "premises": {
            "name": site.name,
            "premises_number": site.premises_number,
            "location_identifier": site.location_identifier,
            "demonstration": site.premises_demo,
        },
    }


def group_option(group):
    parts = [
        group.number,
        group.name,
        group.get_kind_display(),
        group.species.common_name,
        group.production_class,
        client_option(group.client),
        site_option(group.premises),
    ]
    return " · ".join(part for part in parts if part)


def group_token(group):
    """An opaque check on every displayed fact and the identity of each chosen record."""
    facts = [
        group.pk,
        group.revision,
        group.species_id,
        group.client_id,
        group.client.name,
        group.client.account_number,
        group.premises_id,
        group.premises.code,
        group_copy(group),
    ]
    signature = signing.Signer(salt="accessions.group").signature(json.dumps(facts, sort_keys=True))
    return f"{group.pk}:{signature}"


def group_counts(values):
    """All three answers together. None is unknown. Affected and dead can overlap."""
    if values is None:
        return dict.fromkeys(COUNT_LABELS)
    if not isinstance(values, dict) or values.keys() != COUNT_LABELS.keys():
        raise ValidationError("Give all three counts, leaving unknown values blank.")
    out = {}
    errors = {}
    for field, value in values.items():
        if value is None:
            out[field] = None
            continue
        if type(value) not in (int, Decimal):
            errors[field] = "Give a whole number."
            continue
        value = Decimal(value)
        if (
            not value.is_finite()
            or value < 0
            or value >= 10**MAX_DIGITS
            or value != value.to_integral_value()
        ):
            errors[field] = f"Give a whole number from 0 to {10**MAX_DIGITS - 1}."
        elif field == "group_total" and value == 0:
            errors[field] = "Give a positive group size or leave it blank."
        else:
            out[field] = value.to_integral_value()
    total = out.get("group_total")
    if total is not None:
        for field in ("group_affected", "group_dead"):
            if out.get(field) is not None and out[field] > total:
                errors[field] = "This count cannot exceed the number in the group."
    if errors:
        raise ValidationError(errors)
    return out


def counts_of(subject):
    return {field: getattr(subject, field) for field in COUNT_LABELS}


def recorded_group(subject):
    """Receipt and correction history. Convert exact whole numbers for JSON."""
    return {
        "group": subject.group_id,
        **subject.group_snapshot,
        **{
            key: int(value) if value is not None else None
            for key, value in counts_of(subject).items()
        },
    }


def held_group(accession, group_id, shown):
    """Read the choice again after its locks. The caller holds the client and premises."""
    owners = [accession.submitter_id, accession.owner_id]
    offered = offered_groups(owners)
    species_id = offered.filter(pk=group_id).values_list("species_id", flat=True).first()
    if species_id is None:
        raise ValidationError({"group": GROUP_NOT_OFFERED})
    share_lock(Species, [species_id])
    share_lock(AnimalGroup, [group_id])
    group = offered.filter(pk=group_id).first()
    if group is None:
        raise ValidationError({"group": GROUP_NOT_OFFERED})
    if accession.collection_premises_id != group.premises_id:
        raise ValidationError({"collection_premises": GROUP_PREMISES})
    if (
        group.species_id != species_id
        or not isinstance(shown, str)
        or not constant_time_compare(shown, group_token(group))
    ):
        raise ValidationError({"group": GROUP_CHANGED})
    return group
