"""Independent checks of the written matching rule, using synthetic catalog records."""

from datetime import timedelta
from decimal import Decimal
from itertools import product

import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.urls import reverse

from animals.models import Breed
from animals.vocabulary import Sex
from catalog import intervals
from catalog.interval_models import ReferenceInterval
from catalog.selectors import interval_for

from . import test_interval_database_rules as db_rules
from .test_interval_database_rules import DAY, raw_insert

setting = db_rules.setting

pytestmark = pytest.mark.django_db

SEXES = {
    "": (None, Sex.UNKNOWN, Sex.MALE, Sex.FEMALE, Sex.MALE_CASTRATED, Sex.FEMALE_SPAYED),
    Sex.MALE: (Sex.MALE, Sex.MALE_CASTRATED),
    Sex.FEMALE: (Sex.FEMALE, Sex.FEMALE_SPAYED),
    Sex.MALE_CASTRATED: (Sex.MALE_CASTRATED,),
    Sex.FEMALE_SPAYED: (Sex.FEMALE_SPAYED,),
}


def test_selectors_against_subject_matrix(setting, client):
    component, dog = setting["wbc"], setting["dog"]
    breed = Breed.objects.create(species=dog, name="Example hound")
    client.force_login(setting["keeper"])
    definitions = []
    for selected_breed, age, sx in product((None, breed), (False, True), SEXES):
        kwargs = (
            {"age_from": 1, "age_under": 2, "age_from_unit": "days", "age_under_unit": "days"}
            if age
            else {}
        )
        row = intervals.create_interval(
            unit_shown=intervals.UNCLAIMED,
            actor=setting["keeper"],
            component=component,
            species=dog,
            sex=sx,
            breed=selected_breed,
            source="Synthetic matrix",
            low="0.50",
            valid_from=DAY,
            valid_to=DAY + timedelta(days=3),
            **kwargs,
        )
        definitions.append((selected_breed, age, sx, row))
    for given_breed, days, sex, offset in product(
        (None, breed), (None, 0, 1, Decimal("1.99"), 2), SEXES[""], (-1, 0, 2, 3)
    ):
        on = DAY + timedelta(days=offset)
        matches = []
        for b, aged, sx, row in definitions:
            if (
                0 <= offset < 3
                and (b is None or given_breed == b)
                and (not aged or days is not None and 1 <= days < 2)
                and sex in SEXES[sx]
            ):
                matches.append(((bool(b), aged, 0 if not sx else 3 - len(SEXES[sx])), row))
        assert len({key for key, _ in matches}) == len(matches)
        expected = [row for key, row in sorted(matches, reverse=True)]
        subject = dict(species=dog, age_days=days, sex=sex, breed=given_breed, on=on)
        assert intervals.applicable_intervals(component, **subject) == expected
        winner = expected[0] if expected else None
        assert interval_for(component, **subject) == winner
        # Exercise each shape of subject in the rendered preview on the first day.
        if offset == 0:
            response = client.get(
                reverse("catalog:interval-preview"),
                {
                    "test": component.test_id,
                    "species": dog.pk,
                    "age": "" if days is None else str(days),
                    "age_unit": "days",
                    "sex": "" if sex in (None, Sex.UNKNOWN) else sex,
                    "breed": given_breed.pk if given_breed else "",
                    "on": on,
                },
            )
            assert response.status_code == 200
            (result,) = response.context["rows"]
            assert (result["applies"], result["passed_over"]) == (winner, expected[1:])


@pytest.mark.parametrize("retired", ["component", "species", "breed"])
def test_historical_preview_after_retirement(setting, client, retired):
    component, dog = setting["wbc"], setting["dog"]
    breed = Breed.objects.create(species=dog, name="Synthetic hound")
    row = intervals.create_interval(
        unit_shown=intervals.UNCLAIMED,
        actor=setting["keeper"],
        species=dog,
        breed=breed,
        component=component,
        valid_from=DAY,
        high="3",
        source="Study",
    )
    record = {"species": dog, "component": component, "breed": breed}[retired]
    type(record).objects.filter(pk=record.pk).update(is_active=False)
    assert interval_for(component, species=dog, breed=breed, on=DAY) == row
    client.force_login(setting["keeper"])
    response = client.get(
        reverse("catalog:interval-preview"),
        {
            "test": component.test_id,
            "species": dog.pk,
            "breed": breed.pk,
            "on": DAY,
        },
    )
    assert [r["applies"] for r in response.context["rows"]] == [row], response.context[
        "form"
    ].errors


def test_python_and_database_pair_rules(setting):
    """Generate every ordered pair on each axis, plus cases changing all axes together."""
    age_ranges = [(None, None), (None, 2), (1, 3), (2, None), (3, 4), (0, 1)]
    dates = [(0, None), (0, 1), (1, 3), (2, 2), (3, None)]
    base = ((None, 2), (0, None), "", None)
    breeds = [None] + [Breed.objects.create(species=setting["dog"], name=n).pk for n in ("A", "B")]
    axes = [age_ranges, dates, list(SEXES), breeds]
    pairs = []
    for axis, values in enumerate(axes):
        for a, b in product(values, repeat=2):
            first, second = list(base), list(base)
            first[axis], second[axis] = a, b
            pairs.append((first, second))
    combinations = list(product(*axes))
    pairs.extend(zip(combinations, reversed(combinations), strict=True))

    def columns(spec):
        (lower, upper), (start, end), sex, breed = spec
        return dict(
            age_from_days=lower,
            age_under_days=upper,
            age_from_unit="days" if lower is not None else "",
            age_under_unit="days" if upper is not None else "",
            sex=sex,
            breed_id=breed,
            valid_from=DAY + timedelta(days=start),
            valid_to=DAY + timedelta(days=end) if end is not None else None,
        )

    def covered(spec):
        (lower, upper), (start, end), sex, breed = spec
        # Every possible change point on this finite set of definitions is an integer.
        return {
            (d, age, sx, b)
            for d, age, sx, b in product(range(5), range(5), SEXES[""], breeds)
            if d >= start
            and (end is None or d < end)
            and (lower is None or age >= lower)
            and (upper is None or age < upper)
            and sx in SEXES[sex]
            and (breed is None or b == breed)
        }

    def rank(spec):
        age, _, sex, breed = spec
        return breed is not None, age != (None, None), len(SEXES[sex])

    all_ages_and_days = [(age, day, "", None) for age, day in product(age_ranges, dates)]
    all_sexes_and_breeds = [(base[0], base[1], sx, b) for sx, b in product(SEXES, breeds)]
    pairs.extend(product(all_ages_and_days, repeat=2))
    pairs.extend(product(all_sexes_and_breeds, repeat=2))

    def exemplar(spec, pk):
        return ReferenceInterval(
            pk=pk, component=setting["wbc"], species=setting["dog"], **columns(spec)
        )

    existing_rows = {spec: exemplar(spec, 1) for spec in combinations}
    new_rows = {spec: exemplar(spec, None) for spec in combinations}
    subjects = {spec: covered(spec) for spec in combinations}
    for first, second in product(combinations, repeat=2):
        expected = rank(first) == rank(second) and not subjects[first].isdisjoint(subjects[second])
        assert intervals.conflicts(new_rows[second], existing_rows[first]) == expected, (
            first,
            second,
        )
    for first, second in pairs:
        expected = rank(first) == rank(second) and bool(covered(first) & covered(second))
        with transaction.atomic():
            raw_insert(setting, **columns(first))
            persisted = ReferenceInterval.objects.get()
            proposed = ReferenceInterval(
                component=setting["wbc"], species=setting["dog"], **columns(second)
            )
            assert intervals.conflicts(proposed, persisted) == expected, (first, second)
            try:
                raw_insert(setting, **columns(second))
            except IntegrityError as exc:
                assert "same specificity" in str(exc)
                rejected = True
            else:
                rejected = False
            assert rejected == expected, (first, second)
            transaction.set_rollback(True)


@pytest.mark.parametrize("bound", ["from", "under"])
def test_database_requires_age_when_unit_given(setting, bound):
    with pytest.raises(IntegrityError):
        raw_insert(setting, **{f"age_{bound}_unit": "years"})


def test_database_requires_finite_age(setting):
    with pytest.raises(IntegrityError):
        raw_insert(setting, age_from_unit="days", age_from_days="NaN")


def test_new_interval_cannot_take_a_retired_unit(setting):
    # Ruled (RI-09): an interval takes its component's unit; a component keeps a retired unit it
    # already holds, and retiring a unit does not stop its components being used.
    unit = setting["unit"]
    type(unit).objects.filter(pk=unit.pk).update(is_active=False)
    added = intervals.create_interval(
        unit_shown=intervals.UNCLAIMED,
        actor=setting["keeper"],
        species=setting["dog"],
        component=setting["wbc"],
        low=1,
        valid_from=DAY,
        source="Study",
    )
    assert added.unit_id == unit.pk


@pytest.mark.parametrize("sex", [Sex.MALE_CASTRATED, Sex.FEMALE_SPAYED])
def test_preview_validates_the_sex_vocabulary_of_the_species(setting, client, sex):
    species = setting["dog"]
    type(species).objects.filter(pk=species.pk).update(neutered_sex_values=False)
    subject = dict(
        species=species,
        component=setting["wbc"],
        low="1",
        valid_from=DAY,
        actor=setting["keeper"],
        source="Synthetic",
    )
    with pytest.raises(ValidationError, match="does not use"):
        intervals.create_interval(unit_shown=intervals.UNCLAIMED, **subject, sex=sex)
    base_sex = Sex.MALE if sex == Sex.MALE_CASTRATED else Sex.FEMALE
    row = intervals.create_interval(unit_shown=intervals.UNCLAIMED, **subject, sex=base_sex)
    assert interval_for(setting["wbc"], species=species, sex=base_sex, on=DAY) == row
    client.force_login(setting["keeper"])
    response = client.get(
        reverse("catalog:interval-preview"),
        {
            "test": setting["wbc"].test_id,
            "species": species.pk,
            "sex": sex,
            "on": DAY,
        },
    )
    assert "sex" in response.context["form"].errors
    assert not response.context["rows"]


def test_saved_age_bound_never_breaks_lookup_for_valid_subject(setting):
    try:
        raw_insert(setting, age_under_days="NaN", age_under_unit="days")
    except IntegrityError:
        pass
    assert interval_for(setting["wbc"], species=setting["dog"], age_days=1, on=DAY) is None
