"""Premises identification numbers (PIN) and location identifiers (LID) of a client site of kind
premises: the one place their text is classified. Forms, services and the demonstration seed all
call `clean_premises_number` and `clean_location_identifier`; the database checks only their
shape (migration 0003), not the check character.

What the texts say, as read on 2026-12-08:

- APHIS, Animal Disease Traceability Official Animal Identification Device Standards, v3.1
  (2024-11-05), "Location Numbering Systems" and Table 3: a PIN is seven alphanumeric characters,
  the last a check character "based on ISO/IEC 7064:2003"; the first two may be the State's
  postal abbreviation. A LID is six or eight alphanumeric characters, the first two the State or
  Tribal postal abbreviation. Neither contains the letters O or I except in the State or Tribal
  code.
- 9 CFR 81.1 (eCFR, current to 2026-12-07): the seven-character PIN's check digit "is based upon
  the ISO 7064 Mod 36/37 check digit algorithm".
- APHIS, National Animal Identification System Program Standards and Technical Reference,
  v2.1 (October 2007), section III, "Check digit calculation algorithm - ISO 7064, MOD 37, 36":
  the character values (Table A-2: 0 to 9, then A to Z as 10 to 35), the steps, and the worked
  PIN 104G7M3 (Table A-4), which `check_character` reproduces.

The sample PINs printed in the format tables of those documents (A123R69, OH341T4, 004T567,
025B7HK) do not satisfy the algorithm: they illustrate the format only.

A PIN or LID is assigned by a State, Tribal or Federal animal health authority. This module checks
that a number is well formed; whether the authority issued it to this place is not something the
laboratory can tell from the number (looking numbers up with an authority is not part of this).
"""

import re
from string import whitespace

from django.core.exceptions import ValidationError
from django.utils.translation import gettext_noop

# ISO 7064 MOD 37,36 character values (NAIS Technical Reference, Table A-2).
ALPHABET = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
PIN_LENGTH = 7
LID_LENGTHS = (6, 8)
# What the database checks (shape only; clients.migrations.0003).
PIN_SHAPE = r"^[0-9A-Z]{7}$"
LID_SHAPE = r"^[A-Z]{2}([0-9A-Z]{4}|[0-9A-Z]{6})$"

# Worded in the person's language by the form of a site (clients.forms.WordedRefusals).
PIN_LENGTH_MESSAGE = gettext_noop("A premises identification number is seven letters and digits.")
PIN_CHARACTERS = gettext_noop("Use only the letters A to Z and the digits 0 to 9.")
PIN_O_OR_I = gettext_noop(
    "A premises identification number has no letter O or I, except in a State or Tribal code "
    "in its first two characters. Check for a 0 (zero) or a 1 (one)."
)
PIN_CHECK = gettext_noop(
    "The last character is not the check character of the first six (ISO 7064 MOD 37,36). "
    "Check the number against the premises registration."
)
LID_LENGTH_MESSAGE = gettext_noop("A location identifier is six or eight letters and digits.")
LID_CODE = gettext_noop(
    "A location identifier starts with the two letters of a State or Tribal code."
)
LID_O_OR_I = gettext_noop(
    "A location identifier has no letter O or I after its State or Tribal code. Check for a 0 "
    "(zero) or a 1 (one)."
)
NOT_TEXT = "Write this as text."


def _ascii_upper(value):
    """`value` stripped of surrounding spaces and in capitals. Anything but the ASCII letters and
    digits is refused before capitals are made, so no other character turns into one of them."""
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValidationError(NOT_TEXT)
    value = value.strip(whitespace)  # Only ordinary ASCII whitespace surrounds a number.
    if not value:
        return ""
    if not re.fullmatch(r"[0-9A-Za-z]+", value, flags=re.ASCII):
        raise ValidationError(PIN_CHARACTERS)
    return value.upper()


def check_character(first_six):
    """The ISO 7064 MOD 37,36 check character of `first_six` (capital letters and digits), as the
    NAIS Technical Reference works it: P1 = 36; for each character from the left,
    S = (P mod 37) + value, P = (S mod 36, or 36 when that is 0) x 2; the check character's value
    a makes (P mod 37) + a leave 1 after division by 36."""
    product = 36
    for character in first_six:
        total = product % 37 + ALPHABET.index(character)
        product = ((total % 36) or 36) * 2
    return ALPHABET[(1 - product % 37) % 36]


def _no_o_or_i(text):
    return "O" not in text and "I" not in text


def clean_premises_number(value):
    """A premises identification number as stored ("" when none is given), or ValidationError:
    seven ASCII letters and digits in capitals, no O or I except in a State or Tribal code (two
    letters) at the start, and a last character that is the check character of the first six."""
    pin = _ascii_upper(value)
    if not pin:
        return ""
    if len(pin) != PIN_LENGTH:
        raise ValidationError(PIN_LENGTH_MESSAGE)
    code, rest = pin[:2], pin[2:]
    if not _no_o_or_i(rest) or (not _no_o_or_i(code) and not code.isalpha()):
        raise ValidationError(PIN_O_OR_I)
    if check_character(pin[:6]) != pin[6]:
        raise ValidationError(PIN_CHECK)
    return pin


def clean_location_identifier(value):
    """A location identifier as stored ("" when none is given), or ValidationError: six or eight
    ASCII letters and digits in capitals, the first two letters (a State or Tribal code), and no O
    or I after them. A LID has no check character."""
    lid = _ascii_upper(value)
    if not lid:
        return ""
    if len(lid) not in LID_LENGTHS:
        raise ValidationError(LID_LENGTH_MESSAGE)
    if not lid[:2].isalpha():
        raise ValidationError(LID_CODE)
    if not _no_o_or_i(lid[2:]):
        raise ValidationError(LID_O_OR_I)
    return lid


def demonstration_number(base):
    """A complete PIN for the six characters `base`: for the demonstration seed and tests, which
    use invented bases starting ZZ (no State or Tribal code)."""
    return base + check_character(base)
