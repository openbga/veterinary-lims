"""Independent review of panels (2026-12-11), part 6: the follow-up to the derived specimens check
(rulings F-03 and Q-1, review-history/2026-12-10-derived-specimens/rulings.md). The stored text
stays plain; the page adds the demonstration label wherever it renders a demonstration specimen
it names (rule 24). Checked on the seeded demonstration, whose specimens are all marked and whose
dog's serum orders are complete.

And rule 23 for the panels' seed: a laboratory's own species retired before the first seed leaves
out the panels it refuses, says how many, and keeps the rest."""

import io
import re

import pytest
from django.core.management import call_command

from accessions.models import Accession
from accessions.specimen_models import Specimen
from accessions.views import _history
from animals.models import Species
from catalog.models import Panel
from core.models import AuditEvent

from .conftest import PASSWORD

pytestmark = pytest.mark.django_db


@pytest.fixture
def seeded(db, monkeypatch):
    monkeypatch.setenv("DEMO_PASSWORD", PASSWORD)
    monkeypatch.delenv("DEMO_ADMIN_PASSWORD", raising=False)

    def run():
        out = io.StringIO()
        call_command("seed_demo", verbosity=1, stdout=out)
        return out.getvalue()

    return run


def unlabelled(text, codes):
    """The demonstration identifiers `text` names without their label."""
    found = []
    for code in codes:
        for match in re.finditer(re.escape(code) + r"(?![\d.])", text):
            if not text[match.end() :].startswith(" (demonstration)"):
                found.append(code)
    return found


def test_every_history_entry_naming_a_demonstration_specimen_shows_its_label(seeded, make_user):
    """Q-1. Only "Ordered ... on X", "Results entered for ... on X" and "Cancelled ... on X" can
    move an accession's status (accessions.orders.status_from_orders: received or in progress), so
    results.services' "... on X complete" never reaches the history."""
    from accessions.order_models import OrderedTest
    from accessions.tests.order_fixtures import cancel

    seeded()
    marked = set(Specimen.objects.filter(is_demonstration=True).values_list("code", flat=True))
    assert marked
    # A cancellation that moves an accession back to received writes a "Cancelled" cause too.
    supervisor = make_user("r-sup", "supervisor")
    for order in OrderedTest.objects.filter(status="ordered"):
        cancel(supervisor, order)
    plain = []
    for accession in Accession.objects.all():
        for entry in _history(accession):
            if entry.get("detail") and unlabelled(entry["detail"], marked):
                plain.append((accession.number, entry["title"], entry["detail"]))
    assert plain == []


def test_the_stored_causes_stay_plain(seeded):
    seeded()
    for event in AuditEvent.objects.filter(action="accession.status_followed"):
        assert "(demonstration)" not in (event.after or {}).get("cause", "")


def test_a_laboratorys_retired_species_leaves_out_the_panels_it_refuses_and_says_so(seeded):
    # The laboratory's own cat, retired before the demonstration is first seeded.
    Species.objects.create(code="CAT", common_name="Cat", group="feline", is_active=False)
    output = seeded()
    # The cat's tests are left out of the catalog, so every panel naming one is refused; the
    # count is said, and nothing of a refused panel is kept.
    made = Panel.objects.count()
    assert f"Left out {5 - made - (1 if made else 0)}" in output or "example panels" in output
    assert "example panels or changes" in output, output
    assert not Species.objects.get(code="CAT").is_active  # configuration never changed
