"""Reading what is typed for a result line, and judging a number against a reference interval.

Every path that turns typed text into a result goes through these functions (the entry service,
the seed and the tests); none reads a number another way.

A number is read exactly and never through a binary float: the text, spaces before and after
removed, is kept as typed, and the number is the Decimal it writes. What a number may look like:

- digits 0 to 9 only (another script's digits, such as ٣, are refused rather than read), an
  optional minus sign, and a point before the decimal places: 12, 0.5, -3.25;
- a leading zero before the point (0.5, not .5) and no other leading zero, so that a point is
  never missed on a report;
- no plus sign, no thousands separator or decimal comma (1,5 is refused: it reads as 1.5 or
  15 depending on the reader), no exponent (1e3), no spaces inside the number;
- at most the decimal places the component reports (its `decimals`, 0 to 6): entry never rounds,
  so a value with more places is refused and the person enters it as it is to be reported; fewer
  places are kept as typed (5 for a line of two places stays 5);
- at most 12 digits before the point, and 40 characters in all;
- optionally `<` or `>` first, with or without one space after it (`<5`, `> 100`), when the value
  lies below or above what the method measures. `<` or `>` alone, doubled, or followed by `=`, and
  `≤` or `≥`, are refused, as is anything else between it and the number (a tab, a line break,
  two spaces).

Text PostgreSQL cannot store (a NUL character, or an unpaired surrogate UTF-8 cannot encode) is
refused in every text read here: a number, a text result, a reason and a comment.

A negative zero is zero: -0 is kept as typed and read as 0.

A number is judged only against an interval in its own unit (results.intervals decides that).
Against an interval it is flagged low when it lies below the low limit and high when it lies above
the high limit; a value equal to a limit lies within. A value with a qualifier is flagged only by
what it says for certain: `<x` is low when x is at or below the low limit (every value it allows
is below the interval) and never high; `>x` is high when x is at or above the high limit and never
low. So `<5` against 3 to 10 is not flagged: it may lie within the interval.
"""

import re
from decimal import Decimal
from typing import NamedTuple

from django.core.exceptions import ValidationError

from catalog.titres import DILUTION, FORMAT, reciprocal

from .models import (
    DECIMAL_PLACES,
    NUMBER_TEXT_MAX,
    TEXT_MAX,
    WHOLE_DIGITS,
    Flag,
    Qualifier,
    TitreInterpretation,
)

# A plain number: an optional minus, a whole part with no leading zero but a lone 0, and decimal
# places after a point. ASCII digits only: Python's \d and Decimal() also accept other scripts'.
NUMBER = re.compile(r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?")

EMPTY = "Enter a value."
TOO_LONG = f"Keep the value to {NUMBER_TEXT_MAX} characters."
QUALIFIER_ALONE = "Give the number after {qualifier}."
ONE_QUALIFIER = "Use one < or >, then the number."
NOT_LESS_EQUAL = "Use < or > before the number; ≤ and ≥ are not used."
NO_PLUS = "Leave out the plus sign."
COMMA = "Use a point for decimal places and no thousands separator: 1.5 or 1500."
EXPONENT = "Write the number in full, without an exponent: 1000, not 1e3."
DIGITS = "Use the digits 0 to 9."
SPACES = "Write the number without spaces inside it."
AFTER_QUALIFIER = "Put at most one space between {qualifier} and the number."
NUL = "Remove the NUL character: it cannot be stored."
UNENCODABLE = "Remove the character that cannot be stored (an unpaired surrogate)."
LEADING_POINT = "Write a zero before the point: 0.5, not .5."
NOT_A_NUMBER = (
    "Enter a number such as 12 or 0.5, with < or > first when it lies beyond what is measured."
)
TOO_LARGE = f"Use {WHOLE_DIGITS} digits or fewer before the point."
WHOLE_ONLY = "This line reports whole numbers: enter no decimal places."
PLACES = "This line reports {places} decimal places: enter at most {places}."
ONE_PLACE = "This line reports 1 decimal place: enter at most 1."
TEXT_EMPTY = "Enter the result."
TEXT_TOO_LONG = f"Keep the text to {TEXT_MAX} characters."


class Reading(NamedTuple):
    """A number as typed: `text` (spaces before and after removed), the `qualifier` ("", "<" or
    ">") and the `number` it writes, a Decimal with the places typed and no negative zero."""

    text: str
    qualifier: str
    number: Decimal


def _why_not(rest):
    """The message for text that is not a plain number."""
    if rest.startswith("+"):
        return NO_PLUS
    if "," in rest:
        return COMMA
    if any(not ("0" <= ch <= "9") and ch.isdigit() for ch in rest) or any(
        ch.isnumeric() and not ("0" <= ch <= "9") for ch in rest
    ):
        return DIGITS
    if re.fullmatch(r"-?[0-9.]+[eE][+-]?[0-9]+", rest):
        return EXPONENT
    if any(ch.isspace() for ch in rest):
        return SPACES
    if re.fullmatch(r"-?\.[0-9]+", rest):
        return LEADING_POINT
    return NOT_A_NUMBER


def read_number(text, *, decimals):
    """Read `text` (a str) as a number for a line that reports `decimals` decimal places (0 to
    6): a Reading, or a ValidationError saying what to change. The rules are this module's
    docstring."""
    if not isinstance(text, str):
        raise TypeError("Give the value as text.")
    if type(decimals) is not int or not 0 <= decimals <= DECIMAL_PLACES:
        raise TypeError("Give the line's decimal places as a whole number from 0 to 6.")
    text = storable(text).strip()
    if not text:
        raise ValidationError(EMPTY)
    if len(text) > NUMBER_TEXT_MAX:
        raise ValidationError(TOO_LONG)
    qualifier, rest = Qualifier.NONE, text
    if text[0] in "≤≥":
        raise ValidationError(NOT_LESS_EQUAL)
    if text[0] in "<>":
        qualifier, rest = text[0], text[1:]
        rest = rest[1:] if rest.startswith(" ") else rest
        if not rest.strip():
            raise ValidationError(QUALIFIER_ALONE.format(qualifier=qualifier))
        if rest[0] in "<>=≤≥":
            raise ValidationError(ONE_QUALIFIER)
        if rest[0].isspace() or not rest[0].isprintable():
            raise ValidationError(AFTER_QUALIFIER.format(qualifier=qualifier))
    if not NUMBER.fullmatch(rest):
        raise ValidationError(_why_not(rest))
    number = Decimal(rest)
    whole = rest.lstrip("-").split(".")[0]
    if len(whole.lstrip("0")) > WHOLE_DIGITS:
        raise ValidationError(TOO_LARGE)
    places = len(rest.split(".")[1]) if "." in rest else 0
    if places > decimals:
        if decimals == 0:
            raise ValidationError(WHOLE_ONLY)
        raise ValidationError(ONE_PLACE if decimals == 1 else PLACES.format(places=decimals))
    if number.is_zero():
        number = number.copy_abs()  # -0 is 0 (PostgreSQL keeps no negative zero either)
    return Reading(text, qualifier, number)


def read_titre(text, settings):
    """Keep the dilution and optional qualifier as reported, checking the ordered series."""
    if not isinstance(text, str):
        raise ValidationError("Enter the titre as a dilution.")
    text = storable(text).strip()
    qualifier = text[0] if text and text[0] in "<>" else Qualifier.NONE
    label = text[1:].removeprefix(" ") if qualifier else text
    if not DILUTION.fullmatch(label):
        raise ValidationError(FORMAT)
    if label not in settings["series"]:
        raise ValidationError("Enter a dilution from this order's series.")
    return Reading(text, qualifier, reciprocal(label))


def interpret_titre(reading, settings, species):
    """An inequality gets a label only when the whole range has that interpretation."""
    limits = settings["cutoffs"].get(species)
    if limits is None:
        return TitreInterpretation.NO_RULE
    if reading.qualifier != Qualifier.ABOVE and reading.number <= reciprocal(limits["negative"]):
        return TitreInterpretation.NEGATIVE
    if reading.qualifier != Qualifier.BELOW and reading.number >= reciprocal(limits["positive"]):
        return TitreInterpretation.POSITIVE
    if reading.qualifier:
        return TitreInterpretation.AMBIGUOUS
    return TitreInterpretation.SUSPECT


def read_text(text, *, empty=TEXT_EMPTY, name="text"):
    """Text as typed for a text line, a reason or a comment: spaces before and after removed (as
    str.strip does, which is what the database's blank rule allows), not blank, at most TEXT_MAX
    characters."""
    if not isinstance(text, str):
        raise TypeError(f"Give the {name} as text.")
    text = storable(text).strip()
    if not text:
        raise ValidationError(empty)
    if len(text) > TEXT_MAX:
        raise ValidationError(TEXT_TOO_LONG)
    return text


def storable(text):
    """`text` (a str) unchanged, or a ValidationError when PostgreSQL cannot store it: a NUL, or a
    code point UTF-8 cannot encode (an unpaired surrogate, which a Python str may hold)."""
    if "\x00" in text:
        raise ValidationError(NUL)
    try:
        text.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise ValidationError(UNENCODABLE) from exc
    return text


def same_number(a, b):
    """Whether two readings say the same: the same qualifier and the same number, whatever
    places were typed (2.00 is 2)."""
    return a.qualifier == b.qualifier and a.number == b.number


def flag(number, qualifier, *, low, high):
    """The flag of `number` (a Decimal) with `qualifier` against limits `low` and `high` (Decimals,
    either None for an open limit), by what the value says for certain (module docstring)."""
    if isinstance(number, float) or isinstance(low, float) or isinstance(high, float):
        raise TypeError("Judge Decimals, never floats.")
    if qualifier == Qualifier.NONE:
        if low is not None and number < low:
            return Flag.LOW
        if high is not None and number > high:
            return Flag.HIGH
        return Flag.NONE
    if qualifier == Qualifier.BELOW:
        # Every value below `number` is below `low` only when number <= low.
        return Flag.LOW if low is not None and number <= low else Flag.NONE
    if qualifier == Qualifier.ABOVE:
        return Flag.HIGH if high is not None and number >= high else Flag.NONE
    raise ValueError(f"Unknown qualifier {qualifier!r}.")
