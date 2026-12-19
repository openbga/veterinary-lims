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
    # Staff authorizations extended the supervisor's list, just before results.
    assert supervisor.endswith(", staff authorizations and results")
    supervisor = supervisor.removesuffix(", staff authorizations and results") + " and results"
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
    pathologist = pathologist.removesuffix("; reviews results")
    addition = "; approves test methods others recorded"
    assert pathologist.endswith(addition)
    accounts["demo_pathologist"] = pathologist.removesuffix(addition)
    # Ruled (26): the Billing dashboard item's addition to the billing account's sentence.
    billing = accounts["demo_billing"]
    added = (
        ". Publishes price lists, manages accession charges and issues invoices and credit notes."
    )
    assert billing.endswith(added)
    accounts["demo_billing"] = billing.removesuffix(added)
    monkeypatch.setattr(seed_demo, "ANNOUNCED_ACCOUNTS", tuple(accounts.items()))


@pytest.fixture
def order_before_billing(request):
    """Create just the order under its original app registry. The current migration
    graph then tests the earlier clinical guard without first meeting a financial one.
    """
    from django.test import modify_settings

    with modify_settings(INSTALLED_APPS={"remove": "billing"}):
        return request.getfixturevalue("order")


@pytest.fixture
def seed_before_indicators(monkeypatch):
    """Historical seed checks count the reports and accessions before the two dated
    examples or run while the reports migrations are unapplied."""
    monkeypatch.setattr("indicators.seed.seed_records", lambda ctx: None)


@pytest.fixture
def seed_before_reports(monkeypatch, seed_before_indicators):
    """Rule 26: tests written for the seed before released reports count the accessions,
    specimens and orders the earlier seeds make, or seed with the results app unapplied (which
    takes the reports tables down with it). They seed without the reports example
    (reports.seed); the reports app and its pages stay installed."""
    monkeypatch.setattr("reports.seed.seed_records", lambda ctx: 0)
    monkeypatch.setattr("referrals.seed.seed_records", lambda ctx: None)


@pytest.fixture
def seed_before_portal(monkeypatch, seed_before_indicators):
    """Rule 26: tests written for the seed before the client portal's reports count the report
    versions the seed releases. They seed without the portal's farm example and the later
    Billing dashboard examples; the pages stay installed."""
    monkeypatch.setattr("reports.seed._dairy", lambda ctx, accounts: None)
    monkeypatch.setattr("billing.seed.seed_records", lambda ctx: None)


@pytest.fixture
def seed_without_supervisor_example(monkeypatch):
    """Rule 26: tests written for the seed before the Laboratory supervisor dashboard count the
    hospital's accessions. They seed without that item's previous-month example
    (accessions.dashboard.seed._last_month, one more hospital accession); its pages stay."""
    monkeypatch.setattr("accessions.dashboard.seed._last_month", lambda *args: 0)
