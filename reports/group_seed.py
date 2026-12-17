"""An invented group submission in the demonstration farm's permitted site."""

import datetime

from django.utils import timezone

from accessions.days import laboratory_date
from accessions.group_subjects import group_token
from accessions.services import receive_accession
from animals.groups import create_group
from animals.models import Species
from clients.models import ClientSite

REFERENCE = "GR-DEMO-17"


def example(ctx, accounts):
    """Use the same services and marked example data as the other demonstration reports."""
    from . import seed

    client = (ctx.created.get("clients") or {}).get("EXDAIRY")
    site = ClientSite.objects.filter(
        client=client, code="NORTH", kind=ClientSite.Kind.PREMISES, is_active=True
    ).first()
    species = Species.objects.filter(code="CATTLE", is_active=True).first()
    if client is None or site is None or species is None:
        raise seed._LeftOut
    desk, entrant, reviewer = (accounts[key] for key in (seed.DESK, seed.ENTRANT, seed.PATHOLOGIST))
    group = create_group(
        actor=desk,
        client_id=client.pk,
        premises_id=site.pk,
        name="Willow herd",
        kind="herd",
        species_id=species.pk,
        production_class="Dairy",
    )
    received = timezone.now().replace(second=0, microsecond=0) - datetime.timedelta(days=4)
    accession = receive_accession(
        actor=desk,
        submitter_id=client.pk,
        submitter_site=site,
        client_reference=REFERENCE,
        collected_on=laboratory_date(received),
        received_at=received,
        route="courier",
        history="Demonstration submission for the whole group.",
        collection_premises=site,
        premises_shown=(site.name, site.premises_number, site.location_identifier),
        group=group,
        group_shown=group_token(group),
        group_counts={"group_total": 48, "group_affected": 3, "group_dead": 0},
    )
    specimen = seed._specimen(entrant, accession, "FECES")
    order = seed._order(desk, specimen, "FEC-FLOT")
    seed._finish(order, seed.FLOTATION, entrant, reviewer)
    seed._release(reviewer, accession)
    return accession
