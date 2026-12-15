"""Independent QA review of code maps: local codes, `code_for`, the "not yet mapped" list and its
page, and the additive `every_*` selectors of animals and catalog.

Written from the intended behaviour, not from the implementation. Synthetic data only: every
external code is EX-nnnn in the invented system "Example terms". Days come from `services.today()`.
"""

import html
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from urllib.parse import parse_qs, urlsplit

import pytest
from django.core.exceptions import ValidationError
from django.db import connection, connections, transaction
from django.test import Client
from django.test.utils import CaptureQueriesContext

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
from terminology.tests.pages import CREATE, UNMAPPED, content, text

pytestmark = pytest.mark.django_db

SYSTEM = "Example terms"
KINDS = [kind.value for kind in local_codes.LISTED_KINDS]
COMPOUND = [kind.value for kind in COMPOUND_KINDS]
LOCK = re.compile(
    r"\bFOR\s+(NO\s+KEY\s+UPDATE|UPDATE|KEY\s+SHARE|SHARE)\b|pg_advisory", re.IGNORECASE
)


# Records of every kind ------------------------------------------------------------------------


def make(kind, code, *, active=True, parent_active=True):
    """One synthetic record of `kind` with own code `code`; compound kinds get their own parent
    (code "P" + code, active unless `parent_active` is false)."""
    if kind == "species":
        return Species.objects.create(
            code=code, common_name=f"Species {code}", group=TaxonomicGroup.CANINE, is_active=active
        )
    if kind == "breed":
        parent = Species.objects.create(
            code=f"P{code}",
            common_name=f"Parent {code}",
            group=TaxonomicGroup.CANINE,
            is_active=parent_active,
        )
        return Breed.objects.create(
            species=parent, name=f"Breed {code}", code=code, is_active=active
        )
    if kind == "specimen_type":
        return SpecimenType.objects.create(
            code=code, name=f"Type {code}", coolant=Coolant.COLD_PACKS, is_active=active
        )
    if kind == "test":
        return Test.objects.create(
            code=code, name=f"Test {code}", section=_section(), is_active=active
        )
    if kind == "component":
        parent = Test.objects.create(
            code=f"P{code}", name=f"Parent {code}", section=_section(), is_active=parent_active
        )
        return Component.objects.create(
            test=parent,
            code=code,
            name=f"Component {code}",
            kind=ResultKind.TEXT,
            order=1,
            is_active=active,
        )
    if kind == "unit":
        return Unit.objects.create(code=code, symbol=f"u{code}", is_active=active)
    if kind == "choice_value":
        parent = ChoiceList.objects.create(
            code=f"P{code}", name=f"List {code}", is_active=parent_active
        )
        return ChoiceValue.objects.create(
            choice_list=parent, code=code, label=f"Value {code}", order=1, is_active=active
        )
    raise AssertionError(kind)


def _section():
    return Section.objects.get_or_create(code="REVSECT", defaults={"name": "Review section"})[0]


def key_of(record):
    return local_codes.local_key(record)[1]


def asked(kind, **extra):
    extra.setdefault("system", SYSTEM)
    return selectors.unmapped(kind, **extra)


def listing(found):
    return {item.record.local_code: item.why for item in found}


# A. Local codes ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("kind", "typed", "saved"),
    [
        ("species", " dog ", "DOG"),
        ("species", "dog", "DOG"),
        ("species", "pos_1-x", "POS_1-X"),
        ("unit", "mmol-l", "MMOL-L"),
        ("organism", "ecoli", "ECOLI"),
        ("test", "A" * 20, "A" * 20),
        ("breed", "dog/beagle", "DOG/BEAGLE"),
        ("breed", " dog / beagle ", "DOG/BEAGLE"),
        ("breed", "dog /beagle", "DOG/BEAGLE"),
        ("breed", "dog/ beagle", "DOG/BEAGLE"),
        ("component", " cbc / wbc ", "CBC/WBC"),
        ("choice_value", "pos-neg / pos", "POS-NEG/POS"),
        ("choice_value", "A" * 20 + "/" + "B" * 20, "A" * 20 + "/" + "B" * 20),
    ],
)
def test_a_local_code_is_capitalised_and_trimmed(kind, typed, saved):
    assert local_codes.clean_local_code(kind, typed) == saved


@pytest.mark.parametrize(
    ("kind", "typed"),
    [
        ("breed", "DOG/BEAGLE/X"),  # a second slash
        ("component", "A/B/C"),
        ("species", "DOG/BEAGLE"),  # a slash in a non-compound kind
        ("specimen_type", "A/B"),
        ("test", "A/B"),
        ("unit", "A/B"),
        ("organism", "A/B"),
        ("breed", "DOG"),  # no slash in a compound kind
        ("component", "CBC"),
        ("choice_value", "POS-NEG"),
        ("breed", "/BEAGLE"),  # empty parts
        ("breed", "DOG/"),
        ("breed", " / "),
        ("breed", "/"),
        ("component", "CBC/ "),
        ("species", ""),
        ("species", "   "),
        ("species", "DO G"),  # characters outside A-Z 0-9 _ -
        ("species", "DOG!"),
        ("species", "DOG.1"),
        ("species", "DOG,CAT"),
        ("breed", "DO G/BEAGLE"),
        ("breed", "DOG/BEA GLE"),
        ("species", "DO\nG"),
        ("species", "DO\tG"),
        ("species", "DOG​"),  # zero-width space is not whitespace to strip()
        ("species", "DOé"),
        ("species", "DOÉ"),
        ("species", "DOK"),  # the Kelvin sign
        ("species", "ＤＯＧ"),  # fullwidth capitals
        ("species", "ｄｏｇ"),  # fullwidth lower case
        ("species", "DOG٣"),  # an Arabic-Indic digit
        ("species", "A" * 21),  # over the length of a code
        ("breed", "A" * 21 + "/B"),
        ("breed", "A/" + "B" * 21),
    ],
)
def test_a_form_that_is_not_a_local_code_is_a_validation_error_on_local_code(kind, typed):
    with pytest.raises(ValidationError) as caught:
        local_codes.clean_local_code(kind, typed)
    assert set(caught.value.message_dict) == {"local_code"}


@pytest.mark.parametrize("typed", [None, 5, b"DOG", ["DOG"]], ids=repr)
def test_a_local_code_that_is_not_text_is_a_validation_error_on_local_code(typed):
    with pytest.raises(ValidationError) as caught:
        local_codes.clean_local_code("species", typed)
    assert set(caught.value.message_dict) == {"local_code"}


@pytest.mark.parametrize("kind", [None, "pet", "", "SPECIES", 3], ids=repr)
def test_an_unknown_kind_is_a_validation_error_on_local_kind(kind):
    with pytest.raises(ValidationError) as caught:
        local_codes.clean_local_code(kind, "DOG")
    assert set(caught.value.message_dict) == {"local_kind"}


@pytest.mark.parametrize(
    "typed",
    ["DOſ", "ıD", "DOGı", "Doß", "DOﬁ"],
    ids=["long-s", "dotless-i", "dotless-i-end", "sharp-s", "fi-ligature"],
)
def test_a_non_ascii_letter_is_not_accepted_as_another_ascii_code(typed):
    """str.upper() turns these into ASCII (long s -> S, dotless i -> I, sharp s -> SS, the fi
    ligature -> FI). Typed text that is not written in A-Z must be refused, not read as a
    different code than the one typed."""
    for kind in ("species", "unit"):
        try:
            saved = local_codes.clean_local_code(kind, typed)
        except ValidationError as error:
            assert set(error.message_dict) == {"local_code"}
        else:
            pytest.fail(f"{typed!r} was accepted as {saved!r}")


def test_the_local_form_of_every_record_kind():
    species, breed = make("species", "DOG"), make("breed", "BEAGLE")
    assert local_codes.local_key(species) == (LocalKind.SPECIES, "DOG")
    assert local_codes.local_key(breed) == (LocalKind.BREED, "PBEAGLE/BEAGLE")
    assert local_codes.local_key(make("specimen_type", "SERUM")) == (
        LocalKind.SPECIMEN_TYPE,
        "SERUM",
    )
    assert local_codes.local_key(make("test", "CBC")) == (LocalKind.TEST, "CBC")
    assert local_codes.local_key(make("component", "WBC")) == (LocalKind.COMPONENT, "PWBC/WBC")
    assert local_codes.local_key(make("unit", "MMOL-L")) == (LocalKind.UNIT, "MMOL-L")
    assert local_codes.local_key(make("choice_value", "POS")) == (
        LocalKind.CHOICE_VALUE,
        "PPOS/POS",
    )
    uncoded = Breed.objects.create(species=species, name="Mixed")
    assert local_codes.local_key(uncoded) is None


def test_a_key_of_something_that_is_not_a_record_is_a_type_error():
    with pytest.raises(TypeError):
        local_codes.local_key(object())


# A. code_for ---------------------------------------------------------------------------------


def ask(kind, code, on, system=SYSTEM):
    return selectors.code_for(kind, code, system=system, on=on)


@pytest.mark.parametrize("kind", KINDS)
def test_each_side_of_a_day_boundary_for_every_kind(kind, add_map, day):
    record = make(kind, "B1")
    code = key_of(record)
    start, end = day - timedelta(days=10), day + timedelta(days=10)
    code_map = add_map(local_kind=kind, local_code=code, valid_from=start, valid_to=end)
    assert ask(kind, code, start - timedelta(days=1)) is None
    assert ask(kind, code, start) == code_map
    assert ask(kind, code, end - timedelta(days=1)) == code_map
    assert ask(kind, code, end) is None
    assert selectors.code_for_record(record, system=SYSTEM, on=start) == code_map
    assert selectors.code_for_record(record, system=SYSTEM, on=end) is None


def test_an_open_end_is_in_use_on_every_later_day(add_map, day):
    code_map = add_map(valid_from=day)
    assert ask("species", "DOG", day - timedelta(days=1)) is None
    assert ask("species", "DOG", day) == code_map
    assert ask("species", "DOG", date(2999, 12, 31)) == code_map


@pytest.mark.parametrize(
    "on",
    [datetime(2030, 1, 1, 12, 0), "2030-01-01", 20300101, None, 1.5, True, b"2030-01-01"],
    ids=repr,
)
def test_a_day_that_is_not_a_date_is_a_type_error(add_map, on):
    add_map()
    with pytest.raises(TypeError):
        selectors.code_for("species", "DOG", system=SYSTEM, on=on)


def test_a_datetime_that_is_midnight_is_still_not_a_day(add_map, day):
    add_map()
    with pytest.raises(TypeError):
        selectors.code_for(
            "species", "DOG", system=SYSTEM, on=datetime(day.year, day.month, day.day)
        )


@pytest.mark.parametrize("kind", ["pet", "", None, "Species", 5], ids=repr)
def test_an_unknown_kind_raises(day, kind):
    with pytest.raises((ValueError, ValidationError, KeyError)):
        selectors.code_for(kind, "DOG", system=SYSTEM, on=day)


@pytest.mark.parametrize(
    "spelling",
    [
        "Example terms",
        "EXAMPLE TERMS",
        "example terms",
        "  Example terms  ",
        "Example    terms",
        " eXaMpLe   tErMs ",
    ],
)
def test_the_system_is_compared_without_case_or_spacing(add_map, day, spelling):
    code_map = add_map()
    assert ask("species", "DOG", day, system=spelling) == code_map


@pytest.mark.parametrize("spelling", ["Example term", "Exampleterms", "Example terms 2", "Ex"])
def test_a_different_system_is_not_matched(add_map, day, spelling):
    add_map()
    assert ask("species", "DOG", day, system=spelling) is None


def test_a_map_of_a_record_that_does_not_exist_yet_is_returned(add_map, day):
    code_map = add_map(local_code="LATER")
    assert not Species.objects.filter(code="LATER").exists()
    assert ask("species", "LATER", day) == code_map
    make("species", "LATER")
    assert ask("species", "LATER", day) == code_map


def test_a_map_of_a_retired_record_is_returned(add_map, day):
    make("species", "OLDSP", active=False)
    code_map = add_map(local_code="OLDSP")
    assert ask("species", "OLDSP", day) == code_map


def test_a_renamed_record_still_finds_its_map(add_map, day):
    dog = make("species", "DOG")
    code_map = add_map()
    dog.common_name = "Domestic dog"
    dog.save()
    assert selectors.code_for_record(dog, system=SYSTEM, on=day) == code_map
    assert ask("species", "DOG", day) == code_map


@pytest.mark.parametrize("kind", KINDS)
def test_code_for_record_is_code_for_the_key_of_the_record(kind, add_map, day):
    record = make(kind, "R1")
    other = make(kind, "R2")
    code_map = add_map(local_kind=kind, local_code=key_of(record))
    assert selectors.code_for_record(record, system=SYSTEM, on=day) == code_map
    assert selectors.code_for_record(other, system=SYSTEM, on=day) is None
    assert ask(*local_codes.local_key(record), day) == code_map
    # A map of another kind with the same local code is not this record's map.
    assert selectors.code_for_record(record, system="Other terms", on=day) is None


def test_a_breed_without_a_code_has_no_map(add_map, day):
    dog = make("species", "DOG")
    uncoded = Breed.objects.create(species=dog, name="Mixed")
    assert selectors.code_for_record(uncoded, system=SYSTEM, on=day) is None


def test_a_breed_with_a_code_finds_its_map_and_the_same_code_in_another_species_does_not(
    add_map, day
):
    dog = make("species", "DOG")
    cat = make("species", "CAT")
    beagle = Breed.objects.create(species=dog, name="Beagle", code="BEAGLE")
    other = Breed.objects.create(species=cat, name="Beagle", code="BEAGLE")
    code_map = add_map(local_kind="breed", local_code="DOG/BEAGLE")
    assert selectors.code_for_record(beagle, system=SYSTEM, on=day) == code_map
    assert selectors.code_for_record(other, system=SYSTEM, on=day) is None


def test_a_component_of_a_retired_test_still_finds_its_map(add_map, day):
    component = make("component", "WBC")
    code_map = add_map(local_kind="component", local_code=key_of(component))
    component.test.is_active = False
    component.test.save()
    component.refresh_from_db()
    assert selectors.code_for_record(component, system=SYSTEM, on=day) == code_map


def test_a_retired_choice_value_of_a_retired_list_still_finds_its_map(add_map, day):
    value = make("choice_value", "POS", active=False, parent_active=False)
    code_map = add_map(local_kind="choice_value", local_code=key_of(value))
    assert selectors.code_for_record(value, system=SYSTEM, on=day) == code_map


def test_code_for_record_refuses_what_is_not_a_record(day):
    with pytest.raises(TypeError):
        selectors.code_for_record(object(), system=SYSTEM, on=day)


def test_code_for_record_refuses_a_day_that_is_not_a_date_even_for_an_uncoded_breed(day):
    dog = make("species", "DOG")
    uncoded = Breed.objects.create(species=dog, name="Mixed")
    # An uncoded breed has no map; whether a bad `on` is also refused is not pinned, only that
    # nothing but a TypeError or None can come back.
    try:
        assert selectors.code_for_record(uncoded, system=SYSTEM, on="2030-01-01") is None
    except TypeError:
        pass


# B. Not yet mapped: the selector -------------------------------------------------------------


def build_world(kind, add_map, keeper, day):
    """One record of `kind` per situation, named by what has happened to its maps. Returns
    {name: local code}."""
    codes = {}

    def record(name, **kw):
        codes[name] = key_of(make(kind, name, **kw))
        return codes[name]

    def mapped(name, **kw):
        kw.setdefault("code", f"EX-{len(codes):04d}")
        return add_map(local_kind=kind, local_code=codes[name], **kw)

    for name in ("NEVER", "CURRENT", "FUTURE", "ENDED", "ENDTODAY", "WITHDRAWN", "OTHER"):
        record(name)
    for name in ("OTHEREND", "CASEY", "ENDEDCUR"):
        record(name)
    record("RETIRED", active=False)
    if kind in COMPOUND:
        record("PARENTOLD", parent_active=False)
    mapped("CURRENT", valid_from=day - timedelta(days=5))
    mapped("FUTURE", valid_from=day + timedelta(days=5))
    mapped("ENDED", valid_from=day - timedelta(days=30), valid_to=day - timedelta(days=1))
    mapped("ENDTODAY", valid_from=day - timedelta(days=30), valid_to=day)
    withdrawn = mapped("WITHDRAWN", valid_from=day + timedelta(days=5))
    services.update_map(
        actor=keeper,
        map_id=withdrawn.pk,
        expected_revision=withdrawn.revision,
        reason="withdrawn before it applied",
        valid_to=withdrawn.valid_from,
    )
    mapped("OTHER", system="Other terms", valid_from=day - timedelta(days=5))
    mapped(
        "OTHEREND",
        system="Other terms",
        valid_from=day - timedelta(days=50),
        valid_to=day - timedelta(days=5),
    )
    mapped("CASEY", system="Example  TERMS", valid_from=day - timedelta(days=5))
    mapped("ENDEDCUR", valid_from=day - timedelta(days=60), valid_to=day - timedelta(days=30))
    mapped("ENDEDCUR", valid_from=day - timedelta(days=30), code="EX-7777")
    return codes


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("spelling", [SYSTEM, "EXAMPLE   TERMS", "  example terms "])
def test_unmapped_per_kind_and_system(kind, spelling, add_map, keeper, day):
    codes = build_world(kind, add_map, keeper, day)
    found = listing(asked(kind, system=spelling))
    expected = {
        codes["NEVER"]: "never",
        codes["ENDED"]: "ended",
        codes["ENDTODAY"]: "ended",
        codes["OTHER"]: "never",  # a map in another system does not count
        codes["OTHEREND"]: "never",  # and an ended map in another system is no history here
    }
    withdrawn = found.pop(codes["WITHDRAWN"], None)
    assert withdrawn in ("never", "ended"), "a map that never applied does not count as mapped"
    assert found == expected
    for name in ("CURRENT", "FUTURE", "CASEY", "ENDEDCUR", "RETIRED", "PARENTOLD"):
        assert codes.get(name) not in found


@pytest.mark.parametrize("kind", KINDS)
def test_include_retired_adds_the_retired_records_and_those_of_retired_parents(
    kind, add_map, keeper, day
):
    codes = build_world(kind, add_map, keeper, day)
    default = listing(asked(kind))
    everything = listing(asked(kind, include_retired=True))
    assert set(default) < set(everything)
    added = set(everything) - set(default)
    expected = {codes["RETIRED"]} | ({codes["PARENTOLD"]} if kind in COMPOUND else set())
    assert added == expected
    assert everything[codes["RETIRED"]] == "never"
    assert {c: w for c, w in everything.items() if c in default} == default


@pytest.mark.parametrize("kind", KINDS)
def test_a_record_that_is_mapped_in_its_own_right_is_not_listed_when_retired(kind, add_map, day):
    record = make(kind, "GONE", active=False)
    add_map(local_kind=kind, local_code=key_of(record))
    assert asked(kind, include_retired=True) == []
    assert asked(kind) == []


@pytest.mark.parametrize("kind", KINDS)
def test_nothing_is_listed_without_records(kind):
    assert asked(kind) == []
    assert asked(kind, include_retired=True) == []


def test_unmapped_follows_the_day_asked(add_map, day):
    make("species", "DOG")
    start, end = day - timedelta(days=10), day + timedelta(days=10)
    add_map(valid_from=start, valid_to=end)
    for on, expected in (
        (start - timedelta(days=1), {}),  # starts later than that day: counts as mapped
        (start, {}),
        (end - timedelta(days=1), {}),
        (end, {"DOG": "ended"}),
        (end + timedelta(days=1), {"DOG": "ended"}),
    ):
        assert listing(asked("species", day=on)) == expected, on


def test_a_system_only_differing_by_case_is_the_same_system(add_map, keeper, day):
    make("species", "DOG")
    add_map(system="Example terms")
    assert asked("species", system="EXAMPLE TERMS") == []
    assert listing(asked("species", system="Example terms 2")) == {"DOG": "never"}


@pytest.mark.parametrize("flag", [1, 0, "yes", "", None, [], "False"], ids=repr)
def test_unmapped_include_retired_is_a_real_bool(flag):
    with pytest.raises(TypeError):
        asked("species", include_retired=flag)


def test_unmapped_of_organisms_is_empty_not_an_error(add_map):
    add_map(local_kind="organism", local_code="ECOLI")
    assert asked("organism") == []


def test_unmapped_of_an_unknown_kind_raises():
    with pytest.raises(ValueError):
        asked("pet")


def test_a_breed_without_a_code_is_listed_with_no_code(add_map, day):
    dog = make("species", "DOG")
    Breed.objects.create(species=dog, name="Mixed")
    Breed.objects.create(species=dog, name="Unknown")
    Breed.objects.create(species=dog, name="Retired mix", is_active=False)
    Breed.objects.create(species=dog, name="Beagle", code="BEAGLE")
    found = asked("breed")
    assert sorted((i.record.local_code, i.why) for i in found) == [
        ("", "no_code"),
        ("", "no_code"),
        ("DOG/BEAGLE", "never"),
    ]
    with_retired = asked("breed", include_retired=True)
    assert sorted(i.why for i in with_retired) == ["never", "no_code", "no_code", "no_code"]


def test_a_breed_counts_as_active_only_with_an_active_species(add_map, day):
    old = make("species", "OLD", active=False)
    Breed.objects.create(species=old, name="Orphan", code="ORPHAN", is_active=True)
    assert asked("breed") == []
    assert listing(asked("breed", include_retired=True)) == {"OLD/ORPHAN": "never"}


# B. Not yet mapped: the page -----------------------------------------------------------------


@pytest.fixture
def signed_in(client, keeper):
    client.force_login(keeper)
    return client


def visit(client, kind, system=SYSTEM, **extra):
    response = client.get(UNMAPPED, {"kind": kind, "system": system, **extra})
    assert response.status_code == 200
    return response


def shown(response):
    return {row.record.local_code: row.why for row in response.context["rows"]}


def map_links(response):
    found = []
    for part in text(response).split('href="')[1:]:
        href = html.unescape(part.split('"', 1)[0])
        if href.startswith(CREATE + "?"):
            found.append({k: v[0] for k, v in parse_qs(urlsplit(href).query).items()})
    return found


@pytest.mark.parametrize("kind", KINDS)
def test_the_page_agrees_with_the_selector_for_every_kind(kind, signed_in, add_map, keeper, day):
    codes = build_world(kind, add_map, keeper, day)
    for extra in ({}, {"retired": "on"}):
        response = visit(signed_in, kind, **extra)
        assert shown(response) == listing(asked(kind, include_retired=bool(extra)))
        assert [
            (link["kind"], link["local_code"], link["system"]) for link in map_links(response)
        ] == [(kind, row.record.local_code, SYSTEM) for row in response.context["rows"]]
        body = html.unescape(content(response))
        for code in shown(response):
            assert code in body
    assert codes["CURRENT"] not in shown(visit(signed_in, kind))


def test_the_page_lists_an_uncoded_breed_without_a_map_link(signed_in, add_map, day):
    dog = make("species", "DOG")
    Breed.objects.create(species=dog, name="Mixed")
    Breed.objects.create(species=dog, name="Beagle", code="BEAGLE")
    response = visit(signed_in, "breed")
    assert sorted(shown(response).items()) == [("", "no_code"), ("DOG/BEAGLE", "never")]
    assert [link["local_code"] for link in map_links(response)] == ["DOG/BEAGLE"]
    body = html.unescape(content(response))
    assert "Give the breed a code" in body
    assert "Mixed" in body


def test_the_link_carries_a_compound_code_and_the_system_whole(signed_in, add_map, day):
    dog = make("species", "DOG")
    Breed.objects.create(species=dog, name="Beagle", code="BEAGLE")
    system = "Example terms & more; q=1"
    response = visit(signed_in, "breed", system=system)
    assert map_links(response) == [{"kind": "breed", "local_code": "DOG/BEAGLE", "system": system}]


@pytest.mark.parametrize(
    "system",
    [
        'A&B<script>x</script>"q"',
        '"><img src=x onerror=alert(1)>',
        "<i>x</i> & 'y'",
    ],
)
def test_a_system_with_markup_is_escaped_and_the_link_survives(signed_in, system):
    make("species", "DOG")
    response = visit(signed_in, "species", system=system)
    raw = text(response)
    assert "<script>x</script>" not in raw
    assert "<img src=x" not in raw
    assert "<i>x</i>" not in raw
    # The text of the page says the system as typed (after the page's own unescaping) ...
    assert html.unescape(content(response)).count(services.system_name(system)) >= 1
    # ... and the Map link hands the same system on, however it is encoded.
    assert [link["system"] for link in map_links(response)] == [services.system_name(system)]
    for href in re.findall(r'href="([^"]*terminology[^"]*)"', raw):
        assert "<" not in href and '"' not in href


def test_the_page_escapes_a_record_name(signed_in):
    Species.objects.create(code="DOG", common_name="<b>Dog</b>", group=TaxonomicGroup.CANINE)
    raw = text(visit(signed_in, "species"))
    assert "<b>Dog</b>" not in raw
    assert "&lt;b&gt;Dog&lt;/b&gt;" in raw


# B. Query counts and locks -------------------------------------------------------------------


def fill(kind, start, stop, add_map):
    for i in range(start, stop):
        record = make(kind, f"R{i:03d}", active=i % 7 != 0, parent_active=i % 11 != 0)
        if i % 3 == 0:
            add_map(local_kind=kind, local_code=key_of(record), code=f"EX-{i:04d}")
        if kind == "breed" and i % 5 == 0:
            Breed.objects.create(species=record.species, name=f"Uncoded {i}")


def count(function):
    with CaptureQueriesContext(connection) as captured:
        function()
    return len(captured)


@pytest.mark.parametrize("kind", KINDS)
def test_the_queries_of_the_selector_and_the_page_do_not_grow_with_the_rows(
    kind, signed_in, add_map
):
    def measure():
        return {
            "unmapped": count(lambda: asked(kind)),
            "unmapped retired": count(lambda: asked(kind, include_retired=True)),
            "page": count(lambda: visit(signed_in, kind)),
            "page retired": count(lambda: visit(signed_in, kind, retired="on")),
        }

    fill(kind, 1, 4, add_map)
    visit(signed_in, kind)  # whatever a first visit reads once
    few = measure()
    fill(kind, 4, 31, add_map)
    many = measure()
    assert len(asked(kind, include_retired=True)) > 15
    assert few == many


@pytest.mark.parametrize("kind", KINDS)
def test_reading_takes_no_lock(kind, signed_in, add_map):
    fill(kind, 1, 8, add_map)
    for page, function in (
        (False, lambda: asked(kind)),
        (False, lambda: asked(kind, include_retired=True)),
        (True, lambda: visit(signed_in, kind)),
        (True, lambda: visit(signed_in, kind, retired="on")),
    ):
        with CaptureQueriesContext(connection) as captured:
            function()
        assert captured.captured_queries
        for query in captured.captured_queries:
            if page and (
                "accounts_accountsession" in query["sql"]
                or "pg_advisory_xact_lock(19557," in query["sql"]
            ):
                # The page's own bookkeeping of the signed-in account (its session row, its
                # preference lock): per account, never a laboratory record.
                continue
            assert not LOCK.search(query["sql"]), query["sql"]


def test_the_page_never_writes(signed_in, add_map):
    fill("species", 1, 6, add_map)
    visit(signed_in, "species")
    with CaptureQueriesContext(connection) as captured:
        visit(signed_in, "species")
    writes = [
        q["sql"]
        for q in captured.captured_queries
        if q["sql"].lstrip().upper().startswith(("INSERT", "UPDATE", "DELETE"))
    ]
    assert not [w for w in writes if "django_session" not in w], writes


@pytest.mark.django_db(transaction=True)
def test_a_row_lock_held_elsewhere_does_not_hold_back_the_list_or_the_page(keeper):
    for kind in KINDS:
        make(kind, "LOCKED")
    held, release = threading.Event(), threading.Event()
    models = (Species, Breed, SpecimenType, Test, Component, Unit, ChoiceValue)

    def holder():
        try:
            with transaction.atomic():
                for model in models:
                    list(model.objects.select_for_update())
                held.set()
                release.wait(30)
        finally:
            held.set()
            connections.close_all()

    def reader():
        try:
            for kind in KINDS:
                found = asked(kind)
                assert found and {i.why for i in found} == {"never"}
            client = Client()
            client.force_login(keeper)
            for kind in KINDS:
                assert visit(client, kind).status_code == 200
            return True
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        lock_holder = pool.submit(holder)
        try:
            assert held.wait(15)
            finished = pool.submit(reader).result(timeout=20)
        finally:
            release.set()
            lock_holder.result(timeout=30)
    assert finished is True


# C. The additive selectors -------------------------------------------------------------------

EVERY = [
    (animal_selectors.every_species, "species"),
    (animal_selectors.every_breed, "breed"),
    (catalog_selectors.every_specimen_type, "specimen_type"),
    (catalog_selectors.every_unit, "unit"),
    (catalog_selectors.every_test, "test"),
    (catalog_selectors.every_component, "component"),
    (catalog_selectors.every_choice_value, "choice_value"),
]


@pytest.mark.parametrize(("every", "kind"), EVERY, ids=[kind for _, kind in EVERY])
@pytest.mark.parametrize("flag", [1, 0, "yes", "", None, "True"], ids=repr)
def test_every_selector_wants_a_real_bool(every, kind, flag):
    with pytest.raises(TypeError):
        every(include_retired=flag)


@pytest.mark.parametrize(("every", "kind"), EVERY, ids=[kind for _, kind in EVERY])
def test_every_selector_takes_the_flag_by_keyword_only(every, kind):
    with pytest.raises(TypeError):
        every(True)


@pytest.mark.parametrize(("every", "kind"), EVERY, ids=[kind for _, kind in EVERY])
def test_every_selector_is_active_only_by_default_and_everything_with_retired(every, kind):
    active = make(kind, "ACTIVE")
    retired = make(kind, "RETIRED", active=False)
    assert [r.pk for r in every()] == [active.pk]
    assert [r.pk for r in every(include_retired=False)] == [active.pk]
    assert {r.pk for r in every(include_retired=True)} == {active.pk, retired.pk}


@pytest.mark.parametrize("kind", COMPOUND)
def test_a_compound_record_is_active_only_with_its_parent(kind):
    both = make(kind, "BOTH")
    old_parent = make(kind, "OLDPARENT", parent_active=False)
    retired = make(kind, "RETIRED", active=False)
    both_retired = make(kind, "NEITHER", active=False, parent_active=False)
    every = dict((k, e) for e, k in EVERY)[kind]
    assert [r.pk for r in every()] == [both.pk]
    assert {r.pk for r in every(include_retired=True)} == {
        both.pk,
        old_parent.pk,
        retired.pk,
        both_retired.pk,
    }


@pytest.mark.parametrize(
    ("every", "kind"),
    [item for item in EVERY if item[1] in ("species", "specimen_type", "unit", "test")],
)
def test_the_simple_lists_are_in_code_order(every, kind):
    for code in ("ZULU", "ALFA", "MIKE", "BRAVO"):
        make(kind, code)
    make(kind, "OSCAR", active=False)
    assert [r.code for r in every()] == ["ALFA", "BRAVO", "MIKE", "ZULU"]
    assert [r.code for r in every(include_retired=True)] == [
        "ALFA",
        "BRAVO",
        "MIKE",
        "OSCAR",
        "ZULU",
    ]


def test_breeds_are_in_species_code_then_breed_name_order_with_the_species_read_along(
    django_assert_num_queries,
):
    dog = make("species", "DOG")
    cat = make("species", "CAT")
    for species, name, code in (
        (dog, "Whippet", "A"),
        (cat, "Siamese", "Z"),
        (dog, "Beagle", "Y"),
        (cat, "Birman", "B"),
        (dog, "Collie", ""),
    ):
        Breed.objects.create(species=species, name=name, code=code)
    old = make("species", "ANT", active=False)
    Breed.objects.create(species=old, name="Zebra", code="ZED")
    expected = ["Birman", "Siamese", "Beagle", "Collie", "Whippet"]
    with django_assert_num_queries(1):
        found = animal_selectors.every_breed()
        assert [b.name for b in found] == expected
        assert [b.species.code for b in found] == ["CAT", "CAT", "DOG", "DOG", "DOG"]
    with django_assert_num_queries(1):
        found = animal_selectors.every_breed(include_retired=True)
        assert [b.name for b in found] == ["Zebra", *expected]
        assert [b.species.code for b in found][0] == "ANT"


def test_components_are_in_test_code_then_component_code_order_with_the_test_read_along(
    django_assert_num_queries,
):
    section = _section()
    tests = {
        code: Test.objects.create(code=code, name=f"Test {code}", section=section)
        for code in ("TB", "TA")
    }
    old = Test.objects.create(code="TO", name="Old", section=section, is_active=False)
    for test, code, order in ((tests["TB"], "A", 1), (tests["TA"], "Z", 1), (tests["TA"], "B", 9)):
        Component.objects.create(
            test=test, code=code, name=f"C {test.code}{code}", kind=ResultKind.TEXT, order=order
        )
    Component.objects.create(test=old, code="C", name="Old c", kind=ResultKind.TEXT, order=1)
    with django_assert_num_queries(1):
        found = catalog_selectors.every_component()
        assert [(c.test.code, c.code) for c in found] == [("TA", "B"), ("TA", "Z"), ("TB", "A")]
    with django_assert_num_queries(1):
        found = catalog_selectors.every_component(include_retired=True)
        assert [(c.test.code, c.code) for c in found] == [
            ("TA", "B"),
            ("TA", "Z"),
            ("TB", "A"),
            ("TO", "C"),
        ]


def test_choice_values_are_in_list_code_then_value_code_order_with_the_list_read_along(
    django_assert_num_queries,
):
    lists = {
        code: ChoiceList.objects.create(code=code, name=f"List {code}") for code in ("LB", "LA")
    }
    old = ChoiceList.objects.create(code="LO", name="Old list", is_active=False)
    for choice_list, code, order in (
        (lists["LB"], "A", 1),
        (lists["LA"], "Z", 1),
        (lists["LA"], "B", 9),
    ):
        ChoiceValue.objects.create(
            choice_list=choice_list, code=code, label=f"V{code}", order=order
        )
    ChoiceValue.objects.create(choice_list=old, code="C", label="Old", order=1)
    with django_assert_num_queries(1):
        found = catalog_selectors.every_choice_value()
        assert [(v.choice_list.code, v.code) for v in found] == [
            ("LA", "B"),
            ("LA", "Z"),
            ("LB", "A"),
        ]
    with django_assert_num_queries(1):
        found = catalog_selectors.every_choice_value(include_retired=True)
        assert [(v.choice_list.code, v.code) for v in found][-1] == ("LO", "C")


def test_the_every_selectors_are_lazy_reads_that_take_no_lock():
    for every, kind in EVERY:
        make(kind, "X1")
        sql = str(every(include_retired=True).query)
        assert not LOCK.search(sql), sql


# C. The announcement wording -----------------------------------------------------------------


@pytest.mark.usefixtures("before_turnaround_announcement")
def test_the_seed_announces_the_supervisor_with_the_exact_new_ending():
    from core.management.commands.seed_demo import ANNOUNCED_ACCOUNTS

    summary = dict(ANNOUNCED_ACCOUNTS)["demo_supervisor"]
    # The supervisor also records specimens and keeps their rejection reasons.
    assert summary == (
        "laboratory supervisor: client organizations, sites, contacts, portal access, animals, "
        "specimens and their rejection reasons, species, breeds, sections, specimen types, "
        "units, tests, choice lists, accessions and code maps"
    )
    assert summary.endswith("units, tests, choice lists, accessions and code maps")
    assert "units, tests and choice lists" not in summary
