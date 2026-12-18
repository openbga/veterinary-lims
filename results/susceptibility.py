"""Antimicrobial susceptibility results: a measured value per drug of the ordered panel, each
interpreted with the laboratory's breakpoints (catalog.breakpoints) when it is saved.

The order is on a culture isolate. Its interpretation reads, under the accession lock the save
holds, the isolate's identification (the culture finding on its parent specimen that lists it),
the subject's species and the body site (the type of the received specimen it came from). Every
save of the line works every drug's interpretation again from what stands then, and keeps a copy
of each breakpoint used, so a later change to the table or to the identification never changes a
saved result; saving the line again does, with a reason.

A value is a number (an MIC in µg/mL, or a zone diameter in mm) with an optional qualifier typed
before it: <= or ≤, <, >= or ≥, or >. A drug left empty was not tested and is not reported.
"""

import re
from decimal import Decimal
from typing import NamedTuple

from django.core.exceptions import ValidationError
from django.db.models import Q

from accessions.models import Subject
from accessions.specimen_models import DerivedKind, Specimen
from catalog import breakpoints
from catalog.breakpoint_models import Interpretation
from catalog.models import SUSCEPTIBILITY_KINDS, SUSCEPTIBILITY_UNITS, ChoiceValue, ResultKind

from .models import Result

NUMBER = re.compile(r"[0-9]{1,12}(\.[0-9]{1,6})?")
ON_ISOLATE = "Enter a susceptibility result on an order for a culture isolate."
NEEDS_DRUG = "A susceptibility line takes a value in each drug's box."
NOT_A_NUMBER = (
    "Enter a number with up to 6 decimal places, with <=, <, >= or > before it when reported."
)
MIC_POSITIVE = "An MIC is above 0."
NOT_OFFERED = "Choose a drug of this panel's list."
CHANGED = "This drug's name changed. Check the value and save again."
SHORT = {
    Interpretation.SUSCEPTIBLE: "S",
    Interpretation.INTERMEDIATE: "I",
    Interpretation.SDD: "SDD",
    Interpretation.RESISTANT: "R",
    Interpretation.NONE: "no interpretation",
}


class Measurement(NamedTuple):
    """A drug of the panel (its ChoiceValue id) and its value as typed."""

    drug: int
    text: str


def is_susceptibility(kind):
    return kind in SUSCEPTIBILITY_KINDS


def read_value(text, kind):
    """(qualifier as kept, Decimal, text as kept) for a value typed on a line of `kind`."""
    text = (text or "").strip()
    qualifier, rest = "", text
    for typed in sorted(breakpoints.QUALIFIERS, key=len, reverse=True):
        if text.startswith(typed):
            qualifier, rest = breakpoints.QUALIFIERS[typed], text[len(typed) :].strip()
            break
    if not NUMBER.fullmatch(rest):
        raise ValidationError(NOT_A_NUMBER)
    number = Decimal(rest)
    if kind == ResultKind.MIC and number <= 0:
        raise ValidationError(MIC_POSITIVE)
    return qualifier, number, f"{qualifier}{rest}"


def field_name(component_id, drug_id):
    return f"line-{component_id}-drug-{drug_id}"


def validate(line, measurements, errors):
    """Field errors for the values given, before anything is locked. Returns the readings by
    drug id of those that read."""
    read = {}
    for item in measurements:
        if not isinstance(item, Measurement) or type(item.drug) is not int or item.drug <= 0:
            raise ValidationError(NOT_OFFERED)
        try:
            read[item.drug] = read_value(item.text, line.kind)
        except ValidationError as exc:
            errors.setdefault(field_name(line.component_id, item.drug), []).extend(exc.messages)
    return read


# --- What the interpretation reads ---------------------------------------------------------------


class Isolate(NamedTuple):
    specimen: object
    organism: dict | None  # the identification's id, code and label, or None
    note: str  # why there is no organism to interpret with, or ""
    species: object
    site: object  # the received specimen's type


def isolate_of(order):
    """What an order's susceptibility is interpreted for, read under the accession lock the caller
    holds; ValidationError when the order is not on a culture isolate."""
    specimen = order.specimen
    if specimen.kind != DerivedKind.ISOLATE or specimen.parent_id is None:
        raise ValidationError(ON_ISOLATE)
    received = specimen
    while received.parent_id is not None:
        received = Specimen.objects.select_related("specimen_type").get(pk=received.parent_id)
    found = {}
    for findings in Result.objects.filter(
        order__specimen_id=specimen.parent_id,
        order__accession_id=specimen.accession_id,
        kind=ResultKind.CULTURE,
        findings__contains=[{"specimen": specimen.pk}],
    ).values_list("findings", flat=True):
        for row in findings:
            if row["specimen"] == specimen.pk and row["identification"]:
                value = row["identification"]
                found[value["id"]] = {k: value[k] for k in ("id", "code", "label")}
    organism, note = None, breakpoints.NO_IDENTIFICATION
    if len(found) == 1:
        organism, note = next(iter(found.values())), ""
    elif found:
        note = "No interpretation: the isolate has more than one identification."
    # The subject as it stands, which an amendment may have corrected in this transaction.
    species = Subject.objects.select_related("species").get(pk=specimen.subject_id).species
    return Isolate(specimen, organism, note, species, received.specimen_type)


def work(line, read, drugs, isolate, *, lock=True):
    """The copy a result keeps: the isolate's facts and a row per drug given, in the list's
    order, with its interpretation and the breakpoint used (held FOR SHARE unless `lock` is
    false, for a page's reading)."""
    rows = []
    for drug in sorted((drugs[pk] for pk in read), key=lambda v: (v.order, v.code, v.pk)):
        qualifier, number, text = read[drug.pk]
        found, note = None, isolate.note
        if isolate.organism is not None:
            found, note = breakpoints.applicable(
                measure=line.kind,
                species_id=isolate.species.pk,
                drug_id=drug.pk,
                identification_id=isolate.organism["id"],
                site_id=isolate.site.pk,
                lock=lock,
            )
        interpretation = Interpretation.NONE
        if found is not None:
            interpretation, note = breakpoints.interpret(found, qualifier, number)
        rows.append(
            {
                "drug": {
                    "id": drug.pk,
                    "code": drug.code,
                    "label": drug.label,
                    "revision": drug.revision,
                },
                "value": text,
                "interpretation": interpretation.value,
                "note": note,
                "breakpoint": breakpoints.copy(found) if found is not None else None,
            }
        )
    return {
        "measure": line.kind,
        "unit": SUSCEPTIBILITY_UNITS[line.kind],
        "isolate": isolate.specimen.display_code,
        "organism": isolate.organism,
        "species": {"code": isolate.species.code, "name": isolate.species.common_name},
        "body_site": {"code": isolate.site.code, "name": isolate.site.name},
        "rows": rows,
    }


def summary(copy):
    """The line's value_text: each drug's code, value and interpretation."""
    return " · ".join(
        f"{row['drug']['code']} {row['value']} {SHORT[row['interpretation']]}"
        for row in copy["rows"]
    )


def saved_values(result):
    """Drug id to the value as kept, of a saved result."""
    if result is None or not result.susceptibility:
        return {}
    return {row["drug"]["id"]: row["value"] for row in result.susceptibility["rows"]}


# --- How it reads --------------------------------------------------------------------------------


def label(interpretation):
    return Interpretation(interpretation).label


def table(copy):
    """Rows as pages, the PDF and report copies show them."""
    return {
        "isolate": copy["isolate"],
        "organism": copy["organism"]["label"] if copy["organism"] else "",
        "unit": copy["unit"],
        "measure": "MIC" if copy["measure"] == ResultKind.MIC else "Zone diameter",
        "rows": [
            {
                "drug": row["drug"]["label"],
                "value": row["value"],
                "interpretation": label(row["interpretation"]),
                "note": row["note"],
                "breakpoint": breakpoints.describe(row["breakpoint"]) if row["breakpoint"] else "",
            }
            for row in copy["rows"]
        ],
    }


def drug_count(line):
    """How many drugs a frozen revision line's panel can show: every value of its list."""
    return ChoiceValue.objects.filter(choice_list_id=line["choice_list"]["id"]).count()


def offered_drugs(component, result, posted=None):
    """The drugs an entry form draws for a line: the list's active values, those the line holds
    and, on a post, those given (so a drug retired meanwhile is said on its own box)."""
    current = set(saved_values(result))
    prefix = f"line-{component.component_id}-drug-"
    for key in posted or ():
        if key.startswith(prefix) and key[len(prefix) :].isdigit():
            current.add(int(key[len(prefix) :]))
    return list(
        ChoiceValue.objects.filter(
            Q(is_active=True) | Q(pk__in=current), choice_list_id=component.choice_list_id
        ).order_by("order", "code", "pk")
    )


def drift(order, component, result, drugs):
    """The drugs of a saved line whose interpretation or breakpoint, or the isolate's
    identification, would read otherwise if the line were saved now, from a page's reading
    (nothing locked). Saving any line of the order works the line again, so the entry page says
    so before it is saved."""
    if result is None or not result.susceptibility:
        return []
    try:
        isolate = isolate_of(order)
        read = {
            row["drug"]["id"]: read_value(row["value"], component.kind)
            for row in result.susceptibility["rows"]
        }
        by_id = {value.pk: value for value in drugs}
        if not read.keys() <= by_id.keys():
            return []
        now = work(component, read, by_id, isolate, lock=False)
    except ValidationError:
        return []
    saved = {row["drug"]["id"]: row for row in result.susceptibility["rows"]}

    def key(row):
        bp = row["breakpoint"]
        return row["interpretation"], bp and (bp["id"], bp["revision"]), row["note"]

    if now["organism"] != result.susceptibility["organism"]:
        # A corrected identification relabels every drug, even where nothing else changes.
        return [row["drug"]["label"] for row in now["rows"]]
    return [
        row["drug"]["label"] for row in now["rows"] if key(row) != key(saved[row["drug"]["id"]])
    ]
