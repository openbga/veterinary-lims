import pytest

from accessions.days import laboratory_today
from accessions.tests.test_order_panels import make_panel, screen  # noqa: F401
from billing.charges import charge_form_state
from billing.pricing import publication, publish
from referrals.tests.conftest import *  # noqa: F403
from reports.tests.test_add_ons import extra  # noqa: F401


@pytest.fixture
def clerk(make_user):  # noqa: F811
    return make_user("clerk", "billing")


def price(actor, **fields):
    options = {
        "effective_on": laboratory_today(),
        "currency": "USD",
        "tests": {},
        "panels": {},
        "fees": {},
        "shown": publication(actor)[2],
        "reason": "Revised costs",
    }
    return publish(actor=actor, **(options | fields))


def claim(actor, accession, charge_id=None):
    accession.refresh_from_db()
    return charge_form_state(actor, accession, charge_id=charge_id)[2]
