"""The reporting settings a titre component keeps and its test revision freezes.

A series holds the exact dilution labels a laboratory reports. A cutoff row names a
species by its permanent code, then the last negative and the first positive dilution.
Keeping the same notation in the catalog, order and form avoids reformatting values.
"""

import re
from decimal import Decimal
from itertools import pairwise

from django.core.exceptions import ValidationError

from animals.models import CODE_MAX, CODE_PATTERN, Species

DILUTION = re.compile(r"1:[1-9][0-9]{0,11}")
SERIES_HELP = "List the reported dilutions in increasing order, separated by spaces."
CUTOFF_HELP = (
    "Optional. On each line enter a species code, the highest negative dilution and the "
    "lowest positive dilution, separated by spaces. Values between them are suspect."
)
FORMAT = "Use 1: followed by a positive whole number of up to 12 digits without leading zeros."


def reciprocal(label):
    """The exact reciprocal of a validated dilution label."""
    return Decimal(label[2:])


def series_text(settings):
    return " ".join(settings["series"])


def cutoff_text(settings):
    return "\n".join(
        f"{code} {limits['negative']} {limits['positive']}"
        for code, limits in sorted(settings["cutoffs"].items())
    )


def describe(settings):
    if not settings:
        return ""
    parts = [", ".join(settings["series"])]
    for code, limits in sorted(settings["cutoffs"].items()):
        parts.append(
            f"{code} negative through {limits['negative']}, positive from {limits['positive']}"
        )
    if not settings["cutoffs"]:
        parts.append("No species cutoffs")
    if settings["is_demo"]:
        parts.append("Demonstration settings")
    return " · ".join(parts)


def settings_for(*, is_titre, series, cutoffs, demo=False):
    """Validate the text from the component form or seed. No defaults for a laboratory."""
    if not isinstance(series, str):
        raise ValidationError({"titre_series": SERIES_HELP})
    if not isinstance(cutoffs, str):
        raise ValidationError({"titre_cutoffs": CUTOFF_HELP})
    if type(demo) is not bool:
        raise ValidationError("Say whether these are demonstration settings.")
    if not is_titre:
        if series.strip() or cutoffs.strip() or demo:
            field = "titre_cutoffs" if cutoffs.strip() else "titre_series"
            raise ValidationError({field: "Only a titre result has a series or species cutoffs."})
        return None
    labels = series.split()
    if not labels:
        raise ValidationError({"titre_series": "Give the dilution series for this titre."})
    if any(not DILUTION.fullmatch(label) for label in labels):
        raise ValidationError({"titre_series": FORMAT})
    if any(reciprocal(a) >= reciprocal(b) for a, b in pairwise(labels)):
        raise ValidationError({"titre_series": "List each dilution once in increasing order."})

    rules = {}
    for index, line in enumerate(cutoffs.splitlines(), start=1):
        if not line.strip():
            continue
        fields = line.split()
        if len(fields) != 3:
            raise ValidationError(
                {"titre_cutoffs": f"Line {index} needs a species code and two dilutions."}
            )
        code, negative, positive = fields
        code = code.upper()
        if len(code) > CODE_MAX or not re.fullmatch(CODE_PATTERN, code):
            raise ValidationError({"titre_cutoffs": f"Check the species code on line {index}."})
        if code in rules:
            raise ValidationError({"titre_cutoffs": f"Give only one pair of cutoffs for {code}."})
        if not DILUTION.fullmatch(negative) or not DILUTION.fullmatch(positive):
            raise ValidationError({"titre_cutoffs": f"Check the dilutions for {code}. {FORMAT}"})
        if reciprocal(negative) >= reciprocal(positive):
            raise ValidationError(
                {"titre_cutoffs": f"The positive cutoff must be higher for {code}."}
            )
        rules[code] = {"negative": negative, "positive": positive}
    return {"series": labels, "cutoffs": rules, "is_demo": demo}


def species_ids(settings):
    """Plan the species locks. Codes are permanent, and status is checked under lock."""
    if not settings or not settings["cutoffs"]:
        return []
    codes = settings["cutoffs"]
    return list(Species.objects.filter(code__in=codes).values_list("pk", flat=True))


def check_species(settings, held, previous=None):
    if not settings:
        return
    current = {species.code: species for species in held.rows[Species].values()}
    kept = previous["cutoffs"] if previous else {}
    for code in settings["cutoffs"]:
        if code not in current or (not current[code].is_active and code not in kept):
            raise ValidationError(
                {"titre_cutoffs": f"Choose an active species code in place of {code}."}
            )
