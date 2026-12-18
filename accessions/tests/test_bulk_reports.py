"""A bulk report groups only the original specimen work and only released values."""

import hashlib
import json

import pytest
from django.db import IntegrityError, connection
from django.db.migrations.executor import MigrationExecutor
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from accessions.bulk_models import BulkReceipt
from accessions.derived import add_derived_specimen
from accessions.models import Accession
from accessions.orders import cancel_order
from accessions.specimens import add_specimen, correct_specimen
from accessions.tests.order_fixtures import place
from accessions.tests.test_bulk_receipt import submission  # noqa: F401
from accessions.tests.test_bulk_results import received  # noqa: F401
from animals.models import Animal
from authorizations.tests.helpers import authorize
from reports.content import read_accession
from reports.display import shown
from reports.models import ReportVersion
from reports.tests.conftest import finish, laboratory, pdf_text, release, releaser  # noqa: F401
from results.tests.conftest import (  # noqa: F401
    FULL_PANEL,
    complete,
    enter,
    grams,
    mmol,
    panel,
    posneg,
    review,
    value,
)
from results.tests.test_intervals import interval  # noqa: F401

pytest_plugins = ["accessions.tests.order_fixtures"]
pytestmark = pytest.mark.django_db


@pytest.fixture
def tech(tech, sup, clinpath, serology):
    """The accessions fixtures hold no personal grant. The technologist who enters this module's
    panel and titre results holds one for each of their sections."""
    for section in (clinpath, serology):
        authorize(sup, tech, section)
    return tech


def test_one_row_per_animal_with_only_reviewed_results(
    received,  # noqa: F811
    tech,
    releaser,  # noqa: F811
    value,  # noqa: F811
    interval,  # noqa: F811
    client,
    serum,
    titre,
    cs,
):
    first, second, third = received.orders.order_by("specimen__sequence")
    interval("ALB", low="32.0", high="37.0")
    readings = dict(FULL_PANEL, HW=value("NEG").pk, NOTE="First row note")
    enter(tech, first, readings, comment="Original comment")
    complete(tech, first)
    review(releaser, first)
    enter(tech, second, {"NOTE": "Hidden until reviewed"})
    cancel_order(actor=cs, order_id=third.pk, expected_revision=third.revision, reason="Duplicate")
    source = first.specimen
    child = add_derived_specimen(
        actor=tech,
        parent_id=source.pk,
        expected_revision=source.revision,
        kind="aliquot",
        specimen_type=serum.pk,
        type_shown=serum.name,
        made_on=received.collected_on,
    )
    finish(place(tech, child, titre)[0], tech, releaser, {"RESULT": "Later note"})
    preliminary = release(releaser, received).version
    copy = json.loads(preliminary.content)
    assert copy["format"] == 3 and len(copy["animals"]) == 3
    assert copy["animals"][0]["receipt"] == {
        "tube": True,
        "specimen": source.display_code,
        "reference": "003",
    }
    assert "Hidden until reviewed" not in preliminary.content
    assert "source_sha256" not in preliminary.content and "nonce" not in preliminary.content
    layout = shown(copy)
    assert len(layout["animal_rows"]) == 3
    assert [row[0] for row in layout["animal_rows"]] == ["Tube 003", "AN-000901", "Tube T-5"]
    assert [s["code"] for s in layout["detail_specimens"]] == [child.display_code]
    client.force_login(releaser)
    page = client.get(reverse("reports:version", args=[preliminary.pk]))
    text = " ".join(" ".join(pdf_text(preliminary.pdf)).split())
    for rendered in (page.content.decode(), text):
        assert "Results by animal" in rendered and "Tube 003" in rendered
        assert "Reference interval 32.0 to 37.0 g/L" in rendered and "Low" in rendered
        assert rendered.count("First row note") == rendered.count("Later note") == 1
        assert "Original comment" in rendered and "Reviewed by" in rendered
        assert "Hidden until reviewed" not in rendered
        assert "Pending review" in rendered and "Cancelled" in rendered
    enter(tech, second, {k: v for k, v in readings.items() if k != "NOTE"})
    complete(tech, second)
    review(releaser, second)
    final = release(releaser, received).version
    assert final.kind == "final" and "Hidden until reviewed" in final.content
    old_pdf = bytes(final.pdf)
    Animal.objects.filter(pk=source.subject.animal_id).update(name="Later name")
    final.refresh_from_db()
    assert "Later name" not in final.content and bytes(final.pdf) == old_pdf
    assert hashlib.sha256(old_pdf).hexdigest() == final.pdf_sha256
    assert bytes(ReportVersion.objects.get(pk=preliminary.pk).pdf) == bytes(preliminary.pdf)


def test_reassignment_never_attributes_later_values_to_original_animal(
    received,  # noqa: F811
    cs,
    tech,
    releaser,  # noqa: F811
    titre,
):
    first, second, _ = received.orders.order_by("specimen__sequence")
    cancel_order(actor=cs, order_id=first.pk, expected_revision=first.revision, reason="Replaced")
    specimen = correct_specimen(
        actor=cs,
        specimen_id=first.specimen_id,
        subject=second.specimen.subject_id,
        expected_revision=first.specimen.revision,
        reason="Submission corrected",
    )
    finish(place(tech, specimen, titre)[0], tech, releaser, {"RESULT": "After correction"})
    layout = shown(read_accession(received.pk).content)
    assert "reassigned" in layout["animal_rows"][0][3]
    assert "After correction" not in str(layout["animal_rows"])
    assert "After correction" in str(layout["detail_specimens"])


@pytest.mark.django_db(transaction=True)
def test_prior_release_keeps_its_frozen_content_and_pdf_on_upgrade(
    cs,
    rex,
    receive,
    serum,
    titre,
    tech,
    releaser,  # noqa: F811
    client,
):
    previous = [("accessions", "0052_group_subjects")]
    latest = MigrationExecutor(connection).loader.graph.leaf_nodes()
    try:
        MigrationExecutor(connection).migrate(previous)
        assert BulkReceipt._meta.db_table not in connection.introspection.table_names()
        accession = receive(animals=[rex])
        specimen = add_specimen(
            actor=cs,
            accession_id=accession.pk,
            subject=accession.subjects.get(),
            specimen_type=serum.pk,
            type_shown=serum.name,
            decision="accepted",
            coolant_state="cold",
        )
        finish(place(tech, specimen, titre)[0], tech, releaser)
        with CaptureQueriesContext(connection) as queries:
            previous_copy = release(releaser, accession).version
            client.force_login(tech)
            assert client.get(reverse("accessions:detail", args=[accession.pk])).status_code == 200
            client.force_login(cs)
            query = {"submitter": accession.submitter_id}
            ordinary = client.get(reverse("accessions:receive", query=query))
            assert ordinary.status_code == 200
            direct = reverse("accessions:bulk-receive", query=query)
            assert ordinary.context["bulk_url"] is None
            assert f'href="{direct}"' not in ordinary.content.decode()
            assert client.get(direct).status_code == 404 and client.post(direct).status_code == 404
        assert not any('"accessions_bulk' in q["sql"] for q in queries)
        assert json.loads(previous_copy.content)["format"] == 1
        old = (previous_copy.content, bytes(previous_copy.pdf), previous_copy.pdf_sha256)
        MigrationExecutor(connection).migrate(latest)
        assert not BulkReceipt.objects.exists()
        previous_copy.refresh_from_db()
        assert (previous_copy.content, bytes(previous_copy.pdf), previous_copy.pdf_sha256) == old
        assert read_accession(accession.pk).content == json.loads(previous_copy.content)
        assert Accession.objects.get(pk=accession.pk).number == accession.number
        with pytest.raises(IntegrityError, match="Accession records or their history"):
            MigrationExecutor(connection).migrate(previous)
    finally:
        MigrationExecutor(connection).migrate(latest)


def test_multiple_tests_and_long_values_continue_across_pages(
    received,  # noqa: F811
    tech,
    releaser,  # noqa: F811
    value,  # noqa: F811
    titre,
):
    for index, order in enumerate(received.orders.order_by("specimen__sequence"), 1):
        more = place(tech, order.specimen, titre)[0]
        note = f"Begin{index} " + "Example entry " * 130 + f" End{index}"
        readings = dict(FULL_PANEL, HW=value("NEG").pk, NOTE=note)
        enter(tech, order, readings, comment="Additional entry " * 100)
        complete(tech, order)
        review(releaser, order)
        finish(more, tech, releaser, {"RESULT": f"Second{index}"})
    final = release(releaser, received).version
    pages = pdf_text(final.pdf)
    text = " ".join(" ".join(pages).split())
    assert len(pages) >= 3 and text.count("Results and review") >= 2
    for index in range(1, 4):
        for marker in ("Begin", "End", "Second"):
            assert text.count(f"{marker}{index}") == 1
    assert text.count("Reviewed by") == 6


def test_each_continuation_identifies_the_animal_and_specimen(
    received,  # noqa: F811
    tech,
    releaser,  # noqa: F811
    value,  # noqa: F811
):
    rows = list(received.bulk.rows.all())
    for index, order in enumerate(received.orders.order_by("specimen__sequence"), 1):
        note = "\n".join(f"Entry{index}-{number:03}" for number in range(150))
        finish(order, tech, releaser, dict(FULL_PANEL, HW=value("NEG").pk, NOTE=note))
    version = release(releaser, received).version
    pages = pdf_text(version.pdf)
    for index, row in enumerate(rows, 1):
        containing = [page for page in pages if f"Entry{index}-" in page]
        assert len(containing) >= 3
        for count, page in enumerate(containing):
            assert "Results and review" in page
            assert row.label in page
            assert row.subject.number in page
            if row.subject.name:
                assert row.subject.name in page
            assert row.specimen.display_code in page
            if count:
                assert "(continued)" in page
        joined = " ".join(containing)
        for number in range(150):
            assert joined.count(f"Entry{index}-{number:03}") == 1
    assert sum(page.count("Reviewed by") for page in pages) == 3
