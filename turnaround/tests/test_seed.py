"""The demonstration's calendar and targets, the setup default and reset boundary."""

from datetime import UTC, date, datetime
from io import StringIO

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.utils import timezone

from accounts.models import User
from accounts.setup import setup_lab
from catalog.lab_tests import create_test, update_test
from catalog.models import Section, Test
from core import seeding
from core.management.commands import reset_demo
from core.management.commands.seed_demo import DEMO_LAB_NAME
from core.models import AuditEvent
from turnaround import seed
from turnaround.models import Holiday, Target, WorkingWeek
from turnaround.services import save_holiday, save_target, save_weekdays, working_week

pytestmark = pytest.mark.django_db


@pytest.fixture
def demo_env(monkeypatch):
    monkeypatch.setenv("DEMO_PASSWORD", "Alpine-violet-river-8231")
    monkeypatch.delenv("DEMO_ADMIN_PASSWORD", raising=False)


def run_seed():
    out = StringIO()
    call_command("seed_demo", verbosity=0, stdout=out)
    return out.getvalue()


@pytest.fixture
def prior_demo(demo_env, monkeypatch):
    with monkeypatch.context() as previous:
        previous.setattr(
            seeding, "SEED_APPS", tuple(app for app in seeding.SEED_APPS if app != "turnaround")
        )
        run_seed()
    return User.objects.get(username="demo_supervisor")


def test_fresh_seed_shows_three_invented_targets_and_two_closures(demo_env):
    assert "demonstration turnaround example" not in run_seed()
    assert dict(Target.objects.filter(is_demo=True).values_list("test_id", "business_days")) == {
        "CBC": 1,
        "CHEM": 1,
        "BVDV-PCR": 3,
    }
    assert set(
        Holiday.objects.filter(is_demo=True, active=True).values_list("name", flat=True)
    ) == {"Example laboratory maintenance day", "Example training closure"}
    events = AuditEvent.objects.filter(object_type__startswith="turnaround.")
    assert events.count() == 5
    assert {(event.actor.username, event.reason, event.after["is_demo"]) for event in events} == {
        ("demo_supervisor", seed.REASON, True)
    }
    assert working_week(User.objects.get(username="demo_supervisor")).weekdays == (0, 1, 2, 3, 4)


@pytest.mark.parametrize(
    ("zone", "hour", "expected_latest_closure"),
    [("America/New_York", 1, date(2025, 12, 8)), ("Pacific/Kiritimati", 23, date(2025, 12, 15))],
)
def test_closures_follow_the_local_week_across_years(
    prior_demo, monkeypatch, settings, zone, hour, expected_latest_closure
):
    settings.TIME_ZONE = zone
    # Sunday UTC becomes Monday in Kiritimati when the clock is late enough.
    stamp = datetime(2026, 1, 4, hour, 30, tzinfo=UTC)
    monkeypatch.setattr(timezone, "now", lambda: stamp)
    with timezone.override("UTC"):
        seed.seed_records(seeding.SeedContext(password=""))
    assert Holiday.objects.latest("day").day == expected_latest_closure
    assert all(holiday.day < stamp.date() for holiday in Holiday.objects.all())


def test_upgrade_skips_retired_and_non_demo_catalog_tests(prior_demo, monkeypatch):
    test = Test.objects.get(code="CHEM")
    update_test(
        actor=prior_demo,
        test_id=test.pk,
        expected_revision=test.revision,
        is_active=False,
        reason="Section withdrew the panel",
    )
    create_test(
        actor=prior_demo,
        code="CUSTOM",
        name="Example local panel",
        section=Section.objects.get(code="CLINPATH"),
        specimen_types=list(test.specimen_types.all()),
        reason="Added by a visitor",
    )
    monkeypatch.setattr(seed, "DEMO_TARGETS", (*seed.DEMO_TARGETS, ("CUSTOM", 2)))
    assert "Left out 2 demonstration turnaround examples" in run_seed()
    assert set(Target.objects.values_list("test_id", flat=True)) == {"CBC", "BVDV-PCR"}
    assert Holiday.objects.count() == 2


def test_one_refused_record_leaves_every_other_example_in_place(prior_demo, monkeypatch):
    monkeypatch.setattr(seed, "DEMO_HOLIDAYS", ((9, "   "), *seed.DEMO_HOLIDAYS))
    assert "Left out 1 demonstration turnaround example " in run_seed()
    assert Holiday.objects.count() == 2
    assert Target.objects.count() == 3
    assert AuditEvent.objects.filter(object_type__startswith="turnaround.").count() == 5


def test_a_supervisor_role_removed_since_the_previous_release_is_respected(prior_demo):
    prior_demo.groups.clear()
    assert "Left out 5 demonstration turnaround examples" in run_seed()
    assert not Holiday.objects.exists() and not Target.objects.exists()
    assert not AuditEvent.objects.filter(object_type__startswith="turnaround.").exists()


def test_reseeding_preserves_custom_working_days_holidays_and_targets(prior_demo):
    save_weekdays(actor=prior_demo, weekdays=(1, 2), expected_revision=0, reason="Visitor workweek")
    original = save_holiday(actor=prior_demo, day=date(2020, 4, 7), name="One-off closure")
    save_holiday(
        actor=prior_demo,
        day=original.day,
        name=original.name,
        holiday_id=original.pk,
        expected_revision=1,
        active=False,
        reason="Closure withdrawn",
    )
    save_target(actor=prior_demo, test_code="CBC", business_days=5, expected_revision=0)
    original_events = AuditEvent.objects.count()
    run_seed()
    assert working_week(prior_demo).weekdays == (1, 2)
    assert list(Holiday.objects.values_list("name", "active")) == [("One-off closure", False)]
    assert list(Target.objects.values_list("test_id", "business_days")) == [("CBC", 5)]
    assert AuditEvent.objects.count() == original_events


def test_real_setup_has_default_weekdays_and_no_demonstration_rules(demo_env):
    setup_lab(
        lab_name=DEMO_LAB_NAME,
        username="example_operator",
        email="operator@example.invalid",
        password="Alpine-violet-river-8231",
    )
    # A laboratory named like the demo still owns its calendar.
    run_seed()
    assert working_week(User.objects.get(username="example_operator")).weekdays == (0, 1, 2, 3, 4)
    assert not WorkingWeek.objects.exists()
    assert not Holiday.objects.exists() and not Target.objects.exists()
    with pytest.raises(CommandError, match="not created by the demonstration seed"):
        reset_demo.Command()._require_demo_laboratory()


def test_a_holiday_is_a_business_record_for_reset_preflight():
    Holiday.objects.create(day=date(2024, 4, 17), name="Laboratory closure")
    with pytest.raises(CommandError, match="turnaround_holiday"):
        reset_demo.Command()._require_demo_laboratory()
