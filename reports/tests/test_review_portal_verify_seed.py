"""Independent verification (review-portal, 2026-12-11) at `3a5fa03`, on the demonstration seed as
it stands (every item's examples): Q4's "for an accession never reopened that is the roadmap's 'no
final version'", and the numbers the portal journeys read (9ca4437). Synthetic data only."""

from io import StringIO

import pytest
from django.core.management import call_command
from django.db.models import Exists, OuterRef

from accessions.models import Accession, Status
from accounts.models import User
from reports.models import Kind, ReportVersion
from reports.portal import home_figures, portal_accessions
from reports.tests.test_review_portal_seed import DEMO_ACCOUNTS, demo_env  # noqa: F401

# The demonstration hospital's and farm's portal numbers on the seed as it stands at 3a5fa03:
# (new, at the laboratory, with a preliminary report), accessions listed.
SEEDED = {"demo_client": ((1, 4, 0), 5), "demo_client_farm": ((1, 1, 1), 1)}


@pytest.fixture(autouse=True)
def laboratory():  # the seed sets up its own laboratory profile
    return None


# Ruled (26): without the supervisor's example and the indicators' two amended submissions.
@pytest.mark.usefixtures("demo_env", "seed_without_supervisor_example", "seed_before_indicators")
@pytest.mark.django_db
def test_on_the_seed_at_the_laboratory_by_status_is_no_final_version_and_the_numbers_are_fixed():
    call_command("seed_demo", verbosity=0, stdout=StringIO())
    final = ReportVersion.objects.filter(accession_id=OuterRef("pk"), kind=Kind.FINAL)
    rows = list(Accession.objects.annotate(has_final=Exists(final)))
    assert any(a.has_final for a in rows) and any(not a.has_final for a in rows)
    by_status = {a.pk for a in rows if a.status not in (Status.CANCELLED, Status.FINAL)}
    by_versions = {a.pk for a in rows if a.status != Status.CANCELLED and not a.has_final}
    reopened = {a.pk for a in rows if a.has_final and a.status == Status.PRELIMINARY}
    assert by_status - by_versions == reopened
    assert by_versions <= by_status
    numbers = {
        name: (
            tuple(home_figures(User.objects.get(username=name)))[1:4],
            portal_accessions(User.objects.get(username=name)).count(),
        )
        for name in DEMO_ACCOUNTS
    }
    assert numbers == SEEDED, numbers  # what the portal journeys could pin (9ca4437)
