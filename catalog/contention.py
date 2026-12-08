"""How every page of the catalog app answers a deadlock or serialization failure that PostgreSQL
still raises: the catalog's services take their locks in one order (catalog.lab_tests), so they
should not meet one, and one that happens anyway (raw SQL, a migration, another app's lock) is
answered like a stale form, keeping what was typed, never as a server error."""

from .revisions import CHANGED_MEANWHILE

CONTENTION = {"40P01", "40001"}  # deadlock_detected, serialization_failure


def answer_contention(form, exc):
    """Put the stale-form message on `form` for a deadlock or serialization failure; re-raise any
    other database error."""
    if getattr(exc.__cause__, "sqlstate", None) not in CONTENTION:
        raise exc
    form.add_error(None, CHANGED_MEANWHILE)
