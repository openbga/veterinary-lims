"""Independent checks across entry, completion, specimen collection, and retained history."""

from datetime import timedelta
from decimal import Decimal

import pytest
from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils.html import strip_tags

from accessions.models import Status
from accessions.order_models import OrderStatus
from accessions.services import cancel_accession
from accessions.specimens import correct_specimen
from accessions.tests.order_fixtures import cancel, place
from core.models import AuditEvent
from results import services
from results.models import OrderComment, Result, ResultRevision
from results.tests.conftest import complete, enter

pytestmark = pytest.mark.django_db


@pytest.mark.parametrize("view", ["results:enter", "results:order"])
def test_age_shown_agrees_with_age_used_for_the_specimen(client, tech, panel, add, subject, view):
    collected = subject.birth_date + timedelta(days=10)
    specimen = add(decision="accepted", collected_on=collected)
    order = place(tech, specimen, panel)[0]
    enter(tech, order, {"ALB": "11.0"})
    result = Result.objects.get(order=order)
    assert result.collected_on == collected and result.age_days == Decimal("10")
    assert subject.age_text != "10 days"
    client.force_login(tech)
    response = client.get(reverse(view, args=[order.pk]))
    assert response.status_code == 200
    assert response.context["age_days"] == 10
    rendered = " ".join(strip_tags(response.content.decode()).split())
    assert "10 days" in rendered, f"The date is {collected}, but the page shows {subject.age_text}"


def test_completion_and_post_completion_corrections_are_atomic(tech, sup, order, value):
    baseline = order.revision
    enter(
        tech,
        order,
        {"NOTE": ("not done", "Insufficient synthetic material.")},
        comment="First comment.",
    )
    with pytest.raises(ValidationError, match="ALB, GLU, RATIO, HW"):
        complete(tech, order)
    order.refresh_from_db()
    order.accession.refresh_from_db()
    assert (order.status, order.revision, order.accession.status) == (
        OrderStatus.IN_PROGRESS,
        baseline + 1,
        Status.IN_PROGRESS,
    )
    enter(tech, order, {"ALB": "1.0", "GLU": "> 5.01", "RATIO": "-0", "HW": value("NEG")})
    complete(sup, order)
    order.refresh_from_db()
    before = (order.revision, ResultRevision.objects.count(), AuditEvent.objects.count())
    for changes in (
        {"values": {"ALB": "2.0"}, "comment": "Modified comment."},
        {"values": {"ALB": "", "GLU": "6.00"}, "reason": "Rechecked."},
        {"values": {"ALB": "1"}, "reason": "No different reading."},
    ):
        with pytest.raises(ValidationError):
            enter(sup, order, **changes)
    order.refresh_from_db()
    assert (order.revision, ResultRevision.objects.count(), AuditEvent.objects.count()) == before
    assert OrderComment.objects.get(order=order).text == "First comment."
    enter(
        sup,
        order,
        {"ALB": "2.0", "NOTE": "Material checked."},
        reason="A second synthetic aliquot was available.",
        comment="Second comment.",
    )
    order.refresh_from_db()
    assert (order.status, order.revision) == (OrderStatus.COMPLETE, before[0] + 1)
    assert OrderComment.objects.get(order=order).revision == 2
    assert list(
        ResultRevision.objects.filter(result__component__code="NOTE")
        .order_by("number")
        .values_list("value_text", "not_done_reason")
    ) == [("", "Insufficient synthetic material."), ("Material checked.", "")]


@pytest.mark.parametrize(
    "blocked", ["cancelled_order", "cancelled_accession", "rejected", "reviewed"]
)
def test_closed_workflows_refuse_entry_and_completion_and_keep_history(
    tech, cs, order, specimen, leaked, blocked
):
    if blocked in ("cancelled_order", "rejected"):
        cancel(cs, order)
        if blocked == "rejected":
            specimen.refresh_from_db()
            correct_specimen(
                actor=cs,
                specimen_id=specimen.pk,
                expected_revision=specimen.revision,
                reason="Receipt correction.",
                decision="rejected",
                rejection_reason=leaked.pk,
                reason_shown=leaked.label,
                rejection_note="Synthetic specimen was lost.",
            )
            specimen.refresh_from_db()
            assert specimen.decision == "rejected"
        error = services.CANCELLED_ORDER
    elif blocked == "cancelled_accession":
        acc = order.accession
        acc.refresh_from_db()
        cancel_accession(
            actor=cs,
            accession_id=acc.pk,
            expected_revision=acc.revision,
            reason="Duplicate submission.",
        )
        error = services.CANCELLED_ACCESSION
    else:
        enter(tech, order, {"ALB": "1.0"})
        type(order).objects.filter(pk=order.pk).update(status=OrderStatus.REVIEWED)
        error = services.REVIEWED
    order.refresh_from_db()
    before = (order.revision, ResultRevision.objects.count(), AuditEvent.objects.count())
    for operation in (
        lambda: enter(tech, order, {"NOTE": "New material."}),
        lambda: complete(tech, order),
    ):
        with pytest.raises(ValidationError) as refusal:
            operation()
        assert error in refusal.value.messages
    order.refresh_from_db()
    assert (order.revision, ResultRevision.objects.count(), AuditEvent.objects.count()) == before


def test_failed_status_audit_rolls_back_entire_first_entry(tech, order, monkeypatch):
    record = services.record_event

    def record_or_fail(**event):
        if event["action"] == "orderedtest.results_started":
            raise RuntimeError("Synthetic audit writer unavailable.")
        return record(**event)

    before = AuditEvent.objects.count()
    monkeypatch.setattr(services, "record_event", record_or_fail)
    with pytest.raises(RuntimeError, match="Synthetic audit"):
        enter(tech, order, {"GLU": "5.01", "NOTE": "Preliminary reading."}, comment="New tube.")
    order.refresh_from_db()
    order.accession.refresh_from_db()
    assert (order.status, order.accession.status) == (OrderStatus.ORDERED, Status.RECEIVED)
    assert not Result.objects.filter(order=order).exists()
    assert not OrderComment.objects.filter(order=order).exists()
    assert not ResultRevision.objects.filter(result__order=order).exists()
    assert AuditEvent.objects.count() == before


@pytest.mark.parametrize("action", ["search", "sort"])
def test_worklist_uses_the_test_names_displayed_to_the_entrant(
    client, tech, sup, order, specimen, panel, chem, clinpath, action
):
    from catalog.lab_tests import update_test

    second = place(tech, specimen, chem)[0]
    # A new catalog name moves BIOPANEL from before CHEM to after it alphabetically.
    update_test(
        actor=sup,
        test_id=panel.pk,
        expected_revision=panel.revision,
        reason="Changed the name for future orders.",
        name="Zinc panel",
    )
    client.force_login(tech)
    url = reverse("results:worklist", args=[clinpath.pk])
    initial = client.get(url)
    assert order.test_name in initial.content.decode()
    params = {"q": order.test_name} if action == "search" else {"sort": "test"}
    page = client.get(url, params)
    assert page.status_code == 200
    drawn_ids = [row.pk for row in page.context["page_obj"]]
    expected = [order.pk] if action == "search" else [order.pk, second.pk]
    assert drawn_ids == expected


@pytest.mark.parametrize(
    "separator", ["\t", "\r\n", "\u2028"], ids=["tab", "newline", "line-separator"]
)
def test_qualifier_allows_a_space_but_refuses_an_embedded_control_character(tech, order, separator):
    with pytest.raises(ValidationError):
        enter(tech, order, {"GLU": "<" + separator + "5.00"})
    assert not Result.objects.filter(order=order).exists()


def test_database_rejects_whitespace_only_text_and_not_done_reasons(tech, order):
    from django.db import IntegrityError, connection, transaction

    enter(tech, order, {"NOTE": "Cloudy"})
    result = Result.objects.get(order=order)
    # Rule 28 includes no-break spaces and record separators irrespective of server locale.
    for whitespace in ("\u00a0", "\u202f", "\u2007", "\x1c", "\u3000", " \t\n"):
        for text, reason in [(whitespace, ""), ("", whitespace)]:
            with (
                pytest.raises(IntegrityError, match="result_value_or_not_done"),
                transaction.atomic(),
            ):
                Result.objects.filter(pk=result.pk).update(
                    revision=2, value_text=text, not_done_reason=reason
                )
                with connection.cursor() as cursor:
                    cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
    result.refresh_from_db()
    assert result.value_text == "Cloudy" and result.revision == 1


def test_stale_entry_redraw_shows_the_current_comment_before_inviting_a_retry(
    client, tech, sup, order
):
    from results.tests.test_review_forms import Controls
    from results.tests.test_views import lines_of

    enter(tech, order, {"ALB": "4.0"}, comment="First tube.")
    client.force_login(tech)
    url = reverse("results:enter", args=[order.pk])
    claim = Controls(client.get(url)).claim()
    posted = {
        **claim,
        f"line-{lines_of(order)['ALB']}": "4.5",
        "reason": "Rechecked numeric transcription.",
        "comment": "First tube.",
    }
    current_comment = "Repeat on the second tube."
    enter(sup, order, {}, comment=current_comment, reason="Correct the tube identification.")
    refused = client.post(url, posted)
    assert refused.status_code == 200
    assert services.ORDER_CHANGED in refused.context["form"].non_field_errors()
    # Ruled (ER-05): after a colleague changed the comment, the box holds the comment as it reads
    # now (the text posted was the one shown, so nothing typed is given beside it).
    assert refused.context["form"]["comment"].value() == current_comment
    assert OrderComment.objects.get(order=order).text == current_comment
    # The redraw advances the revision. Show the competing text alongside the retained
    # draft, just as the form shows the current saved value beside each result field.
    refreshed = Controls(refused).claim()
    assert refreshed["expected_revision"] != claim["expected_revision"]
    if current_comment not in strip_tags(refused.content.decode()):
        retried = client.post(url, {**posted, **refreshed})
        assert (
            retried.status_code != 302
            or OrderComment.objects.get(order=order).text == current_comment
        ), "The redraw hid the newer comment and its retry restored the earlier text."


@pytest.mark.parametrize("action", ["save", "complete"])
def test_non_account_actor_is_an_ordinary_service_refusal(order, action):
    from django.core.exceptions import PermissionDenied

    from results.services import ShownClaim

    # A caller supplied a specimen where the API expects the acting account.
    args = {"actor": order.specimen, "order_id": order.pk, "expected_revision": order.revision}
    with pytest.raises((PermissionDenied, ValidationError, TypeError)):
        if action == "save":
            services.save_results(**args, lines={}, shown=ShownClaim({}, {}))
        else:
            services.complete_order(**args)
