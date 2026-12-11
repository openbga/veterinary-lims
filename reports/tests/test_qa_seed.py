"""Independent review (2026-12-11): what a laboratory's own records do to the reports seed (rule
23), and the demonstration marks in the seeded PDFs (rule 24).

Synthetic data only: the demonstration seed."""

import io
import json

import pytest
from django.core.management import call_command

from accessions.tests.conftest import PASSWORD
from reports.models import ReportVersion
from reports.tests.conftest import pdf_text

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def laboratory():  # the seed sets up its own laboratory profile
    return None


def flat(text):
    return "".join(text.split())


def run_seed():
    out = io.StringIO()
    call_command("seed_demo", verbosity=1, stdout=out)
    return out.getvalue()


@pytest.fixture(autouse=True)
def demo_password(monkeypatch):
    monkeypatch.setenv("DEMO_PASSWORD", PASSWORD)
    monkeypatch.delenv("DEMO_ADMIN_PASSWORD", raising=False)


def test_every_invented_value_in_the_seeded_pdfs_is_marked():
    run_seed()
    for version in ReportVersion.objects.all():
        content = json.loads(version.content)
        text = "\n".join(pdf_text(bytes(version.pdf)))
        for specimen in content["specimens"]:
            for test in specimen["tests"]:
                for line in test.get("lines", []):
                    assert line["demo"] is True, line
                    assert line["value"]
        assert flat(text).count("(demonstrationvalue)") == sum(
            len(test.get("lines", []))
            for specimen in content["specimens"]
            for test in specimen["tests"]
        )
