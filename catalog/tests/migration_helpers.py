"""Populate a database before the method register using that release's revision columns."""

from contextlib import contextmanager

from django.db import connection
from django.db.migrations.executor import MigrationExecutor

from catalog.tests.titre_migrations import before_titres


def predecessor_revisions():
    return before_titres((), set())


@contextmanager
def predecessor_catalog():
    """Build order fixtures on the last schema without methods, then restore the register.

    An order made now has an approval. That retained history must block a downgrade before
    the older migration under test is reached. Start with the real predecessor instead.
    """
    target = ("catalog", "0020_susceptibility")
    try:
        MigrationExecutor(connection).migrate([target])
        assert "catalog_method" not in connection.introspection.table_names()
        with predecessor_revisions():
            yield
    finally:
        MigrationExecutor(connection).migrate([("catalog", "0022_method_register_rules")])


def predecessor_orders(request, *fixtures):
    """Make only these fixtures with the previous release's order writer."""
    with predecessor_catalog():
        return tuple(request.getfixturevalue(name) for name in fixtures)
