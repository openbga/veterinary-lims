"""Reported results change only under an instruction, with their history intact."""

import json
from datetime import timedelta
from functools import partial
from unittest.mock import patch

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connection, transaction
from django.urls import reverse

from accessions.models import Status, Subject
from accessions.order_models import OrderedTest, OrderStatus
from accessions.services import cancel_accession, correct_accession
from accessions.tests.test_order_concurrency import race
from animals.models import Animal
from animals.services import update_animal, update_breed, update_species
from core.models import AuditEvent
from reports import amendments
from reports.models import Amendment, AmendmentTarget, ReportVersion
from reports.selectors import accession_versions, unreleased_figures
from reports.tests.conftest import claim_now, finish, pdf_text, release
from reports.tests.test_database import next_row, refused, row_of
from results.models import Result, ResultRevision
from results.review_selectors import returned_orders, review_queue, reviewed_by
from results.selectors import entry_progress, order_history
from results.tests.conftest import FULL_PANEL, complete, enter, review, write_comment
from results.tests.test_verify_interval_upgrade import study

REASON = "The submitted worksheet was transcribed incorrectly."


@pytest.fixture
def original(accession, reviewed_order, releaser):
    return release(releaser, accession).version


def line(order, code="ALB"):
    return order.results.get(component__code=code)


def amend(supervisor, accession, *lines, **kwargs):
    return amendments.open_amendment(
        actor=supervisor,
        accession_id=accession.pk,
        shown=kwargs.pop("shown", None) or amendments.proposal(accession.pk).claim,
        reason=kwargs.pop("reason", REASON),
        results=[v.pk for v in lines],
        **kwargs,
    )


def test_reopen_correct_return_review_and_amend_again(
    original, accession, reviewed_order, releaser, tech, sup, reviewer, cs, authorize_review
):
    order = reviewed_order
    original_bytes = row_of(original)
    first = order.reviews.get()
    old = line(order)
    other = line(order, "GLU")
    before = claim_now(accession)
    instruction = amend(sup, accession, old)
    assert instruction.base == original and instruction.opened_by == sup
    assert instruction.targets.get().original == old.revisions.get()
    assert instruction.targets.get().reported.review_id == first.pk
    order.refresh_from_db()
    assert order.status == OrderStatus.IN_PROGRESS
    assert not entry_progress(OrderedTest.objects.all()).get().is_ready
    assert not returned_orders().exists()
    assert not unreleased_figures().count
    assert not reviewed_by([order])
    with pytest.raises(ValidationError, match="selected result"):
        complete(tech, order)
    with pytest.raises(ValidationError, match="named in the open amendment"):
        enter(tech, order, {"ALB": "32.0", "GLU": "5.5"}, reason="Correction")
    with pytest.raises(ValidationError, match="comment stays locked"):
        write_comment(tech, order, "A comment")
    with pytest.raises(ValidationError):
        release(releaser, accession, shown=before)
    assert old.revisions.count() == other.revisions.count() == 1
    # Both authors hold a review grant too, so only independence refuses their review below.
    enter(authorize_review(sup), order, {"ALB": "32.0"}, reason="Transposition")
    assert entry_progress(OrderedTest.objects.all()).get().is_ready
    complete(tech, order)
    assert not review_queue(sup, mine=True).exists()
    assert not review_queue(authorize_review(tech), mine=True).exists()
    for author in (sup, tech):
        with pytest.raises(ValidationError, match="someone else"):
            review(author, order)
    review(reviewer, order, decision="returned", reason="Check the transcription again.")
    assert returned_orders(entrant=sup).get() == order
    with pytest.raises(ValidationError, match="named in the open amendment"):
        enter(tech, order, {"GLU": "5.50"}, reason="Still outside the selection")
    enter(tech, order, {"ALB": "32.5"}, reason="Sheet checked again")
    complete(tech, order)
    second = review(reviewer, order).review
    assert order.completions.count() == 3 and order.reviews.count() == 3
    assert reviewed_by([order]) == {order.pk: second}
    assert unreleased_figures() == (1, second.reviewed_at)
    with pytest.raises(ValidationError):
        release(releaser, accession, shown=before)
    successor = release(releaser, accession).version
    assert successor.amendment == instruction and successor.is_final
    assert successor.reported_orders.get().review_id == second.pk
    assert json.loads(successor.release)["replaces"] == [original.code]
    assert "replaced" not in json.loads(original.content)
    assert row_of(original) == original_bytes
    text = " ".join(pdf_text(successor.pdf))
    assert f"Amendment to report {original.code}" in text and REASON in text
    assert "BIOPANEL / ALB" in text and "32.5" in text and "31.5" not in text
    assert not unreleased_figures().count
    accession.refresh_from_db()
    assert accession.status == Status.AMENDED and accession.is_reported
    with pytest.raises(ValidationError, match="report version"):
        cancel_accession(
            actor=cs, accession_id=accession.pk, expected_revision=accession.revision, reason=REASON
        )
    again = amend(sup, accession, old)
    assert again.base == successor
    assert not returned_orders().exists()  # a return before the acceptance is no longer current
    enter(tech, order, {"ALB": "32.6"}, reason="Second correction")
    complete(tech, order)
    third = review(releaser, order).review
    final = release(releaser, accession).version
    assert final.reported_orders.get().review_id == third.pk
    assert [(v.code, v.replaced_by) for v in accession_versions(accession)] == [
        (original.code, successor.code),
        (successor.code, final.code),
        (final.code, ""),
    ]
    assert [r.value_text for r in old.revisions.order_by("number")] == [
        "31.5",
        "32.0",
        "32.5",
        "32.6",
    ]
    assert other.revisions.count() == 1 and row_of(original) == original_bytes


def test_detail_only_history_is_private_and_frozen(
    original, accession, reviewed_order, releaser, sup, rex, cs
):
    subject = accession.subjects.get()
    previous = row_of(original)
    original_count = ResultRevision.objects.count()
    a = amend(
        sup,
        accession,
        details={"client_reference": "CORR-12", "owner_name": "Alex Example"},
        animals={subject.pk: {"amended_name": "Rexford"}},
    )
    assert a.details[str(subject.pk)]["amended_name"] == ["Rex", "Rexford"]
    subject.refresh_from_db()
    rex.refresh_from_db()
    assert subject.animal_name == "Rexford" and rex.name == "Rex"
    accession.refresh_from_db()
    with pytest.raises(ValidationError, match="amendment is open"):
        correct_accession(
            actor=cs,
            accession_id=accession.pk,
            expected_revision=accession.revision,
            reason=REASON,
            client_reference="OTHER",
        )
    assert ResultRevision.objects.count() == original_count
    assert reviewed_order.reviews.count() == 1
    version = release(releaser, accession).version
    assert row_of(original) == previous
    assert "Rexford" in version.content and "Alex Example" in version.content
    events = AuditEvent.objects.filter(
        action__in=["amendment.opened", "subject.amended", "accession.amended"]
    )
    assert events.count() == 3
    assert set(events.values_list("actor_id", flat=True)) == {sup.pk}
    audit = json.dumps(list(events.values("before", "after", "reason")))
    assert "Rexford" not in audit and "Alex Example" not in audit and "CORR-12" not in audit


@pytest.mark.parametrize("new_limits", [False, True])
def test_amendment_names_each_result_that_changed_in_print(
    original, accession, reviewed_order, sup, tech, releaser, dog, grams, new_limits
):
    order = reviewed_order
    before = row_of(original)
    if new_limits:
        study(sup, order.test.components.get(code="ALB"), dog, grams)
    amend(sup, accession, line(order), line(order, "GLU"))
    enter(tech, order, {"ALB": "31.9", "GLU": "5.7"}, reason=REASON)
    enter(tech, order, {"ALB": "31.5"}, reason=REASON)
    complete(tech, order)
    review(releaser, order)
    amended = release(releaser, accession).version
    with connection.cursor() as cursor:
        cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")

    def albumin(content):
        lines = content["specimens"][0]["tests"][0]["lines"]
        return next(item for item in lines if item["code"] == "ALB")

    old = albumin(json.loads(original.content))
    content = json.loads(amended.content)
    new = albumin(content)
    assert old["value"] == new["value"] == "31.5"
    assert old["interval"] == old["flag"] == "" and old["note"]
    if new_limits:
        assert new["interval"] == f"5.0 to 20.0 {grams.symbol} (demonstration values)"
        assert new["flag"] == "High (demonstration limits)" and new["note"] == ""
    else:
        assert new == old
    codes = ["ALB", "GLU"] if new_limits else ["GLU"]
    assert content["amendment"]["changes"] == [
        f"{order.specimen.display_code} — BIOPANEL / {code}" for code in codes
    ]
    text = " ".join(" ".join(pdf_text(amended.pdf)).split())
    assert ("BIOPANEL / ALB" in text) is new_limits
    assert "BIOPANEL / GLU" in text
    assert row_of(original) == before


def test_text_corrected_to_not_done_can_read_the_same_in_print(
    accession, order, tech, sup, releaser, value
):
    panel = dict(FULL_PANEL, HW=value("NEG").pk, NOTE="Not done: Missing")
    finish(order, tech, releaser, panel)
    original = release(releaser, accession).version
    before = row_of(original)
    note = line(order, "NOTE")
    assert not note.is_not_done and note.value_text == "Not done: Missing"
    amend(sup, accession, note)
    enter(tech, order, {"NOTE": ("not done", "Missing")}, reason=REASON)
    note.refresh_from_db()
    assert note.is_not_done and note.not_done_reason == "Missing" and not note.value_text
    complete(tech, order)
    review(releaser, order)
    amended = release(releaser, accession).version
    with connection.cursor() as cursor:
        cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
    content = json.loads(amended.content)
    assert (
        content["specimens"][0]["tests"][0]["lines"]
        == json.loads(original.content)["specimens"][0]["tests"][0]["lines"]
    )
    assert content["amendment"]["changes"] == [f"{order.specimen.display_code} — BIOPANEL / NOTE"]
    assert "BIOPANEL / NOTE" in " ".join(pdf_text(amended.pdf))
    assert row_of(original) == before


def test_printed_precision_is_not_a_correction_on_its_own(
    original, accession, reviewed_order, sup, tech, releaser
):
    order = reviewed_order
    before = row_of(original)
    amend(sup, accession, line(order, "GLU"))
    enter(tech, order, {"GLU": "5.7"}, reason=REASON)
    enter(tech, order, {"GLU": "5.2"}, reason=REASON)
    assert line(order, "GLU").value_text == "5.2"
    assert not entry_progress(OrderedTest.objects.all()).get().is_ready
    with pytest.raises(ValidationError, match="Correct a selected result"):
        complete(tech, order)
    refused(
        "UPDATE accessions_orderedtest SET status = 'complete', revision = revision + 1 "
        "WHERE id = %s",
        [order.pk],
        match="Correct a selected result",
    )
    with pytest.raises(ValidationError, match="independently review"):
        release(releaser, accession)
    assert ReportVersion.objects.get() == original and row_of(original) == before


def test_rejudgement_of_selected_numeric_lines(
    original, accession, reviewed_order, releaser, sup, tech, authorize_review
):
    subject = accession.subjects.get()
    codes = ["ALB", "GLU", "RATIO"]
    numbers = [line(reviewed_order, code) for code in codes]
    for edit in (
        {"details": {"collected_on": accession.collected_on - timedelta(days=1)}},
        {"animals": {subject.pk: {"sex": "female"}}},
    ):
        with pytest.raises(ValidationError, match="changes the judgement"):
            amend(sup, accession, numbers[0], **edit)
        assert not Amendment.objects.exists()
    assert Subject.objects.get(pk=subject.pk).sex == subject.sex
    authorize_review(sup)  # a review grant too: only authorship refuses the review below
    instruction = amend(
        sup,
        accession,
        *numbers,
        details={"collected_on": accession.collected_on - timedelta(days=1)},
        animals={subject.pk: {"sex": "female"}},
    )
    assert instruction.targets.filter(rejudged=True).count() == 3
    for result in numbers:
        original_value = result.value_text
        result.refresh_from_db()
        assert result.value_text == original_value and result.revision == 2
        assert result.collected_on == accession.collected_on - timedelta(days=1)
        assert result.changed_by == sup and result.revisions.get(number=2).reason == REASON
    assert line(reviewed_order, "NOTE").revision == 1
    complete(tech, reviewed_order)
    with pytest.raises(ValidationError, match="someone else"):
        review(sup, reviewed_order)
    review(releaser, reviewed_order)
    version = release(releaser, accession).version
    content = json.loads(version.content)
    assert content["animals"][0]["sex"] == "Female"
    for code in codes:
        assert (
            f"{reviewed_order.specimen.display_code} — BIOPANEL / {code}"
            in content["amendment"]["changes"]
        )


def test_authority_stale_foreign_and_unchanged_requests(
    original, accession, reviewed_order, tech, releaser, sup, cs, make_user, clinic
):
    result = line(reviewed_order)
    stale = amendments.proposal(accession.pk).claim
    for actor in (tech, releaser, cs, make_user("outsider", client=clinic)):
        with pytest.raises(PermissionDenied):
            amend(actor, accession, result)
    for options in (
        {"reason": "   "},
        {},
        {"details": {"submitter_site": None}},
        {"animals": {123456: {"sex": "female"}}},
        {"details": {"client_reference": accession.client_reference}},
    ):
        with pytest.raises(ValidationError):
            amend(sup, accession, **options)
    with pytest.raises(ValidationError, match="reviewed"):
        amendments.open_amendment(
            actor=sup,
            accession_id=accession.pk,
            shown=stale,
            results=[result.pk, -1],
            reason=REASON,
        )
    accession.refresh_from_db()
    correct_accession(
        actor=cs,
        accession_id=accession.pk,
        expected_revision=accession.revision,
        reason=REASON,
        client_reference="move",
    )
    with pytest.raises(ValidationError, match="changed"):
        amend(sup, accession, result, shown=stale)
    assert not Amendment.objects.exists()
    sup.groups.clear()
    with pytest.raises(PermissionDenied):
        amend(sup, accession, result)


def test_amending_preliminary_keeps_pending_work_independent(
    second, original, accession, reviewed_order, tech, sup, releaser
):
    assert not original.is_final
    enter(tech, second, {"RESULT": "Synthetic pending value"})
    with pytest.raises(ValidationError):
        amend(sup, accession, line(second, "RESULT"))
    amend(sup, accession, line(reviewed_order))
    enter(tech, reviewed_order, {"ALB": "32.0"}, reason=REASON)
    complete(tech, reviewed_order)
    review(releaser, reviewed_order)
    amended = release(releaser, accession).version
    accession.refresh_from_db()
    assert not amended.is_final and amended.amendment_id and accession.status == Status.PRELIMINARY
    assert "Synthetic pending value" not in amended.content
    complete(tech, second)
    review(releaser, second)
    final = release(releaser, accession).version
    assert (
        final.is_final and not final.amendment_id and "amendment" not in json.loads(final.content)
    )


def test_database_rejects_history_rewrites_scope_and_bypass(
    original, accession, reviewed_order, sup
):
    result = line(reviewed_order)
    instruction = amend(sup, accession, result)
    target = instruction.targets.get()
    refused("UPDATE reports_amendment SET reason = 'different' WHERE id = %s", [instruction.pk])
    refused("DELETE FROM reports_amendmenttarget WHERE id = %s", [target.pk])
    refused(
        "UPDATE reports_amendmenttarget SET original_id = original_id WHERE id = %s", [target.pk]
    )
    refused(
        "UPDATE results_result SET revision = revision + 1 WHERE id = %s",
        [line(reviewed_order, "NOTE").pk],
        match="selected",
    )
    refused("UPDATE accessions_subject SET sex = 'female' WHERE accession_id = %s", [accession.pk])
    refused(next_row(original, kind="preliminary"), match="open amendment")
    with connection.cursor() as cursor:
        cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
    assert AmendmentTarget.objects.get().original == result.revisions.get()


def test_change_rollback_includes_detail_revision_and_audit(
    original, accession, reviewed_order, sup
):
    audits = AuditEvent.objects.count()
    with (
        patch.object(amendments, "record_event", side_effect=RuntimeError("stop")),
        pytest.raises(RuntimeError),
    ):
        amend(sup, accession, line(reviewed_order), details={"client_reference": "changed"})
    accession.refresh_from_db()
    assert accession.client_reference != "changed"
    assert AuditEvent.objects.count() == audits
    assert not Amendment.objects.exists() and not AmendmentTarget.objects.exists()
    reviewed_order.refresh_from_db()
    assert reviewed_order.status == "reviewed"


@pytest.mark.django_db(transaction=True)
def test_competing_amendments_corrections_and_releases(
    original, accession, reviewed_order, tech, sup, releaser
):
    order = reviewed_order
    drawn = partial(
        amend, sup, accession, line(order), shown=amendments.proposal(accession.pk).claim
    )
    first, second = race(drawn, drawn)
    assert isinstance(first, Amendment) and isinstance(second, ValidationError)
    order.refresh_from_db()
    correction = partial(
        enter, tech, order, {"ALB": "32.0"}, reason=REASON, expected_revision=order.revision
    )
    saved, refused_edit = race(correction, correction)
    assert saved and isinstance(refused_edit, ValidationError)
    complete(tech, order)
    review(releaser, order)
    drawn = partial(release, releaser, accession, shown=claim_now(accession))
    done, refused_release = race(drawn, drawn)
    assert done.version.amendment == first and isinstance(refused_release, ValidationError)
    assert (
        ReportVersion.objects.count() == 2 and Result.objects.get(pk=line(order).pk).revision == 2
    )


def test_live_edit_back_to_the_published_detail_is_not_an_amendment(original, accession, sup, cs):
    published = json.loads(original.content)["accession"]["client_reference"]
    accession.refresh_from_db()
    correct_accession(
        actor=cs,
        accession_id=accession.pk,
        expected_revision=accession.revision,
        reason="Corrected the desk record",
        client_reference="Desk change",
    )
    accession.refresh_from_db()
    before = accession.revision, AuditEvent.objects.count()
    with pytest.raises(ValidationError, match="match the released report"):
        amend(sup, accession, details={"client_reference": published})
    accession.refresh_from_db()
    assert accession.client_reference == "Desk change"
    assert before == (accession.revision, AuditEvent.objects.count())
    assert not Amendment.objects.exists()
    assert amendments.proposal(accession.pk).base == original


def test_corrections_since_the_base_are_named_and_the_reopening_keeps_its_reason(
    client, original, accession, reviewed_order, rex, tech, sup, releaser, cs
):
    """An ordinary correction and an animal rename after R1 print in R2, so R2 names them."""
    order = reviewed_order
    accession.refresh_from_db()
    correct_accession(
        actor=cs,
        accession_id=accession.pk,
        expected_revision=accession.revision,
        reason="Corrected the desk record",
        client_reference="Desk change",
        owner_name="Synthetic Owner",
    )
    animal = Animal.objects.get(pk=rex.pk)
    update_animal(
        actor=cs,
        animal_id=animal.pk,
        expected_revision=animal.revision,
        reason="Corrected the animal's name",
        name="Rexie",
    )
    accession.refresh_from_db()
    amend(sup, accession, line(order))
    enter(tech, order, {"ALB": "32.0"}, reason="Transposed digits on the worksheet")
    complete(tech, order)
    review(releaser, order)
    amended = release(releaser, accession).version
    base = json.loads(original.content)
    content = json.loads(amended.content)
    assert (base["accession"]["client_reference"], base["owner"], base["animals"][0]["name"]) == (
        "",
        "",
        "Rex",
    )
    assert (
        content["accession"]["client_reference"],
        content["owner"],
        content["animals"][0]["name"],
    ) == ("Desk change", "Synthetic Owner", "Rexie")
    assert content["amendment"]["changes"] == [
        "Accession — Client's reference",
        "Accession — Owner's name",
        f"Animal {rex.number} — animal name",
        f"{order.specimen.display_code} — BIOPANEL / ALB",
    ]
    reopened = [entry for entry in order_history(order) if entry.title == "Reopened for amendment"]
    assert [(entry.actor, entry.reason, entry.detail) for entry in reopened] == [
        (sup, REASON, f"Amendment to report {original.code}")
    ]
    opened = AuditEvent.objects.get(action="amendment.opened")
    assert opened.reason == REASON and opened.after["report"] == original.code
    client.force_login(releaser)
    response = client.get(reverse("results:order", args=[order.pk]))
    assert response.status_code == 200
    html = response.content.decode()
    assert REASON in html and f"Amendment to report {original.code}" in html


def test_birth_date_is_checked_against_an_unordered_specimen(
    accession, add, reviewed_order, releaser, sup
):
    earlier = add(
        decision="accepted",
        collected_on=accession.collected_on - timedelta(days=4),
        collected_shown=accession.collected_on,
    )
    assert not OrderedTest.objects.filter(specimen=earlier).exists()
    release(releaser, accession)
    subject = accession.subjects.get()
    old = subject.birth_date
    numbers = [line(reviewed_order, code) for code in ("ALB", "GLU", "RATIO")]
    with pytest.raises(ValidationError, match="collected before the corrected birth date"):
        amend(
            sup,
            accession,
            *numbers,
            animals={subject.pk: {"birth_date": accession.collected_on - timedelta(days=2)}},
        )
    subject.refresh_from_db()
    assert subject.birth_date == old and not Amendment.objects.exists()


def test_derived_orders_and_every_numeric_result_follow_the_affected_animal(
    accession, reviewed_order, specimen, panel, tech, releaser, sup, complete_order_of
):
    from accessions.tests.order_fixtures import place
    from accessions.tests.test_derived_database import child

    derived = complete_order_of(place(tech, child(specimen), panel)[0])
    review(releaser, derived)
    release(releaser, accession)
    moved = {"collected_on": accession.collected_on - timedelta(days=1)}
    direct = [line(reviewed_order, code) for code in ("ALB", "GLU", "RATIO")]
    other = [line(derived, code) for code in ("ALB", "GLU", "RATIO")]
    with pytest.raises(ValidationError, match="changes the judgement"):
        amend(sup, accession, *direct, *other[:2], details=moved)
    assert not Amendment.objects.exists()
    instruction = amend(sup, accession, *direct, *other, details=moved)
    assert instruction.targets.filter(rejudged=True).count() == 6
    for order in (reviewed_order, derived):
        assert order.results.filter(revision=2, collected_on=moved["collected_on"]).count() == 3
        complete(tech, order)
        review(releaser, order)
        if order == reviewed_order:
            with pytest.raises(ValidationError, match="independently review"):
                release(releaser, accession)
    assert release(releaser, accession).version.amendment == instruction


def test_direct_writes_cannot_omit_an_affected_order_or_complete_an_unchanged_one(
    original, accession, reviewed_order, sup
):
    from django.db import IntegrityError

    subject = accession.subjects.get()
    with pytest.raises(IntegrityError, match="every affected order"), transaction.atomic():
        Amendment.objects.create(
            base=original,
            reason=REASON,
            opened_by=sup,
            target_count=0,
            details={str(subject.pk): {"sex": [subject.sex, "female"]}},
        )
        Subject.objects.filter(pk=subject.pk).update(sex="female")
        with connection.cursor() as cursor:
            cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
    assert not Amendment.objects.exists()
    amend(sup, accession, line(reviewed_order))
    refused(
        "UPDATE accessions_orderedtest SET status = 'complete', revision = revision + 1 "
        "WHERE id = %s",
        [reviewed_order.pk],
        match="Correct a selected result",
    )


def test_amendment_opener_and_time_on_a_version_do_not_follow_an_account_rename(
    client, original, accession, sup, releaser
):
    from django.urls import reverse

    sup.first_name = "Sam"
    sup.last_name = "Supervisor"
    sup.save(update_fields=["first_name", "last_name"])
    instruction = amend(sup, accession, details={"client_reference": "New reference"})
    version = release(releaser, accession).version
    frozen = json.loads(version.content)["amendment"]
    assert frozen["opened_by"] == "Sam Supervisor"
    assert frozen["opened_at"] == amendments.instant(instruction.opened_at)
    sup.first_name = "Renamed"
    sup.save(update_fields=["first_name"])
    client.force_login(releaser)
    response = client.get(reverse("reports:version", args=[version.pk]))
    assert response.status_code == 200
    html = response.content.decode()
    assert "Sam Supervisor" in html and "Renamed Supervisor" not in html
    assert frozen["opened_at"] in html and original.code in html


def test_a_change_reverted_to_the_original_on_a_complete_order_is_refused(
    original, accession, reviewed_order, tech, sup
):
    result = line(reviewed_order)
    amend(sup, accession, result)
    enter(tech, reviewed_order, {"ALB": "31.9"}, reason=REASON)
    complete(tech, reviewed_order)
    with pytest.raises(ValidationError, match="Correct a selected result"):
        enter(tech, reviewed_order, {"ALB": "31.5"}, reason=REASON)
    result.refresh_from_db()
    assert result.revision == 2 and result.value_text == "31.9"


@pytest.mark.django_db(transaction=True)
def test_concurrent_ordinary_correction_and_opening_are_serialized_by_the_accession(
    original, accession, reviewed_order, cs, sup
):
    """The same stale claim must be refused even after the selected result itself stayed put."""
    page = amendments.proposal(accession.pk)
    editing = partial(
        correct_accession,
        actor=cs,
        accession_id=accession.pk,
        expected_revision=page.accession.revision,
        reason="Changed details since the form opened",
        owner_name="Synthetic Owner",
    )
    _, refusal = race(
        editing, partial(amend, sup, accession, line(reviewed_order), shown=page.claim)
    )
    assert isinstance(refusal, ValidationError) and amendments.STALE in refusal.messages
    assert not Amendment.objects.exists()


@pytest.mark.django_db(transaction=True)
def test_a_supervisor_removed_while_opening_is_refused(original, accession, reviewed_order, sup):
    page = amendments.proposal(accession.pk)
    _, refusal = race(
        sup.groups.clear, partial(amend, sup, accession, line(reviewed_order), shown=page.claim)
    )
    assert isinstance(refusal, PermissionDenied)
    assert not Amendment.objects.exists()
    reviewed_order.refresh_from_db()
    assert reviewed_order.status == OrderStatus.REVIEWED


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("choice", ["species", "breed"])
def test_opening_waits_for_a_rename_and_rechecks_the_signed_details(
    original, accession, reviewed_order, sup, make_user, choice
):
    editor = make_user("editor", "supervisor")
    page = amendments.proposal(accession.pk)
    subject = page.subjects[0]
    if choice == "species":
        rename = partial(
            update_species,
            actor=editor,
            species_id=subject.species_id,
            expected_revision=subject.species.revision,
            reason="Correct the species name",
            common_name="Example dog",
        )
    else:
        rename = partial(
            update_breed,
            actor=editor,
            breed_id=subject.breed_id,
            expected_revision=subject.breed.revision,
            reason="Correct the breed name",
            name="Example beagle",
        )
    _, refusal = race(
        rename, partial(amend, sup, accession, line(reviewed_order), shown=page.claim)
    )
    assert isinstance(refusal, ValidationError) and amendments.STALE in refusal.messages
    assert not Amendment.objects.exists()
    reviewed_order.refresh_from_db()
    assert reviewed_order.status == OrderStatus.REVIEWED
