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

from django.utils import timezone

from accounts.models import User

from ..days import laboratory_date
from ..seed import _animal, _receipt, _site
from ..specimen_seed import _record

# The client's references of the records this step adds.
REFERENCES = ("CAH-8840", "CAH-8841")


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
    if left_out and ctx.stdout is not None:
        ctx.stdout.write(
            f"Left out {left_out} dashboard example{'s' if left_out != 1 else ''} whose animals "
            "or specimen type the earlier seeds left out or the laboratory's configuration "
            "refuses."
        )
