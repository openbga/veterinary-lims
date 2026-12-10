"""Use the order lane's synthetic catalog, receipt and placement fixtures for schedule reads."""

from accessions.tests.conftest import beagle, clinic, cs, dog, make_user, receive, rex, today
from accessions.tests.order_fixtures import (
    accession,
    add,
    chem,
    clinpath,
    edta,
    make_test,
    serology,
    serum,
    specimen,
    subject,
    sup,
    titre,
)

__all__ = [
    "accession",
    "add",
    "beagle",
    "chem",
    "clinic",
    "clinpath",
    "cs",
    "dog",
    "edta",
    "make_test",
    "make_user",
    "receive",
    "rex",
    "serology",
    "serum",
    "specimen",
    "subject",
    "sup",
    "titre",
    "today",
]
