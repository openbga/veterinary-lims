"""Independent review: two supervisors putting a holiday on the same day at once (threaded)."""

import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import date

import pytest
from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError
from django.db import connections

from accounts.models import User
from turnaround import services
from turnaround.models import Holiday

pytestmark = pytest.mark.django_db(transaction=True)


def keeper(name):
    user = User.objects.create_user(name, f"{name}@example.invalid")
    user.groups.add(Group.objects.get_or_create(name="supervisor")[0])
    return user


@pytest.mark.parametrize("kind", ["add", "correct"])
@pytest.mark.parametrize("run", range(3))
def test_one_active_holiday_per_day_under_concurrent_saves(kind, run):
    first, second = keeper("review-first"), keeper("review-second")
    rows = [
        services.save_holiday(actor=first, day=date(2027, 1, 10 + i), name=f"Review {i}")
        for i in range(2)
    ]
    gate = threading.Barrier(2)

    def save(actor, number):
        try:
            gate.wait(timeout=20)
            if kind == "add":
                services.save_holiday(actor=actor, day=date(2027, 2, 1), name=f"New {number}")
            else:
                services.save_holiday(
                    actor=actor,
                    holiday_id=rows[number].pk,
                    day=date(2027, 2, 1),
                    name=f"Review {number}",
                    expected_revision=1,
                    reason="Moved",
                )
        except ValidationError as error:
            assert "An active holiday already uses this date." in error.messages
            return False
        finally:
            connections.close_all()
        return True

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = [pool.submit(save, actor, i) for i, actor in enumerate((first, second))]
        assert sorted(f.result(timeout=30) for f in outcomes) == [False, True]
    assert Holiday.objects.filter(day=date(2027, 2, 1), active=True).count() == 1
