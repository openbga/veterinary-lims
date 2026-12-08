"""Fixtures for every test suite run from the repository root (pyproject testpaths)."""

import pytest


@pytest.fixture(autouse=True)
def _confirmed_unless_marked(request, monkeypatch):
    """Tests that are not about Confirm it is you (accounts.confirmation) save as if the person had
    just confirmed it is them (accounts.confirmation.check, which current() and every form that asks
    read), so that every such form need not be filled in twice. A test marked `confirmation` gets
    the real check."""
    if request.node.get_closest_marker("confirmation") is None:
        monkeypatch.setattr("accounts.confirmation.check", lambda request: (True, None))


@pytest.fixture(autouse=True)
def _migrations_restored(request):
    """A test that unapplies migrations and restores only its own app's (an app's migration
    tests) also took down the apps that depend on it: apply whatever it left unapplied, so the
    next test starts from the whole schema. Only for tests that use a real transaction, the only
    ones that can migrate."""
    yield
    marker = request.node.get_closest_marker("django_db")
    if marker is None or not marker.kwargs.get("transaction"):
        return
    from django.db import connection
    from django.db.migrations.executor import MigrationExecutor

    executor = MigrationExecutor(connection)
    targets = executor.loader.graph.leaf_nodes()
    if executor.migration_plan(targets):
        executor.migrate(targets)
