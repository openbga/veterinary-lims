"""Fixtures of the label tests: the accession and specimen fixtures (accessions/tests/conftest.py
and accessions/tests/specimens/conftest.py, including the app's test clock,
ACCESSIONS_TEST_CLOCK=HH:MM), and helpers to print through labels.services."""

import pytest

from accessions.tests.conftest import *  # noqa: F403
from accessions.tests.specimens.conftest import *  # noqa: F403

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
