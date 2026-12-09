"""The unit claim is required on every application path (review round 2, R2-01): only tests'
own factories say, by name, that they claim no unit."""

import ast
from pathlib import Path

from django.conf import settings

import catalog.intervals as intervals

ROOT = Path(settings.BASE_DIR)


def application_modules():
    for path in sorted(ROOT.glob("*/**/*.py")):
        parts = path.relative_to(ROOT).parts
        if parts[0] in {".venv", "e2e", "build", "staticfiles", "node_modules"} or "tests" in parts:
            continue
        yield path


def test_no_application_code_passes_unclaimed():
    users = []
    for path in application_modules():
        tree = ast.parse(path.read_text())
        for node in ast.walk(tree):
            named = (isinstance(node, ast.Name) and node.id == "UNCLAIMED") or (
                isinstance(node, ast.Attribute) and node.attr == "UNCLAIMED"
            )
            if named and path.name != "intervals.py":
                users.append(f"{path.relative_to(ROOT)}:{node.lineno}")
    assert not users, users


def test_create_interval_has_no_default_claim():
    import inspect

    parameter = inspect.signature(intervals.create_interval).parameters["unit_shown"]
    assert parameter.default is inspect.Parameter.empty
    assert parameter.kind is inspect.Parameter.KEYWORD_ONLY
