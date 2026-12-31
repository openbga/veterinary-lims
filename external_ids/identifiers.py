"""The one rule for an identifier of another system as typed and as compared, used by every path
(the services, the forms, search and the selectors).

An identifier is opaque: kept as the other system writes it, without surrounding spaces, and never
parsed or compared as a number. Text with a control, formatting (zero-width) or line or paragraph
separator character anywhere, at its edges too, is refused before anything is trimmed, since what
is shown would not be what is stored; ordinary spaces around it are then trimmed.

Two limits: the identifier as written holds at most VALUE_MAX characters, and its matching key at
most KEY_MAX. Case folding and NFKC can spell a character out as several ("ß" is "ss", a ligature
its letters), so a key may be longer than its value; KEY_MAX leaves room for that, and a value
whose key would still be longer is refused with a message that says so.

Its matching key (`identifier_key`, stored as ExternalIdentifier.key) is what uniqueness and
search compare: Unicode NFKC normalization, case folding (normalized again), and every space
removed. So "V-1023", "v-1023" and "V - 1023" are one identifier, and full-width digits match ASCII
digits; punctuation is kept, because another system may tell "12-3" from "1-23". The database
checks only that a key is given (it does not classify text); this function is the rule.
"""

import unicodedata

from django.core.exceptions import ValidationError
from django.utils.translation import gettext_noop

VALUE_MAX = 200
KEY_MAX = 600

# Marked for the catalogues and worded where they are shown (external_ids.forms).
REQUIRED = gettext_noop("Type the identifier as the other system writes it.")
TOO_LONG = gettext_noop("Keep the identifier to %(value_max)s characters as written.")
KEY_TOO_LONG = gettext_noop(
    "When compared, this identifier spells out to more than %(key_max)s characters (capitals "
    "folded, ligatures and other compatibility characters written out). Keep it to "
    "%(value_max)s characters as written and fewer such characters."
)
LIMITS = {"value_max": VALUE_MAX, "key_max": KEY_MAX}
INVISIBLE = gettext_noop("The identifier contains control or invisible characters. Type it again.")
NO_KEY = gettext_noop("Type the identifier with at least one letter, digit or symbol.")


def _invisible(character):
    category = unicodedata.category(character)
    return category[0] == "C" or category in ("Zl", "Zp")


def identifier_key(value):
    """An identifier as it is compared: NFKC, case folded and normalized again, spaces removed."""
    text = unicodedata.normalize("NFKC", value or "")
    text = unicodedata.normalize("NFKC", text.casefold())
    return "".join(character for character in text if not character.isspace())


def clean_value(value):
    """(value as stored, matching key) for `value` as typed, or ValidationError: nothing invisible
    anywhere (checked before trimming, so an edge character is refused, not trimmed away), then
    ordinary surrounding spaces removed, at most VALUE_MAX characters as written, and a key that is
    not empty and at most KEY_MAX characters."""
    if value is not None and not isinstance(value, str):
        raise ValidationError(REQUIRED, code="required")
    value = value or ""
    if any(_invisible(character) for character in value):
        raise ValidationError(INVISIBLE, code="invisible")
    value = value.strip()
    if not value:
        raise ValidationError(REQUIRED, code="required")
    if len(value) > VALUE_MAX:
        raise ValidationError(TOO_LONG, code="max_length", params=LIMITS)
    key = identifier_key(value)
    if not key:
        raise ValidationError(NO_KEY, code="no_key")
    if len(key) > KEY_MAX:
        raise ValidationError(KEY_TOO_LONG, code="key_length", params=LIMITS)
    return value, key


def search_key(text):
    """The key a search compares by containment, or "" for text with nothing to compare."""
    text = (text or "").strip()
    if not text or any(_invisible(character) for character in text):
        return ""
    return identifier_key(text)
