"""core.blank_text: one definition of blank text that Python and every PostgreSQL server share."""

import sys

import pytest
from django.db import connection

from core.blank_text import NOT_BLANK_PATTERN, WHITESPACE, WHITESPACE_CODE_POINTS, is_blank

PYTHON_WHITESPACE = [point for point in range(sys.maxunicode + 1) if chr(point).isspace()]


def test_the_list_is_every_code_point_python_calls_whitespace():
    assert list(WHITESPACE_CODE_POINTS) == PYTHON_WHITESPACE
    assert WHITESPACE == "".join(map(chr, PYTHON_WHITESPACE))


@pytest.mark.parametrize("point", PYTHON_WHITESPACE, ids=lambda point: f"U+{point:04X}")
def test_each_whitespace_code_point_is_blank_as_str_strip_says(point):
    character = chr(point)
    assert is_blank(character) and not character.strip()
    assert is_blank(character * 3 + " ")
    assert not is_blank(f"{character}x{character}")


def test_text_that_python_does_not_call_whitespace_is_not_blank():
    for text in ("x", "\u200b", "\ufeff", "\u180e", "\x00", "\U0001f600"):
        assert not text.isspace()
        assert not is_blank(text) and text.strip() == text
    assert is_blank("")


@pytest.mark.django_db
def test_the_server_answers_as_python_for_every_code_point():
    """The pattern, not the server's locale, decides: each character of the Basic Multilingual
    Plane (no NUL, which text cannot hold, and no surrogates) and a sample beyond it is blank in
    PostgreSQL exactly when it is whitespace in Python."""
    points = [p for p in range(1, 0x10000) if not 0xD800 <= p <= 0xDFFF]
    points += [0x10000, 0x1D400, 0x1F600, 0xE0020, 0x10FFFF]
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT point FROM unnest(%s::int[]) AS point WHERE (chr(point) ~ %s) = %s",
            [points, NOT_BLANK_PATTERN, False],
        )
        refused = sorted(row[0] for row in cursor.fetchall())
    assert refused == PYTHON_WHITESPACE


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("text", "not_blank"),
    [
        ("", False),
        ("\u00a0\u2003", False),
        ("\t\n\x0b\x0c\r \x85\xa0\u2003\u3000", False),
        ("".join(map(chr, PYTHON_WHITESPACE)), False),
        (" reason ", True),
        ("\u00a0x", True),
        ("\u200b", True),
    ],
)
def test_the_server_agrees_with_is_blank_on_whole_texts(text, not_blank):
    with connection.cursor() as cursor:
        cursor.execute("SELECT %s ~ %s", [text, NOT_BLANK_PATTERN])
        assert cursor.fetchone()[0] is not_blank
    assert is_blank(text) is not not_blank
