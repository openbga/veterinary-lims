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

from django.utils import timezone

from accounts.models import User
from animals.models import Animal, AnimalIdentifier, Breed, Species
from clients.models import ClientContact, ClientSite

from .models import Accession
from .services import cancel_accession, correct_accession, receive_accession

SEED_ACTOR = "demo_client_services"
REASON = "Demonstration seed"


def _animal(client, *, name=None, identifier=None):
    """The seeded animal of `client` by name, or by an identifier it holds."""
    if identifier is not None:
        held = AnimalIdentifier.objects.filter(
            animal__client=client, value=identifier, is_active=True
        )
        return held.order_by("animal__number").first().animal
    return Animal.objects.get(client=client, name=name)


def _contact(client, name):
    return ClientContact.objects.get(client=client, name=name)


def _site(client, code):
    return ClientSite.objects.get(client=client, code=code)


def _at(day, hour, minute=0):
    """`day` at this time of day in the laboratory's time zone."""
    return timezone.make_aware(datetime.datetime.combine(day, datetime.time(hour, minute)))


def seed_records(ctx):
    """Receive the demonstration accessions once, when the seeds before created organizations and
    animals in this run and no accession exists."""
    clients = ctx.created.get("clients") or {}
    if not clients or not Animal.objects.exists() or Accession.objects.exists():
        return
    actor = User.objects.get(username=SEED_ACTOR)
    supervisor = User.objects.get(username="demo_supervisor")
    today = ctx.day or timezone.localdate()
    day = lambda n: today - datetime.timedelta(days=n)  # noqa: E731
    hospital, clinic, dairy = clients["EXCAH"], clients["EXMAC"], clients["EXDAIRY"]
    agency, owner = clients["EXAGENCY"], clients["EXOWNER"]

    first = receive_accession(
        actor=actor,
        submitter_id=hospital.pk,
        submitter_site=_site(hospital, "MAIN"),
        owner_name="Sam Example",
        client_reference="CAH-8812",
        purpose="diagnostic",
        collected_on=day(4),
        received_at=_at(day(3), 9, 15),
        route="courier",
        history="Vomiting for two days, eating less. No vaccinations in the last month.",
        animals=[_animal(hospital, name="Biscuit")],
    )
    correct_accession(
        actor=actor,
        accession_id=first.pk,
        expected_revision=first.revision,
        reason="Demonstration seed: the reference on the form reads CAH-8821",
        client_reference="CAH-8821",
    )
    receive_accession(
        actor=actor,
        submitter_id=hospital.pk,
        submitter_site=_site(hospital, "EAST"),
        owner_name="Robin Sample",
        client_reference="CAH-8830",
        purpose="diagnostic",
        collected_on=day(1),
        received_at=_at(day(1), 16, 40),
        route="drop_off",
        priority="stat",
        history="Sudden lethargy and pale gums since this morning.",
        animals=[_animal(hospital, name="Pepper")],
    )
    receive_accession(
        actor=actor,
        submitter_id=clinic.pk,
        submitter_site=_site(clinic, "AMB"),
        veterinarian=_contact(clinic, "Synthetic Large Animal Veterinarian"),
        veterinarian_licence="SYN-VET-0412",
        owner=dairy,
        bill_to=dairy,
        client_reference="AMB-2207",
        purpose="diagnostic",
        collected_on=day(2),
        received_at=_at(day(2), 11, 5),
        route="courier",
        history="Two cows off feed after a ration change; milk yield down across the pen.",
        animals=[_animal(dairy, identifier="840 003 123 456 701")],
        new_animals=[
            {
                "client_id": dairy.pk,
                "species": Species.objects.get(code="CATTLE"),
                "breed": Breed.objects.get(species__code="CATTLE", name="Jersey"),
                "sex": "female",
                "estimated_age_value": 2,
                "estimated_age_unit": "years",
                "identifiers": [("ear_tag", "Barn 131")],
            }
        ],
    )
    receive_accession(
        actor=actor,
        submitter_id=agency.pk,
        veterinarian=_contact(agency, "Synthetic Field Veterinarian"),
        owner=dairy,
        client_reference="SURV-26-031",
        purpose="surveillance",
        collected_on=day(1),
        received_at=_at(day(0), 8, 30),
        route="mail",
        received_by=supervisor,
        history="Routine programme sampling of young stock.",
        animals=[_animal(dairy, identifier="Calf 42").pk],
    )
    export = {
        "submitter_id": owner.pk,
        "client_reference": "EXP-MAPLE-1",
        "purpose": "export",
        "collected_on": day(3),
        "received_at": _at(day(3), 14, 20),
        "route": "mail",
        "animals": [_animal(owner, name="Maple")],
    }
    receive_accession(actor=actor, **export)
    twice = receive_accession(actor=actor, **{**export, "received_at": _at(day(3), 14, 35)})
    cancel_accession(
        actor=actor,
        accession_id=twice.pk,
        expected_revision=twice.revision,
        reason="Demonstration seed: the same submission was received twice; the first is kept",
    )


def seed_setup(ctx):
    """Nothing to set up: the demonstration numbers accessions without a prefix."""
