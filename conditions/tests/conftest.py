"""Use the existing independent-review fixtures and the same public services as the forms."""

import pytest

from conditions.services import catalog_line, publish
from results.tests.conftest import *  # noqa: F403
from results.tests.conftest import review


@pytest.fixture
def policy(sup, panel):  # noqa: F811
    def make(component="GLU", values=("5.2",), **changes):
        actor = changes.pop("actor", sup)
        line = catalog_line(sup, panel.components.get(code=component).pk)
        fields = {
            "actor": actor,
            "component_id": line.component.pk,
            "shown": line.claim,
            "code": "LOCAL",
            "name": "Example record",
            "authority": "Example office",
            "category": "Example category",
            "list_version": "Edition A",
            "source": "Local register",
            "expected_revision": 0,
            "target_minutes": 15,
            "values": values,
        }
        return publish(**{**fields, **changes})

    return make


@pytest.fixture
def match(policy, order, complete_order_of, reviewer):  # noqa: F811
    from conditions.models import Match

    policy()
    accepted = review(reviewer, complete_order_of(order))
    return Match.objects.get(review=accepted.review)


@pytest.fixture
def details():
    from django.utils import timezone

    return {
        "notified_at": timezone.now(),
        "notified_by": "Example sender",
        "authority": "Example desk",
        "person": "Example recipient",
        "channel": "Desk phone",
        "case_class": "Example case",
        "follow_up": "No further correspondence recorded.",
    }
