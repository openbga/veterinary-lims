"""Independent verification of corrections on each side of result review."""

from datetime import timedelta

import pytest
from django.core.exceptions import ValidationError
from django.urls import reverse

from accessions.models import Accession
from accessions.order_models import OrderedTest, OrderStatus
from accessions.specimen_models import Specimen
from accessions.specimens import correct_specimen
from accessions.tests.order_fixtures import place
from accessions.tests.specimens.test_specimen_views import add_data
from accessions.tests.test_views import correct_data
from core.models import AuditEvent
from results.models import Result
from results.tests.conftest import review

pytestmark = pytest.mark.django_db

REASON = "Example collection record corrected."


def judged_values(order):
    return list(
        Result.objects.filter(order=order)
        .order_by("pk")
        .values_list("revision", "collected_on", "age_days", "interval_id", "flag", "value_decimal")
    )


def specimen_post(client, specimen, **changes):
    specimen.refresh_from_db()
    url = reverse("accessions:specimen-correct", args=[specimen.pk])
    page = client.get(url)
    assert page.status_code == 200
    form = page.context["form"]
    data = add_data(specimen.subject, specimen.specimen_type, form["shown"].value())
    data.update(reason=REASON, expected_revision=form["expected_revision"].value())
    return client.post(url, {**data, **changes})


def accession_post(client, accession, **changes):
    accession.refresh_from_db()
    url = reverse("accessions:correct", args=[accession.pk])
    page = client.get(url)
    assert page.status_code == 200
    form = page.context["form"]
    data = correct_data(accession, reason=REASON, **changes)
    for name in ("premises_shown", "collection_premises"):
        if name in form.fields:
            data[name] = form[name].value() or ""
    return client.post(url, data)


def assert_amendment(messages):
    text = " ".join(messages).lower()
    assert "reviewed" in text and "amendment" in text, text
    assert "cancel them" not in text


@pytest.mark.parametrize("operation", ["reject", "retype"])
def test_reviewed_specimen_service_and_post_explain_refusal(
    client, cs, reviewer, order, edta, leaked, complete_order_of, operation
):
    done = complete_order_of(order)
    review(reviewer, done)
    specimen = Specimen.objects.get(pk=done.specimen_id)
    revision = specimen.revision
    if operation == "reject":
        fields = {
            "decision": "rejected",
            "rejection_reason": leaked.pk,
            "rejection_note": "Example container empty",
        }
        shown = {"reason_shown": leaked.label}
    else:
        fields = {"specimen_type": edta.pk}
        shown = {"type_shown": edta.name}

    with pytest.raises(ValidationError) as caught:
        correct_specimen(
            actor=cs,
            specimen_id=specimen.pk,
            expected_revision=revision,
            reason=REASON,
            **fields,
            **shown,
        )
    assert_amendment(caught.value.messages)
    client.force_login(cs)
    response = specimen_post(client, specimen, **fields)
    assert response.status_code == 200
    assert_amendment(response.context["form"].non_field_errors())
    specimen.refresh_from_db()
    assert specimen.is_testable and specimen.revision == revision
    assert not AuditEvent.objects.filter(reason=REASON).exists()


@pytest.mark.parametrize("state", ["complete", "reviewed", "returned"])
@pytest.mark.parametrize("target", ["accession", "specimen"])
def test_changing_the_inherited_collection_date_through_correction_pages(
    client, cs, reviewer, order, complete_order_of, state, target
):
    done = complete_order_of(order)
    specimen = done.specimen
    accession = done.accession
    if state == "reviewed":
        review(reviewer, done)
    elif state == "returned":
        review(reviewer, done, "returned", "Example reading needs checking.")
    day = accession.collected_on - timedelta(days=1)
    client.force_login(cs)
    before = judged_values(done)
    if target == "accession":
        response = accession_post(client, accession, collected_on=day.isoformat())
    else:
        response = specimen_post(client, specimen, collected_on=day.isoformat())
    specimen.refresh_from_db()
    if state == "reviewed":
        assert response.status_code == 200
        form = response.context["form"]
        assert_amendment(form.non_field_errors())
        assert f"Results of {done.test.code} are reviewed" in " ".join(form.non_field_errors())
        assert "%(" not in response.content.decode()
        assert form["reason"].value() == REASON
        assert form["collected_on"].value() == day.isoformat()
        assert specimen.collection_date != day
        assert not AuditEvent.objects.filter(reason=REASON).exists()
        assert judged_values(done) == before
    else:
        assert response.status_code == 302
        assert specimen.collection_date == day
        assert AuditEvent.objects.filter(reason=REASON).exists()


def test_accession_date_can_move_when_reviewed_specimen_has_its_own_date(
    client, cs, reviewer, accession, add, tech, panel, complete_order_of
):
    original = accession.collected_on
    own_date = original - timedelta(days=3)
    specimen = add(decision="accepted", collected_on=own_date)
    done = complete_order_of(place(tech, specimen, panel)[0])
    review(reviewer, done)
    before = judged_values(done)
    assert any(row[1] == own_date and row[2] is not None for row in before)
    client.force_login(cs)
    new_day = original - timedelta(days=1)
    response = accession_post(client, accession, collected_on=new_day.isoformat())
    assert response.status_code == 302, response.context["form"].errors
    assert Accession.objects.get(pk=accession.pk).collected_on == new_day
    assert Specimen.objects.get(pk=specimen.pk).collection_date == own_date
    assert judged_values(done) == before
    assert OrderedTest.objects.get(pk=done.pk).status == OrderStatus.REVIEWED


def test_unrelated_accession_correction_page_stays_usable(
    client, cs, reviewer, order, complete_order_of
):
    done = complete_order_of(order)
    review(reviewer, done)
    client.force_login(cs)
    before = judged_values(done)
    response = accession_post(client, done.accession, client_reference="EXAMPLE-41")
    assert response.status_code == 302
    assert Accession.objects.get(pk=done.accession_id).client_reference == "EXAMPLE-41"
    assert judged_values(done) == before
    assert AuditEvent.objects.filter(reason=REASON).exists()


def test_review_page_help_identifies_the_comment_and_completion_exceptions(
    client, reviewer, order, complete_order_of
):
    done = complete_order_of(order)
    client.force_login(reviewer)
    response = client.get(reverse("results:review", args=[done.pk]))
    assert response.status_code == 200
    tips = " ".join(response.context["page_documentation"]["good_to_know"]).lower()
    assert "entered or changed any of its values" in tips
    assert "writing its comment or marking it complete does not count" in tips


def test_received_ancestor_correction_post_keeps_the_reviewed_aliquots_effective_date(
    client, cs, reviewer, specimen, serum, panel, complete_order_of
):
    from accessions.days import laboratory_today
    from accessions.derived import add_derived_specimen
    from accessions.specimen_models import DerivedKind

    aliquot = add_derived_specimen(
        actor=cs,
        parent_id=specimen.pk,
        expected_revision=specimen.revision,
        kind=DerivedKind.ALIQUOT,
        made_on=laboratory_today(),
        specimen_type=serum,
        type_shown=serum.name,
    )
    done = complete_order_of(place(cs, aliquot, panel)[0])
    review(reviewer, done)
    before = judged_values(done)
    original_day = aliquot.collection_date
    client.force_login(cs)
    wanted = (original_day - timedelta(days=1)).isoformat()
    response = specimen_post(client, specimen, collected_on=wanted)
    assert response.status_code == 200
    form = response.context["form"]
    assert_amendment(form.non_field_errors())
    assert form["collected_on"].value() == wanted
    assert Specimen.objects.get(pk=aliquot.pk).collection_date == original_day
    assert judged_values(done) == before
    assert not AuditEvent.objects.filter(reason=REASON).exists()
