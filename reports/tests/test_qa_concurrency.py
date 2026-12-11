"""Independent review (2026-12-11): a release decided from one locked reading, against the
accession's writers the author's threaded tests do not race (an order cancelled, a test ordered, a
specimen decided or added, the accession corrected), in both orders; and the kind rule read
exactly as the roadmap words it.

Synthetic data only. Threaded tests against PostgreSQL with accessions' `race` helper."""

from functools import partial

import pytest
from django.core.exceptions import ValidationError
from django.urls import reverse

from accessions.models import Accession
from accessions.order_models import OrderedTest, OrderStatus
from accessions.services import correct_accession
from accessions.specimen_models import Specimen
from accessions.specimens import add_specimen, decide_specimen
from accessions.tests.order_fixtures import cancel, place
from accessions.tests.test_order_concurrency import race
from reports import services
from reports.models import Kind, ReportedOrder, ReportVersion
from reports.services import release_report
from reports.tests.conftest import claim_now, pdf_text, release


def drawn(actor, accession):
    """A release with the claim of a page drawn now, before either writer begins."""
    return partial(
        release_report, actor=actor, accession_id=accession.pk, shown=claim_now(accession)
    )


def refused_as_changed(result):
    assert isinstance(result, ValidationError), result
    assert services.CHANGED in result.messages, result.messages


@pytest.fixture
def pending_specimen(cs, accession, subject, serum):
    """A second serum specimen of the dog, not decided yet."""
    return add_specimen(
        actor=cs,
        accession_id=accession.pk,
        subject=subject.pk,
        specimen_type=serum.pk,
        coolant_state="cold",
        type_shown=serum.name,
    )


def decide(actor, specimen):
    return decide_specimen(
        actor=actor,
        specimen_id=specimen.pk,
        expected_revision=Specimen.objects.get(pk=specimen.pk).revision,
        decision="accepted",
    )


@pytest.mark.django_db(transaction=True)
class TestRaces:
    def test_an_order_cancelled_first_refuses_the_release(
        self, accession, reviewed_order, second, releaser, cs
    ):
        claim = drawn(releaser, accession)
        cancelled, released = race(partial(cancel, cs, second), claim)
        assert getattr(cancelled, "status", None) == OrderStatus.CANCELLED, cancelled
        refused_as_changed(released)
        assert not ReportVersion.objects.exists()

    def test_a_release_first_then_the_cancellation_waits(
        self, accession, reviewed_order, second, releaser, cs
    ):
        released, cancelled = race(drawn(releaser, accession), partial(cancel, cs, second))
        assert isinstance(released, services.Released), released
        assert released.version.kind == Kind.PRELIMINARY
        assert getattr(cancelled, "status", None) == OrderStatus.CANCELLED, cancelled
        assert ReportedOrder.objects.get(version=released.version, order=second).state == "pending"

    def test_a_test_ordered_first_refuses_the_release(
        self, accession, reviewed_order, releaser, tech, specimen, titre
    ):
        claim = drawn(releaser, accession)
        ordered, released = race(partial(place, tech, specimen, titre), claim)
        assert isinstance(ordered, list), ordered
        refused_as_changed(released)
        assert not ReportVersion.objects.exists()

    def test_a_release_first_then_the_test_ordered_waits(
        self, accession, reviewed_order, releaser, tech, specimen, titre
    ):
        released, ordered = race(drawn(releaser, accession), partial(place, tech, specimen, titre))
        assert isinstance(released, services.Released), released
        assert released.version.kind == Kind.FINAL
        assert released.version.orders_count == 1
        assert isinstance(ordered, list), ordered

    def test_a_specimen_decided_first_refuses_the_release(
        self, accession, reviewed_order, pending_specimen, releaser, cs
    ):
        claim = drawn(releaser, accession)
        decided, released = race(partial(decide, cs, pending_specimen), claim)
        assert getattr(decided, "decision", None) == "accepted", decided
        refused_as_changed(released)
        assert not ReportVersion.objects.exists()

    def test_a_release_first_then_the_decision_waits(
        self, accession, reviewed_order, pending_specimen, releaser, cs
    ):
        released, decided = race(drawn(releaser, accession), partial(decide, cs, pending_specimen))
        assert isinstance(released, services.Released), released
        assert released.version.kind == Kind.PRELIMINARY
        assert getattr(decided, "decision", None) == "accepted", decided

    def test_a_specimen_added_first_refuses_the_release(
        self, accession, reviewed_order, releaser, cs, subject, serum
    ):
        claim = drawn(releaser, accession)
        added, released = race(
            partial(
                add_specimen,
                actor=cs,
                accession_id=accession.pk,
                subject=subject.pk,
                specimen_type=serum.pk,
                coolant_state="cold",
                type_shown=serum.name,
            ),
            claim,
        )
        assert isinstance(added, Specimen), added
        refused_as_changed(released)

    def test_the_accession_corrected_first_refuses_the_release(
        self, accession, reviewed_order, releaser, cs
    ):
        claim = drawn(releaser, accession)
        revision = Accession.objects.get(pk=accession.pk).revision
        corrected, released = race(
            partial(
                correct_accession,
                actor=cs,
                accession_id=accession.pk,
                expected_revision=revision,
                reason="Synthetic correction for the review.",
                client_reference="QA-RACE",
            ),
            claim,
        )
        assert getattr(corrected, "client_reference", None) == "QA-RACE", corrected
        refused_as_changed(released)


# --- The release page: drawn, the state changed, then posted ----------------------------------


def test_a_page_drawn_before_a_specimen_was_decided_is_refused_and_drawn_again(
    client, accession, reviewed_order, pending_specimen, releaser, cs
):
    client.force_login(releaser)
    url = reverse("reports:release", kwargs={"pk": accession.pk})
    drawn_page = client.get(url)
    shown = drawn_page.context["form"]["shown"].value()
    decide(cs, pending_specimen)
    response = client.post(url, {"shown": shown})
    assert response.status_code == 200
    assert services.CHANGED in response.content.decode().replace("&#x27;", "'")
    assert not ReportVersion.objects.exists()
    # Drawn again from a new reading: its claim now releases the final report.
    again = response.context["form"]["shown"].value()
    assert again != shown
    response = client.post(url, {"shown": again})
    assert response.status_code == 302
    assert ReportVersion.objects.get().kind == Kind.FINAL


# --- The kind, exactly as the roadmap words it ---------------------------------------------------


def test_a_pending_specimen_keeps_the_report_preliminary_and_it_says_why(
    accession, reviewed_order, pending_specimen, releaser
):
    version = release(releaser, accession).version
    assert version.kind == Kind.PRELIMINARY
    text = "\n".join(pdf_text(ReportVersion.objects.get(pk=version.pk).pdf))
    assert "Not decided yet" in text


def test_a_test_waiting_for_review_or_returned_is_listed_as_pending(
    accession, reviewed_order, second, releaser, tech
):
    from results.tests.conftest import complete, enter, review

    enter(tech, second, {"RESULT": "1:32"})
    complete(tech, second)  # waiting for review
    first = release(releaser, accession).version
    assert first.kind == Kind.PRELIMINARY
    text = "\n".join(pdf_text(ReportVersion.objects.get(pk=first.pk).pdf))
    assert "Tests pending" in text and "Antibody titre (TITRE)" in text
    assert "1:32" not in text  # a value not reviewed yet is never copied
    review(releaser, OrderedTest.objects.get(pk=second.pk), decision="returned", reason="Again.")
    assert OrderedTest.objects.get(pk=second.pk).status == OrderStatus.IN_PROGRESS


def test_a_deviation_counts_as_accepted_and_a_cancelled_order_as_closed(
    accession, reviewed_order, second, releaser, cs, add
):
    cancel(cs, second)
    deviation = add(
        decision="deviation",
        deviation="Received warm.",
        report_statement="Results for heat-labile analytes may be affected.",
        client_consulted=False,
    )
    assert deviation.decision == "deviation"
    version = release(releaser, accession).version
    assert version.kind == Kind.FINAL
    text = "\n".join(pdf_text(ReportVersion.objects.get(pk=version.pk).pdf))
    assert "Results for heat-labile analytes may be affected." in text
    assert "Cancelled: not tested" in text


@pytest.mark.xfail(strict=True, reason="Question Q1 of the review: intent to confirm")
def test_a_final_report_with_nothing_reviewed_and_nothing_rejected_reports_nothing(
    accession, specimen, releaser
):
    """Question, not a finding: an accession with an accepted specimen and no test ordered takes
    a final report that says 'No tests were ordered.' (every order reviewed or cancelled holds
    vacuously). The author refuses a preliminary that reports nothing (departure 3)."""
    with pytest.raises(ValidationError):
        release(releaser, accession)
