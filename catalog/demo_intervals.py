"""Demonstration seed for reference intervals (catalog.seed.seed_records runs it), written through
the audited services as the demonstration's laboratory supervisor. The product ships no reference
intervals (roadmap open decision 2). Every limit here is invented for the demonstration, is not a
reference interval for any population, and is saved with `is_demo`, so every page that shows one
says "Demonstration values".

They are kept for the seeded Complete blood count and Chemistry profile, for dogs and cats: most by
species alone, some split by sex, by age and by breed, one with only a high limit, one ended and
replaced a year ago, and one due to be replaced next month. Days are counted from the day the seed
runs, so the demonstration shows the same states after each reset.
"""

import datetime

from django.core.exceptions import ValidationError
from django.db import transaction

from accounts.models import User
from animals.models import Breed, Species

from .interval_models import ReferenceInterval
from .intervals import UnitWritten, create_interval, update_interval
from .intervals import today as intervals_today
from .models import Component

SEED_ACTOR = "demo_supervisor"
SOURCE = "Demonstration values, invented: not from any study"
REASON = "Demonstration seed"

# (test code, component code, species code, low, high, subject) with subject a dict of sex,
# age_from/age_from_unit, age_under/age_under_unit and breed (a breed name of the species).
DEMO_INTERVALS = (
    # Complete blood count, dogs
    ("CBC", "WBC", "DOG", "5.50", "16.50", {}),
    ("CBC", "RBC", "DOG", "5.40", "8.60", {}),
    ("CBC", "HGB", "DOG", "13.0", "20.0", {}),
    ("CBC", "HCT", "DOG", "38.0", "56.0", {}),
    ("CBC", "HCT", "DOG", "30.0", "48.0", {"age_under": 6, "age_under_unit": "months"}),
    ("CBC", "HCT", "DOG", "41.0", "59.0", {"breed": "German Shepherd Dog"}),
    ("CBC", "MCV", "DOG", "60.0", "76.0", {}),
    ("CBC", "PLT", "DOG", "150", "480", {}),
    # Complete blood count, cats
    ("CBC", "WBC", "CAT", "5.00", "18.50", {}),
    ("CBC", "RBC", "CAT", "6.50", "10.50", {}),
    ("CBC", "HGB", "CAT", "9.5", "15.5", {}),
    ("CBC", "HCT", "CAT", "29.0", "47.0", {}),
    ("CBC", "MCV", "CAT", "39.0", "55.0", {}),
    ("CBC", "PLT", "CAT", "180", "520", {}),
    # Chemistry profile, dogs
    ("CHEM", "BUN", "DOG", "8", "28", {}),
    ("CHEM", "CREA", "DOG", "0.5", "1.6", {}),
    ("CHEM", "ALT", "DOG", None, "110", {}),
    ("CHEM", "ALP", "DOG", "15", "140", {"age_from": 1, "age_from_unit": "years"}),
    ("CHEM", "ALP", "DOG", "40", "390", {"age_under": 1, "age_under_unit": "years"}),
    ("CHEM", "TP", "DOG", "5.4", "7.6", {}),
    ("CHEM", "ALB", "DOG", "2.6", "4.0", {}),
    ("CHEM", "K", "DOG", "3.6", "5.6", {}),
    # Chemistry profile, cats
    ("CHEM", "GLU", "CAT", "70", "150", {}),
    ("CHEM", "BUN", "CAT", "15", "34", {}),
    ("CHEM", "CREA", "CAT", "0.8", "2.2", {}),  # for a cat whose sex is not known
    ("CHEM", "CREA", "CAT", "0.9", "2.2", {"sex": "male"}),
    ("CHEM", "CREA", "CAT", "0.8", "2.0", {"sex": "female"}),
    ("CHEM", "ALT", "CAT", "10", "95", {}),
    ("CHEM", "ALP", "CAT", "10", "80", {}),
    ("CHEM", "TP", "CAT", "6.0", "8.2", {}),
    ("CHEM", "ALB", "CAT", "2.4", "3.9", {}),
)
# The invented upper endpoint also demonstrates a result waiting for a call.
DEMO_CRITICAL = {("CBC", "WBC", "CAT"): {"critical_high": "18.50"}}
# The unit each component's demonstration limits are written in, by the symbol a report prints.
# When the laboratory has since given the component another unit, its intervals are left out:
# the numbers are not for that unit.
DEMO_UNITS = {
    ("CBC", "WBC"): "×10³/µL",
    ("CBC", "RBC"): "×10⁶/µL",
    ("CBC", "HGB"): "g/dL",
    ("CBC", "HCT"): "%",
    ("CBC", "MCV"): "fL",
    ("CBC", "PLT"): "×10³/µL",
    ("CHEM", "GLU"): "mg/dL",
    ("CHEM", "BUN"): "mg/dL",
    ("CHEM", "CREA"): "mg/dL",
    ("CHEM", "ALT"): "U/L",
    ("CHEM", "ALP"): "U/L",
    ("CHEM", "TP"): "g/dL",
    ("CHEM", "ALB"): "g/dL",
    ("CHEM", "K"): "mmol/L",
}
# Replaced a year ago: (test, component, species, the old limits, the new limits).
REPLACED = (("CHEM", "GLU", "DOG", ("65", "125"), ("70", "135")),)
# Due to be replaced next month: (test, component, species, limits now, limits next month).
SCHEDULED = (("CHEM", "K", "CAT", ("3.5", "5.4"), ("3.6", "5.5")),)


def seed_reference_intervals(ctx):
    """Add the demonstration's reference intervals once, when there are none and the demonstration
    tests are there (a laboratory's own catalog gets none).

    Each interval is added in its own savepoint, through the services, so that what the
    laboratory has changed since the demonstration's catalog was seeded decides: an interval the
    services refuse (a retired component, test, species or breed, a breed or species no longer
    there, a conflict with an interval the laboratory added) is left out, and the rest are added.
    Nothing the laboratory changed is changed. How many were left out is reported."""
    if ReferenceInterval.objects.exists():
        return
    components = {
        (component.test.code, component.code): component
        for component in Component.objects.filter(
            test__code__in=("CBC", "CHEM"), kind="numeric"
        ).select_related("test")
    }
    if not components:
        return
    actor = User.objects.get(username=SEED_ACTOR)
    species = {animal.code: animal for animal in Species.objects.filter(code__in=("DOG", "CAT"))}
    today = intervals_today()
    in_use_from = today - datetime.timedelta(days=365)
    planned, made = 0, []

    def add(test, code, animal, low, high, valid_from, valid_to=None, **subject):
        """The interval added, or None when the laboratory's records leave it out."""
        nonlocal planned
        planned += 1
        breed = subject.pop("breed", None)
        if (test, code) not in components or animal not in species:
            return None
        if breed:
            breed = Breed.objects.filter(species=species[animal], name=breed).first()
            if breed is None:  # a laboratory set up before the demonstration's breeds
                return None
        try:
            with transaction.atomic():
                interval = create_interval(
                    actor=actor,
                    component=components[test, code],
                    unit_shown=UnitWritten(DEMO_UNITS[test, code]),
                    species=species[animal],
                    breed=breed,
                    low=low,
                    high=high,
                    source=SOURCE,
                    valid_from=valid_from,
                    valid_to=valid_to,
                    is_demo=True,
                    reason=REASON,
                    **DEMO_CRITICAL.get((test, code, animal), {}),
                    **subject,
                )
        except ValidationError:
            return None
        made.append(interval)
        return interval

    def ended_later(args, end):
        """add(*args) open, then its end given, in one savepoint: the interval, or None when
        either step is refused (nothing of it is then kept or counted as added)."""
        added_before = len(made)
        try:
            with transaction.atomic():
                interval = add(*args)
                if interval is None:
                    raise _LeftOut
                update_interval(
                    actor=actor,
                    interval_id=interval.pk,
                    expected_revision=interval.revision,
                    reason="Demonstration seed: replaced by the new analyser's limits next month",
                    valid_to=end,
                )
                interval.refresh_from_db()
                return interval
        except ValidationError, _LeftOut:
            del made[added_before:]
            return None

    for test, code, animal, low, high, subject in DEMO_INTERVALS:
        add(test, code, animal, low, high, in_use_from, **dict(subject))
    for test, code, animal, old, new in REPLACED:
        add(test, code, animal, *old, today - datetime.timedelta(days=730), in_use_from)
        add(test, code, animal, *new, in_use_from)
    next_month = today + datetime.timedelta(days=30)
    for test, code, animal, now, later in SCHEDULED:
        # Each half stands or falls alone, ending with its final days. The current one is added
        # open and then given its end in one savepoint, so its history shows the end given; if
        # that is refused (the laboratory has an interval from next month), it is added with its
        # end at once. The replacement is tried whatever became of the current one.
        current = ended_later((test, code, animal, *now, in_use_from), next_month)
        if current is None:
            planned -= 1  # counted again by the fallback
            add(test, code, animal, *now, in_use_from, next_month)
        add(test, code, animal, *later, next_month)
    left_out = planned - len(made)
    if left_out and ctx.stdout is not None:
        ctx.stdout.write(
            f"Reference intervals: {left_out} of {planned} demonstration intervals left out, "
            "as the laboratory's records refuse them."
        )
    ctx.created["reference_intervals"] = made


class _LeftOut(Exception):
    """An interval of a pair the seed left out before giving it its end."""
