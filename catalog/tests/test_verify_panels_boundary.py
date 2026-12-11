# ruff: noqa: B007, B023 (each lambda is called at once, inside the loop)
"""Verification of the panels review round (head 3e73da2), rulings F-03 and F-04: every argument of
the panel services typed at the boundary, on create and on update. A refused call saves nothing.
Synthetic records only."""

import pytest
from django.core.exceptions import ValidationError

from catalog.lab_tests import create_test
from catalog.models import Panel, PanelRevision
from catalog.panels import create_panel, update_panel
from core.models import AuditEvent

pytestmark = pytest.mark.django_db


@pytest.fixture
def glucose(keeper, serology, serum):
    return create_test(
        actor=keeper, code="GLU", name="Glucose", section=serology, specimen_types=[serum]
    )


@pytest.fixture
def urea(keeper, serology, serum):
    return create_test(
        actor=keeper, code="UREA", name="Urea", section=serology, specimen_types=[serum]
    )


@pytest.fixture
def wellness(keeper, glucose, urea, dog):
    return create_panel(
        actor=keeper, code="WELLNESS", name="Wellness", tests=[glucose, urea], species=[dog]
    )


def counts():
    return Panel.objects.count(), PanelRevision.objects.count(), AuditEvent.objects.count()


def refused(call):
    before = counts()
    with pytest.raises((ValidationError, TypeError)):
        call()
    assert counts() == before


def _bad_ids(other):
    """Values that are not a test or species record or a whole-number id."""
    return [
        ("other model", lambda: [other]),
        ("true", lambda: [True]),
        ("false", lambda: [False]),
        ("digits", lambda: ["1"]),
        ("zero", lambda: [0]),
        ("negative", lambda: [-1]),
        ("float", lambda: [1.0]),
        ("none in list", lambda: [None]),
    ]


def test_create_refuses_every_malformed_test_or_species(keeper, glucose, dog, serology):
    for name, value in _bad_ids(serology):
        refused(lambda: create_panel(actor=keeper, code="T1", name="T", tests=value()))
        refused(
            lambda: create_panel(
                actor=keeper, code="T2", name="T", tests=[glucose], species=value()
            )
        )
    for empty in ([], (), set(), False, 0, "", {}, "1", True, glucose.pk):
        refused(lambda: create_panel(actor=keeper, code="T3", name="T", tests=empty))
    for falsy in (False, 0, "", {}, "1", True, dog.pk, dog):
        refused(
            lambda: create_panel(actor=keeper, code="T4", name="T", tests=[glucose], species=falsy)
        )


def test_create_refuses_malformed_text(keeper, glucose):
    for field in ("code", "name", "reason"):
        for value in (1, True, ["X"], b"X"):
            args = {"code": "T5", "name": "T", "tests": [glucose], field: value}
            refused(lambda: create_panel(actor=keeper, **args))


def test_create_takes_a_species_of_none_as_none_chosen(keeper, glucose):
    panel = create_panel(actor=keeper, code="T6", name="T", tests=[glucose], species=None)
    assert not panel.species.exists()


def test_update_refuses_every_malformed_argument(keeper, wellness, serology, dog):
    def change(**data):
        values = {
            "actor": keeper,
            "panel_id": wellness.pk,
            "expected_revision": Panel.objects.get(pk=wellness.pk).revision,
            "reason": "Reviewed",
        }
        values.update(data)
        return lambda: update_panel(**values)

    for name, value in _bad_ids(serology):
        refused(change(tests=value()))
        refused(change(species=value()))
    for empty in ([], (), False, 0, "", {}, "1", True):
        refused(change(tests=empty))
    for falsy in (False, 0, "", {}, "1", True, dog):
        refused(change(species=falsy))
    for panel_id in (wellness, str(wellness.pk), True, 0, -1, None, float(wellness.pk)):
        refused(change(panel_id=panel_id))
    for revision in (str(wellness.revision), True, None, 0, float(wellness.revision)):
        refused(change(expected_revision=revision))
    for active in (1, 0, "true", "", None):
        refused(change(is_active=active))
    for reason in (None, 1, True, ""):
        refused(change(reason=reason, name="Renamed"))
    for value in (1, True, None):
        refused(change(name=value))
    assert list(wellness.species.all()) == [dog]
