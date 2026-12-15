"""Reviewed, not yet released: the selector, its one aggregate query, and the Accessions list
filtered for it, which shows the same accessions."""

import pytest
from django.urls import reverse

from accessions.models import Accession
from accessions.services import cancel_accession
from reports.selectors import (
    accession_versions,
    unreleased_accessions,
    unreleased_figures,
    unreleased_url,
    with_final,
    without_final,
)
from reports.tests.conftest import finish, release
from results.review_models import Review


def listed(client, user):
    client.force_login(user)
    response = client.get(unreleased_url())
    assert response.status_code == 200
    return response.context["page_obj"].paginator.count, [
        row.pk for row in response.context["page_obj"].object_list
    ]


def test_a_reviewed_test_no_version_reports_is_counted_until_it_is_released(
    accession, reviewed_order, second, releaser, tech, client, django_assert_num_queries
):
    review = Review.objects.get(order=reviewed_order)
    with django_assert_num_queries(1):
        figure = unreleased_figures()
    assert (figure.count, figure.oldest) == (1, review.reviewed_at)
    assert listed(client, tech) == (1, [accession.pk])

    release(releaser, accession)
    assert unreleased_figures() == (0, None)
    assert listed(client, tech) == (0, [])

    finish(second, tech, releaser)  # reviewed since the preliminary version
    later = Review.objects.get(order=second)
    assert unreleased_figures() == (1, later.reviewed_at)
    assert listed(client, tech) == (1, [accession.pk])
    assert unreleased_accessions().get().oldest_unreleased_review == later.reviewed_at

    release(releaser, accession)
    assert unreleased_figures() == (0, None)


def test_a_cancelled_accession_is_not_counted(accession, reviewed_order, cs, tech, client):
    accession.refresh_from_db()
    cancel_accession(
        actor=cs, accession_id=accession.pk, expected_revision=accession.revision, reason="Test"
    )
    assert unreleased_figures() == (0, None)
    assert listed(client, tech) == (0, [])


def test_versions_say_which_is_current_and_what_replaced_them(
    accession, reviewed_order, second, releaser, tech
):
    first = release(releaser, accession).version
    finish(second, tech, releaser)
    final = release(releaser, accession).version
    versions = accession_versions(accession)
    assert [(v.code, v.is_current, v.replaced_by) for v in versions] == [
        (first.code, False, final.code),
        (final.code, True, ""),
    ]
    assert list(with_final(Accession.objects.all())) == [accession]
    assert not without_final(Accession.objects.all()).exists()


@pytest.mark.parametrize("chosen", ["", "something-else"])
def test_the_list_filter_offers_one_value(accession, reviewed_order, tech, client, chosen):
    client.force_login(tech)
    response = client.get(reverse("accessions:list"), {"report": chosen})
    assert response.status_code == 200
    if chosen:
        assert response.context["filter_form"].errors
    else:
        assert response.context["page_obj"].paginator.count == 1
