"""Populate the schema before results 0005 using the real result-entry services."""

from catalog.tests.titre_migrations import before_titres
from reports.models import Amendment, ReportedOrder
from results.models import Result, ResultRevision, Review


def before_titre_results():
    return before_titres(
        (Result, ResultRevision, Review, ReportedOrder, Amendment),
        {"titre_reciprocal", "titre_species", "titre_interpretation", "titre_is_demo"},
    )
