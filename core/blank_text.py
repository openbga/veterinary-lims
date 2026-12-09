"""Blank text: one definition for the services in Python and for the database's rules.

Text is blank when it is empty or holds only whitespace, and whitespace is what Python's
`str.isspace` says it is, so `text.strip()` in a service and the database rule agree. PostgreSQL's
`\\s`, `\\S` and `[[:space:]]` follow the server's locale: U+00A0 and U+2003 are spaces on one
server and not on another, so a rule written with them refuses a blank reason on one and accepts
it on the next. A database rule that tests text for blankness uses NOT_BLANK_PATTERN instead,
which names every whitespace code point and consults no locale:

- a constraint: `Q(field__regex=NOT_BLANK_PATTERN)` in the model (makemigrations writes the
  pattern's value into the migration);
- a trigger or other SQL: `<expression> ~ '<NOT_BLANK_PATTERN>'`, with the value written into the
  migration as a literal.

A migration keeps the literal rather than importing it, so that a change here shows up as a new
migration instead of rewriting what a database has already applied. tests/test_core_blank_text.py
pins the list against Python and the pattern against PostgreSQL.
"""

# Every code point for which str.isspace() is true, in order.
WHITESPACE_CODE_POINTS = (
    0x0009,
    0x000A,
    0x000B,
    0x000C,
    0x000D,
    0x001C,
    0x001D,
    0x001E,
    0x001F,
    0x0020,
    0x0085,
    0x00A0,
    0x1680,
    0x2000,
    0x2001,
    0x2002,
    0x2003,
    0x2004,
    0x2005,
    0x2006,
    0x2007,
    0x2008,
    0x2009,
    0x200A,
    0x2028,
    0x2029,
    0x202F,
    0x205F,
    0x3000,
)

WHITESPACE = "".join(map(chr, WHITESPACE_CODE_POINTS))

# A PostgreSQL regular expression that matches text holding at least one character that is not
# whitespace. Each code point is a four-digit \u escape and there are no ranges, so the answer
# is the same on every server whatever its locale.
NOT_BLANK_PATTERN = "[^" + "".join(f"\\u{point:04x}" for point in WHITESPACE_CODE_POINTS) + "]"


def is_blank(text):
    """Whether `text` is empty or only whitespace: what NOT_BLANK_PATTERN refuses."""
    return not text.strip(WHITESPACE)
