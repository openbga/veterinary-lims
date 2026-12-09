"""The accession's database rules test text for blankness with core.blank_text's pattern only:
PostgreSQL's own whitespace classes follow the server's locale and differ between servers."""

import re
from pathlib import Path

from django.db.migrations.loader import MigrationLoader

from accessions.models import Accession
from core.blank_text import NOT_BLANK_PATTERN

APP = Path(__file__).resolve().parents[1]
LOCALE_CLASSES = re.compile(r"\\\\[sS]|\\[sS]\b|\[\[:space:\]\]|\b(?:b|l|r)?trim\s*\(", re.I)


def test_no_rule_of_the_item_uses_the_servers_whitespace_classes():
    sources = [*sorted(APP.glob("*models.py")), *sorted((APP / "migrations").glob("0*.py"))]
    found = [
        f"{path.relative_to(APP)}:{number}: {line.strip()}"
        for path in sources
        for number, line in enumerate(path.read_text().splitlines(), 1)
        if LOCALE_CLASSES.search(line)
    ]
    assert found == []


def test_the_cancel_reason_rule_uses_the_shared_pattern_in_model_and_migration():
    def regex_values(constraint):
        stack, values = [constraint.condition], []
        while stack:
            node = stack.pop()
            for child in getattr(node, "children", ()):
                if isinstance(child, tuple) and child[0] == "cancel_reason__regex":
                    values.append(child[1])
                else:
                    stack.append(child)
        return values

    model = {c.name: c for c in Accession._meta.constraints}["accession_cancelled_with_reason"]
    state = MigrationLoader(None).project_state(("accessions", "0001_accessions_and_subjects"))
    migrated = {c.name: c for c in state.models["accessions", "accession"].options["constraints"]}
    assert regex_values(model) == [NOT_BLANK_PATTERN]
    assert regex_values(migrated["accession_cancelled_with_reason"]) == [NOT_BLANK_PATTERN]
