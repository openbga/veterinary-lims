"""A narrative line as entered, saved and printed.

The saved diagnoses also make up value_text. No generic result reader needs to see a private
description, and no client copy needs the saved narrative object. Only printed() decides which
sections leave the laboratory. Staff reviewing a result see the whole record and its print choice.
"""

from dataclasses import dataclass

from django.core.exceptions import ValidationError
from django.db import models

from .models import TEXT_MAX
from .values import storable


class PrintMode(models.TextChoices):
    FULL = "full", "Full report"
    DIAGNOSIS = "diagnosis", "Diagnosis only"


@dataclass(frozen=True)
class Narrative:
    diagnoses: str
    print_mode: str
    gross: str = ""
    microscopic: str = ""
    comment: str = ""


def normalize(text):
    if not isinstance(text, str):
        raise ValidationError("Enter the narrative as text.")
    value = storable(text).replace("\r\n", "\n").replace("\r", "\n").strip()
    if len(value) > TEXT_MAX:
        raise ValidationError(f"Keep each section to {TEXT_MAX} characters.")
    return value


def read_narrative(value):
    """Return the versioned value. Preserve the order of nonblank diagnosis lines."""
    if not isinstance(value, Narrative):
        raise ValidationError("Enter the narrative in its separate fields.")
    if value.print_mode not in PrintMode.values:
        raise ValidationError("Choose Full report or Diagnosis only.")
    diagnoses = [line.strip() for line in normalize(value.diagnoses).splitlines() if line.strip()]
    if not diagnoses:
        raise ValidationError("Enter at least one diagnosis, one per line.")
    return {
        "print_mode": value.print_mode,
        "gross": normalize(value.gross),
        "microscopic": normalize(value.microscopic),
        "diagnoses": diagnoses,
        "comment": normalize(value.comment),
    }


def _sections(value, *, full):
    if full and value["gross"]:
        yield "Gross description", value["gross"]
    if full and value["microscopic"]:
        yield "Microscopic description", value["microscopic"]
    yield "Diagnoses", "\n".join(value["diagnoses"])
    if full and value["comment"]:
        yield "Narrative comment", value["comment"]


def printed(value):
    """The only projection for a report, including a report amendment."""
    sections = _sections(value, full=value["print_mode"] == PrintMode.FULL)
    return "\n".join(f"{label}\n{text}" for label, text in sections)


def staff_label(value):
    """The complete saved result, including its print choice, for the staff history."""
    sections = _sections(value, full=True)
    return "\n".join(
        [PrintMode(value["print_mode"]).label, *(f"{label}\n{text}" for label, text in sections)]
    )
