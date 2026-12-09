"""Rule 28: the code maps' database rules test text for blankness with core.blank_text's pattern
only. PostgreSQL's own whitespace classes follow the server's locale and differ between servers;
comparing with '' alone lets a value of spaces through."""

import re
from datetime import date
from pathlib import Path

import pytest
from django.db import IntegrityError, transaction
from django.db.migrations.loader import MigrationLoader

from core.blank_text import NOT_BLANK_PATTERN, WHITESPACE
from terminology.models import CodeMap

APP = Path(__file__).resolve().parents[1]
LOCALE_CLASSES = re.compile(r"\\\\[sS]|\\[sS]\b|\[\[:space:\]\]|\b(?:b|l|r)?trim\s*\(", re.I)
RULE = "codemap_system_and_code_given"


def test_no_rule_of_the_app_uses_the_servers_whitespace_classes():
    sources = [APP / "models.py", *sorted((APP / "migrations").glob("0*.py"))]
    found = [
        f"{path.relative_to(APP)}:{number}: {line.strip()}"
        for path in sources
        for number, line in enumerate(path.read_text().splitlines(), 1)
        if LOCALE_CLASSES.search(line)
    ]
    assert found == []


def regex_values(constraint):
    stack, values = [constraint.condition], []
    while stack:
        node = stack.pop()
        for child in getattr(node, "children", ()):
            if isinstance(child, tuple):
                values.append(child)
            else:
                stack.append(child)
    return sorted(values)


def test_the_system_and_code_rule_uses_the_shared_pattern_in_model_and_migration():
    model = {c.name: c for c in CodeMap._meta.constraints}[RULE]
    state = MigrationLoader(None).project_state(("terminology", "0001_initial"))
    migrated = {c.name: c for c in state.models["terminology", "codemap"].options["constraints"]}
    expected = [("code__regex", NOT_BLANK_PATTERN), ("system__regex", NOT_BLANK_PATTERN)]
    assert regex_values(model) == expected
    assert regex_values(migrated[RULE]) == expected


def raw_map(keeper, **values):
    """A map written past the services (no strip, no validation): only the database decides."""
    fields = {
        "local_kind": "species",
        "local_code": "DOG",
        "system": "Example terms",
        "code": "EX-0001",
        "valid_from": date(2026, 1, 1),
        "created_by": keeper,
        **values,
    }
    with transaction.atomic():
        CodeMap.objects.bulk_create([CodeMap(**fields)])


@pytest.mark.django_db
@pytest.mark.parametrize("field", ["system", "code"])
@pytest.mark.parametrize(
    "blank",
    ["", " ", "\u00a0", "\u2003", "\u3000 \t", WHITESPACE],
    ids=["empty", "space", "no-break-space", "em-space", "ideographic-and-tab", "every-space"],
)
def test_the_database_refuses_a_system_or_code_of_whitespace_only(keeper, field, blank):
    with pytest.raises(IntegrityError, match=RULE):
        raw_map(keeper, **{field: blank})
    assert not CodeMap.objects.exists()


@pytest.mark.django_db
@pytest.mark.parametrize("text", ["X", " X ", "\u200bX", "EX 1"])
def test_the_database_accepts_text_with_a_character_that_is_not_whitespace(keeper, text):
    raw_map(keeper, code=text)
    assert CodeMap.objects.get().code == text
