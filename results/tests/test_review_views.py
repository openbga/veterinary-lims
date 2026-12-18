"""The review pages: who reaches the queue, the review page and the returned list; accepting and
returning through the form; what a refused review keeps and says, from the page's own reading;
the order page's review facts; and each list showing exactly what its dashboard figure counts."""

import pytest
from django.core.exceptions import ValidationError
from django.urls import reverse

from accessions.order_models import OrderedTest, OrderStatus
from accessions.tests.conftest import READERS
from results import reviews
from results.forms import review_claim_text
from results.models import OrderComment, Review
from results.review_selectors import (
    returned_figures,
    returned_url,
    review_figures,
    review_queue_url,
)
from results.services import REVIEWED
from results.tests.conftest import enter, review, write_comment

pytestmark = pytest.mark.django_db

RETURN_WHY = "Synthetic reason: the albumin reads high against the total protein."


def drawn(order):
    """What the review page posts, drawn now."""
    found = OrderedTest.objects.select_related("accession", "specimen").get(pk=order.pk)
    return {
        "expected_revision": found.revision,
        "shown": review_claim_text(found, OrderComment.objects.filter(order=found).first()),
    }


@pytest.fixture
def done(order, complete_order_of):
    return complete_order_of(order)


def test_the_queue_and_review_page_need_the_capability(client, make_user, done, reviewer):
    queue = reverse("results:review-queue")
    page = reverse("results:review", args=[done.pk])
    for role in READERS:
        client.force_login(make_user(f"reader-{role}", role))
        assert client.get(queue).status_code == 403, role
        assert client.get(page).status_code == 403, role
        assert client.post(page, {**drawn(done), "decision": "accepted"}).status_code == 403
    assert not Review.objects.exists()
    client.force_login(reviewer)
    assert client.get(queue).status_code == 200
    assert client.get(page).status_code == 200


def test_every_staff_role_reads_the_returned_list(client, make_user):
    for role in READERS:
        client.force_login(make_user(f"reader-{role}", role))
        assert client.get(reverse("results:returned")).status_code == 200, role


def test_accepting_through_the_page(client, done, reviewer):
    client.force_login(reviewer)
    response = client.post(
        reverse("results:review", args=[done.pk]), {**drawn(done), "decision": "accepted"}
    )
    assert response.status_code == 302
    assert response["Location"] == reverse("results:review-queue")
    assert OrderedTest.objects.get(pk=done.pk).status == OrderStatus.REVIEWED
    page = client.get(reverse("results:order", args=[done.pk])).content.decode()
    assert "Reviewed by" in page and "Reviewed: results accepted" in page


def test_a_return_without_a_reason_keeps_the_choice(client, done, reviewer):
    client.force_login(reviewer)
    response = client.post(
        reverse("results:review", args=[done.pk]), {**drawn(done), "decision": "returned"}
    )
    assert response.status_code == 200
    form = response.context["form"]
    assert form.errors["reason"] == [reviews.RETURN_REASON_NEEDED]
    assert form["decision"].value() == "returned"
    response = client.post(
        reverse("results:review", args=[done.pk]),
        {**drawn(done), "decision": "returned", "reason": RETURN_WHY},
    )
    assert response.status_code == 302
    page = client.get(reverse("results:order", args=[done.pk])).content.decode()
    assert RETURN_WHY in page and "Returned to the entrant" in page


def test_a_page_drawn_before_a_change_says_so_from_its_own_reading(client, done, reviewer, tech):
    client.force_login(reviewer)
    before = drawn(done)
    enter(tech, done, {"ALB": "29.0"}, reason="Synthetic reason: read again.")
    response = client.post(
        reverse("results:review", args=[done.pk]),
        {**before, "decision": "returned", "reason": RETURN_WHY},
    )
    assert response.status_code == 200
    form = response.context["form"]
    assert form.non_field_errors() == [reviews.ORDER_CHANGED]
    assert form["reason"].value() == RETURN_WHY
    now = OrderedTest.objects.get(pk=done.pk).revision
    assert f'name="expected_revision" value="{now}"' in response.content.decode()
    assert not Review.objects.exists()


def test_a_comment_written_while_the_page_was_open_refuses_the_review(client, done, reviewer, tech):
    client.force_login(reviewer)
    before = drawn(done)
    write_comment(tech, done, "Synthetic comment written meanwhile.")
    response = client.post(
        reverse("results:review", args=[done.pk]), {**before, "decision": "accepted"}
    )
    assert response.context["form"].non_field_errors() == [reviews.COMMENT_CHANGED]
    assert "Synthetic comment written meanwhile." in response.content.decode()
    assert not Review.objects.exists()


def test_a_reviewer_who_changed_a_value_after_opening_the_page_is_refused(
    authorize_review, client, done, sup
):
    changer = authorize_review(sup)
    client.force_login(changer)
    assert client.get(reverse("results:review", args=[done.pk])).status_code == 200
    before = drawn(done)
    enter(changer, done, {"ALB": "29.0"}, reason="Synthetic reason: read again.")
    response = client.post(
        reverse("results:review", args=[done.pk]), {**before, "decision": "accepted"}
    )
    errors = response.context["form"].non_field_errors()
    assert reviews.AUTHOR in errors and reviews.ORDER_CHANGED in errors
    response = client.post(
        reverse("results:review", args=[done.pk]), {**drawn(done), "decision": "accepted"}
    )
    assert response.context["form"].non_field_errors() == [reviews.AUTHOR]
    assert not Review.objects.exists()


def test_an_author_is_sent_to_the_results_page(authorize_review, client, done, tech):
    author = authorize_review(tech)
    client.force_login(author)
    response = client.get(reverse("results:review", args=[done.pk]), follow=True)
    assert response.redirect_chain[-1][0] == reverse("results:order", args=[done.pk])
    assert reviews.AUTHOR in response.content.decode()
    assert "Review results</a>" not in response.content.decode()


def test_the_order_page_offers_review_to_an_eligible_reviewer_only(client, done, reviewer, tech):
    client.force_login(reviewer)
    page = client.get(reverse("results:order", args=[done.pk])).content.decode()
    assert reverse("results:review", args=[done.pk]) in page
    client.force_login(tech)
    page = client.get(reverse("results:order", args=[done.pk])).content.decode()
    assert reverse("results:review", args=[done.pk]) not in page


def test_the_queue_shows_what_waiting_for_your_review_counts(
    authorize_review, client, done, reviewer, tech
):
    client.force_login(reviewer)
    response = client.get(review_queue_url(mine=True))
    rows = list(response.context["page_obj"])
    assert [row.pk for row in rows] == [done.pk]
    assert review_figures(reviewer).count == response.context["page_obj"].paginator.count
    response = client.get(review_queue_url(mine=True, stat=True))
    assert response.context["page_obj"].paginator.count == review_figures(reviewer).part == 0
    author = authorize_review(tech)
    client.force_login(author)
    response = client.get(review_queue_url(mine=True))
    assert response.context["page_obj"].paginator.count == review_figures(author).count == 0
    response = client.get(review_queue_url())
    assert response.context["page_obj"].paginator.count == 1  # every complete order


def test_the_returned_list_shows_what_returned_to_you_counts(client, done, reviewer, tech):
    review(reviewer, done, "returned", RETURN_WHY)
    client.force_login(tech)
    response = client.get(returned_url(mine=True))
    assert [row.pk for row in response.context["page_obj"]] == [done.pk]
    assert returned_figures(tech).count == response.context["page_obj"].paginator.count == 1
    client.force_login(reviewer)
    response = client.get(returned_url(mine=True))
    assert response.context["page_obj"].paginator.count == returned_figures(reviewer).count == 0
    assert client.get(returned_url()).context["page_obj"].paginator.count == 1


@pytest.mark.parametrize(
    "garbage",
    [
        {"expected_revision": "x"},
        {"expected_revision": "99999999999999999999"},
        {"shown": "a1 s1"},
        {"shown": "a1 s1 c1 c2"},
        {"shown": "zz"},
        {"decision": "maybe"},
        {"decision": ""},
        {"reason": "\x00"},
    ],
)
def test_a_malformed_review_post_is_refused_on_the_page(client, done, reviewer, garbage):
    """Rule 9: no malformed input is a server error; nothing is saved."""
    client.force_login(reviewer)
    data = {**drawn(done), "decision": "accepted", **garbage}
    response = client.post(reverse("results:review", args=[done.pk]), data)
    assert response.status_code == 200
    assert response.context["form"].errors
    assert not Review.objects.exists()


def test_a_malformed_queue_filter_shows_no_rows(client, done, reviewer):
    client.force_login(reviewer)
    for query in ("?reviewer=someone", "?priority=urgent"):
        response = client.get(reverse("results:review-queue") + query)
        assert response.status_code in (200, 400), query
        if response.status_code == 200:
            assert response.context["page_obj"].paginator.count == 0, query


def test_an_order_on_a_derived_specimen_is_reviewed(
    client, cs, tech, serum, specimen, panel, reviewer, complete_order_of
):
    """An order placed on an aliquot (a derived specimen, accessions.derived) is reviewed like any
    other: it waits in the queue, its review page names the aliquot, the review's claim holds the
    aliquot's revision and its received specimen's (whose collection day the page shows), and
    accepting locks it."""
    from datetime import timedelta

    from accessions.days import laboratory_today
    from accessions.derived import add_derived_specimen
    from accessions.specimen_models import DerivedKind, Specimen
    from accessions.specimens import correct_specimen
    from accessions.tests.order_fixtures import place

    aliquot = add_derived_specimen(
        actor=cs,
        parent_id=specimen.pk,
        expected_revision=Specimen.objects.get(pk=specimen.pk).revision,
        kind=DerivedKind.ALIQUOT,
        made_on=laboratory_today(),
        specimen_type=serum,
        type_shown=serum.name,
    )
    (order,) = place(cs, aliquot, panel)
    done = complete_order_of(order)
    client.force_login(reviewer)
    queue = client.get(review_queue_url(mine=True))
    assert [row.pk for row in queue.context["page_obj"]] == [done.pk]
    page = client.get(reverse("results:review", args=[done.pk]))
    assert page.status_code == 200
    assert aliquot.code in page.content.decode()
    assert f" s{Specimen.objects.get(pk=aliquot.pk).revision} " in drawn(done)["shown"]
    # The collection day the page shows is the received specimen's: correcting it while the page
    # is open refuses the review.
    before = drawn(done)
    received = Specimen.objects.select_related("accession").get(pk=specimen.pk)
    correct_specimen(
        actor=cs,
        specimen_id=received.pk,
        expected_revision=received.revision,
        collected_on=received.accession.collected_on - timedelta(days=1),
        collected_shown=received.accession.collected_on,
        reason="Synthetic reason: the requisition gives the day before.",
    )
    refused = client.post(
        reverse("results:review", args=[done.pk]), {**before, "decision": "accepted"}
    )
    assert refused.context["form"].non_field_errors() == [reviews.SPECIMEN_CHANGED]
    response = client.post(
        reverse("results:review", args=[done.pk]), {**drawn(done), "decision": "accepted"}
    )
    assert response.status_code == 302
    assert OrderedTest.objects.get(pk=done.pk).status == OrderStatus.REVIEWED
    with pytest.raises(ValidationError) as refused:
        enter(tech, done, {"ALB": "29.0"}, reason="Synthetic reason: read again.")
    assert REVIEWED in refused.value.messages


def test_an_order_that_came_from_a_panel_is_reviewed(
    client, cs, sup, specimen, panel, reviewer, complete_order_of
):
    """Panels: an order placed through a panel keeps the panel's revision and is reviewed like
    any other: it waits in the queue, its review page opens, and accepting locks it."""
    from accessions.orders import order_panel
    from accessions.specimen_models import Specimen
    from accessions.tests.order_fixtures import shown
    from catalog.models import Panel, Test
    from catalog.panels import create_panel

    made = create_panel(actor=sup, code="SYN-PANEL", name="Synthetic panel", tests=[panel.pk])
    revision = Panel.objects.select_related("current_revision").get(pk=made.pk).current_revision
    (order,) = order_panel(
        actor=cs,
        specimen_id=specimen.pk,
        expected_revision=Specimen.objects.get(pk=specimen.pk).revision,
        panel=made.pk,
        panel_revision_shown=revision.number,
        revisions_shown=shown(*Test.objects.filter(pk__in=revision.test_ids)),
    )
    assert order.panel_revision_id == revision.pk
    done = complete_order_of(order)
    client.force_login(reviewer)
    queue = client.get(review_queue_url(mine=True))
    assert [row.pk for row in queue.context["page_obj"]] == [done.pk]
    assert client.get(reverse("results:review", args=[done.pk])).status_code == 200
    response = client.post(
        reverse("results:review", args=[done.pk]), {**drawn(done), "decision": "accepted"}
    )
    assert response.status_code == 302
    stored = OrderedTest.objects.get(pk=done.pk)
    assert stored.status == OrderStatus.REVIEWED and stored.panel_revision_id == revision.pk
