"""Demonstration seed for sections, specimen types and units (core.seeding), written through the
audited services as the demonstration's laboratory supervisor. The product ships none of these
(setup_lab loads none): they are the laboratory's own lists, and these show what one looks like,
with one record of each kind retired. The units carry no UCUM codes: the laboratory fills that
column (roadmap open decision 8).
"""

from accounts.models import User

from .models import Coolant, Section, SpecimenType, Unit
from .services import (
    create_section,
    create_specimen_type,
    create_unit,
    update_section,
    update_specimen_type,
    update_unit,
)

# The staff account the seed acts as, and the one that leads the demonstration's sections.
SEED_ACTOR = "demo_supervisor"
REASON = "Demonstration seed"

# (code, name, led by the seed's supervisor)
DEMO_SECTIONS = (
    ("CLINPATH", "Clinical pathology", True),
    ("SEROLOGY", "Serology", True),
    ("MICRO", "Microbiology", False),
    ("MOLDX", "Molecular diagnostics", False),
    ("HISTO", "Histopathology", False),
    ("PARASIT", "Parasitology", False),
    ("ENDO", "Endocrinology", False),
)
# (code, name, container, coolant, can be divided)
DEMO_SPECIMEN_TYPES = (
    ("SERUM", "Serum", "Red-top tube", Coolant.COLD_PACKS, True),
    ("WB-EDTA", "Whole blood, EDTA", "Lavender-top tube", Coolant.COLD_PACKS, False),
    ("PLASMA-CIT", "Plasma, citrate", "Blue-top tube", Coolant.DRY_ICE, False),
    ("URINE", "Urine", "Sterile cup", Coolant.COLD_PACKS, True),
    ("FECES", "Feces", "Leak-proof cup", Coolant.COLD_PACKS, True),
    ("MILK", "Milk", "Sterile vial", Coolant.COLD_PACKS, True),
    ("SWAB-TM", "Swab in transport medium", "Swab tube", Coolant.COLD_PACKS, False),
    ("TISSUE-FF", "Tissue, formalin-fixed", "Formalin jar", Coolant.AMBIENT, False),
    ("SWAB-DRY", "Swab, dry", "Swab sleeve", Coolant.AMBIENT, False),
)
# (code, symbol exactly as printed, description)
DEMO_UNITS = (
    ("G-DL", "g/dL", "Grams per decilitre"),
    ("MG-DL", "mg/dL", "Milligrams per decilitre"),
    ("MMOL-L", "mmol/L", "Millimoles per litre"),
    ("UMOL-L", "µmol/L", "Micromoles per litre"),
    ("U-L", "U/L", "Units per litre"),
    ("PCT", "%", "Percent"),
    ("FL", "fL", "Femtolitres"),
    ("PG", "pg", "Picograms"),
    ("K-UL", "×10³/µL", "Thousands per microlitre"),
    ("M-UL", "×10⁶/µL", "Millions per microlitre"),
    ("NG-ML", "ng/mL", "Nanograms per millilitre"),
    ("K-UL-OLD", "K/uL", "Thousands per microlitre (typed form)"),
)
# (model, code, reason): records the seed retires after adding them.
RETIRED = (
    (Section, "ENDO", "Demonstration seed: merged into Clinical pathology"),
    (SpecimenType, "SWAB-DRY", "Demonstration seed: dry swabs are not accepted for culture"),
    (Unit, "K-UL-OLD", "Demonstration seed: replaced by ×10³/µL"),
)


def seed_setup(ctx):
    """Create the demonstration's sections, specimen types and units once, when none exists."""
    if Section.objects.exists() or SpecimenType.objects.exists() or Unit.objects.exists():
        return
    actor = User.objects.get(username=SEED_ACTOR)
    created = {}
    for code, name, led in DEMO_SECTIONS:
        created[Section, code] = create_section(
            actor=actor, code=code, name=name, lead=actor if led else None, reason=REASON
        )
    for code, name, container, coolant, divisible in DEMO_SPECIMEN_TYPES:
        created[SpecimenType, code] = create_specimen_type(
            actor=actor,
            code=code,
            name=name,
            container=container,
            coolant=coolant,
            divisible=divisible,
            reason=REASON,
        )
    for code, symbol, description in DEMO_UNITS:
        created[Unit, code] = create_unit(
            actor=actor, code=code, symbol=symbol, description=description, reason=REASON
        )
    retire = {Section: update_section, SpecimenType: update_specimen_type, Unit: update_unit}
    ids = {Section: "section_id", SpecimenType: "specimen_type_id", Unit: "unit_id"}
    for model, code, reason in RETIRED:
        obj = created[model, code]
        created[model, code] = retire[model](
            actor=actor,
            **{ids[model]: obj.pk},
            expected_revision=obj.revision,
            reason=reason,
            is_active=False,
        )
    ctx.created["catalog"] = created


def seed_records(ctx):
    """The demonstration's test catalog (catalog.demo_catalog), its invented reference intervals
    (catalog.demo_intervals), methods and panels, each once."""
    from .demo_catalog import seed_test_catalog
    from .demo_intervals import seed_reference_intervals
    from .demo_methods import seed_methods
    from .demo_panels import seed_demo_panels

    seed_test_catalog(ctx)
    seed_reference_intervals(ctx)
    seed_methods(ctx)
    seed_demo_panels(ctx)
