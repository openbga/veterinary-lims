"""One synthetic, waiting request. Running the seed again adds nothing."""

from uuid import uuid4

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connection

from accessions.days import laboratory_today
from accounts.models import User

from .choices import Choices
from .declarations import AnimalLine, Declaration, SpecimenLine
from .models import Submission
from .services import submit_request


def seed_setup(ctx):
    """No additional configuration."""


def _find(options, code):
    return next(value for value, row in options.items() if row["code"] == code)


def seed_records(ctx):
    client = ctx.created.get("clients", {}).get("EXCAH")
    if not client or not ctx.created.get("accessions"):
        return
    # Historical upgrade rehearsals may already have accessions but no requests.
    if Submission._meta.db_table not in connection.introspection.table_names():
        return
    account = User.objects.filter(username="demo_client", client=client).first()
    if not account:
        return
    try:
        choices = Choices(account)
        species = _find(choices.species, "DOG")
        kind = _find(choices.types, "SERUM")
        selection = _find(choices.offer(species, kind), "CHEM")
        specimen = SpecimenLine("s1", kind, 1, (selection,))
        animal = AnimalLine("a1", "Maple", species, (specimen,), "client_own", "EX-448")
        data = Declaration("CAH-9032", _find(choices.sites, "MAIN"), laboratory_today(), (animal,))
        submit_request(actor=account, client_id=client.pk, token=uuid4(), data=data)
    except StopIteration, ValidationError, PermissionDenied:
        if ctx.stdout:
            ctx.stdout.write("Left out the example request. Its site or catalog was unavailable.")
