"""Only a sealed demonstration can create matches for its synthetic specimens."""

import pytest

from accessions.order_models import OrderedTest
from accessions.tests.conftest import PASSWORD
from animals import seed as animal_seed
from authorizations.tests.helpers import authorize
from catalog import seed as catalog_seed
from catalog.models import Section
from conditions.models import Condition, Match, Notification
from conditions.selectors import MATCHES
from conditions.services import catalog_line, publish
from core import demo
from core.models import AuditEvent, Lab
from core.seeding import SeedContext
from results.models import Review
from results.seed import EXAMPLES
from results.tests.conftest import grant_review, review
from results.tests.test_review_seed import account, run_seed

pytestmark = pytest.mark.django_db


def _publish(actor, component, code, value):
    return publish(
        actor=actor,
        code=code,
        component_id=component.pk,
        shown=catalog_line(actor, component.pk).claim,
        expected_revision=0,
        name="Existing local item",
        authority="Example office",
        category="Example",
        source="Existing register",
        list_version="A",
        target_minutes=15,
        values=[value],
    )


@pytest.mark.parametrize("sealed", [False, True])
def test_example_reviews_and_later_manual_acceptance_do_not_pollute_an_existing_list(
    monkeypatch, make_user, sealed
):
    if not sealed:
        manager = grant_review(make_user("demo_supervisor", "supervisor"))
        pathologist = grant_review(make_user("demo_pathologist", "pathologist"))
        entrant = make_user("demo_technologist", "technologist")
        ctx = SeedContext(password=PASSWORD)
        animal_seed.seed_setup(ctx)
        catalog_seed.seed_setup(ctx)
        catalog_seed.seed_records(ctx)
        # The seed grants nothing to accounts or sections that existed before it ran. This
        # laboratory has recorded its own grants for the sections of the examples below.
        for section in Section.objects.filter(code__in=("CLINPATH", "SEROLOGY")):
            authorize(manager, entrant, section)
            authorize(manager, manager, section, action="both")
            authorize(manager, pathologist, section, action="review")
        code, _, entries, *_ = EXAMPLES[0]
        name, (value, _) = next(iter(entries.items()))
        line = ctx.created["catalog_tests"][code].components.get(code=name)
        policy = _publish(manager, line, "EXISTING", value)

    run_seed(monkeypatch)
    assert demo.is_sealed(Lab.objects.get()) is sealed
    manager = account("supervisor")
    if sealed:
        assert set(Condition.objects.values_list("code", flat=True)) == {"DEMO-A", "DEMO-B"}
        assert MATCHES.filtered(manager, {"status": "pending"}).get().code == "DEMO-A"
        assert Notification.objects.get().match.code == "DEMO-B"
    else:
        assert Condition.objects.get() == policy
        assert Review.objects.filter(order__test_id=line.test_id, decision="accepted").exists()
        assert not Match.objects.exists() and not Notification.objects.exists()
        assert not AuditEvent.objects.filter(action="condition.matched").exists()

    pending = OrderedTest.objects.get(test__code=EXAMPLES[1][0], status="complete")
    assert pending.specimen.is_demonstration
    saved = pending.results.get()
    _publish(manager, saved.component, "MANUAL", saved.choice_id)
    accepted = review(account("pathologist"), pending).review
    assert accepted.is_accepted
    assert Match.objects.filter(review=accepted, code="MANUAL").exists() is sealed
    assert Match.objects.count() == (3 if sealed else 0)


def test_an_ordinary_specimen_keeps_matching_without_a_demo_seal(
    order, policy, complete_order_of, reviewer
):
    assert not order.specimen.is_demonstration
    condition = policy()
    accepted = review(reviewer, complete_order_of(order)).review
    assert Match.objects.get(review=accepted).condition == condition
