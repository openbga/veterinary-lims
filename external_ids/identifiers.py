"""The one rule for an identifier of another system as typed and as compared, used by every path
(the services, the forms, search and the selectors).

An identifier is opaque: kept exactly as the other system writes it, apart from surrounding
spaces, and never parsed or compared as a number. Text with control, formatting (zero-width) or
line-separator characters is refused, since what is shown would not be what is stored.

Its matching key (`identifier_key`, stored as ExternalIdentifier.key) is what uniqueness and
search compare: Unicode NFKC normalization, case folding (normalized again), and every space
removed. So "V-1023", "v-1023" and "V - 1023" are one identifier, and full-width digits match ASCII
digits; punctuation is kept, because another system may tell "12-3" from "1-23". The database
checks only that a key is given (it does not classify text); this function is the rule.
"""

import unicodedata

from django.core.exceptions import ValidationError

VALUE_MAX = 200

REQUIRED = "Type the identifier as the other system writes it."
TOO_LONG = f"Keep the identifier to {VALUE_MAX} characters."
INVISIBLE = "The identifier contains control or invisible characters. Type it again."
NO_KEY = "Type the identifier with at least one letter, digit or symbol."


def _invisible(character):
    category = unicodedata.category(character)
    return category[0] == "C" or category in ("Zl", "Zp")


def identifier_key(value):
    """An identifier as it is compared: NFKC, case folded and normalized again, spaces removed."""
    text = unicodedata.normalize("NFKC", value or "")
    text = unicodedata.normalize("NFKC", text.casefold())
    return "".join(character for character in text if not character.isspace())


def clean_value(value):
    """(value as stored, matching key) for `value` as typed, or ValidationError: surrounding spaces
    removed, nothing invisible, at most VALUE_MAX characters, and a key that is not empty."""
    if value is not None and not isinstance(value, str):
        raise ValidationError(REQUIRED, code="required")
    value = (value or "").strip()
    if not value:
        raise ValidationError(REQUIRED, code="required")
    if len(value) > VALUE_MAX:
        raise ValidationError(TOO_LONG, code="max_length")
    if any(_invisible(character) for character in value):
        raise ValidationError(INVISIBLE, code="invisible")
    key = identifier_key(value)
    if not key:
        raise ValidationError(NO_KEY, code="no_key")
    if len(key) > VALUE_MAX:
        # NFKC can lengthen text (a ligature becomes two letters): the key has the value's limit.
        raise ValidationError(TOO_LONG, code="max_length")
    return value, key


def search_key(text):
    """The key a search compares by containment, or "" for text with nothing to compare."""
    text = (text or "").strip()
    if not text or any(_invisible(character) for character in text):
        return ""
    return identifier_key(text)
