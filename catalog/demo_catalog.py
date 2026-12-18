"""Demonstration seed for the test catalog (catalog.seed.seed_records runs it), written through the
audited services as the demonstration's laboratory supervisor. The product ships no tests or choice
lists: they are the laboratory's own, and these show what a small catalog looks like. A few tests
across sections, with numeric, choice and text components, some offered for every species and some
for named ones; one test, one component and one choice value retired; one test changed after it
was added, so that its earlier revision is kept. Each test is added in its own savepoint, as the
animals seed adds its examples: one the laboratory's own lists refuse (a starter species, section,
specimen type or unit it names retired, renamed or missing) is skipped and leaves nothing behind.
Components name their units by the symbol a report prints (catalog.units.unit_for_symbol refuses
one the laboratory has not added).
"""

from django.core.exceptions import ValidationError
from django.db import transaction

from accounts.models import User
from animals.models import Species

from .choice_lists import add_choice_value, create_choice_list, update_choice_value
from .demo_methods import example_clock
from .lab_tests import add_component, create_test, update_component, update_test
from .models import ChoiceList, ResultKind, Section, SpecimenType, Test
from .units import unit_for_symbol

SEED_ACTOR = "demo_supervisor"
REASON = "Demonstration seed"
N, C, T = ResultKind.NUMERIC, ResultKind.CHOICE, ResultKind.TEXT

# (code, name, values as (code, label, abnormal))
DEMO_CHOICE_LISTS = (
    ("POS-NEG", "Negative or positive", (("NEG", "Negative", False), ("POS", "Positive", True))),
    (
        "PCR",
        "PCR detection",
        (
            ("ND", "Not detected", False),
            ("DET", "Detected", True),
            ("INC", "Inconclusive", False),
        ),
    ),
    (
        "DIPSTICK",
        "Dipstick grade",
        (
            ("NEG", "Negative", False),
            ("TRACE", "Trace", False),
            ("1PLUS", "1+", True),
            ("2PLUS", "2+", True),
            ("3PLUS", "3+", True),
            ("4PLUS", "4+", True),
        ),
    ),
    (
        "OVA",
        "Parasite ova seen",
        (
            ("NONE", "None seen", False),
            ("FEW", "Few", True),
            ("MODERATE", "Moderate", True),
            ("MANY", "Many", True),
        ),
    ),
)
# (list code, value code, reason): values the seed retires after adding them.
RETIRED_VALUES = (("DIPSTICK", "4PLUS", "Demonstration seed: the strips read in use stop at 3+"),)

# Components as (code, name, kind, unit symbol or choice list code, decimal places).
DEMO_TESTS = (
    {
        "code": "CBC",
        "name": "Complete blood count",
        "section": "CLINPATH",
        "species": ("DOG", "CAT"),
        "specimen_types": ("WB-EDTA",),
        "turnaround": "1 business day",
        "submitter_note": "Fill the tube to the line and keep it cold. Do not freeze. Send two air-"
        "dried blood films with the tube.",
        "components": (
            ("WBC", "White blood cells", N, "×10³/µL", 2),
            ("RBC", "Red blood cells", N, "×10⁶/µL", 2),
            ("HGB", "Hemoglobin", N, "g/dL", 1),
            ("HCT", "Hematocrit", N, "%", 1),
            ("MCV", "Mean cell volume", N, "fL", 1),
            ("PLT", "Platelets", N, "×10³/µL", 0),
            ("BANDS", "Band neutrophils", N, "×10³/µL", 2),
            ("FILM", "Blood film comment", T, None, None),
        ),
    },
    {
        "code": "CHEM",
        "name": "Chemistry profile",
        "section": "CLINPATH",
        "species": ("DOG", "CAT"),
        "specimen_types": ("SERUM",),
        "turnaround": "1 business day",
        "submitter_note": "Separate the serum within an hour of collection. A hemolysed sample "
        "may be reported with a comment.",
        "components": (
            ("GLU", "Glucose", N, "mg/dL", 0),
            ("BUN", "Urea nitrogen", N, "mg/dL", 0),
            ("CREA", "Creatinine", N, "mg/dL", 1),
            ("ALT", "Alanine aminotransferase", N, "U/L", 0),
            ("ALP", "Alkaline phosphatase", N, "U/L", 0),
            ("TP", "Total protein", N, "g/dL", 1),
            ("ALB", "Albumin", N, "g/dL", 1),
            ("K", "Potassium", N, "mmol/L", 1),
        ),
    },
    {
        "code": "BILE-ACIDS",
        "name": "Bile acids, before and after a meal",
        "section": "CLINPATH",
        "species": (),
        "specimen_types": ("SERUM",),
        "turnaround": "1 to 2 business days",
        "submitter_note": "Two tubes: one after a 12-hour fast and one two hours after a meal. "
        "Label each with the time it was drawn.",
        "components": (
            ("PRE", "Bile acids, fasting", N, "µmol/L", 1),
            ("POST", "Bile acids, after a meal", N, "µmol/L", 1),
        ),
    },
    {
        "code": "UA",
        "name": "Urinalysis",
        "section": "CLINPATH",
        "species": (),
        "specimen_types": ("URINE",),
        "turnaround": "1 business day",
        "submitter_note": "At least 5 mL in a sterile cup, refrigerated. Say how it was collected.",
        "components": (
            ("USG", "Specific gravity", N, None, 3),
            ("PH", "pH", N, None, 1),
            ("PROT", "Protein (dipstick)", C, "DIPSTICK", None),
            ("GLU-UA", "Glucose (dipstick)", C, "DIPSTICK", None),
            ("SEDIMENT", "Sediment", T, None, None),
        ),
    },
    {
        "code": "HW-AG",
        "name": "Heartworm antigen",
        "section": "SEROLOGY",
        "species": ("DOG",),
        "specimen_types": ("SERUM", "WB-EDTA"),
        "turnaround": "2 business days",
        "submitter_note": "",
        "components": (("HW-AG", "Heartworm antigen", C, "POS-NEG", None),),
    },
    {
        "code": "BVDV-PCR",
        "name": "Bovine viral diarrhea virus PCR",
        "section": "MOLDX",
        "species": ("CATTLE",),
        "specimen_types": ("WB-EDTA", "SERUM"),
        "turnaround": "3 to 5 business days",
        "submitter_note": "Whole blood or serum from one animal. Pooled samples are not accepted "
        "for this test.",
        "components": (
            ("BVDV", "BVDV RNA", C, "PCR", None),
            ("BVDV-NOTE", "Interpretive comment", T, None, None),
        ),
    },
    {
        "code": "FEC-FLOT",
        "name": "Fecal flotation",
        "section": "PARASIT",
        "species": (),
        "specimen_types": ("FECES",),
        "turnaround": "1 to 2 business days",
        "submitter_note": "At least 5 g of fresh feces, refrigerated, in a leak-proof cup.",
        "components": (
            ("OVA", "Parasite ova", C, "OVA", None),
            ("ORGANISMS", "Organisms identified", T, None, None),
        ),
    },
    {
        "code": "HISTO-1",
        "name": "Histopathology, one site",
        "section": "HISTO",
        "species": (),
        "specimen_types": ("TISSUE-FF",),
        "turnaround": "3 to 5 business days",
        "submitter_note": "Fix in ten times the tissue's volume of 10% neutral buffered formalin.",
        "components": (
            ("DX", "Diagnosis", T, None, None),
            ("COMMENT", "Comment", T, None, None),
        ),
    },
    {
        "code": "FEC-SMEAR",
        "name": "Direct fecal smear",
        "section": "PARASIT",
        "species": (),
        "specimen_types": ("FECES",),
        "turnaround": "1 business day",
        "submitter_note": "",
        "components": (("SMEAR", "Smear findings", T, None, None),),
    },
)
# Changes after the tests are added, each keeping the earlier revision.
# (test code, component code or None, changes, reason)
CHANGES = (
    ("CBC", "BANDS", {"is_active": False}, "Demonstration seed: reported in the film comment"),
    (
        "CHEM",
        None,
        {"turnaround": "Same day for samples received by 10 a.m.; else 1 business day"},
        "Demonstration seed: second analyser in service",
    ),
    (
        "FEC-SMEAR",
        None,
        {"is_active": False},
        "Demonstration seed: replaced by Fecal flotation",
    ),
)


def seed_test_catalog(ctx):
    """Create the demonstration's choice lists and tests once, when none exists. Reads the
    sections, specimen types and units by code (the catalog's setup seed adds them) and the
    starter species."""
    if Test.objects.exists() or ChoiceList.objects.exists():
        return
    actor = User.objects.get(username=SEED_ACTOR)
    lists = {}
    for code, name, values in DEMO_CHOICE_LISTS:
        choice_list = create_choice_list(actor=actor, code=code, name=name, reason=REASON)
        lists[code] = choice_list
        for value_code, label, abnormal in values:
            add_choice_value(
                actor=actor,
                choice_list_id=choice_list.pk,
                code=value_code,
                label=label,
                abnormal=abnormal,
                reason=REASON,
            )
    for list_code, value_code, reason in RETIRED_VALUES:
        value = lists[list_code].values.get(code=value_code)
        update_choice_value(
            actor=actor,
            choice_value_id=value.pk,
            expected_revision=value.revision,
            reason=reason,
            is_active=False,
        )

    sections = {section.code: section for section in Section.objects.all()}
    specimen_types = {kind.code: kind for kind in SpecimenType.objects.all()}
    species = {animal.code: animal for animal in Species.objects.all()}
    tests = {}
    for spec in DEMO_TESTS:
        with example_clock(ctx, spec["code"]):
            test = _example(
                lambda spec=spec: _add_test(actor, spec, lists, sections, specimen_types, species)
            )
        if test is not None:
            tests[test.code] = test
    for test_code, component_code, changes, reason in CHANGES:
        if test_code in tests:
            _example(
                lambda test_code=test_code, component_code=component_code, changes=changes,
                reason=reason: _change(actor, tests, test_code, component_code, changes, reason)
            )  # fmt: skip
    ctx.created["catalog_tests"] = {
        code: Test.objects.get(pk=test.pk) for code, test in tests.items()
    }


def _example(step):
    """Run one example in its own savepoint, as the animals seed does: its result, or None when
    the laboratory's own lists refuse it (a starter species, section, specimen type or unit it
    names retired, renamed or missing), which leaves nothing of it behind."""
    try:
        with transaction.atomic():
            return step()
    except ValidationError, KeyError:
        return None


def _add_test(actor, spec, lists, sections, specimen_types, species):
    """One demonstration test with its components."""
    test = create_test(
        actor=actor,
        code=spec["code"],
        name=spec["name"],
        section=sections[spec["section"]],
        species=[species[code] for code in spec["species"]],
        specimen_types=[specimen_types[code] for code in spec["specimen_types"]],
        turnaround=spec["turnaround"],
        submitter_note=spec["submitter_note"],
        reason=REASON,
    )
    for code, name, kind, detail, decimals in spec["components"]:
        add_component(
            actor=actor,
            test_id=test.pk,
            code=code,
            name=name,
            kind=kind,
            unit=unit_for_symbol(detail) if kind == N and detail else None,
            decimals=decimals,
            choice_list=lists[detail] if kind == C else None,
            reason=REASON,
        )
    return test


def _change(actor, tests, test_code, component_code, changes, reason):
    """One change made after the tests are added, keeping the earlier revision."""
    test = Test.objects.get(pk=tests[test_code].pk)
    if component_code is None:
        tests[test_code] = update_test(
            actor=actor,
            test_id=test.pk,
            expected_revision=test.revision,
            reason=reason,
            **changes,
        )
    else:
        component = test.components.get(code=component_code)
        update_component(
            actor=actor,
            component_id=component.pk,
            expected_revision=component.revision,
            reason=reason,
            **changes,
        )
