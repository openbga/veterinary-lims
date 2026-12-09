"""Blank text in label database rules must have the same meaning in every database locale."""

import re
from pathlib import Path


def test_label_database_rules_avoid_locale_dependent_whitespace_and_empty_string_checks():
    app = Path(__file__).resolve().parents[1]
    sources = [app / "models.py", *sorted((app / "migrations").glob("0*.py"))]
    forbidden = re.compile(
        r"\\\\[sS]|\\[sS]\b|\[\[:space:\]\]|\b(?:b|l|r)?trim\s*\(|(?:<>|!=)\s*''",
        re.I,
    )
    assert [
        (path.name, number, line.strip())
        for path in sources
        for number, line in enumerate(path.read_text().splitlines(), 1)
        if forbidden.search(line)
    ] == []
