"""Synthetic runs on the results tests' panel (results/tests/conftest.py): `order` is the panel on
the dog's accepted serum; `more_orders(n)` adds n further accepted serum specimens with the panel
ordered on each."""

import pytest

from accessions.tests.order_fixtures import place
from results.tests.conftest import *  # noqa: F403
from runs.models import Layout, Run
from runs.services import add_control, add_orders, create_run, remove_position


@pytest.fixture
def more_orders(add, tech, panel):  # noqa: F811
    def run(count, **values):
        return [place(tech, add(decision="accepted"), panel, **values)[0] for _ in range(count)]

    return run


def new_run(actor, test, *, layout=Layout.LIST, gather=True, order_ids=None, operator=None, **kw):
    from accessions.days import laboratory_today

    return create_run(
        actor=actor,
        test_id=test.pk,
        set_up_on=kw.pop("set_up_on", laboratory_today()),
        instrument=kw.pop("instrument", "Example analyser 1"),
        operator_id=(operator or actor).pk,
        layout=layout,
        gather=gather,
        order_ids=order_ids,
        **kw,
    )


def revision(run):
    return Run.objects.get(pk=run.pk).revision


def add_to(actor, run, orders):
    return add_orders(
        actor=actor,
        run_id=run.pk,
        expected_revision=revision(run),
        order_ids=[o.pk for o in orders],
    )


def add_ctrl(actor, run, label="Positive control", place=""):
    return add_control(
        actor=actor, run_id=run.pk, expected_revision=revision(run), label=label, place=place
    )


def take_off(actor, run, position, reason="Specimen clotted; set up again tomorrow."):
    return remove_position(
        actor=actor,
        run_id=run.pk,
        expected_revision=revision(run),
        position_id=position.pk,
        reason=reason,
    )
