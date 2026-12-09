"""setup_lab loads no reference intervals (the product ships none); the demonstration seed adds
invented ones, each marked as demonstration values, for dogs and cats, split by sex, by age and by
breed, once, and adds them to a demonstration whose catalog was seeded before intervals existed.
Synthetic data only."""

import datetime

import pytest
from django.core.management import call_command
from django.utils import timezone

from accounts.setup import setup_lab
from animals.vocabulary import Sex, age_in_days
from catalog.demo_intervals import DEMO_INTERVALS, REPLACED, SCHEDULED, SOURCE
from catalog.interval_models import ReferenceInterval
from catalog.intervals import interval_for
from catalog.models import Component
from core.models import AuditEvent

pytestmark = pytest.mark.django_db


@pytest.fixture
def seeded(monkeypatch):
    monkeypatch.setenv("DEMO_PASSWORD", "Synthetic-shared-fixture-4821")
    monkeypatch.setenv("DEMO_ADMIN_PASSWORD", "Synthetic-private-fixture-7713")
    call_command("seed_demo", verbosity=0)


def test_setup_lab_loads_no_reference_intervals():
    setup_lab(
        lab_name="Example Reference Laboratory",
        username="owner",
        email="owner@example.invalid",
        password="a-long-unique-passphrase-93",
    )
    assert not ReferenceInterval.objects.exists()


def test_the_demonstration_seed_adds_invented_marked_intervals_once(seeded, monkeypatch):
    count = len(DEMO_INTERVALS) + 2 * len(REPLACED) + 2 * len(SCHEDULED)
    assert ReferenceInterval.objects.count() == count
    assert not ReferenceInterval.objects.filter(is_demo=False).exists()
    assert set(ReferenceInterval.objects.values_list("source", flat=True)) == {SOURCE}
    assert set(ReferenceInterval.objects.values_list("species__code", flat=True)) == {"DOG", "CAT"}
    assert set(ReferenceInterval.objects.values_list("component__test__code", flat=True)) == {
        "CBC",
        "CHEM",
    }
    assert ReferenceInterval.objects.exclude(sex="").exists()
    assert ReferenceInterval.objects.exclude(age_from_days=None, age_under_days=None).exists()
    assert ReferenceInterval.objects.exclude(breed=None).exists()
    events = AuditEvent.objects.filter(object_type="catalog.referenceinterval")
    assert {event.actor.username for event in events} == {"demo_supervisor"}
    assert all(event.after["is_demo"] for event in events)
    call_command("seed_demo", verbosity=0)  # a second run adds nothing
    assert ReferenceInterval.objects.count() == count


def test_the_demonstration_shows_each_kind_of_answer(seeded):
    today = timezone.localdate()

    def component(test, code):
        return Component.objects.get(test__code=test, code=code)

    from animals.models import Breed, Species

    dog, cat = Species.objects.get(code="DOG"), Species.objects.get(code="CAT")
    shepherd = Breed.objects.get(species=dog, name="German Shepherd Dog")
    hct = component("CBC", "HCT")
    puppy = age_in_days(3, "months")
    assert str(interval_for(hct, species=dog, on=today).low) == "38.0"
    assert str(interval_for(hct, species=dog, age_days=puppy, on=today).low) == "30.0"
    assert str(interval_for(hct, species=dog, breed=shepherd, age_days=puppy, on=today).low) == (
        "41.0"
    )
    crea = component("CHEM", "CREA")
    assert str(interval_for(crea, species=cat, sex=Sex.MALE_CASTRATED, on=today).low) == "0.9"
    assert str(interval_for(crea, species=cat, on=today).low) == "0.8"
    alt = interval_for(component("CHEM", "ALT"), species=dog, on=today)
    assert alt.low is None and str(alt.high) == "110"
    glucose = component("CHEM", "GLU")
    year_ago = today - datetime.timedelta(days=400)
    assert str(interval_for(glucose, species=dog, on=year_ago).low) == "65"
    assert str(interval_for(glucose, species=dog, on=today).low) == "70"
    potassium = component("CHEM", "K")
    assert str(interval_for(potassium, species=cat, on=today).low) == "3.5"
    later = today + datetime.timedelta(days=31)
    assert str(interval_for(potassium, species=cat, on=later).low) == "3.6"


def test_a_demonstration_seeded_before_intervals_gets_them(monkeypatch):
    """The hosted demonstration upgraded: its catalog is there and it has no intervals; the next
    seed adds them without adding the catalog again."""
    import catalog.demo_intervals as demo_intervals

    monkeypatch.setenv("DEMO_PASSWORD", "Synthetic-shared-fixture-4821")
    monkeypatch.setenv("DEMO_ADMIN_PASSWORD", "Synthetic-private-fixture-7713")
    monkeypatch.setattr(demo_intervals, "seed_reference_intervals", lambda ctx: None)
    call_command("seed_demo", verbosity=0)
    assert not ReferenceInterval.objects.exists()
    components = Component.objects.count()
    monkeypatch.undo()
    monkeypatch.setenv("DEMO_PASSWORD", "Synthetic-shared-fixture-4821")
    monkeypatch.setenv("DEMO_ADMIN_PASSWORD", "Synthetic-private-fixture-7713")
    call_command("seed_demo", verbosity=0)
    assert ReferenceInterval.objects.exists()
    assert Component.objects.count() == components
