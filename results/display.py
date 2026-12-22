"""How a result's values read on pages and in the history: one wording for every page.

Limits and numbers are written from their Decimals without an exponent, with the places they
were typed with. An interval whose limits are demonstration values says so wherever it is shown.
"""

from animals.vocabulary import describe_days
from catalog.calculations import describe, inputs
from catalog.intervals import critical_label as thresholds_label

from . import findings, susceptibility
from .models import Judgement

DEMO_MARK = "demonstration values"
VALUE_DEMO_MARK = "demonstration value"
FLAG_DEMO_MARK = "demonstration limits"
# What judgement_note says of a number no reference interval applies to, for the accession's
# animal, group or pool. A released copy keeps the note as written (reports.content), so the
# report's page finds those lines by this text (reports.display.without_interval).
NO_INTERVAL_ANIMAL = "No reference interval matches this animal."
NO_INTERVAL_GROUP = "No reference interval matches this group."
NO_INTERVAL_POOL = "No individual reference interval applies to this pool."
NO_INTERVAL_NOTES = (NO_INTERVAL_ANIMAL, NO_INTERVAL_GROUP, NO_INTERVAL_POOL)


def number_text(value):
    return "" if value is None else format(value, "f")


def _formula(formula, codes, decimals):
    places = "decimal place" if decimals == 1 else "decimal places"
    return f"{describe(formula, codes)} · {decimals} {places}"


def _input_label(row):
    if row["not_done"]:
        value = f"Not done ({row['not_done']})"
    else:
        value = f"{row['value']} {row['unit']}".strip()
    if row["is_demo"]:
        value += f" ({VALUE_DEMO_MARK})"
    return f"{row['code']} = {value} (revision {row['revision']})"


def working(copy):
    """Working from this revision alone, including the original scale of each input."""
    codes = {row["component"]: row["code"] for row in copy["inputs"]}
    formula = _formula(copy["formula"], codes, copy["decimals"])
    return " · ".join([formula, *(_input_label(row) for row in copy["inputs"])])


def _pending_calculation(line, lines):
    """Show available inputs and name missing ones while a calculation is pending."""
    pair = inputs(line.calculation)
    codes = {pk: lines[pk].component.code for pk in pair}
    parts = [_formula(line.calculation, codes, line.decimals)]
    for pk in pair:
        result = lines[pk].result
        if result is None:
            parts.append(f"Waiting for {codes[pk]}")
        else:
            parts.append(f"{codes[pk]} = {value_label(result)} (revision {result.revision})")
    return " · ".join(parts)


def value_row(line, by_id, subject=None):
    """The same value, interpretation and working on all staff order pages."""
    result = line.result
    explanation = ""
    if line.component.calculation:
        explanation = (
            working(result.calculation) if result else _pending_calculation(line.component, by_id)
        )
    return {
        "line": line.component,
        "value": value_label(result),
        "narrative": result.narrative if result else None,
        "is_demo": bool(result and result.is_demo),
        "flag": flag_label(result),
        "critical": critical_label(result),
        "critical_limits": critical_limits(result),
        "limits": limits_label(result),
        "note": "" if result and result.findings else judgement_note(result, subject),
        "working": explanation,
        "findings": [findings.describe(item) for item in result.findings]
        if result and result.findings
        else [],
        "susceptibility": susceptibility.table(result.susceptibility)
        if result and result.susceptibility
        else None,
    }


def value_label(values):
    """A line's value as it reads: the number with its qualifier as typed and its unit, the label
    chosen, the text, or "Not done: <reason>"."""
    if values is None:
        return ""
    if values.not_done_reason:
        text = f"Not done: {values.not_done_reason}"
    elif values.unit_symbol:
        text = f"{values.value_text} {values.unit_symbol}"
    else:
        text = values.value_text
    return f"{text} ({VALUE_DEMO_MARK})" if values.is_demo else text


def limits_label(values):
    """The interval a number was judged against, as kept with it: 3.0 to 10.0 g/L, from 3.0 g/L,
    up to 10.0 g/L; marked when its limits are demonstration values. "" without one."""
    if values is None or values.judgement not in (Judgement.JUDGED, Judgement.OTHER_UNIT):
        return ""
    low, high = number_text(values.interval_low), number_text(values.interval_high)
    if low and high:
        text = f"{low} to {high}"
    elif low:
        text = f"from {low}"
    else:
        text = f"up to {high}"
    if values.interval_unit_symbol:
        text += f" {values.interval_unit_symbol}"
    if values.interval_is_demo:
        text += f" ({DEMO_MARK})"
    return text


def flag_label(values):
    """A number's flag as pages show it, wherever they do: Low or High, marked when the limits it
    was worked from are demonstration values (rule 24), even for a measured value. "" without
    one."""
    if values is None or not values.flag:
        return ""
    text = values.get_flag_display()
    return f"{text} ({FLAG_DEMO_MARK})" if values.interval_is_demo else text


def critical_label(values):
    if values is None or not values.critical_flag:
        return ""
    label = f"Critical {values.critical_flag}"
    return f"{label} ({FLAG_DEMO_MARK})" if values.interval_is_demo else label


def critical_limits(values):
    if values is None:
        return ""
    label = thresholds_label(values.critical_low, values.critical_high, values.interval_unit_symbol)
    return f"{label} ({DEMO_MARK})" if label and values.interval_is_demo else label


def judgement_note(values, subject=None):
    """What a number's comparison says beyond its flag: that no interval matched, or that the one
    found is in another unit and was not compared. "" otherwise. `subject`, the accession's
    animal or group, names which one no interval matched; without it the note names the animal."""
    if values is None:
        return ""
    if values.findings:
        return "\n".join(findings.describe(item) for item in values.findings)
    if values.titre_interpretation:
        label = values.get_titre_interpretation_display()
        mark = " (demonstration settings)" if values.titre_is_demo else ""
        return f"{label} ({values.titre_species}){mark}"
    if values.judgement == Judgement.NO_INTERVAL:
        if subject is not None and subject.is_pool:
            return NO_INTERVAL_POOL
        if subject is not None and subject.is_group:
            return NO_INTERVAL_GROUP
        return NO_INTERVAL_ANIMAL
    if values.judgement == Judgement.OTHER_UNIT:
        return "The reference interval is in another unit: not compared."
    return ""


def judged_age(values, subject):
    """The age a number was judged at as a person reads it ("10 days"), from the days saved with
    it; "about ..." when the animal's age is estimated (`subject`, the animal as the accession
    copied it, has no date of birth); "" for a line without a number or an age."""
    if values is None or values.value_decimal is None or values.age_days is None:
        return ""
    text = describe_days(values.age_days)
    return text if subject.birth_date is not None else f"about {text}"
