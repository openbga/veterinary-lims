"""Demonstration records for the client services dashboard (accessions.dashboard), seeded with
the accessions (accessions.seed.seed_records) through the same services.

The earlier examples leave two of its figures at zero, so two submissions arrive the minute the
seed runs, on the laboratory's today whatever the hour (nothing in the future): a STAT dog from the
small animal hospital whose specimens are not recorded yet (Accessions with no specimen, and
Accessions received today with its STAT part); and a routine dog whose serum was accepted with a
deviation before the client could be consulted (Deviations without client consultation). Each
stands or falls alone in its own savepoint. Every name, reference and wording is invented.
"""

from django.utils import timezone

from accounts.models import User

from .days import laboratory_date
from .specimen_seed import _record

# The client's references of the records this module adds (tests scope earlier counts by them).
REFERENCES = ("CAH-8840", "CAH-8841")


def seed_dashboard(ctx, *, receive, animal, site, hospital):
    """Receive the two examples with `receive` (accessions.seed._receipt) under `hospital`, with
    its animals found by `animal` and its site by `site`."""
    recorder = User.objects.filter(username="demo_client_services").first()
    if recorder is None or hospital is None:
        return
    received = timezone.now().replace(second=0, microsecond=0)
    common = {
        "actor": recorder,
        "submitter_id": hospital.pk,
        "submitter_site": site(hospital, "MAIN"),
        "purpose": "diagnostic",
        "collected_on": laboratory_date(received),
        "received_at": received,
        "route": "drop_off",
    }
    waiting = receive(
        **common,
        owner_name="Robin Sample",
        client_reference=REFERENCES[0],
        priority="stat",
        history="Collapsed on a walk this morning; the specimens are still being unpacked.",
        animals=[animal(hospital, name="Pepper")],
    )
    unconsulted = receive(
        **common,
        owner_name="Sam Example",
        client_reference=REFERENCES[1],
        history="Recheck of liver values after a change of diet.",
        animals=[animal(hospital, name="Biscuit")],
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
