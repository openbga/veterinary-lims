"""Verify the four K-01 blank-text checks on PostgreSQL and in migration 0003."""

import ast
from pathlib import Path

import pytest

from core.blank_text import NOT_BLANK_PATTERN, WHITESPACE_CODE_POINTS

from .test_specimen_database import refused, run

DECISION_FIELDS = ("deviation", "report_statement", "rejection_note")
SPACES = tuple(map(chr, WHITESPACE_CODE_POINTS))
BLANKS = ("", *SPACES, "".join(SPACES))
WORDING = "\u00a0Échantillon\u2003"


@pytest.mark.django_db
def test_rejection_label_requires_text_in_postgresql(leaked):
    sql = "UPDATE accessions_rejectionreason SET label = %s WHERE id = %s"
    run(sql, [WORDING, leaked.pk])
    for blank in BLANKS:
        refused(sql, [blank, leaked.pk], match="rejectionreason_label_given")
    leaked.refresh_from_db()
    assert leaked.label == WORDING


@pytest.mark.django_db
@pytest.mark.parametrize("field", DECISION_FIELDS)
def test_specimen_decision_requires_text_in_postgresql(add, leaked, field):
    if field == "rejection_note":
        specimen = add(
            decision="rejected", rejection_reason=leaked.pk, rejection_note="Seal was broken"
        )
    else:
        specimen = add(
            decision="deviation",
            deviation="Warm on arrival",
            report_statement="Temperature may affect the result",
        )
    sql = f"UPDATE accessions_specimen SET {field} = %s WHERE id = %s"
    run(sql, [WORDING, specimen.pk])
    for blank in BLANKS:
        refused(sql, [blank, specimen.pk], match="specimen_decision_complete")
    specimen.refresh_from_db()
    assert getattr(specimen, field) == WORDING


def test_migration_freezes_the_four_canonical_patterns_as_literals():
    migration = (
        Path(__file__).resolve().parents[2] / "migrations/0003_specimens_and_rejection_reasons.py"
    )
    lookups = {f"{field}__regex" for field in ("label", *DECISION_FIELDS)}
    found = {}
    for node in ast.walk(ast.parse(migration.read_text())):
        if not isinstance(node, ast.Tuple) or len(node.elts) != 2:
            continue
        lookup, pattern = node.elts
        if isinstance(lookup, ast.Constant) and lookup.value in lookups:
            assert isinstance(pattern, ast.Constant), lookup.value
            assert lookup.value not in found
            found[lookup.value] = pattern.value
    assert found == dict.fromkeys(lookups, NOT_BLANK_PATTERN)
