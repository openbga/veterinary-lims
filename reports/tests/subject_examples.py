"""Synthetic specimens of a group and of a pool, for the lists that name whom a row is about
(Send-outs, Report deliveries and Pathology cases)."""

from accessions.group_subjects import group_token
from accessions.tests.order_fixtures import place
from accessions.tests.pool_fixtures import set_limit, store
from animals.groups import create_group
from clients.models import ClientSite

GROUP_NAME = "Meadow pen"
POOL = "EXT-A"


def group_specimen(cs, receive, add, farm, site, dog):
    """An accepted specimen of a pen of dogs at the farm's premises, received from the clinic with
    the farm as the owner."""
    yard = ClientSite.objects.create(client=farm, name="Elm site", kind="premises", code="ELM")
    group = create_group(
        actor=cs,
        client_id=farm.pk,
        premises_id=yard.pk,
        species_id=dog.pk,
        name=GROUP_NAME,
        kind="pen",
        production_class="Working",
    )
    record = receive(
        owner=farm,
        submitter_site=site,
        collection_premises=yard,
        premises_shown=(yard.name, "", ""),
        group=group,
        group_shown=group_token(group),
        group_counts={"group_total": 12, "group_affected": None, "group_dead": 0},
    )
    return add(accession_id=record.pk, subject=record.subjects.get().pk, decision="accepted")


def pooled_order(cs, sup, sources, titre):
    """The titre ordered on one pool of all of `sources` (accessions.tests.pool_fixtures): the
    pool is the only subject the report is about."""
    members = list(sources)
    target = store(cs, members, reference=POOL)
    (order,) = place(cs, target, set_limit(sup, titre, members))
    return order
