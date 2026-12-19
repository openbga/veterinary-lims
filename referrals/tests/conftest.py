"""Synthetic orders and a staff-only outside report."""

import pytest

from accessions.days import laboratory_today
from accessions.order_models import OrderedTest
from attachments.inspection import inspect_bytes
from authorizations.tests.helpers import authorize
from referrals.services import (
    order_state,
    receive_report,
    record_shipment,
    refer_order,
    save_laboratory,
)
from reports.tests.conftest import *  # noqa: F403

NAME = "Example Harbor Reference Laboratory"
NUMBER = "DEMO-OUTSIDE-853"
TRACKING = "DEMO-TRACKING-742"
DATA = b"Synthetic outside report, version one."


def shown_now(order):
    return order_state(OrderedTest.objects.select_related("accession", "specimen").get(pk=order.pk))


def assign(actor, order, lab, **kwargs):
    return refer_order(
        actor=actor,
        order_id=order.pk,
        shown=kwargs.pop("shown", shown_now(order)),
        laboratory_id=lab.pk,
        laboratory_revision=lab.revision,
        **kwargs,
    )


def ship(actor, order, **kwargs):
    return record_shipment(
        actor=actor,
        order_id=order.pk,
        shown=kwargs.pop("shown", shown_now(order)),
        shipped_on=kwargs.pop("shipped_on", laboratory_today()),
        tracking_number=kwargs.pop("tracking_number", TRACKING),
        **kwargs,
    )


def receive_file(actor, order, data=DATA, **kwargs):
    return receive_report(
        actor=actor,
        order_id=order.pk,
        shown=kwargs.pop("shown", shown_now(order)),
        received_on=kwargs.pop("received_on", laboratory_today()),
        outside_accession=kwargs.pop("outside_accession", NUMBER),
        confirmed=kwargs.pop("confirmed", True),
        files=kwargs.pop("files", [inspect_bytes("sample-source.txt", data)]),
        **kwargs,
    )


@pytest.fixture
def reviewer(pathologist, authorize_review, sup, serology):  # noqa: F811
    """The independent reviewer. The order referred here (`second`) is the serology titre, so
    this person holds a review grant for serology beside the shared Clinical pathology one."""
    person = authorize_review(pathologist)
    authorize(sup, person, serology, action="review")
    return person


@pytest.fixture
def outside(sup):  # noqa: F811
    return save_laboratory(actor=sup, code="example", name=NAME, deadline_days=None)


@pytest.fixture
def assigned(cs, second, outside):  # noqa: F811
    return assign(cs, second, outside)


@pytest.fixture
def shipped(cs, second, assigned):  # noqa: F811
    return ship(cs, second)


@pytest.fixture
def received(cs, second, shipped):  # noqa: F811
    return receive_file(cs, second)
