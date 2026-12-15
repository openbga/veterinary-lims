"""Use the order lane's synthetic catalog, receipt and placement fixtures for schedule reads."""

import pytest
from django.db import connection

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
    "without_review_rules",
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


@pytest.fixture
def without_review_rules(db):
    """Ruled (26): tests that walk an order's status by direct writes (complete, reviewed and back)
    to exercise turnaround's completion record, written before independent review. They run
    without the review item's rule on an order's status (results migration 0004), which now makes
    an order reviewed only through its review and keeps it so; the test's transaction rolls the
    change back."""
    with connection.cursor() as cursor:
        cursor.execute(
            "ALTER TABLE accessions_orderedtest DISABLE TRIGGER results_order_review_state"
        )
