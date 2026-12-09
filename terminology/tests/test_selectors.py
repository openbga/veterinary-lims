"""The reads other apps and the pages share: which code a record has on a day (`code_for`), which
records have none yet (`unmapped`), and how a record is named for a map (`local_codes`).

The laboratory's own records are made directly with the ORM, as the tests of animals and catalog
make them. Synthetic data only; days come from `services.today()` (the `day` fixture).
"""

from datetime import date, datetime, timedelta

import pytest
from django.core.exceptions import ValidationError

from animals import selectors as animal_selectors
from animals.models import Breed, Species, TaxonomicGroup
from catalog import selectors as catalog_selectors
from catalog.models import (
    ChoiceList,
    ChoiceValue,
    Component,
    Coolant,
    ResultKind,
    Section,
    SpecimenType,
    Test,
    Unit,
)
from terminology import local_codes, selectors, services
from terminology.models import COMPOUND_KINDS, LocalKind

pytestmark = pytest.mark.django_db

SYSTEM = "Example terms"


# The laboratory's records ---------------------------------------------------------------------


@pytest.fixture
def dog(db):
    return Species.objects.create(code="DOG", common_name="Dog", group=TaxonomicGroup.CANINE)


@pytest.fixture
def beagle(dog):
    return Breed.objects.create(species=dog, name="Beagle", code="BEAGLE")


@pytest.fixture
def section(db):
    return Section.objects.create(code="HEMATOLOGY", name="Hematology")


@pytest.fixture
def cbc(section):
    return Test.objects.create(code="CBC", name="Complete blood count", section=section)


@pytest.fixture
def wbc(cbc):
    return Component.objects.create(
        test=cbc, code="WBC", name="White cells", kind=ResultKind.TEXT, order=1
    )


@pytest.fixture
def pos_neg(db):
    return ChoiceList.objects.create(code="POS-NEG", name="Positive or negative")


@pytest.fixture
def positive(pos_neg):
    return ChoiceValue.objects.create(choice_list=pos_neg, code="POS", label="Positive", order=1)


@pytest.fixture
def serum(db):
    return SpecimenType.objects.create(code="SERUM", name="Serum", coolant=Coolant.COLD_PACKS)


@pytest.fixture
def mmol(db):
    return Unit.objects.create(code="MMOL-L", symbol="mmol/L")


def shape(found):
    """What `unmapped` found, as (local code, why) pairs."""
    return [(item.record.local_code, item.why) for item in found]


# code_for ------------------------------------------------------------------------------------


def test_a_map_is_in_use_from_its_first_day_until_the_day_before_its_end(add_map, day):
    start, end = day - timedelta(days=10), day + timedelta(days=10)
    code_map = add_map(valid_from=start, valid_to=end)

    def asked(on):
        return selectors.code_for("species", "DOG", system=SYSTEM, on=on)

    assert asked(start) == code_map  # the first day: in use
    assert asked(start - timedelta(days=1)) is None
    assert asked(day) == code_map
    assert asked(end - timedelta(days=1)) == code_map  # the day before the end: in use
    assert asked(end) is None  # the end: no longer
    assert asked(end + timedelta(days=400)) is None
    assert asked(date(1990, 1, 1)) is None


def test_an_open_ended_map_answers_every_day_from_its_start(add_map, day):
    code_map = add_map(valid_from=day - timedelta(days=10))
    for on in (day - timedelta(days=10), day, day + timedelta(days=36500)):
        assert selectors.code_for("species", "DOG", system=SYSTEM, on=on) == code_map
    assert selectors.code_for("species", "DOG", system=SYSTEM, on=day - timedelta(days=11)) is None


def test_on_the_day_one_map_ends_and_the_next_starts_the_next_one_answers(add_map, day):
    middle = day + timedelta(days=5)
    first = add_map(valid_from=day - timedelta(days=30), valid_to=middle, code="EX-1")
    second = add_map(valid_from=middle, code="EX-2")
    ask = lambda on: selectors.code_for("species", "DOG", system=SYSTEM, on=on)  # noqa: E731
    assert ask(middle - timedelta(days=1)) == first
    assert ask(middle) == second
    assert ask(middle + timedelta(days=1)) == second


def test_a_withdrawn_map_answers_for_no_day(add_map, keeper, day):
    start = day + timedelta(days=5)
    withdrawn = add_map(valid_from=start, code="EX-1")
    services.update_map(
        actor=keeper, map_id=withdrawn.pk, expected_revision=1, reason="r", valid_to=start
    )
    for on in (start - timedelta(days=1), start, start + timedelta(days=1)):
        assert selectors.code_for("species", "DOG", system=SYSTEM, on=on) is None
    covering = add_map(valid_from=day - timedelta(days=30), code="EX-2")
    assert selectors.code_for("species", "DOG", system=SYSTEM, on=start) == covering


def test_the_map_carries_what_a_message_records(add_map, day):
    add_map(code="EX-7", display="Dog", system_release="2026")
    found = selectors.code_for("species", "DOG", system=SYSTEM, on=day)
    assert (found.code, found.display, found.system_release) == ("EX-7", "Dog", "2026")


def test_another_system_record_or_kind_has_its_own_answer(add_map, day):
    add_map(code="EX-1")
    assert selectors.code_for("species", "DOG", system="Another system", on=day) is None
    assert selectors.code_for("species", "CAT", system=SYSTEM, on=day) is None
    assert selectors.code_for("test", "DOG", system=SYSTEM, on=day) is None
    assert selectors.code_for("breed", "DOG/BEAGLE", system=SYSTEM, on=day) is None


@pytest.mark.parametrize(
    "asked",
    ["Example terms", "EXAMPLE TERMS", "example terms", " Example   terms ", "eXaMpLe TeRmS"],
)
def test_a_system_is_matched_without_regard_to_capitals_or_spacing(add_map, day, asked):
    code_map = add_map()
    assert selectors.code_for("species", "DOG", system=asked, on=day) == code_map


def test_a_known_system_is_matched_in_any_case(add_map, day):
    code_map = add_map(system="loinc")
    assert code_map.system == "LOINC"
    for asked in ("LOINC", "loinc", "Loinc"):
        assert selectors.code_for("species", "DOG", system=asked, on=day) == code_map


def test_the_organism_kind_is_answered_by_code(add_map, day):
    code_map = add_map(local_kind="organism", local_code="ecoli")
    assert selectors.code_for("organism", "ECOLI", system=SYSTEM, on=day) == code_map


@pytest.mark.parametrize(
    "on", [datetime(2030, 1, 1, 12, 0), "2030-01-01", None, 20300101, 1.5], ids=repr
)
def test_a_day_that_is_not_a_date_is_a_type_error(add_map, on):
    add_map()
    with pytest.raises(TypeError):
        selectors.code_for("species", "DOG", system=SYSTEM, on=on)


@pytest.mark.parametrize("on", [datetime(2030, 1, 1, 12, 0), "2030-01-01", 20300101, 1.5], ids=repr)
def test_unmapped_refuses_a_day_that_is_not_a_date(dog, on):
    with pytest.raises(TypeError):
        selectors.unmapped("species", system=SYSTEM, day=on)


def test_a_system_that_is_not_text_is_refused(add_map, day):
    add_map()
    with pytest.raises(ValidationError):
        selectors.code_for("species", "DOG", system=None, on=day)


def test_a_kind_outside_the_list_is_a_value_error(day):
    with pytest.raises(ValueError):
        selectors.code_for("pet", "DOG", system=SYSTEM, on=day)


def test_code_for_reads_one_query(add_map, day, django_assert_num_queries):
    add_map()
    with django_assert_num_queries(1):
        selectors.code_for("species", "DOG", system=SYSTEM, on=day)


# code_for_record -----------------------------------------------------------------------------


def test_code_for_record_with_a_species(add_map, dog, day):
    code_map = add_map()
    assert selectors.code_for_record(dog, system=SYSTEM, on=day) == code_map


def test_code_for_record_with_a_breed_with_and_without_a_code(add_map, dog, beagle, day):
    code_map = add_map(local_kind="breed", local_code="DOG/BEAGLE", code="EX-B")
    assert selectors.code_for_record(beagle, system=SYSTEM, on=day) == code_map
    nameless = Breed.objects.create(species=dog, name="Mixed breed")
    assert nameless.code == ""
    assert selectors.code_for_record(nameless, system=SYSTEM, on=day) is None


def test_code_for_record_with_a_component_and_a_choice_value(add_map, wbc, positive, day):
    component_map = add_map(local_kind="component", local_code="CBC/WBC", code="EX-C")
    choice_map = add_map(local_kind="choice_value", local_code="POS-NEG/POS", code="EX-V")
    assert selectors.code_for_record(wbc, system=SYSTEM, on=day) == component_map
    assert selectors.code_for_record(positive, system=SYSTEM, on=day) == choice_map


def test_code_for_record_with_the_other_kinds(add_map, cbc, serum, mmol, day):
    add_map(local_kind="test", local_code="CBC", code="EX-T")
    add_map(local_kind="specimen_type", local_code="SERUM", code="EX-S")
    add_map(local_kind="unit", local_code="MMOL-L", code="EX-U")
    assert selectors.code_for_record(cbc, system=SYSTEM, on=day).code == "EX-T"
    assert selectors.code_for_record(serum, system=SYSTEM, on=day).code == "EX-S"
    assert selectors.code_for_record(mmol, system=SYSTEM, on=day).code == "EX-U"


def test_code_for_record_follows_the_day(add_map, dog, day):
    add_map(valid_from=day + timedelta(days=3))
    assert selectors.code_for_record(dog, system=SYSTEM, on=day) is None
    assert selectors.code_for_record(dog, system=SYSTEM, on=day + timedelta(days=3)) is not None


def test_code_for_record_refuses_a_record_of_another_kind(day):
    with pytest.raises(TypeError):
        selectors.code_for_record(object(), system=SYSTEM, on=day)
    with pytest.raises(TypeError):
        selectors.code_for_record("DOG", system=SYSTEM, on=day)


# systems_in_use ------------------------------------------------------------------------------


def test_the_systems_in_use_are_listed_once_by_name(add_map):
    assert selectors.systems_in_use() == []
    add_map(system="Zeta terms", local_code="DOG")
    add_map(system="loinc", local_code="CAT")
    add_map(system="UCUM", local_code="PIG")
    assert selectors.systems_in_use() == ["LOINC", "UCUM", "Zeta terms"]


def test_a_system_saved_in_two_spellings_is_listed_in_the_first_spelling_saved(add_map):
    """The docstring says the first spelling saved. Two pairs saved in opposite orders, so that
    whatever the database's collation sorts first, one pair would come out the wrong way if the
    list took the first in sort order rather than the first saved."""
    add_map(system="Alpha terms", local_code="DOG")
    add_map(system="ALPHA TERMS", local_code="CAT")
    add_map(system="BETA TERMS", local_code="DOG")
    add_map(system="Beta terms", local_code="CAT")
    assert selectors.systems_in_use() == ["Alpha terms", "BETA TERMS"]


# unmapped ------------------------------------------------------------------------------------


def test_species_with_no_map_are_listed_as_never_mapped(add_map, dog, day):
    cat = Species.objects.create(code="CAT", common_name="Cat", group=TaxonomicGroup.FELINE)
    assert cat.pk
    add_map(local_code="DOG")
    assert shape(selectors.unmapped("species", system=SYSTEM)) == [("CAT", "never")]
    assert shape(selectors.unmapped("species", system="Another system")) == [
        ("CAT", "never"),
        ("DOG", "never"),
    ]


def test_a_species_whose_maps_have_all_ended_is_listed_as_ended(add_map, dog, day):
    add_map(valid_from=day - timedelta(days=60), valid_to=day - timedelta(days=30))
    found = selectors.unmapped("species", system=SYSTEM)
    assert shape(found) == [("DOG", "ended")]
    assert found[0].record.name == "Dog" and found[0].record.is_active


def test_a_map_ending_today_leaves_the_record_unmapped_today(add_map, dog, day):
    add_map(valid_from=day - timedelta(days=60), valid_to=day)
    assert shape(selectors.unmapped("species", system=SYSTEM)) == [("DOG", "ended")]
    assert shape(selectors.unmapped("species", system=SYSTEM, day=day - timedelta(days=1))) == []


def test_a_map_that_starts_later_counts_as_mapped(add_map, dog, day):
    add_map(valid_from=day + timedelta(days=20))
    assert selectors.unmapped("species", system=SYSTEM) == []


def test_a_map_that_ends_later_is_mapped_until_then(add_map, dog, day):
    add_map(valid_from=day - timedelta(days=5), valid_to=day + timedelta(days=5))
    assert selectors.unmapped("species", system=SYSTEM) == []
    assert selectors.unmapped("species", system=SYSTEM, day=day + timedelta(days=4)) == []
    ended = selectors.unmapped("species", system=SYSTEM, day=day + timedelta(days=5))
    assert shape(ended) == [("DOG", "ended")]


def test_a_withdrawn_map_does_not_make_a_record_mapped(add_map, keeper, dog, day):
    start = day + timedelta(days=5)
    withdrawn = add_map(valid_from=start)
    services.update_map(
        actor=keeper, map_id=withdrawn.pk, expected_revision=1, reason="r", valid_to=start
    )
    # Ruled (Q4): it was never in use, so the record has never been mapped, as the help defines.
    assert shape(selectors.unmapped("species", system=SYSTEM)) == [("DOG", "never")]


def test_the_system_is_compared_without_capitals(add_map, dog):
    add_map()
    for system in ("EXAMPLE TERMS", "example terms"):
        assert selectors.unmapped("species", system=system) == []


def test_retired_records_are_listed_only_when_asked(add_map, dog):
    Species.objects.create(
        code="OWL", common_name="Owl", group=TaxonomicGroup.AVIAN, is_active=False
    )
    assert shape(selectors.unmapped("species", system=SYSTEM)) == [("DOG", "never")]
    assert shape(selectors.unmapped("species", system=SYSTEM, include_retired=False)) == [
        ("DOG", "never")
    ]
    both = selectors.unmapped("species", system=SYSTEM, include_retired=True)
    assert shape(both) == [("DOG", "never"), ("OWL", "never")]
    assert [item.record.is_active for item in both] == [True, False]


def test_breeds_are_listed_with_the_code_of_their_species(add_map, dog, beagle):
    found = selectors.unmapped("breed", system=SYSTEM)
    assert shape(found) == [("DOG/BEAGLE", "never")]
    assert found[0].record.name == "Beagle (Dog)"
    add_map(local_kind="breed", local_code="DOG/BEAGLE")
    assert selectors.unmapped("breed", system=SYSTEM) == []


def test_a_breed_without_a_code_is_reported_as_having_no_code(add_map, dog, beagle):
    Breed.objects.create(species=dog, name="Mixed breed")
    found = selectors.unmapped("breed", system=SYSTEM)
    assert shape(found) == [("DOG/BEAGLE", "never"), ("", "no_code")]  # by breed name
    assert found[1].record.name == "Mixed breed (Dog)" and found[1].record.is_active
    # Mapping the other breed leaves it alone in the list, still with no code.
    add_map(local_kind="breed", local_code="DOG/BEAGLE")
    assert shape(selectors.unmapped("breed", system=SYSTEM)) == [("", "no_code")]
    assert shape(selectors.unmapped("breed", system="Another system")) == [
        ("DOG/BEAGLE", "never"),
        ("", "no_code"),
    ]


def test_a_retired_breed_without_a_code_is_listed_only_when_asked(dog):
    Breed.objects.create(species=dog, name="Old mix", is_active=False)
    assert selectors.unmapped("breed", system=SYSTEM) == []
    assert shape(selectors.unmapped("breed", system=SYSTEM, include_retired=True)) == [
        ("", "no_code")
    ]


def test_the_breeds_of_a_retired_species_are_retired_with_it(dog, beagle):
    dog.is_active = False
    dog.save()
    assert selectors.unmapped("breed", system=SYSTEM) == []
    found = selectors.unmapped("breed", system=SYSTEM, include_retired=True)
    assert shape(found) == [("DOG/BEAGLE", "never")]
    assert found[0].record.is_active is False


def test_components_choice_values_and_the_catalog_kinds_are_listed(
    add_map, wbc, positive, serum, mmol, cbc
):
    assert shape(selectors.unmapped("component", system=SYSTEM)) == [("CBC/WBC", "never")]
    assert shape(selectors.unmapped("choice_value", system=SYSTEM)) == [("POS-NEG/POS", "never")]
    assert shape(selectors.unmapped("specimen_type", system=SYSTEM)) == [("SERUM", "never")]
    assert shape(selectors.unmapped("unit", system=SYSTEM)) == [("MMOL-L", "never")]
    assert shape(selectors.unmapped("test", system=SYSTEM)) == [("CBC", "never")]
    for kind, code in (
        ("component", "CBC/WBC"),
        ("choice_value", "POS-NEG/POS"),
        ("specimen_type", "SERUM"),
        ("unit", "MMOL-L"),
        ("test", "CBC"),
    ):
        add_map(local_kind=kind, local_code=code)
        assert selectors.unmapped(kind, system=SYSTEM) == []


def test_a_component_of_a_retired_test_and_a_retired_value_are_retired(wbc, cbc, positive):
    cbc.is_active = False
    cbc.save()
    positive.is_active = False
    positive.save()
    assert selectors.unmapped("component", system=SYSTEM) == []
    assert selectors.unmapped("choice_value", system=SYSTEM) == []
    assert shape(selectors.unmapped("component", system=SYSTEM, include_retired=True)) == [
        ("CBC/WBC", "never")
    ]
    assert shape(selectors.unmapped("choice_value", system=SYSTEM, include_retired=True)) == [
        ("POS-NEG/POS", "never")
    ]


def test_a_map_of_one_kind_does_not_map_a_record_of_another(add_map, dog, cbc):
    add_map(local_kind="test", local_code="DOG")
    assert shape(selectors.unmapped("species", system=SYSTEM)) == [("DOG", "never")]
    assert shape(selectors.unmapped("test", system=SYSTEM)) == [("CBC", "never")]


def test_organisms_have_no_list_yet(add_map):
    add_map(local_kind="organism", local_code="ECOLI")
    assert selectors.unmapped("organism", system=SYSTEM) == []
    assert selectors.unmapped("organism", system=SYSTEM, include_retired=True) == []


@pytest.mark.parametrize("bad", [1, 0, "yes", "", None, 1.0])
def test_unmapped_refuses_a_flag_that_is_not_a_boolean(dog, bad):
    with pytest.raises(TypeError):
        selectors.unmapped("species", system=SYSTEM, include_retired=bad)
    with pytest.raises(TypeError):
        local_codes.local_records("species", include_retired=bad)


def test_unmapped_reads_the_laboratorys_day_by_default(add_map, dog, day):
    add_map(valid_from=day - timedelta(days=60), valid_to=day + timedelta(days=1))
    assert selectors.unmapped("species", system=SYSTEM) == []
    assert shape(selectors.unmapped("species", system=SYSTEM, day=day + timedelta(days=1))) == [
        ("DOG", "ended")
    ]


# local_code, local_key, clean_local_code -----------------------------------------------------


def test_local_code_builds_the_form_of_each_kind():
    assert local_codes.local_code("species", "DOG") == "DOG"
    assert local_codes.local_code(LocalKind.TEST, "CBC") == "CBC"
    assert local_codes.local_code("breed", "BEAGLE", within="DOG") == "DOG/BEAGLE"
    assert local_codes.local_code("component", "WBC", within="CBC") == "CBC/WBC"
    assert local_codes.local_code("choice_value", "POS", within="POS-NEG") == "POS-NEG/POS"


def test_local_code_refuses_a_missing_or_a_surplus_part():
    for kind in COMPOUND_KINDS:
        with pytest.raises(ValueError):
            local_codes.local_code(kind, "X")
    for kind in ("species", "specimen_type", "test", "unit", "organism"):
        with pytest.raises(ValueError):
            local_codes.local_code(kind, "X", within="Y")
    with pytest.raises(ValueError):
        local_codes.local_code("pet", "X")


def test_local_key_of_each_kind_of_record(dog, beagle, wbc, positive, serum, mmol, cbc):
    assert local_codes.local_key(dog) == (LocalKind.SPECIES, "DOG")
    assert local_codes.local_key(beagle) == (LocalKind.BREED, "DOG/BEAGLE")
    assert local_codes.local_key(serum) == (LocalKind.SPECIMEN_TYPE, "SERUM")
    assert local_codes.local_key(cbc) == (LocalKind.TEST, "CBC")
    assert local_codes.local_key(wbc) == (LocalKind.COMPONENT, "CBC/WBC")
    assert local_codes.local_key(mmol) == (LocalKind.UNIT, "MMOL-L")
    assert local_codes.local_key(positive) == (LocalKind.CHOICE_VALUE, "POS-NEG/POS")
    # The kind is a LocalKind that is also its text.
    assert local_codes.local_key(dog)[0] == "species"


def test_local_key_of_a_breed_without_a_code_is_none(dog):
    assert local_codes.local_key(Breed.objects.create(species=dog, name="Mixed breed")) is None


def test_local_key_of_something_else_is_a_type_error(section):
    for thing in (section, None, "DOG", 5, object()):
        with pytest.raises(TypeError):
            local_codes.local_key(thing)


def test_local_key_reads_the_related_record_it_needs(beagle):
    fresh = Breed.objects.get(pk=beagle.pk)
    assert local_codes.local_key(fresh) == (LocalKind.BREED, "DOG/BEAGLE")


@pytest.mark.parametrize(
    ("kind", "typed", "expected"),
    [
        ("species", "dog", "DOG"),
        ("species", "  Dog\t", "DOG"),
        ("species", "9-LIVES_2", "9-LIVES_2"),
        ("species", "A" * 20, "A" * 20),
        ("breed", "dog/beagle", "DOG/BEAGLE"),
        ("breed", " dog  /  beagle ", "DOG/BEAGLE"),
        ("breed", "A" * 20 + "/" + "B" * 20, "A" * 20 + "/" + "B" * 20),
        ("component", "cbc / wbc", "CBC/WBC"),
        ("choice_value", "pos-neg/pos", "POS-NEG/POS"),
        ("organism", "e_coli", "E_COLI"),
    ],
)
def test_clean_local_code_accepts_and_normalises(kind, typed, expected):
    assert local_codes.clean_local_code(kind, typed) == expected
    assert len(expected) <= 41  # the column's length


@pytest.mark.parametrize(
    ("kind", "typed"),
    [
        ("species", ""),
        ("species", "   "),
        ("species", "DOG/BEAGLE"),
        ("species", "DO G"),
        ("species", "-DOG"),
        ("species", "_DOG"),
        ("species", "DOG!"),
        ("species", "DÖG"),
        ("species", "A" * 21),
        ("breed", "DOG"),
        ("breed", "DOG/"),
        ("breed", "/BEAGLE"),
        ("breed", "DOG/BEAGLE/X"),
        ("breed", "DOG//BEAGLE"),
        ("breed", "DOG/" + "B" * 21),
        ("breed", "-A/B"),
        ("component", "CBC"),
        ("choice_value", "POS NEG/POS"),
        ("unit", "MMOL/L"),
        ("test", "CBC/WBC"),
    ],
)
def test_clean_local_code_refuses_with_a_message_on_the_field(kind, typed):
    with pytest.raises(ValidationError) as refused:
        local_codes.clean_local_code(kind, typed)
    assert list(refused.value.message_dict) == ["local_code"]


@pytest.mark.parametrize("typed", [None, 5, b"DOG", ["DOG"], 1.5])
def test_clean_local_code_refuses_what_is_not_text(typed):
    with pytest.raises(ValidationError) as refused:
        local_codes.clean_local_code("species", typed)
    assert list(refused.value.message_dict) == ["local_code"]


def test_the_message_for_a_form_gives_an_example_of_the_kind():
    for kind in LocalKind:
        with pytest.raises(ValidationError) as refused:
            local_codes.clean_local_code(kind, "bad code!")
        assert local_codes.EXAMPLES[kind] in refused.value.message_dict["local_code"][0]


def test_clean_kind():
    assert local_codes.clean_kind("species") is LocalKind.SPECIES
    for bad in ("", "Species", "pet", None, 5, LocalKind, ["species"]):
        with pytest.raises(ValidationError) as refused:
            local_codes.clean_kind(bad)
        assert list(refused.value.message_dict) == ["local_kind"]


def test_every_listed_kind_has_a_source_and_the_organism_has_none():
    assert set(local_codes.LISTED_KINDS) == set(LocalKind) - {LocalKind.ORGANISM}
    assert set(local_codes.SOURCES) == set(local_codes.LISTED_KINDS)


# local_records and find_local ----------------------------------------------------------------


def test_local_records_are_the_laboratorys_records_in_code_order(dog):
    Species.objects.create(code="CAT", common_name="Cat", group=TaxonomicGroup.FELINE)
    Species.objects.create(
        code="OWL", common_name="Owl", group=TaxonomicGroup.AVIAN, is_active=False
    )
    assert [r.local_code for r in local_codes.local_records("species")] == ["CAT", "DOG"]
    assert [r.local_code for r in local_codes.local_records("species", include_retired=True)] == [
        "CAT",
        "DOG",
        "OWL",
    ]
    record = local_codes.local_records("species")[1]
    assert (record.kind, record.name, record.is_active) == ("species", "Dog", True)
    assert record.url.endswith(f"/{dog.pk}/")
    assert local_codes.local_records("organism") == []


def test_find_local_finds_a_record_active_or_retired(dog, beagle, wbc, positive, cbc):
    assert local_codes.find_local("species", "DOG").name == "Dog"
    assert local_codes.find_local("breed", "DOG/BEAGLE").name == "Beagle (Dog)"
    assert local_codes.find_local("test", "CBC").name == "Complete blood count"
    assert (
        local_codes.find_local("component", "CBC/WBC").name == "White cells (Complete blood count)"
    )
    assert (
        local_codes.find_local("choice_value", "POS-NEG/POS").name
        == "Positive (Positive or negative)"
    )
    dog.is_active = False
    dog.save()
    found = local_codes.find_local("species", "DOG")
    assert found is not None and found.is_active is False


def test_find_local_is_none_when_there_is_no_such_record(dog, beagle):
    assert local_codes.find_local("species", "CAT") is None
    assert local_codes.find_local("species", "DOG/BEAGLE") is None
    assert local_codes.find_local("breed", "DOG") is None
    assert local_codes.find_local("breed", "DOG/POODLE") is None
    assert local_codes.find_local("breed", "CAT/BEAGLE") is None
    assert local_codes.find_local("organism", "ECOLI") is None
    assert local_codes.find_local("species", "dog") is None  # codes are as saved: capitals


# The every_* selectors of animals and catalog ------------------------------------------------

EVERY = [
    animal_selectors.every_species,
    animal_selectors.every_breed,
    catalog_selectors.every_specimen_type,
    catalog_selectors.every_unit,
    catalog_selectors.every_test,
    catalog_selectors.every_component,
    catalog_selectors.every_choice_value,
]


@pytest.mark.parametrize("every", EVERY, ids=lambda f: f.__name__)
@pytest.mark.parametrize("bad", [1, 0, "yes", "", None, 1.0, [True]])
def test_the_every_selectors_refuse_a_flag_that_is_not_a_boolean(every, bad):
    with pytest.raises(TypeError):
        every(include_retired=bad)


@pytest.mark.parametrize("every", EVERY, ids=lambda f: f.__name__)
def test_the_every_selectors_take_the_flag_by_keyword_only(every):
    with pytest.raises(TypeError):
        every(True)


@pytest.mark.parametrize("every", EVERY, ids=lambda f: f.__name__)
def test_the_every_selectors_answer_with_no_records(every):
    assert list(every()) == [] and list(every(include_retired=True)) == []


def test_the_every_selectors_list_active_records_and_all_with_the_flag(
    dog, beagle, wbc, positive, serum, mmol, cbc
):
    retired = [
        Species.objects.create(
            code="OWL", common_name="Owl", group=TaxonomicGroup.AVIAN, is_active=False
        ),
        SpecimenType.objects.create(
            code="OLD", name="Old", coolant=Coolant.AMBIENT, is_active=False
        ),
        Unit.objects.create(code="OLD", symbol="old", is_active=False),
    ]
    assert retired
    assert [s.code for s in animal_selectors.every_species()] == ["DOG"]
    assert [s.code for s in animal_selectors.every_species(include_retired=True)] == ["DOG", "OWL"]
    assert [s.code for s in catalog_selectors.every_specimen_type()] == ["SERUM"]
    assert [s.code for s in catalog_selectors.every_specimen_type(include_retired=True)] == [
        "OLD",
        "SERUM",
    ]
    assert [u.code for u in catalog_selectors.every_unit(include_retired=True)] == [
        "MMOL-L",
        "OLD",
    ]
    assert [b.code for b in animal_selectors.every_breed()] == ["BEAGLE"]
    assert [c.code for c in catalog_selectors.every_component()] == ["WBC"]
    assert [v.code for v in catalog_selectors.every_choice_value()] == ["POS"]
    assert [t.code for t in catalog_selectors.every_test()] == ["CBC"]


def test_the_every_selectors_read_the_related_record_along(
    django_assert_num_queries, dog, beagle, wbc, positive
):
    with django_assert_num_queries(1):
        for breed in animal_selectors.every_breed():
            assert breed.species.code
    with django_assert_num_queries(1):
        for component in catalog_selectors.every_component():
            assert component.test.code
    with django_assert_num_queries(1):
        for value in catalog_selectors.every_choice_value():
            assert value.choice_list.code
