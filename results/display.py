"""How a result's values read on pages and in the history: one wording for every page.

Limits and numbers are written from their Decimals without an exponent, with the places they
were typed with. An interval whose limits are demonstration values says so wherever it is shown.
"""

from animals.vocabulary import describe_days

from .models import Judgement

DEMO_MARK = "demonstration values"
VALUE_DEMO_MARK = "demonstration value"
FLAG_DEMO_MARK = "demonstration limits"


def number_text(value):
    return "" if value is None else format(value, "f")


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


def judgement_note(values):
    """What a number's comparison says beyond its flag: that no interval matched, or that the one
    found is in another unit and was not compared. "" otherwise."""
    if values is None:
        return ""
    if values.titre_interpretation:
        label = values.get_titre_interpretation_display()
        mark = " (demonstration settings)" if values.titre_is_demo else ""
        return f"{label} ({values.titre_species}){mark}"
    if values.judgement == Judgement.NO_INTERVAL:
        return "No reference interval matches this animal."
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
