"""The specimens' database rules test text for blankness with core.blank_text's pattern only (K-01):
PostgreSQL's own whitespace classes follow the server's locale and differ between servers. Beside
accessions/tests/test_blank_text_rules.py, which reads the app's models.py and migrations, this
reads the specimen modules too."""

import re
from pathlib import Path

import pytest
from django.db import IntegrityError, transaction
from django.db.migrations.loader import MigrationLoader

from accessions.specimen_models import RejectionReason, Specimen
from core.blank_text import NOT_BLANK_PATTERN, WHITESPACE_CODE_POINTS

APP = Path(__file__).resolve().parents[2]
LOCALE_CLASSES = re.compile(r"\\\\[sS]|\\[sS]\b|\[\[:space:\]\]|\b(?:b|l|r)?trim\s*\(", re.I)
RULES = {
    ("rejectionreason", "rejectionreason_label_given"): ["label__regex"],
    ("specimen", "specimen_decision_complete"): [
        "deviation__regex",
        "report_statement__regex",
        "rejection_note__regex",
    ],
}


def regex_values(constraint):
    stack, values = [constraint.condition], {}
    while stack:
        node = stack.pop()
        for child in getattr(node, "children", ()):
            if isinstance(child, tuple) and child[0].endswith("__regex"):
                values.setdefault(child[0], []).append(child[1])
            else:
                stack.append(child)
    return values


def test_the_specimen_modules_use_no_server_whitespace_class():
    sources = sorted(APP.glob("specimen*.py")) + [
        APP / "migrations" / "0003_specimens_and_rejection_reasons.py",
        APP / "migrations" / "0004_specimen_database_rules.py",
    ]
    found = [
        f"{path.name}:{number}: {line.strip()}"
        for path in sources
        for number, line in enumerate(path.read_text().splitlines(), 1)
        if LOCALE_CLASSES.search(line)
    ]
    assert found == []


def test_the_four_rules_use_the_shared_pattern_in_model_and_migration():
    models = {"rejectionreason": RejectionReason, "specimen": Specimen}
    state = MigrationLoader(None).project_state(
        ("accessions", "0003_specimens_and_rejection_reasons")
    )
    for (model, name), lookups in RULES.items():
        declared = {c.name: c for c in models[model]._meta.constraints}[name]
        migrated = {c.name: c for c in state.models["accessions", model].options["constraints"]}
        for found in (regex_values(declared), regex_values(migrated[name])):
            assert {lookup: found.get(lookup) for lookup in lookups} == {
                lookup: [NOT_BLANK_PATTERN] for lookup in lookups
            }


@pytest.mark.django_db
@pytest.mark.parametrize("point", WHITESPACE_CODE_POINTS)
def test_the_database_refuses_a_wording_of_only_that_blank(point):
    with pytest.raises(IntegrityError), transaction.atomic():
        RejectionReason.objects.create(code="BLANK", label=chr(point) * 2)
    assert RejectionReason.objects.create(code="SEEN", label=chr(point) + "x").pk
