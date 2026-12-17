"""Fixtures for the reports tests, on top of the results tests' (results/tests/conftest.py, with the
accessions tests' fixtures and their autouse ACCESSIONS_TEST_CLOCK=HH:MM clock): the laboratory's
profile, a releaser (a pathologist holding Can review and release results who entered nothing),
a second order on the same specimen, and `release`, which releases as a page drawn just now would
(the claim read from the database now)."""

import io

import pytest

from accessions.order_models import OrderedTest
from accessions.tests.order_fixtures import place
from authorizations.tests.helpers import authorize
from core.models import Lab
from reports.content import content_sha256, read_accession
from reports.models import ReportVersion
from reports.services import ReleaseClaim, release_report
from results.tests.conftest import *  # noqa: F403  the results fixtures
from results.tests.conftest import FULL_PANEL, complete, enter, grant_review, review

LAB_NAME = "Example Veterinary Diagnostic Laboratory"


@pytest.fixture(autouse=True)
def laboratory(db):
    return Lab.objects.update_or_create(
        pk=1,
        defaults={
            "name": LAB_NAME,
            "address_line1": "200 Example Way",
            "city": "Springfield",
            "state": "IL",
            "postal_code": "62701",
            "phone": "555-0100",
        },
    )[0]


@pytest.fixture
def releaser(make_user, sup, clinpath, serology):  # noqa: F811
    """A pathologist holding the capability Can review and release results."""
    reviewer = grant_review(make_user("releaser", "pathologist"))
    for section in (clinpath, serology):
        authorize(sup, reviewer, section, action="review")
    return reviewer


@pytest.fixture
def tech(make_result_user, sup, serology):  # noqa: F811
    entrant = make_result_user("tech", "technologist")
    authorize(sup, entrant, serology)
    return entrant


@pytest.fixture
def second(tech, specimen, titre):  # noqa: F811
    """A second order on the dog's serum: the antibody titre (one text line, RESULT)."""
    return place(tech, specimen, titre)[0]


def claim_now(accession):
    """What a release page drawn now claims: the copy's SHA-256 and the number of versions."""
    reading = read_accession(accession.pk)
    return ReleaseClaim(
        content_sha256(reading.content),
        ReportVersion.objects.filter(accession_id=accession.pk).count(),
    )


def release(actor, accession, **kwargs):
    """Release the accession's next version as a page drawn now would."""
    return release_report(
        actor=actor,
        accession_id=kwargs.pop("accession_id", accession.pk),
        shown=kwargs.pop("shown", None) or claim_now(accession),
    )


@pytest.fixture
def reviewed_order(order, tech, value, releaser):  # noqa: F811
    """The panel entered whole by the technologist, marked complete and accepted by the
    releaser."""
    enter(tech, order, dict(FULL_PANEL, HW=value("NEG").pk))
    complete(tech, order)
    review(releaser, order)
    return OrderedTest.objects.get(pk=order.pk)


def finish(order, entrant, reviewer, values=None):
    """Enter `values` ({code: value}; the titre's RESULT by default) on `order`, mark it complete
    and accept it."""
    enter(entrant, order, values or {"RESULT": "1:64"})
    complete(entrant, order)
    review(reviewer, order)
    return OrderedTest.objects.get(pk=order.pk)


def pdf_text(data):
    """The text of each page of a PDF (bytes), read back from the file."""
    import pypdfium2

    document = pypdfium2.PdfDocument(io.BytesIO(bytes(data)))
    try:
        pages = []
        for index in range(len(document)):
            page = document[index]
            text = page.get_textpage()
            pages.append(text.get_text_range())
            text.close()
            page.close()
        return pages
    finally:
        document.close()


@pytest.fixture
def seed_before_group_reports(monkeypatch):
    """The archived release fixtures use the exact pre-group demonstration reports."""
    monkeypatch.setattr("reports.group_seed.example", lambda ctx, accounts: None)
