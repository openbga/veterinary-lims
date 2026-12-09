"""Demonstration seed for the code maps (core.seeding), written through the audited services as the
demonstration's laboratory supervisor.

The product ships no terminology content: these maps link the demonstration's records to invented
codes in an invented code system (terminology.services.DEMO_SYSTEM), marked as demonstration values
(is_demo) on every page that shows them. They are not codes of LOINC, SNOMED CT, UCUM, a NAHLN
value set or any other real system.

Maps are added once, when the laboratory has none, each in its own savepoint. A map is added only
for a record the laboratory has, active, under the demonstration's code; one whose record is
missing or retired, or that the laboratory's own maps refuse, is left out, and the seed says how
many were. Its days start 30 days before the laboratory's today, so nothing is in the future at
any hour in any zone; one record shows an earlier map that has ended.
"""

from datetime import timedelta

from django.core.exceptions import ValidationError
from django.db import DatabaseError, transaction

from accounts.models import User

from .local_codes import find_local
from .models import CodeMap
from .services import DEMO_SYSTEM, create_map, today

SEED_ACTOR = "demo_supervisor"
REASON = "Demonstration seed"
RELEASE = "Demonstration release 2026.2"
EARLIER_RELEASE = "Demonstration release 2025.1"
NOTE = "Invented for the demonstration: not a code of any real code system."

# (kind, local code, invented code, display text)
DEMO_MAPS = (
    ("species", "DOG", "DEMO-SP-0001", "Dog (demonstration term)"),
    ("species", "CAT", "DEMO-SP-0002", "Cat (demonstration term)"),
    ("species", "CATTLE", "DEMO-SP-0003", "Cattle (demonstration term)"),
    ("species", "HORSE", "DEMO-SP-0004", "Horse (demonstration term)"),
    ("specimen_type", "SERUM", "DEMO-SPEC-0101", "Serum specimen (demonstration term)"),
    ("specimen_type", "WB-EDTA", "DEMO-SPEC-0102", "Whole blood, EDTA (demonstration term)"),
    ("test", "CBC", "DEMO-TEST-1001", "Blood count panel (demonstration term)"),
    ("component", "CBC/WBC", "DEMO-OBS-2001", "Leukocytes in blood (demonstration term)"),
    ("component", "CBC/HCT", "DEMO-OBS-2002", "Hematocrit of blood (demonstration term)"),
    ("unit", "MMOL-L", "DEMO-UNIT-31", "Millimole per litre (demonstration term)"),
    ("unit", "G-DL", "DEMO-UNIT-32", "Gram per decilitre (demonstration term)"),
    ("choice_value", "POS-NEG/POS", "DEMO-RES-0401", "Positive (demonstration term)"),
    ("choice_value", "POS-NEG/NEG", "DEMO-RES-0402", "Negative (demonstration term)"),
)
# An earlier map of one record that has ended: (kind, local code, invented code, display text).
EARLIER = ("species", "HORSE", "DEMO-SP-0904", "Equine (demonstration term, withdrawn)")


def seed_setup(ctx):
    """Nothing: the code maps are records the laboratory keeps, not configuration."""


def _added(step):
    """Run one map in its own savepoint: the map, or None when it is refused, by the service or
    by the database's rules; nothing of it is left behind."""
    try:
        with transaction.atomic():
            return step()
    except ValidationError, DatabaseError:
        return None


def seed_records(ctx):
    """Add the demonstration's code maps once, when the laboratory has none."""
    if CodeMap.objects.exists():
        return
    actor = User.objects.get(username=SEED_ACTOR)
    day = today()
    start = day - timedelta(days=30)
    skipped = 0

    def add(kind, local, code, display, **days):
        record = find_local(kind, local)
        if record is None or not record.is_active:
            return None
        return _added(
            lambda: create_map(
                actor=actor,
                local_kind=kind,
                local_code=local,
                system=DEMO_SYSTEM,
                code=code,
                display=display,
                system_release=days.pop("release", RELEASE),
                note=NOTE,
                reason=REASON,
                is_demo=True,
                **days,
            )
        )

    kind, local, code, display = EARLIER
    if (
        add(
            kind,
            local,
            code,
            display,
            valid_from=day - timedelta(days=400),
            valid_to=start,
            release=EARLIER_RELEASE,
        )
        is None
    ):
        skipped += 1
    for kind, local, code, display in DEMO_MAPS:
        if add(kind, local, code, display, valid_from=start) is None:
            skipped += 1
    if skipped and ctx.stdout is not None:
        ctx.stdout.write(
            f"Left out {skipped} demonstration code map{'s' if skipped != 1 else ''} whose record "
            "the laboratory does not have, or has retired."
        )
