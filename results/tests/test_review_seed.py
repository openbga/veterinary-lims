"""The demonstration seed's reviews (results.review_seed): the chemistry profile accepted by the
pathologist, the heartworm antigen waiting for review, the STAT blood count completed and returned
to the technologist by the supervisor; the supervisor and the pathologist hold the capability and
nobody else does; nothing added again by a second run; the figures each demonstration account
sees; and an example the laboratory's configuration refuses left out whole and counted."""

import io

import pytest
from django.core.management import call_command

from accessions.order_models import OrderedTest, OrderStatus
from accessions.tests.conftest import PASSWORD
from accounts.models import User
from core.models import AuditEvent
from results.models import Decision, OrderCompletion, Result, Review
from results.permissions import can_review
from results.review_seed import RETURNED
from results.review_selectors import returned_figures, review_figures
from results.selectors import value_authors

pytestmark = pytest.mark.django_db


def run_seed(monkeypatch):
    monkeypatch.setenv("DEMO_PASSWORD", PASSWORD)
    monkeypatch.delenv("DEMO_ADMIN_PASSWORD", raising=False)
    out = io.StringIO()
    call_command("seed_demo", verbosity=1, stdout=out)
    return out.getvalue()


@pytest.fixture
def seeded(db, monkeypatch):
    return run_seed(monkeypatch)


def account(name):
    return User.objects.get(username=f"demo_{name}")


def test_the_seed_reviews_its_examples(seeded):
    assert "example review" not in seeded, seeded
    chem = OrderedTest.objects.get(test__code="CHEM")
    assert chem.status == OrderStatus.REVIEWED
    (accepted,) = Review.objects.filter(order=chem)
    assert accepted.decision == Decision.ACCEPTED
    assert accepted.reviewed_by == account("pathologist")
    assert account("supervisor").pk in value_authors(chem)  # changed a value: not its reviewer
    assert OrderedTest.objects.get(test__code="HW-AG").status == OrderStatus.COMPLETE
    cbc = OrderedTest.objects.get(test__code="CBC")
    assert cbc.status == OrderStatus.IN_PROGRESS
    (returned,) = Review.objects.filter(order=cbc)
    assert (returned.decision, returned.reason) == (Decision.RETURNED, RETURNED)
    assert returned.reviewed_by == account("supervisor")
    assert OrderCompletion.objects.filter(order=cbc).count() == 1
    assert not Result.objects.filter(order=cbc, is_demo=False).exists()
    assert Result.objects.filter(order=cbc).count() == 7  # every line of its revision
    assert AuditEvent.objects.filter(action="orderedtest.returned", reason=RETURNED).count() == 1


def test_the_figures_each_account_sees(seeded):
    for name in ("supervisor", "pathologist"):
        figure = review_figures(account(name))
        assert (figure.count, figure.part) == (1, 0), name  # the heartworm antigen
    assert returned_figures(account("technologist")).count == 1  # the blood count
    assert returned_figures(account("pathologist")).count == 0


def test_only_the_supervisor_and_the_pathologist_review(seeded):
    holders = {user.username for user in User.objects.all() if can_review(user)}
    assert holders == {"demo_supervisor", "demo_pathologist"}
    grant = AuditEvent.objects.get(
        action="account.created", object_id=str(account("pathologist").pk)
    )
    assert grant.after["permissions"] == ["accounts.review_results"]


def test_a_second_run_adds_nothing(seeded, monkeypatch):
    before = (Review.objects.count(), OrderCompletion.objects.count(), AuditEvent.objects.count())
    run_seed(monkeypatch)
    assert (
        Review.objects.count(),
        OrderCompletion.objects.count(),
        AuditEvent.objects.count(),
    ) == before


def test_an_example_the_configuration_refuses_is_left_out_whole(db, monkeypatch):
    from results import reviews

    real = reviews.review_order

    def refuse_returns(**kwargs):
        if kwargs["decision"] == "returned":
            raise reviews.ValidationError("Synthetic refusal.")
        return real(**kwargs)

    monkeypatch.setattr("results.review_seed.review_order", refuse_returns)
    output = run_seed(monkeypatch)
    assert "Left out 1 example review" in output
    cbc = OrderedTest.objects.get(test__code="CBC")
    assert cbc.status == OrderStatus.IN_PROGRESS
    assert Result.objects.filter(order=cbc).count() == 2  # as the results seed left it
    assert not OrderCompletion.objects.filter(order=cbc).exists()
    assert OrderedTest.objects.get(test__code="CHEM").status == OrderStatus.REVIEWED
