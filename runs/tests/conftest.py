"""Synthetic runs on the results tests' panel (results/tests/conftest.py): `order` is the panel on
the dog's accepted serum; `more_orders(n)` adds n further accepted serum specimens with the panel
ordered on each."""

import pytest

from accessions.tests.order_fixtures import place
from results.tests.conftest import *  # noqa: F403
from runs.acceptance import decide_run, record_controls
from runs.materials import create_material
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


@pytest.fixture
def second(make_user):  # noqa: F811
    """A technologist who is not the operator of the runs `tech` sets up."""
    return make_user("second", "technologist")


def line_id(test, code):
    return test.components.get(code=code).pk


@pytest.fixture
def material(sup, panel):  # noqa: F811
    """Chemistry control level 1 for the panel: ALB 30.0 to 34.0, GLU at least 4.5; RATIO none."""
    return create_material(
        actor=sup,
        test_id=panel.pk,
        name="Chemistry control level 1",
        ranges={line_id(panel, "ALB"): ("30.0", "34.0"), line_id(panel, "GLU"): ("4.5", "")},
    )


def add_material(actor, run, material, place=""):
    return add_control(
        actor=actor,
        run_id=run.pk,
        expected_revision=revision(run),
        material_id=material.pk,
        place=place,
    )


def record(actor, run, values, reason=""):
    return record_controls(
        actor=actor,
        run_id=run.pk,
        expected_revision=revision(run),
        values=values,
        reason=reason,
    )


def decide(actor, run, decision, reason=""):
    return decide_run(
        actor=actor,
        run_id=run.pk,
        expected_revision=revision(run),
        decision=decision,
        reason=reason,
    )
