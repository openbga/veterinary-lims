"""Demonstration records for the client services dashboard (accessions.dashboard), a seed step of
its own in core.seeding.SEED_APPS, after every other app's records, written through the same
services as the accessions seed.

The earlier examples leave two of its figures at zero, so two submissions arrive the minute the
seed runs, on the laboratory's today whatever the hour (nothing in the future): a STAT dog from the
small animal hospital whose specimens are not recorded yet (Accessions with no specimen, and
Accessions received today with its STAT part); and a routine dog whose serum was accepted with a
deviation before the client could be consulted (Deviations without client consultation). Added
only in the run in which the accessions seed received its own examples; each stands or falls alone
in its own savepoint. Every name, reference and wording is invented.
"""

import datetime

from django.utils import timezone

from accounts.models import User
from core.seeding import clock

from ..days import day_start, laboratory_date, laboratory_today
from ..seed import _animal, _receipt, _site
from ..specimen_seed import _record

# The client's references of the records this step adds.
REFERENCES = ("CAH-8840", "CAH-8841")
# The Laboratory supervisor dashboard's example of the previous month (receipt outcomes).
LAST_MONTH = ("CAH-8790",)


def seed_setup(ctx):
    """No configuration of its own."""


def seed_records(ctx):
    if not (ctx.created.get("accessions") or {}):
        return  # the accessions seed received nothing in this run
    hospital = (ctx.created.get("clients") or {}).get("EXCAH")
    recorder = User.objects.filter(username="demo_client_services").first()
    if recorder is None or hospital is None:
        return
    received = timezone.now().replace(second=0, microsecond=0)
    common = {
        "actor": recorder,
        "submitter_id": hospital.pk,
        "submitter_site": _site(hospital, "MAIN"),
        "purpose": "diagnostic",
        "collected_on": laboratory_date(received),
        "received_at": received,
        "route": "drop_off",
    }
    waiting = _receipt(
        **common,
        owner_name="Robin Sample",
        client_reference=REFERENCES[0],
        priority="stat",
        history="Collapsed on a walk this morning; the specimens are still being unpacked.",
        animals=[_animal(hospital, name="Pepper")],
    )
    unconsulted = _receipt(
        **common,
        owner_name="Sam Example",
        client_reference=REFERENCES[1],
        history="Recheck of liver values after a change of diet.",
        animals=[_animal(hospital, name="Biscuit")],
    )
    recorded = unconsulted is not None and _record(
        recorder,
        unconsulted,
        type_code="SERUM",
        coolant_state="warm",
        decision="deviation",
        deviation="Serum moderately haemolysed; the practice could not be reached yet.",
        client_consulted=False,
        client_asked=False,
        report_statement="The serum was haemolysed: potassium, AST and LDH may read high.",
    )
    left_out = [waiting, unconsulted].count(None) + (unconsulted is not None and not recorded)
    left_out += _last_month(recorder, hospital, common)
    if left_out and ctx.stdout is not None:
        ctx.stdout.write(
            f"Left out {left_out} dashboard example{'s' if left_out != 1 else ''} whose animals "
            "or specimen type the earlier seeds left out or the laboratory's configuration "
            "refuses."
        )


def _last_month(recorder, hospital, common):
    """The receipt outcomes' previous month (accessions.dashboard.outcomes): a submission received
    on the 15th of the laboratory's previous calendar month at 10:00, its specimens decided an
    hour later, on that day (seeded with core.seeding.clock): serum accepted, urine rejected (not
    enough to test), whole blood accepted with a deviation after the client was consulted. Returns
    how many of the four records were left out."""
    first = laboratory_today().replace(day=1)
    received = day_start((first - datetime.timedelta(days=1)).replace(day=15))
    received += datetime.timedelta(hours=10)
    accession = _receipt(
        **{**common, "collected_on": laboratory_date(received), "received_at": received},
        owner_name="Sam Example",
        client_reference=LAST_MONTH[0],
        history="Annual wellness screen.",
        animals=[_animal(hospital, name="Biscuit")],
    )
    if accession is None:
        return 4
    examples = (
        {"type_code": "SERUM", "coolant_state": "cold", "decision": "accepted"},
        {
            "type_code": "URINE",
            "coolant_state": "cold",
            "decision": "rejected",
            "reason_code": "QNS",
            "rejection_note": "Less than a millilitre arrived; the practice was asked for more.",
        },
        {
            "type_code": "WB-EDTA",
            "coolant_state": "warm",
            "decision": "deviation",
            "deviation": "Cold packs warm on arrival.",
            "client_consulted": True,
            "client_asked": True,
            "report_statement": "The specimen arrived warm: cell counts may be affected.",
        },
    )
    with clock(received + datetime.timedelta(hours=1)):
        return sum(not _record(recorder, accession, **values) for values in examples)
