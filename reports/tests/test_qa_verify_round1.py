"""Verification of review round 1 of Release preliminary and final reports (reviewer
`review-independent`, 2026-12-11): F2/Q3 after a final version followed by a preliminary one, on
the service, the page and the panel; F1 with every long text at once and a PDF failure of another
kind; the statuses for a cancelled addition after F, P; threaded release against a cancellation
and an order placed against a release. Synthetic data only."""

import logging

import pytest
from django.core.exceptions import ValidationError
from django.urls import reverse

from accessions.models import Accession, Status
from accessions.tests.order_fixtures import place
from reports import pdf, services
from reports.models import ReportVersion
from reports.tests.conftest import FULL_PANEL, finish, pdf_text, release
from results.models import TEXT_MAX
from results.tests.conftest import complete, enter, review, write_comment

NARRATIVE_MAX = 2000


def status_of(accession):
    return Accession.objects.get(pk=accession.pk).status


def correct_reference(cs, accession, text="REF-SYNTHETIC-2"):
    from accessions.services import correct_accession

    held = Accession.objects.get(pk=accession.pk)
    return correct_accession(
        actor=cs,
        accession_id=held.pk,
        expected_revision=held.revision,
        reason="Synthetic: the reference was misread.",
        client_reference=text,
    )


def offered(client, accession):
    page = client.get(reverse("accessions:detail", kwargs={"pk": accession.pk}))
    assert page.status_code == 200
    url = reverse("reports:release", kwargs={"pk": accession.pk})
    return f'href="{url}"'.encode() in page.content


def post_release(client, accession):
    url = reverse("reports:release", kwargs={"pk": accession.pk})
    page = client.get(url)
    form = page.context["form"]
    return client.post(url, {"shown": form["shown"].value()})


# --- F2 / Q3 after F, P ---------------------------------------------------------------------------


@pytest.fixture
def final_then_preliminary(accession, reviewed_order, releaser, tech, specimen, titre, chem):
    """R1 final; two tests ordered since; one reviewed, the other pending: R2 preliminary."""
    first = release(releaser, accession).version
    assert first.kind == "final"
    added, pending = place(tech, specimen, titre, chem)
    finish(added, tech, releaser)
    second = release(releaser, accession).version
    assert (second.number, second.kind) == (2, "preliminary")
    return pending


def test_after_a_final_and_a_preliminary_a_changed_detail_alone_is_refused(
    final_then_preliminary, accession, releaser, cs, client
):
    """Ruling F2: after a final version, a version is released only when an order is reviewed that
    the latest version does not report as reviewed; changed details alone wait for amended
    reports."""
    correct_reference(cs, accession)
    client.force_login(releaser)
    link = offered(client, accession)
    try:
        third = release(releaser, accession).version
        outcome = f"released R{third.number} {third.kind}"
    except ValidationError as exc:
        outcome = " ".join(exc.messages)
    assert not link and "amended reports" in outcome, (f"panel offers a release: {link}", outcome)
    assert ReportVersion.objects.filter(accession=accession).count() == 2


def test_after_a_final_the_page_the_post_and_the_panel_agree(
    accession, reviewed_order, releaser, tech, specimen, titre, cs, client
):
    release(releaser, accession)
    client.force_login(releaser)
    correct_reference(cs, accession)  # a changed detail alone
    assert not offered(client, accession)
    response = post_release(client, accession)
    assert response.status_code == 200
    errors = " ".join(response.context["form"].non_field_errors())
    assert "amended reports" in errors
    added = place(tech, specimen, titre)[0]  # ordered since, pending
    assert status_of(accession) == Status.PRELIMINARY
    assert not offered(client, accession)
    assert post_release(client, accession).status_code == 200
    assert ReportVersion.objects.filter(accession=accession).count() == 1
    finish(added, tech, releaser)
    assert offered(client, accession)
    assert post_release(client, accession).status_code == 302
    latest = ReportVersion.objects.filter(accession=accession).latest("number")
    assert (latest.number, latest.kind) == (2, "final")
    assert status_of(accession) == Status.FINAL


def test_a_cancelled_addition_after_final_then_preliminary(
    final_then_preliminary, accession, releaser, cs
):
    """F, P (one added test pending), then that test cancelled: what the status and the release
    say (observed for the report)."""
    from accessions.order_models import OrderedTest
    from accessions.orders import cancel_order

    held = OrderedTest.objects.get(pk=final_then_preliminary.pk)
    cancel_order(
        actor=cs, order_id=held.pk, expected_revision=held.revision, reason="Synthetic withdrawal"
    )
    status = status_of(accession)
    try:
        third = release(releaser, accession).version
        outcome = f"released R{third.number} {third.kind}"
    except ValidationError as exc:
        outcome = f"refused: {exc.messages}"
    print("F-P-CANCELLED", status, outcome, status_of(accession))


# --- F1 -----------------------------------------------------------------------------------------


def shaped(limit, shape):
    if shape == "word":
        return "W" * limit
    return "\n".join(["x"] * ((limit + 1) // 2))[:limit]


@pytest.mark.parametrize("shape", ["word", "lines"])
def test_every_long_text_at_once_on_one_report_releases(
    shape, accession, order, second, tech, value, releaser, add, edta
):
    from core.models import Lab

    Lab.objects.filter(pk=1).update(
        name=shaped(160, shape), address_line1=shaped(160, shape), address_line2=shaped(160, shape)
    )
    add(
        specimen_type=edta.pk,
        decision="deviation",
        deviation="Under-filled tube.",
        report_statement=shaped(NARRATIVE_MAX, shape),
    )
    values = dict(
        FULL_PANEL,
        HW=value("NEG").pk,
        NOTE=shaped(TEXT_MAX, shape),
        RATIO=("not done", shaped(TEXT_MAX, shape)),
    )
    enter(tech, order, values)
    write_comment(tech, order, shaped(TEXT_MAX, shape))
    complete(tech, order)
    review(releaser, order)
    enter(tech, second, {"RESULT": shaped(TEXT_MAX, shape)})
    write_comment(tech, second, shaped(TEXT_MAX, shape))
    complete(tech, second)
    review(releaser, second)
    version = release(releaser, accession).version
    pages = pdf_text(bytes(ReportVersion.objects.get(pk=version.pk).pdf))
    assert f"End of report {version.code}" in pages[-1]
    for number, page in enumerate(pages, start=1):
        assert f"Page {number} of {len(pages)}" in page


@pytest.mark.parametrize("error", [ValueError, KeyError, RecursionError, ZeroDivisionError])
def test_a_pdf_failure_of_any_kind_is_a_refusal_logging_only_its_kind(
    error, accession, reviewed_order, releaser, monkeypatch, caplog
):
    from accessions.models import Accession as Record

    owner = Record.objects.get(pk=accession.pk).owner_name or "Synthetic"

    def fails(content, release_details):
        raise error(f"synthetic failure naming {owner} and {content['laboratory']['name']}")

    monkeypatch.setattr(pdf, "render", fails)
    with caplog.at_level(logging.DEBUG), pytest.raises(ValidationError) as refused:
        release(releaser, accession)
    assert services.PDF_FAILED in refused.value.messages
    assert not ReportVersion.objects.exists()
    assert status_of(accession) != Status.PRELIMINARY
    logged = " ".join(record.getMessage() for record in caplog.records)
    assert owner not in logged and "synthetic failure" not in logged, logged
    monkeypatch.undo()
    assert release(releaser, accession).version.number == 1


# --- Statuses: threaded ------------------------------------------------------------------------


@pytest.mark.django_db(transaction=True)
def test_a_release_against_a_cancellation_under_way(accession, reviewed_order, releaser, cs):
    from accessions.services import cancel_accession
    from accessions.tests.test_order_concurrency import race
    from reports.tests.conftest import claim_now

    held = Accession.objects.get(pk=accession.pk)
    shown = claim_now(accession)
    first, second = race(
        lambda: cancel_accession(
            actor=cs,
            accession_id=held.pk,
            expected_revision=held.revision,
            reason="Synthetic: sent in error.",
        ),
        lambda: services.release_report(actor=releaser, accession_id=accession.pk, shown=shown),
    )
    assert isinstance(second, ValidationError), second
    assert status_of(accession) == Status.CANCELLED
    assert not ReportVersion.objects.exists()


@pytest.mark.django_db(transaction=True)
def test_a_cancellation_against_a_release_under_way(accession, reviewed_order, releaser, cs):
    from accessions.services import REPORT_RELEASED, cancel_accession
    from accessions.tests.test_order_concurrency import race
    from reports.tests.conftest import claim_now

    held = Accession.objects.get(pk=accession.pk)
    shown = claim_now(accession)
    first, second = race(
        lambda: services.release_report(actor=releaser, accession_id=accession.pk, shown=shown),
        lambda: cancel_accession(
            actor=cs,
            accession_id=held.pk,
            expected_revision=held.revision,
            reason="Synthetic: sent in error.",
        ),
    )
    assert isinstance(second, ValidationError), second
    assert status_of(accession) == Status.FINAL
    # Drawn again now, the cancellation is refused because a version is released.
    held = Accession.objects.get(pk=accession.pk)
    with pytest.raises(ValidationError) as refused:
        cancel_accession(
            actor=cs, accession_id=held.pk, expected_revision=held.revision, reason="Synthetic."
        )
    assert REPORT_RELEASED in refused.value.messages


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("first_in", ["order", "release"])
def test_an_order_placed_against_a_release(
    first_in, accession, reviewed_order, releaser, tech, specimen, titre
):
    from accessions.orders import order_tests
    from accessions.specimen_models import Specimen
    from accessions.tests.order_fixtures import shown as shown_tests
    from accessions.tests.test_order_concurrency import race
    from reports.tests.conftest import claim_now

    claim = claim_now(accession)
    revisions = shown_tests(titre)
    specimen_revision = Specimen.objects.get(pk=specimen.pk).revision

    def ordering():
        return order_tests(
            actor=tech,
            specimen_id=specimen.pk,
            expected_revision=specimen_revision,
            tests=[titre.pk],
            revisions_shown=revisions,
        )

    def releasing():
        return services.release_report(actor=releaser, accession_id=accession.pk, shown=claim)

    pair = (ordering, releasing) if first_in == "order" else (releasing, ordering)
    first, second = race(*pair)
    versions = list(ReportVersion.objects.filter(accession=accession))
    if first_in == "order":
        assert isinstance(second, ValidationError) and not versions
        assert status_of(accession) == Status.IN_PROGRESS
    else:
        assert not isinstance(second, ValidationError), second
        assert [v.kind for v in versions] == ["final"]
        assert status_of(accession) == Status.PRELIMINARY  # an order placed after the final


# --- Raw SQL against the status values ---------------------------------------------------------


@pytest.mark.django_db(transaction=True)
def test_raw_sql_status_values(accession):
    from django.db import DatabaseError, connection, transaction

    # Amended reports add "amended" to the status values; a value outside them is refused.
    with pytest.raises(DatabaseError), transaction.atomic(), connection.cursor() as cursor:
        cursor.execute(
            "UPDATE accessions_accession SET status = 'withdrawn', revision = revision + 1 "
            "WHERE id = %s",
            [accession.pk],
        )
    for value in ("preliminary", "final", "amended"):  # a value, not a workflow: rule 16
        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute(
                "UPDATE accessions_accession SET status = %s, revision = revision + 1 "
                "WHERE id = %s",
                [value, accession.pk],
            )
        assert status_of(accession) == value
