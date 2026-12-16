"""The laboratory's administrative requirements, stored only on a test revision.

An absent key is an ordinary revision, including every revision before official forms.
A present key must be complete. There are no starter policies or inferred time limits.
"""

import datetime
import re

from django.core.exceptions import ValidationError
from django.utils.html import format_html

FORM_NUMBER_MAX = 60
EDITION_MAX = 40
MAX_DAYS = (datetime.date.max - datetime.date.min).days
REQUIRED_FIELDS = {
    "owner": "Owner or producer",
    "client_reference": "Client's reference",
    "collection_premises": "Collection premises",
    "veterinarian": "Submitting veterinarian",
    "accreditation": "Veterinarian accreditation number",
    "animal_identifier": "Animal identifier on the form",
    "description": "Animal description",
    "markings": "Markings or explicit absence",
    "home_premises": "Home premises",
}


def clean_text(value, *, name, limit, required=False):
    if not isinstance(value, str) or (value.strip() and not value.strip().isprintable()):
        raise ValidationError({name: "Use one line of printable text."})
    value = value.strip()
    if required and not value:
        raise ValidationError({name: "This field is required for an official test."})
    if len(value) > limit:
        raise ValidationError({name: f"Keep this to {limit} characters."})
    return value


def policy(value):
    """Check a complete policy and keep the requirements in display order."""
    if value is None:
        return None
    if not isinstance(value, dict) or set(value) != {
        "number",
        "edition",
        "max_days",
        "required_fields",
    }:
        raise ValidationError("Give the official form number, edition, window and field choices.")
    days = value["max_days"]
    if type(days) is not int or not 0 <= days <= MAX_DAYS:
        raise ValidationError({"max_days": "Give a whole number of days, zero or more."})
    fields = value["required_fields"]
    if (
        not isinstance(fields, list)
        or any(not isinstance(key, str) or key not in REQUIRED_FIELDS for key in fields)
        or len(set(fields)) != len(fields)
    ):
        raise ValidationError({"required_fields": "Choose each required field once from the list."})
    return {
        "number": clean_text(
            value["number"], name="form_number", limit=FORM_NUMBER_MAX, required=True
        ),
        "edition": clean_text(value["edition"], name="edition", limit=EDITION_MAX, required=True),
        "max_days": days,
        "required_fields": [key for key in REQUIRED_FIELDS if key in fields],
    }


def keep_spaces(text):
    """For native option labels and ReportLab, where CSS cannot keep a run of spaces.

    Ordinary spaces between words remain available for wrapping. Display only.
    """
    return re.sub(" {2,}", lambda run: "\xa0" * len(run[0]), text)


def requirements(value):
    """Escaped label for the catalog, its history and the choice on an accession."""
    if not value:
        return "Ordinary test"
    days = value["max_days"]
    labels = ["draw date", "serial", *(REQUIRED_FIELDS[key] for key in value["required_fields"])]
    return format_html(
        '<span class="vr-verbatim">{}</span>',
        f"Official form {value['number']}, edition {value['edition']} · "
        f"{days} calendar day{'s' if days != 1 else ''} at most · "
        f"Required fields include {', '.join(labels)}.",
    )
