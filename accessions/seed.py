"""Demonstration seed for accessions (core.seeding), written through accessions.services as the
demonstration's client services account, under the organizations and animals the clients and
animals seeds created in the same run.

Six submissions received over the last days: a practice's dog with its owner named as text, a
STAT cat from the same practice, a mixed clinic's veterinarian submitting for a dairy (one cow of
the herd and a heifer recorded on the same page, billed to the dairy), an agency's surveillance
submission from the same farm, and an owner's horse for export, received twice by mistake with
the second cancelled. One correction shows the history keeping the first value and the reason.
Every name, number and reference is invented; the licence number is synthetic.
"""

import datetime

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from accounts.models import User
from animals.models import Animal, AnimalIdentifier, Breed, Species
from clients.models import ClientContact, ClientSite

from .dashboard_seed import seed_dashboard
from .days import laboratory_date
from .derived_seed import seed_derived_specimens
from .models import Accession
from .order_seed import seed_orders
from .services import cancel_accession, correct_accession, receive_accession
from .specimen_seed import seed_reasons, seed_specimens

SEED_ACTOR = "demo_client_services"
REASON = "Demonstration seed"


def _animal(client, *, name=None, identifier=None):
    """The seeded animal of `client` by name, or by an identifier it holds; None when the animals
    seed left that example out."""
    if identifier is not None:
        held = AnimalIdentifier.objects.filter(
            animal__client=client, value=identifier, is_active=True
        )
        found = held.order_by("animal__number").first()
        return found.animal if found is not None else None
    return Animal.objects.filter(client=client, name=name).order_by("number").first()


def _receipt(**details):
    """Receive one example accession in its own savepoint: the accession, or None when an animal
    it needs is not there (the animals seed left it out) or the laboratory's configuration
    refuses it, which leaves nothing of it behind."""
    if any(animal is None for animal in details.get("animals", ())):
        return None
    try:
        with transaction.atomic():
            return receive_accession(**details)
    except ValidationError:
        return None


def _contact(client, name):
    return ClientContact.objects.get(client=client, name=name)


def _site(client, code):
    return ClientSite.objects.get(client=client, code=code)


def _premises(client, code):
    """The organization's premises site with this code, or None when the laboratory has none (the
    accession is then received without a collection premises)."""
    sites = ClientSite.objects.filter(
        client=client, code=code, kind=ClientSite.Kind.PREMISES, is_active=True
    )
    return sites.first()


def _shown(site):
    """What a form would show of `site` as collection premises (accessions.services checks it)."""
    if site is None:
        return None
    return [site.name, site.premises_number, site.location_identifier]


def _times(now):
    """(received at, collected on) of a receipt `hours` before `now`, collected `days` before the
    laboratory's day of receipt: counted back from the moment the seed runs, so that none is in
    the future whatever the hour and the zone (the hosted reset runs at 08:00 UTC, in the small
    hours of the laboratory's day)."""
    start = now.replace(second=0, microsecond=0)

    def at(hours, days=0):
        received = start - datetime.timedelta(hours=hours)
        return received, laboratory_date(received) - datetime.timedelta(days=days)

    return at


def seed_records(ctx):
    """Receive the demonstration accessions once, when the seeds before created organizations and
    animals in this run and no accession exists."""
    clients = ctx.created.get("clients") or {}
    if not clients or not Animal.objects.exists() or Accession.objects.exists():
        return
    actor = User.objects.get(username=SEED_ACTOR)
    supervisor = User.objects.get(username="demo_supervisor")
    at = _times(timezone.now())
    first_at, first_on = at(76, days=1)
    stat_at, stat_on = at(20)
    dairy_at, dairy_on = at(52)
    agency_at, agency_on = at(2, days=1)
    export_at, export_on = at(68)
    hospital, clinic, dairy = clients["EXCAH"], clients["EXMAC"], clients["EXDAIRY"]
    north, south = _premises(dairy, "NORTH"), _premises(dairy, "SOUTH")
    agency, owner = clients["EXAGENCY"], clients["EXOWNER"]

    first = _receipt(
        actor=actor,
        submitter_id=hospital.pk,
        submitter_site=_site(hospital, "MAIN"),
        owner_name="Sam Example",
        client_reference="CAH-8812",
        purpose="diagnostic",
        collected_on=first_on,
        received_at=first_at,
        route="courier",
        history="Vomiting for two days, eating less. No vaccinations in the last month.",
        animals=[_animal(hospital, name="Biscuit")],
    )
    if first is not None:
        correct_accession(
            actor=actor,
            accession_id=first.pk,
            expected_revision=first.revision,
            reason="Demonstration seed: the reference on the form reads CAH-8821",
            client_reference="CAH-8821",
        )
    stat = _receipt(
        actor=actor,
        submitter_id=hospital.pk,
        submitter_site=_site(hospital, "EAST"),
        owner_name="Robin Sample",
        client_reference="CAH-8830",
        purpose="diagnostic",
        collected_on=stat_on,
        received_at=stat_at,
        route="drop_off",
        priority="stat",
        history="Sudden lethargy and pale gums since this morning.",
        animals=[_animal(hospital, name="Pepper")],
    )
    cattle = Species.objects.filter(code="CATTLE").first()
    heifer = (
        [
            {
                "client_id": dairy.pk,
                "species": cattle,
                "breed": Breed.objects.filter(species=cattle, name="Jersey").first(),
                "sex": "female",
                "estimated_age_value": 2,
                "estimated_age_unit": "years",
                "identifiers": [("ear_tag", "Barn 131")],
            }
        ]
        if cattle is not None
        else []
    )
    herd = _receipt(
        actor=actor,
        submitter_id=clinic.pk,
        submitter_site=_site(clinic, "AMB"),
        veterinarian=_contact(clinic, "Synthetic Large Animal Veterinarian"),
        veterinarian_licence="SYN-VET-0412",
        owner=dairy,
        bill_to=dairy,
        collection_premises=north,
        premises_shown=_shown(north),
        client_reference="AMB-2207",
        purpose="diagnostic",
        collected_on=dairy_on,
        received_at=dairy_at,
        route="courier",
        history="Two cows off feed after a ration change; milk yield down across the pen.",
        animals=[_animal(dairy, identifier="840 003 123 456 701")],
        new_animals=heifer,
    )
    calf = _animal(dairy, identifier="Calf 42")
    survey = _receipt(
        actor=actor,
        submitter_id=agency.pk,
        veterinarian=_contact(agency, "Synthetic Field Veterinarian"),
        owner=dairy,
        collection_premises=south,
        premises_shown=_shown(south),
        client_reference="SURV-26-031",
        purpose="surveillance",
        collected_on=agency_on,
        received_at=agency_at,
        route="mail",
        received_by=supervisor,
        history="Routine programme sampling of young stock.",
        animals=[calf.pk if calf is not None else None],
    )
    export = {
        "actor": actor,
        "submitter_id": owner.pk,
        "client_reference": "EXP-MAPLE-1",
        "purpose": "export",
        "collected_on": export_on,
        "received_at": export_at,
        "route": "mail",
        "animals": [_animal(owner, name="Maple")],
    }
    kept = _receipt(**export)
    twice = None
    if kept is not None:
        twice = _receipt(**{**export, "received_at": export_at + datetime.timedelta(minutes=15)})
    if twice is not None:
        cancel_accession(
            actor=actor,
            accession_id=twice.pk,
            expected_revision=twice.revision,
            reason="Demonstration seed: the same submission was received twice; the first is kept",
        )
    named = {"first": first, "stat": stat, "herd": herd, "survey": survey, "kept": kept}
    seed_specimens(ctx, named)  # the specimens item
    seed_orders(ctx, named)  # the order tests item
    # The dashboards item: what its client services figures count.
    seed_dashboard(ctx, receive=_receipt, animal=_animal, site=_site, hospital=hospital)
    # What later seeds (labels) use by identity, not by looking it up again.
    ctx.created["accessions"] = {"first": first, "stat": stat, "herd": herd, "kept": kept}
    seed_derived_specimens(ctx, survey)
    left_out = [first, stat, herd, survey, kept, twice].count(None)
    if left_out and ctx.stdout is not None:
        ctx.stdout.write(
            f"Left out {left_out} example accession{'s' if left_out != 1 else ''} whose animals "
            "the animals seed left out or the laboratory's configuration refuses."
        )


def seed_setup(ctx):
    """The demonstration numbers accessions without a prefix; the specimens item adds its example
    rejection reasons."""
    seed_reasons(ctx)
