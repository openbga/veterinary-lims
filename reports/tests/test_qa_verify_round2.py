"""Verification of round 2 of Release preliminary and final reports (reviewer
`review-independent`, 2026-12-11): reports.services.new_work against the ruling's (a), (b), (c) and
its two exclusions, on the page, its POST and the Reports panel, with the status afterwards, over
sequences the author's table does not have; and threaded releases against the cancellation of a
pending order and a specimen decision, both orders of arrival. Synthetic data only."""

import pytest
from django.core.exceptions import ValidationError
from django.urls import reverse

from accessions.models import Accession, Status
from accessions.order_models import OrderedTest
from accessions.specimen_models import Specimen
from accessions.tests.order_fixtures import place
from reports import services
from reports.models import ReportVersion
from reports.tests.conftest import claim_now, finish, release

REFUSED = "refused"
CHEM = {"NA": "140", "K": "4.1"}


def status_of(accession):
    return Accession.objects.get(pk=accession.pk).status


def correct_reference(cs, accession, text="REF-ROUND-2"):
    from accessions.services import correct_accession

    held = Accession.objects.get(pk=accession.pk)
    correct_accession(
        actor=cs,
        accession_id=held.pk,
        expected_revision=held.revision,
        reason="Synthetic: the reference was misread.",
        client_reference=text,
    )


def cancel(cs, order):
    from accessions.orders import cancel_order

    held = OrderedTest.objects.get(pk=order.pk)
    cancel_order(actor=cs, order_id=held.pk, expected_revision=held.revision, reason="Withdrawn")


def decide(cs, specimen, decision="accepted", **fields):
    from accessions.specimens import decide_specimen

    held = Specimen.objects.get(pk=specimen.pk)
    decide_specimen(
        actor=cs, specimen_id=held.pk, expected_revision=held.revision, decision=decision, **fields
    )


def outcome(client, accession, expect, status):
    """The panel, the page's POST and the status agree with `expect` (REFUSED or a kind)."""
    detail = client.get(reverse("accessions:detail", kwargs={"pk": accession.pk}))
    url = reverse("reports:release", kwargs={"pk": accession.pk})
    linked = f'href="{url}"'.encode() in detail.content
    page = client.get(url)
    before = ReportVersion.objects.filter(accession=accession).count()
    response = client.post(url, {"shown": page.context["form"]["shown"].value()})
    after = list(ReportVersion.objects.filter(accession=accession).order_by("number"))
    if expect == REFUSED:
        errors = " ".join(response.context["form"].non_field_errors())
        assert (linked, response.status_code, len(after)) == (False, 200, before), errors
        assert "amended reports" in errors, errors
    else:
        assert (linked, response.status_code, len(after)) == (True, 302, before + 1)
        assert after[-1].kind == expect
    assert status_of(accession) == status
    return after


@pytest.fixture
def logged_in(client, releaser):
    client.force_login(releaser)
    return client


def test_p_p_by_a_twice(
    logged_in, accession, reviewed_order, releaser, tech, specimen, titre, chem
):
    titre_order, chem_order = place(tech, specimen, titre, chem)
    assert release(releaser, accession).version.kind == "preliminary"
    finish(titre_order, tech, releaser)
    outcome(logged_in, accession, "preliminary", Status.PRELIMINARY)
    outcome(logged_in, accession, REFUSED, Status.PRELIMINARY)  # nothing new since R2
    finish(chem_order, tech, releaser, CHEM)
    outcome(logged_in, accession, "final", Status.FINAL)


def test_p_then_b_and_c_together(
    logged_in, accession, reviewed_order, second, releaser, cs, add, edta
):
    waiting = add(specimen_type=edta.pk)  # not decided
    assert release(releaser, accession).version.kind == "preliminary"
    cancel(cs, second)
    decide(cs, waiting)
    outcome(logged_in, accession, "final", Status.FINAL)


def test_f_p_f_then_a_detail(
    logged_in, accession, reviewed_order, releaser, tech, cs, specimen, titre, chem
):
    assert release(releaser, accession).version.kind == "final"
    titre_order, chem_order = place(tech, specimen, titre, chem)
    finish(titre_order, tech, releaser)
    outcome(logged_in, accession, "preliminary", Status.PRELIMINARY)
    finish(chem_order, tech, releaser, CHEM)
    outcome(logged_in, accession, "final", Status.FINAL)
    correct_reference(cs, accession)
    outcome(logged_in, accession, REFUSED, Status.FINAL)


def test_f_p_then_the_pending_addition_cancelled_is_final_again(
    logged_in, accession, reviewed_order, releaser, tech, cs, specimen, titre, chem
):
    """Question 1 of round 1, as ruled: (b) releases R3 final and the status is Final again."""
    assert release(releaser, accession).version.kind == "final"
    titre_order, chem_order = place(tech, specimen, titre, chem)
    finish(titre_order, tech, releaser)
    outcome(logged_in, accession, "preliminary", Status.PRELIMINARY)
    cancel(cs, chem_order)
    outcome(logged_in, accession, "final", Status.FINAL)


def test_a_pending_order_reviewed_and_a_detail_changed_together(
    logged_in, accession, reviewed_order, second, releaser, tech, cs
):
    assert release(releaser, accession).version.kind == "preliminary"
    finish(second, tech, releaser)
    correct_reference(cs, accession, "REF-WITH-NEW-WORK")
    versions = outcome(logged_in, accession, "final", Status.FINAL)
    assert "REF-WITH-NEW-WORK" in versions[-1].content


def test_a_second_specimen_decided_while_an_order_is_pending_releases_nothing(
    logged_in, accession, reviewed_order, second, releaser, cs, add, edta
):
    waiting = add(specimen_type=edta.pk)
    assert release(releaser, accession).version.kind == "preliminary"
    decide(cs, waiting)
    outcome(logged_in, accession, REFUSED, Status.PRELIMINARY)


def test_p_then_an_order_placed_since_and_cancelled_is_not_new_work(
    logged_in, accession, reviewed_order, second, releaser, tech, cs, specimen, chem
):
    assert release(releaser, accession).version.kind == "preliminary"
    added = place(tech, specimen, chem)[0]
    outcome(logged_in, accession, REFUSED, Status.PRELIMINARY)  # placed since, pending
    cancel(cs, added)
    outcome(logged_in, accession, REFUSED, Status.PRELIMINARY)  # placed since, cancelled


def test_p_then_the_undecided_specimen_rejected_is_final(
    logged_in, accession, reviewed_order, releaser, cs, add, edta, leaked
):
    waiting = add(specimen_type=edta.pk)
    assert release(releaser, accession).version.kind == "preliminary"
    decide(
        cs,
        waiting,
        "rejected",
        rejection_reason=leaked.pk,
        reason_shown=leaked.label,
        rejection_note="Synthetic: empty on arrival.",
    )
    outcome(logged_in, accession, "final", Status.FINAL)


def test_p_then_a_specimen_decided_and_an_order_placed_on_it_then_cancelled(
    logged_in, accession, reviewed_order, releaser, tech, cs, add, edta, chem
):
    """(c) waits while an order placed since on the decided specimen is pending, and applies once
    that order is cancelled (an order placed since and cancelled is not work, the decision is)."""
    waiting = add(specimen_type=edta.pk)
    assert release(releaser, accession).version.kind == "preliminary"
    decide(cs, waiting)
    added = place(tech, Specimen.objects.get(pk=waiting.pk), chem)[0]
    outcome(logged_in, accession, REFUSED, Status.PRELIMINARY)
    cancel(cs, added)
    outcome(logged_in, accession, "final", Status.FINAL)


# --- Threaded: one locked reading ----------------------------------------------------------------


def _race(first, second):
    from accessions.tests.test_order_concurrency import race

    return race(first, second)


@pytest.fixture
def p_with_new_work(accession, reviewed_order, releaser, tech, specimen, titre, chem):
    """R1 preliminary with the titre and the chemistry pending; the titre then reviewed (new work,
    still preliminary while the chemistry is pending)."""
    titre_order, chem_order = place(tech, specimen, titre, chem)
    assert release(releaser, accession).version.kind == "preliminary"
    finish(titre_order, tech, releaser)
    return chem_order


def releasing(releaser, accession):
    shown = claim_now(accession)
    return lambda: services.release_report(actor=releaser, accession_id=accession.pk, shown=shown)


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("first_in", ["cancel", "release"])
def test_a_release_against_the_cancellation_of_a_pending_order(
    first_in, p_with_new_work, accession, releaser, cs
):
    go = releasing(releaser, accession)

    def stop():
        cancel(cs, p_with_new_work)

    first, second = _race(stop, go) if first_in == "cancel" else _race(go, stop)
    versions = list(ReportVersion.objects.filter(accession=accession).order_by("number"))
    if first_in == "cancel":
        assert isinstance(second, ValidationError) and len(versions) == 1, second
        assert status_of(accession) == Status.PRELIMINARY
        final = release(releaser, accession).version  # drawn again: (a) and (b), final
        assert final.kind == "final" and status_of(accession) == Status.FINAL
    else:
        assert not isinstance(second, ValidationError), second
        assert [v.kind for v in versions] == ["preliminary", "preliminary"]
        state = dict(versions[-1].reported_orders.values_list("order_id", "state"))
        assert state[p_with_new_work.pk] == "pending"
        assert status_of(accession) == Status.PRELIMINARY
        assert release(releaser, accession).version.kind == "final"  # (b) now
        assert status_of(accession) == Status.FINAL


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("first_in", ["decision", "release"])
def test_a_release_against_a_specimen_decision(
    first_in, accession, reviewed_order, second, releaser, tech, cs, add, edta
):
    waiting = add(specimen_type=edta.pk)
    assert release(releaser, accession).version.kind == "preliminary"
    finish(second, tech, releaser)  # (a): R2 would be preliminary while the specimen waits
    go = releasing(releaser, accession)

    def deciding():
        decide(cs, waiting)

    first, second_result = _race(deciding, go) if first_in == "decision" else _race(go, deciding)
    versions = list(ReportVersion.objects.filter(accession=accession).order_by("number"))
    if first_in == "decision":
        assert isinstance(second_result, ValidationError) and len(versions) == 1, second_result
        assert release(releaser, accession).version.kind == "final"
    else:
        assert not isinstance(second_result, ValidationError), second_result
        assert [v.kind for v in versions] == ["preliminary", "preliminary"]
        assert release(releaser, accession).version.kind == "final"  # (c) now
    assert status_of(accession) == Status.FINAL
