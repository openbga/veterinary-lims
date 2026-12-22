"""Which sections, specimen types and units a form offers, and who may lead a section. A retired
record is not offered for a new record, but stays chosen on a record that already names it, so
saving that record's other details keeps it. The test catalog and accessions read through these."""

from dataclasses import dataclass
from datetime import date

from django.contrib.auth import get_user_model
from django.db.models import Count, Exists, OuterRef, Q

from .models import (
    ChoiceList,
    ChoiceValue,
    Component,
    ResultKind,
    Section,
    SpecimenType,
    Test,
    Unit,
)
from .permissions import LEAD_ROLE
from .revisions import revision_components as frozen_components


def _offered(model, current, ordering):
    condition = Q(is_active=True)
    if current is not None:
        condition |= Q(pk=getattr(current, "pk", current))
    return model.objects.filter(condition).order_by(*ordering)


def offered_sections(current=None):
    """Active sections, plus `current` (a Section or its id) when it is retired."""
    return _offered(Section, current, ("name", "pk"))


def offered_specimen_types(current=None):
    """Active specimen types, plus `current` (a SpecimenType or its id) when it is retired."""
    return _offered(SpecimenType, current, ("name", "pk"))


def offered_units(current=None):
    """Active units, plus `current` (a Unit or its id) when it is retired."""
    return _offered(Unit, current, ("symbol", "pk"))


def lead_candidates(current=None):
    """Active laboratory accounts in the supervisor or admin role group, plus `current` (the
    section's lead, an account or its id) whatever it holds now, so that saving a section's other
    details keeps its lead. catalog.services decides again, under its locks, for a new lead."""
    condition = Q(is_active=True, client__isnull=True, groups__name__in=(LEAD_ROLE, "admin"))
    if current is not None:
        condition |= Q(pk=getattr(current, "pk", current))
    return (
        get_user_model()
        .objects.filter(condition)
        .distinct()
        .order_by("first_name", "last_name", "username")
    )


# The test catalog. Accessions and results read the catalog through these and catalog.revisions;
# the catalog never imports from them.


def offered_tests(current=None):
    """Active tests, plus `current` (a Test or its id) when it is retired."""
    return _offered(Test, current, ("name", "pk"))


def offered_choice_lists(current=None):
    """Active choice lists, plus `current` (a ChoiceList or its id) when it is retired."""
    return _offered(ChoiceList, current, ("name", "pk"))


def offered_choice_values(choice_list, current=None):
    """Active values of `choice_list` in their order, plus `current` (a ChoiceValue or its id)
    when it is retired and of that list. A result is chosen from these."""
    condition = Q(is_active=True)
    if current is not None:
        condition |= Q(pk=getattr(current, "pk", current))
    return ChoiceValue.objects.filter(
        condition, choice_list_id=getattr(choice_list, "pk", choice_list)
    ).order_by("order", "code", "pk")


def for_species(queryset, species):
    """`queryset` of tests narrowed to those offered for `species` (a Species or its id): the
    tests that name it, and those that name none, which are offered for every species."""
    through = Test.species.through
    named = through.objects.filter(test_id=OuterRef("pk"))
    return queryset.filter(
        ~Exists(named) | Exists(named.filter(species_id=getattr(species, "pk", species)))
    )


@dataclass(frozen=True)
class NumericTest:
    """A test offered for a species with numeric lines: its `lines` (active numeric components,
    the only kind a reference interval is kept for), how many of them have a reference interval
    in use for every animal of the species (`covered`), and how many have intervals in use only
    for some animals: each sets a sex, an age range or a breed (`partial`). Of the lines
    covered, `ending` have an interval ending within intervals.ENDS_SOON_DAYS of the day asked
    about, the first on `ends_on` (None when none does): they still count until their end day."""

    test: Test
    lines: int
    covered: int
    partial: int = 0
    ending: int = 0
    ends_on: date | None = None

    @property
    def complete(self):
        return self.covered == self.lines

    @property
    def label(self):
        """In words: "6 of 6 lines", "0 of 1 line"."""
        return f"{self.covered} of {self.lines} line{'' if self.lines == 1 else 's'}"


@dataclass(frozen=True)
class SpeciesTests:
    """The tests offered for a species on a day and how many of their numeric lines have a
    reference interval in use (tests_for_species). It says which intervals the laboratory has
    recorded, not whether a test is fit to run."""

    numeric: list  # NumericTest, by test name
    without_numeric: list  # tests offered for it with no line that takes an interval, by name
    not_offered: list  # tests not offered for it, by name
    demo: bool = False  # an interval counted for a listed test is a demonstration value


def tests_for_species(species, on=None):
    """The tests for `species` (a record or its id) on day `on` (the laboratory's today by
    default), sorted three ways:

    - numeric: those offered for it (by name, or for every species) with at least one active
      numeric line, each with how many of those lines have a reference interval in use that day
      for every animal of the species (Cover.for_every_animal, through
      catalog.intervals.species_coverage), how many only for some animals, and how many of
      those covered end soon, the first on which day;
    - without_numeric: those offered for it whose active lines are all of kinds that take no
      reference interval (choice, text, titre, culture, narrative, MIC or zone diameter);
    - not_offered: those that name other species only.

    Only tests that can be ordered are read, as orderable_tests reads them: active, with a
    current revision and at least one active line. `demo` says whether an interval counted for
    a listed test (for every animal or for some) is a demonstration value. Two queries: the
    tests and the intervals."""
    from . import intervals  # read when called, as interval_for below does

    on = intervals.today() if on is None else on
    species_id = getattr(species, "pk", species)
    named = Test.species.through.objects.filter(test_id=OuterRef("pk"))
    tests = list(
        Test.objects.filter(
            Exists(Component.objects.filter(test_id=OuterRef("pk"), is_active=True)),
            is_active=True,
            current_revision__isnull=False,
        )
        .annotate(
            names_any=Exists(named),
            names_this=Exists(named.filter(species_id=species_id)),
            numeric_lines=Count(
                "components",
                filter=Q(components__is_active=True, components__kind=ResultKind.NUMERIC),
            ),
        )
        .order_by("name", "pk")
    )
    covers = {}
    for cover in intervals.species_coverage(species_id, on).values():
        covers.setdefault(cover.intervals[0].component.test_id, []).append(cover)
    numeric, without_numeric, not_offered, demo = [], [], [], False
    for test in tests:
        if test.names_any and not test.names_this:
            not_offered.append(test)
        elif test.numeric_lines:
            found = covers.get(test.pk, [])
            counted = [cover for cover in found if cover.for_every_animal]
            ends = [cover.ends_on for cover in counted if cover.ends_on is not None]
            demo = demo or any(cover.is_demo for cover in found)
            numeric.append(
                NumericTest(
                    test,
                    test.numeric_lines,
                    covered=len(counted),
                    partial=len(found) - len(counted),
                    ending=len(ends),
                    ends_on=min(ends, default=None),
                )
            )
        else:
            without_numeric.append(test)
    return SpeciesTests(numeric, without_numeric, not_offered, demo)


tests_for_species.__test__ = False  # a catalog question, not a test case


def orderable_tests(*, species, specimen_type):
    """The active tests offered for `species` that accept `specimen_type` (each a record or its
    id) and report at least one active component, by name. An order is made against a test's
    current revision (Test.current_revision).

    The species and the specimen type are matched as given, active or retired: a record that
    already names a retired species or specimen type keeps it, and a test that applies to that
    species and type still applies. Whether a new order may be placed for such a specimen is the
    ordering item's rule, not this question's."""
    queryset = Test.objects.filter(
        Exists(Component.objects.filter(test_id=OuterRef("pk"), is_active=True)),
        Exists(
            Test.specimen_types.through.objects.filter(
                test_id=OuterRef("pk"),
                specimentype_id=getattr(specimen_type, "pk", specimen_type),
            )
        ),
        is_active=True,
        current_revision__isnull=False,
    )
    return for_species(queryset, species).select_related("section", "current_revision")


def test_applies(test, *, species, specimen_type):
    """Whether `test` is one of orderable_tests(species=..., specimen_type=...): an order outside
    them needs a reason (Order tests on specimens). A retired species or specimen type is matched
    as orderable_tests matches it: whether it may be ordered on is the ordering item's rule."""
    return (
        orderable_tests(species=species, specimen_type=specimen_type)
        .filter(pk=getattr(test, "pk", test))
        .exists()
    )


test_applies.__test__ = False  # a catalog question, not a test case


def revision_components(revision):
    """The components of `revision` (a TestRevision) in print order, as it froze them
    (catalog.revisions.RevisionComponent): what a result line is entered against.

    A revision freezes a unit's symbol and a list's name as they read when it was written; a
    correction of the unit shows from the test's next revision. A result must therefore copy the
    unit symbol it prints from the unit as read under lock when the value is saved, not from this
    frozen label, so that a corrected unit applies to every result entered after the
    correction."""
    return frozen_components(revision)


# The laboratory's whole lists, for pages that go through them (the code maps' list of what is not
# yet mapped). Each reads only and locks nothing: the active records, and the retired ones too
# with `include_retired`. A component or a choice value counts as active only while the test or
# list it belongs to is active too.


def _flag(include_retired):
    if not isinstance(include_retired, bool):
        raise TypeError("include_retired is True or False.")
    return include_retired


def every_specimen_type(*, include_retired=False):
    queryset = SpecimenType.objects.all()
    if not _flag(include_retired):
        queryset = queryset.filter(is_active=True)
    return queryset.order_by("code", "pk")


def every_unit(*, include_retired=False):
    queryset = Unit.objects.all()
    if not _flag(include_retired):
        queryset = queryset.filter(is_active=True)
    return queryset.order_by("code", "pk")


def every_test(*, include_retired=False):
    queryset = Test.objects.all()
    if not _flag(include_retired):
        queryset = queryset.filter(is_active=True)
    return queryset.order_by("code", "pk")


def every_component(*, include_retired=False):
    """Components with their test read along, by test code and component code."""
    queryset = Component.objects.select_related("test")
    if not _flag(include_retired):
        queryset = queryset.filter(is_active=True, test__is_active=True)
    return queryset.order_by("test__code", "code", "pk")


def every_choice_value(*, include_retired=False):
    """Choice values with their list read along, by list code and value code."""
    queryset = ChoiceValue.objects.select_related("choice_list")
    if not _flag(include_retired):
        queryset = queryset.filter(is_active=True, choice_list__is_active=True)
    return queryset.order_by("choice_list__code", "code", "pk")


# Reference intervals. A result asks which interval applies to its component for the animal's
# species, sex, age in days at collection and breed on the collection day; the rule, its order of
# specificity and what applies when the sex, age or breed is unknown are in catalog.intervals.


def interval_for(component, *, species, sex=None, age_days=None, breed=None, on):
    """The one ReferenceInterval that applies to a result, or None (intervals.interval_for).

    Arguments: `component` and `species` (a record or its id), `sex` (an animals.vocabulary.Sex
    value; None, "" or unknown when not known), `age_days` (a Decimal or int number of days at
    collection, from animals.vocabulary.age_in_days; None when not known), `breed` (a Breed, its
    id or None) and `on` (a datetime.date, the collection day in the laboratory's zone; a
    string or None is a TypeError, and so is a datetime, raised before any query). Keyword-only
    after `component`; this signature is stable.

    Returns the one most specific interval in use on `on`, with its `unit`, `species` and `breed`
    already read. A result copies its `pk`, `revision`, `low` and `high` (Decimals; either may be
    None, never both), `unit` (the Unit the limits are in, None for a unitless component) and
    `is_demo`. Returns None, never raises, when nothing matches: no interval for that component
    and species, none in use that day (not yet started, or ended on or before it), or none whose
    sex, age range and breed cover the subject. A read without locks: a writer that must decide
    from it reads again under its own lock."""
    from .intervals import interval_for as applying

    return applying(component, species=species, sex=sex, age_days=age_days, breed=breed, on=on)


def panels_for_species(species):
    """The active panels offered for `species` (a Species or its id): those that name it, and
    those that name none, which are offered for every species; by name, with their current
    revision read along. Whether each of a panel's tests applies to a specimen is the ordering
    item's rule (accessions.orders.order_panel), asked test by test."""
    from .panel_models import Panel

    named = Panel.species.through.objects.filter(panel_id=OuterRef("pk"))
    return (
        Panel.objects.filter(is_active=True, current_revision__isnull=False)
        .filter(~Exists(named) | Exists(named.filter(species_id=getattr(species, "pk", species))))
        .select_related("current_revision")
        .order_by("name", "pk")
    )


def panel_applies(panel, species):
    """Whether `panel` (a Panel) is offered for `species` (a Species or its id)."""
    ids = set(panel.species.values_list("pk", flat=True))
    return not ids or getattr(species, "pk", species) in ids
