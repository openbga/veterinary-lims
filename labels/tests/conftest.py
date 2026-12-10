"""Fixtures of the label tests: the accession and specimen fixtures (accessions/tests/conftest.py
and accessions/tests/specimens/conftest.py, including the app's test clock,
ACCESSIONS_TEST_CLOCK=HH:MM), and helpers to print through labels.services."""

import pytest

from accessions.tests.conftest import *  # noqa: F403
from accessions.tests.specimens.conftest import *  # noqa: F403


@pytest.fixture(autouse=True)
def label_size_row(request):
    """The label size row as labels.0001 makes it (the default at revision 1), for every test
    that uses the database: the test runner's flush after a transactional test empties the table
    with TRUNCATE, as reset_demo does before it makes the row again."""
    marker = request.node.get_closest_marker("django_db")
    if marker is None and not {"db", "transactional_db"} & set(request.fixturenames):
        return
    if marker is not None:
        request.getfixturevalue("_django_db_helper")
    else:  # set up the database the test asks for before this fixture writes to it
        names = set(request.fixturenames)
        request.getfixturevalue("transactional_db" if "transactional_db" in names else "db")
    from labels.services import _ensure_settings_row

    _ensure_settings_row()


PRINTERS = ("admin", "supervisor", "client_services", "technologist")
NOT_PRINTERS = ("pathologist", "billing")
SIZE_KEEPERS = ("admin", "supervisor")
NOT_SIZE_KEEPERS = ("client_services", "technologist", "pathologist", "billing")


@pytest.fixture
def claim():
    """The signed claim a print page would carry for `accession` as it stands now."""
    from accessions.specimen_selectors import accession_specimens
    from labels.services import label_settings, print_claim

    def make(accession):
        return print_claim(accession, list(accession_specimens(accession)), label_settings())

    return make


@pytest.fixture
def print_now(cs, claim):
    """Print labels for `specimens` of their accession (defaults: client services, one copy)."""
    from labels.services import print_labels

    def run(specimens, actor=None, copies=1, shown=None, accession=None):
        accession = accession or specimens[0].accession
        return print_labels(
            actor=actor or cs,
            accession_id=accession.pk,
            specimens=[specimen.pk for specimen in specimens],
            copies=copies,
            shown=shown if shown is not None else claim(accession),
        )

    return run
