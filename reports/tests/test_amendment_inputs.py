"""Amendments use the ordered calculations, titre cutoffs and exact original releases."""

import json
from datetime import timedelta

import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError, connection, transaction
from django.urls import reverse

from accessions.models import Accession, Subject
from accessions.order_models import OrderedTest, OrderStatus
from accessions.tests.test_order_concurrency import race
from authorizations.tests.helpers import authorize
from catalog.lab_tests import update_component
from core.models import AuditEvent
from reports.models import Amendment, AmendmentTarget, ReportVersion
from reports.tests.conftest import claim_now, finish, pdf_text, release
from reports.tests.test_amendment_pages import post_data
from reports.tests.test_amendments import REASON, amend
from reports.tests.test_database import refused, row_of
from reports.tests.test_report_data_downloads import csv_rows, route
from results import calculations, services
from results.models import ResultRevision
from results.reviews import ACCESSION_CHANGED
from results.selectors import entry_progress
from results.tests.conftest import complete, enter, grant_review, review, review_claim
from results.tests.test_calculations import by_code, calculated  # noqa: F401
from results.tests.test_concurrency import entering
from results.tests.test_titres import endpoint, ordered  # noqa: F401
from results.tests.test_verify_interval_upgrade import study
from results.tests.test_views import post_data as entry_data

pytestmark = pytest.mark.django_db


@pytest.fixture
def math_order(calculated, tech, releaser):  # noqa: F811
    return finish(calculated, tech, releaser, {"A": "5.00", "B": "8.00"})


@pytest.fixture
def issued(math_order, accession, releaser):
    return release(releaser, accession).version


def test_amend_an_input_through_a_rounded_tie_then_amend_again(
    client, math_order, issued, accession, tech, sup, releaser
):
    original = row_of(issued)
    rows = by_code(math_order)
    url = reverse("reports:amend", args=[accession.pk])
    client.force_login(sup)
    page = client.get(url)
    choices = page.context["form"].fields["results"].choices
    assert {int(pk) for pk, _ in choices} == {rows["A"].pk, rows["B"].pk}
    data = post_data(page, accession, results=[rows["A"].pk])
    forged = client.post(url, {**data, "results": [rows["R"].pk]})
    assert "results" in forged.context["form"].errors
    with pytest.raises(ValidationError, match="input"):
        amend(sup, accession, rows["R"])
    assert not Amendment.objects.exists()
    assert client.post(url, data).status_code == 302
    instruction = Amendment.objects.get()
    assert instruction.target_count == 4
    assert {
        (t.original.result_id, t.original.number, t.reported.review_id, t.rejudged)
        for t in instruction.targets.all()
    } == {(rows[c].pk, 1, issued.reported_orders.get().review_id, False) for c in "ARPS"}

    client.force_login(tech)
    url = reverse("results:enter", args=[math_order.pk])
    page = client.get(url)
    assert page.status_code == 200
    fields = page.context["form"].fields
    assert f"line-{rows['A'].component_id}" in fields
    for code in "BRPS":
        assert f"line-{rows[code].component_id}" not in fields
    assert b"Selected results on this order" in page.content
    assert b"B = 8.00 (revision 1)" in page.content
    with pytest.raises(ValidationError, match="named in the open amendment"):
        enter(tech, math_order, {"B": "7"}, reason=REASON)
    with pytest.raises(ValidationError, match="calculated result"):
        enter(tech, math_order, {"R": "7"}, reason=REASON)
    update = entry_data(math_order, {"A": "4.96"}, reason=REASON)
    assert client.post(url, update).status_code == 302
    assert services.ORDER_CHANGED in client.post(url, update).context["form"].non_field_errors()
    current = by_code(math_order)
    assert current["B"].revision == 1
    for code in "RPS":
        before, after = current[code].revisions.order_by("number")
        assert before.value_text == after.value_text == rows[code].value_text
        assert before.calculation == rows[code].calculation
        assert [item["revision"] for item in after.calculation["inputs"]] == [2, 1]
        assert calculations.replay(after.calculation).reading.text == after.value_text

    complete(tech, math_order)
    stale = claim_now(accession)
    correction = review(releaser, math_order).review
    with pytest.raises(ValidationError, match="changed"):
        release(releaser, accession, shown=stale)
    amended = release(releaser, accession).version
    assert amended.reported_orders.get().review_id == correction.pk
    assert row_of(issued) == original
    assert "MATH / A" in " ".join(pdf_text(amended.pdf))
    again = amend(sup, accession, current["B"])
    assert again.base == amended
    assert {
        (t.original.result_id, t.original.number, t.reported.review_id) for t in again.targets.all()
    } == {(current[c].pk, current[c].revision, correction.pk) for c in "BRPS"}
    enter(tech, math_order, {"B": "0"}, reason=REASON)
    current = by_code(math_order)
    assert [item["revision"] for item in current["R"].calculation["inputs"]] == [2, 2]
    assert current["R"].not_done_reason == calculations.ZERO
    assert current["P"].not_done_reason == calculations.NOT_DONE
    complete(tech, math_order)
    review(releaser, math_order)
    third = release(releaser, accession).version
    assert json.loads(third.content)["amendment"]["base"] == amended.code
    assert row_of(issued) == original


def test_rounded_calculation_with_a_new_flag_is_named_in_the_amendment(
    math_order, issued, accession, tech, sup, releaser, dog, grams, client
):
    original = row_of(issued)
    client.force_login(tech)
    first_url = route("staff", "json", issued.pk)
    frozen = client.get(first_url).content
    study(sup, math_order.test.components.get(code="P"), dog, grams)
    amend(sup, accession, by_code(math_order)["A"])
    enter(tech, math_order, {"A": "4.96"}, reason=REASON)
    complete(tech, math_order)
    review(releaser, math_order)
    amended = release(releaser, accession).version
    with connection.cursor() as cursor:
        cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")

    def product(data):
        lines = data["specimens"][0]["tests"][0]["lines"]
        return next(line for line in lines if line["code"] == "P")

    data = client.get(route("staff", "json", amended.pk)).json()
    before, after = product(json.loads(frozen)), product(data)
    assert before["value"] == after["value"] == "4.96"
    assert before["interval"] == before["flag"] == "" and before["note"]
    assert after["interval"] == f"5.0 to 20.0 {grams.symbol} (demonstration values)"
    assert after["flag"] == "Low (demonstration limits)" and after["note"] == ""
    changes = [f"{math_order.specimen.display_code} — MATH / {code}" for code in ("P", "A")]
    assert data["report"]["amendment"]["changes"] == changes
    assert json.loads(amended.content)["amendment"]["changes"] == changes
    text = " ".join(" ".join(pdf_text(amended.pdf)).split())
    assert "MATH / P" in text and "MATH / A" in text
    assert "MATH / R" not in text and "MATH / S" not in text
    assert row_of(issued) == original and client.get(first_url).content == frozen


@pytest.mark.parametrize(
    ("selection", "rejudged"),
    [("R", ""), ("A", ""), ("ARS", ""), ("RPS", ""), ("ARPS", "A"), ("ARPS", "RPS")],
)
def test_database_requires_the_whole_calculation_selection(
    math_order, issued, sup, selection, rejudged
):
    rows = by_code(math_order)
    details = {}
    if rejudged:
        previous = issued.accession.collected_on
        details = {
            "accession": {"collected_on": [str(previous), str(previous - timedelta(days=1))]}
        }
    with pytest.raises(IntegrityError, match="Select a calculation"), transaction.atomic():
        instruction = Amendment.objects.create(
            base=issued, opened_by=sup, reason=REASON, target_count=len(selection), details=details
        )
        for code in selection:
            AmendmentTarget.objects.create(
                amendment=instruction,
                reported=issued.reported_orders.get(),
                original=rows[code].revisions.get(),
                rejudged=code in rejudged,
            )
        with connection.cursor() as cursor:
            cursor.execute("SET CONSTRAINTS reports_amendment_calculations IMMEDIATE")
    assert not Amendment.objects.exists()


def test_species_reassesses_calculations_and_titres_together(
    calculated,  # noqa: F811
    ordered,  # noqa: F811
    endpoint,  # noqa: F811
    accession,
    subject,
    sup,
    tech,
    releaser,
    cattle,
    dog,
    grams,
    client,
    serology,
):
    study(sup, calculated.test.components.get(code="P"), dog, grams)
    math = finish(calculated, tech, releaser, {"A": "5.00", "B": "8.00"})
    titre = finish(ordered, tech, releaser, {"END": "1:37"}).results.get()
    old = release(releaser, accession).version
    old_bytes = row_of(old)
    rows = by_code(math)
    assert rows["P"].flag == "low"
    assert titre.titre_interpretation == "suspect"
    update_component(
        actor=sup,
        component_id=endpoint.pk,
        expected_revision=endpoint.revision,
        reason="Later synthetic settings",
        titre_series="1:11 1:37 1:83",
        titre_cutoffs="CATTLE 1:11 1:37",
    )
    changes = {subject.pk: {"species": cattle, "breed": None, "sex": "female"}}
    for incomplete in ((rows["A"], rows["B"]), (rows["A"], titre)):
        with pytest.raises(ValidationError, match="changes the judgement"):
            amend(sup, accession, *incomplete, animals=changes)
        assert not Amendment.objects.exists()
    instruction = amend(grant_review(sup), accession, rows["A"], rows["B"], titre, animals=changes)
    assert instruction.targets.filter(rejudged=True).count() == 6
    after = by_code(math)
    assert not after["P"].flag and after["P"].interval_id is None
    for code in "ABRPS":
        assert after[code].revision == 2 and after[code].changed_by == sup
        assert after[code].value_text == rows[code].value_text
        if code in "RPS":
            copy = after[code].calculation
            assert [item["revision"] for item in copy["inputs"]] == [2, 2]
            assert calculations.replay(copy).reading.text == rows[code].value_text
    titre.refresh_from_db()
    assert (titre.revision, titre.value_text, titre.titre_species) == (2, "1:37", "CATTLE")
    assert titre.titre_interpretation == "negative"
    assert titre.revisions.get(number=1).titre_species == "DOG"
    assert titre.revisions.get(number=2).changed_by == sup
    # The supervisor holds a review grant for these orders, so only authorship refuses.
    authorize(sup, sup, serology, action="review")
    for order in (math, ordered):
        complete(tech, order)
        with pytest.raises(ValidationError, match="someone else"):
            review(sup, order)
        review(releaser, order)
    amended = release(releaser, accession).version
    assert "Negative (CATTLE)" in amended.content
    assert "Suspect (DOG)" in old.content and row_of(old) == old_bytes
    assert "Negative (CATTLE)" in " ".join(pdf_text(amended.pdf))

    client.force_login(tech)
    for version, schema, note in (
        (old, "vl.report-data/1", "Suspect (DOG)"),
        (amended, "vl.report-data/2", "Negative (CATTLE)"),
    ):
        data = client.get(route("staff", "json", version.pk)).json()
        assert data["schema"] == schema
        lines = {
            line["code"]: line
            for specimen in data["specimens"]
            for test in specimen["tests"]
            for line in test["lines"]
        }
        assert lines["END"]["value"] == "1:37" and lines["END"]["note"] == note
        assert lines["P"]["value"] == rows["P"].value_text
        assert bool(lines["P"]["flag"]) == (version == old)
        assert "calculation" not in lines["P"] and "inputs" not in lines["P"]
        csv = csv_rows(client.get(route("staff", "csv", version.pk)).content)
        assert {row["component_code"]: row["note"] for row in csv} == {
            code: line["note"] for code, line in lines.items()
        }


def test_collection_date_is_a_reviewed_fact_even_for_a_titre_alone(
    ordered,  # noqa: F811
    accession,
    tech,
    releaser,
    sup,
    serology,
):
    order = finish(ordered, tech, releaser, {"END": "1:37"})
    original = release(releaser, accession).version
    original_row = row_of(original)
    accepted = original.reported_orders.get().review_id
    previous_claim = review_claim(order)
    old_day = accession.collected_on
    new_day = old_day - timedelta(days=1)
    details = {"collected_on": new_day}
    with pytest.raises(ValidationError, match="changes the judgement"):
        amend(sup, accession, details=details)
    with pytest.raises(IntegrityError, match="every affected order"), transaction.atomic():
        Amendment.objects.create(
            base=original,
            reason=REASON,
            opened_by=sup,
            target_count=0,
            details={"accession": {"collected_on": [str(old_day), str(new_day)]}},
        )
        Accession.objects.filter(pk=accession.pk).update(collected_on=new_day)
    assert not Amendment.objects.exists()
    assert Accession.objects.get(pk=accession.pk).collected_on == old_day

    titre = order.results.get()
    instruction = amend(grant_review(sup), accession, titre, details=details)
    assert instruction.targets.get().rejudged
    before, after = titre.revisions.order_by("number")
    assert before.value_text == after.value_text == "1:37"
    assert before.titre_interpretation == after.titre_interpretation == "suspect"
    assert after.changed_by == sup
    complete(tech, order)
    with pytest.raises(ValidationError, match="independently review"):
        release(releaser, accession)
    with pytest.raises(ValidationError) as stale:
        review(releaser, order, shown=previous_claim)
    assert ACCESSION_CHANGED in stale.value.messages
    # The supervisor holds a review grant for this order, so only authorship refuses.
    authorize(sup, sup, serology, action="review")
    with pytest.raises(ValidationError, match="someone else"):
        review(sup, order)
    fresh = review(releaser, order).review
    amended = release(releaser, accession).version
    assert amended.reported_orders.get().review_id == fresh.pk != accepted
    content = json.loads(amended.content)
    assert content["specimens"][0]["collected_on"] == str(new_day)
    assert f"{order.specimen.display_code} — DEMO / END" in content["amendment"]["changes"]
    assert row_of(original) == original_row


def test_species_correction_cannot_omit_a_titre_in_sql(
    ordered,  # noqa: F811
    accession,
    subject,
    tech,
    releaser,
    sup,
    cattle,
):
    finish(ordered, tech, releaser, {"END": "1:37"})
    old = release(releaser, accession).version
    with pytest.raises(IntegrityError, match="every titre"), transaction.atomic():
        Amendment.objects.create(
            base=old,
            opened_by=sup,
            reason=REASON,
            target_count=0,
            details={
                str(subject.pk): {
                    "species_id": [str(subject.species_id), str(cattle.pk)],
                    "breed_id": [str(subject.breed_id), None],
                }
            },
        )
        Subject.objects.filter(pk=subject.pk).update(species=cattle, breed=None)
    assert not Amendment.objects.exists()


def test_reverting_a_titre_with_different_spacing_cannot_complete_the_order(
    ordered,  # noqa: F811
    accession,
    tech,
    releaser,
    sup,
):
    titre = finish(ordered, tech, releaser, {"END": "> 1:141"}).results.get()
    release(releaser, accession)
    amend(sup, accession, titre)
    enter(tech, ordered, {"END": "1:83"}, reason=REASON)
    enter(tech, ordered, {"END": ">1:141"}, reason=REASON)
    assert not entry_progress(OrderedTest.objects.all()).get().is_ready
    with pytest.raises(ValidationError, match="Correct a selected result"):
        complete(tech, ordered)
    refused(
        "UPDATE accessions_orderedtest SET status = 'complete', revision = revision + 1 "
        "WHERE id = %s",
        [ordered.pk],
        match="Correct a selected result",
    )


def test_failed_reassessment_rolls_back_every_input_and_the_instruction(
    math_order, issued, accession, sup, monkeypatch
):
    rows = by_code(math_order)
    before = AuditEvent.objects.count()
    original = services._write

    def stop(order, wanted, *args, **kwargs):
        result = original(order, wanted, *args, **kwargs)
        if wanted.line.code == "P":
            raise RuntimeError("Synthetic failure after a calculated revision")
        return result

    monkeypatch.setattr(services, "_write", stop)
    with pytest.raises(RuntimeError, match="Synthetic failure"):
        amend(
            sup,
            accession,
            rows["A"],
            rows["B"],
            details={"collected_on": accession.collected_on - timedelta(days=1)},
        )
    math_order.refresh_from_db()
    assert math_order.status == OrderStatus.REVIEWED
    assert not Amendment.objects.exists() and not AmendmentTarget.objects.exists()
    assert ResultRevision.objects.count() == 5 and AuditEvent.objects.count() == before
    assert ReportVersion.objects.get() == issued


@pytest.mark.django_db(transaction=True)
def test_competing_amended_inputs_cannot_cross_revisions(
    math_order, issued, accession, sup, tech, serology
):
    rows = by_code(math_order)
    amend(sup, accession, rows["A"], rows["B"])
    authorize(sup, sup, serology)  # both correct the serology order: only the race refuses one
    saved, refusal = race(
        entering(tech, math_order, {"A": "4.96"}, reason=REASON),
        entering(sup, math_order, {"B": "7"}, reason=REASON),
    )
    assert isinstance(refusal, ValidationError) and services.ORDER_CHANGED in refusal.messages
    assert len(saved.results) == 4
    current = by_code(math_order)
    assert current["B"].revision == 1
    for code in "RPS":
        assert [item["revision"] for item in current[code].calculation["inputs"]] == [2, 1]
    assert ResultRevision.objects.count() == 9
