from dataclasses import replace
from uuid import uuid4

import pytest

from accessions.days import laboratory_today
from accessions.tests import conftest as accounts
from accessions.tests import order_fixtures
from clients.models import PortalAccess
from submissions.choices import Choices
from submissions.declarations import AnimalLine, Declaration, SpecimenLine
from submissions.services import receive_request, submit_request

clinic = accounts.clinic
cs = accounts.cs
dog = accounts.dog
make_user = accounts.make_user
other = accounts.other
site = accounts.site
chem = order_fixtures.chem
clinpath = order_fixtures.clinpath
edta = order_fixtures.edta
make_test = order_fixtures.make_test
serum = order_fixtures.serum
sup = order_fixtures.sup


@pytest.fixture
def sender(make_user, clinic, site):
    user = make_user("sender", client=clinic, first_name="Morgan", last_name="Example")
    grant = PortalAccess.objects.create(user=user, client=clinic)
    grant.sites.add(site)
    return user


@pytest.fixture
def draft(sender, chem):
    picks = Choices(sender)
    species = next(iter(picks.species))
    kind = next(key for key, row in picks.types.items() if row["code"] == "SERUM")
    test = next(iter(picks.offer(species, kind)))
    item = SpecimenLine("s1", kind, 1, (test,))
    line = AnimalLine("a1", "Hazel", species, (item,), "client_own", "ABC-22")
    return Declaration("RX-121", next(iter(picks.sites)), laboratory_today(), (line,))


@pytest.fixture
def submit(sender, draft):
    def create(data=draft, actor=sender, token=None):
        return submit_request(
            actor=actor, client_id=actor.client_id, token=token or uuid4(), data=data
        )

    return create


@pytest.fixture
def actual(draft):
    line = draft.animals[0]
    specimen = replace(line.specimens[0], coolant="none")
    return replace(draft, animals=(replace(line, specimens=(specimen,)),))


@pytest.fixture
def receive(cs, actual):
    def convert(record, data=actual, actor=cs, reason=""):
        return receive_request(
            actor=actor,
            submission_id=record.pk,
            data=data,
            reason=reason,
            route="courier",
            purpose="other",
        )

    return convert
