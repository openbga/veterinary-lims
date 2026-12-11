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


@pytest.fixture
def before_turnaround_announcement(monkeypatch):
    """Scope earlier releases' exact wording checks to the responsibilities they published."""
    from core.management.commands import seed_demo

    accounts = dict(seed_demo.ANNOUNCED_ACCOUNTS)
    supervisor = accounts["demo_supervisor"]
    # Ruled (26): the independent review item's addition first, then the earlier ones.
    assert supervisor.endswith(", and reviews results")
    supervisor = supervisor.removesuffix(", and reviews results")
    # Ruled (26): verify each precise addition, latest first (the results item, then turnaround),
    # and restore the earlier list's final conjunction after each.
    for added in (" and results", ", working days, holidays and turnaround targets"):
        assert supervisor.endswith(added)
        earlier, last = supervisor.removesuffix(added).rsplit(", ", 1)
        supervisor = f"{earlier} and {last}"
    accounts["demo_supervisor"] = supervisor
    # Ruled (26): the independent review item's addition to the pathologist's sentence.
    pathologist = accounts["demo_pathologist"]
    assert pathologist.endswith("; reviews results")
    accounts["demo_pathologist"] = pathologist.removesuffix("; reviews results")
    monkeypatch.setattr(seed_demo, "ANNOUNCED_ACCOUNTS", tuple(accounts.items()))
