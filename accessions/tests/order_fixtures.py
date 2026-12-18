"""Fixtures and helpers shared by the order tests (test_order_*.py), on top of
accessions/tests/conftest.py: specimen types, a small test catalog made through the catalog's own
services, an open accession of the clinic's dog with an accepted specimen, and `place` and
`cancel`, which order and cancel with the revisions the database holds now (what a form that has
just been loaded would carry).

The test files import what they use from here by name; nothing is registered globally."""

from calendar import isleap, weekday
from itertools import count

import pytest
from django.utils import timezone

from accessions.order_models import OrderedTest
from accessions.orders import cancel_order, order_tests
from accessions.specimen_models import RejectionReason, Specimen
from animals.models import Animal
from catalog.lab_tests import add_component, create_test
from catalog.models import Coolant, ResultKind, Section, SpecimenType, Test
from catalog.tests.method_helpers import approve_for_orders

ORDERERS = ("admin", "supervisor", "client_services", "technologist")
NOT_ORDERERS = ("pathologist", "billing")
CANCELLERS = ("admin", "supervisor", "client_services")
NOT_CANCELLERS = ("technologist", "pathologist", "billing")


def order_calendar_year(example_year):
    """Keep the example's calendar while placing frozen orders after real method approval."""
    first_weekday = weekday(example_year, 1, 1)
    leap_year = isleap(example_year)
    return next(
        year
        for year in count(timezone.now().year + 1)
        if isleap(year) == leap_year and weekday(year, 1, 1) == first_weekday
    )


def messages(exc):
    """The messages of a ValidationError caught by pytest.raises, as one flat list of text."""
    error = exc.value
    if hasattr(error, "error_dict"):
        return [text for texts in error.message_dict.values() for text in texts]
    return error.messages


def shown(*tests):
    """The revision number of each test as it stands now: what a freshly loaded form claims."""
    return {test.pk: Test.objects.get(pk=test.pk).current_revision.number for test in tests}


def place(actor, specimen, *tests, **values):
    """Order `tests` on `specimen` as a form loaded just now would: the specimen's revision and
    each test's revision number read from the database. Returns the orders."""
    values.setdefault("revisions_shown", shown(*tests))
    return order_tests(
        actor=actor,
        specimen_id=specimen.pk,
        expected_revision=values.pop(
            "expected_revision", Specimen.objects.get(pk=specimen.pk).revision
        ),
        tests=[test.pk for test in tests],
        **values,
    )


def cancel(actor, order, reason="Not needed after all.", **values):
    """Cancel `order` as a form loaded just now would (its revision read from the database)."""
    return cancel_order(
        actor=actor,
        order_id=order.pk,
        expected_revision=values.pop(
            "expected_revision", OrderedTest.objects.get(pk=order.pk).revision
        ),
        reason=reason,
        **values,
    )


# --- Reference records ----------------------------------------------------------------------------


@pytest.fixture
def serum(db):
    return SpecimenType.objects.create(
        code="SERUM", name="Serum", container="Red-top tube", coolant=Coolant.COLD_PACKS
    )


@pytest.fixture
def edta(db):
    return SpecimenType.objects.create(
        code="WB-EDTA",
        name="Whole blood, EDTA",
        container="Lavender-top tube",
        coolant=Coolant.COLD_PACKS,
    )


@pytest.fixture
def leaked(db):
    return RejectionReason.objects.create(code="LEAKED", label="Container leaked in transit")


@pytest.fixture
def tech(make_user):
    return make_user("tech", "technologist")


@pytest.fixture
def sup(make_user):
    return make_user("sup", "supervisor")


@pytest.fixture
def clinpath(db):
    return Section.objects.create(code="CLINPATH", name="Clinical pathology")


@pytest.fixture
def serology(db):
    return Section.objects.create(code="SEROLOGY", name="Serology")


@pytest.fixture
def make_test(sup):
    """Make an active test through the catalog's services, with these components (code, order)
    of the text kind, and return it as it stands."""

    def make(
        code,
        name,
        section,
        species,
        types,
        components=(("RESULT", None),),
        actor=None,
        *,
        approved=True,
    ):
        actor = actor or sup
        test = create_test(
            actor=actor,
            code=code,
            name=name,
            section=section,
            species=species,
            specimen_types=types,
        )
        for component, order in components:
            add_component(
                actor=actor,
                test_id=test.pk,
                code=component,
                name=component.title(),
                kind=ResultKind.TEXT,
                order=order,
            )
        if approved:
            return approve_for_orders(actor, test)
        return Test.objects.get(pk=test.pk)

    return make


@pytest.fixture
def chem(make_test, clinpath, dog, serum, edta):
    """A dog test on serum and whole blood; two components printed K before NA."""
    return make_test(
        "CHEM",
        "Chemistry panel",
        clinpath,
        [dog],
        [serum, edta],
        components=(("NA", 2), ("K", 1)),
    )


@pytest.fixture
def titre(make_test, serology, serum):
    """A test offered for every species on serum."""
    return make_test("TITRE", "Antibody titre", serology, [], [serum])


@pytest.fixture
def cow_pcr(make_test, serology, cattle, serum):
    """A cattle-only test: ordered on a dog it is outside the catalog's rule."""
    return make_test("COWPCR", "Cattle PCR", serology, [cattle], [serum])


@pytest.fixture
def cbc(make_test, clinpath, dog, edta):
    """A dog test on whole blood only: ordered on serum it is outside the catalog's rule."""
    return make_test("CBC", "Complete blood count", clinpath, [dog], [edta])


# --- An accession with an accepted specimen -------------------------------------------------------


@pytest.fixture
def rex2(clinic, dog):
    return Animal.objects.create(
        number="AN-000903", client=clinic, species=dog, name="Scout", sex="female"
    )


@pytest.fixture
def accession(receive, rex):
    return receive(animals=[rex])


@pytest.fixture
def subject(accession):
    return accession.subjects.get()


@pytest.fixture
def add(cs, accession, subject, serum):
    """Record a specimen on the accession (defaults: the dog, serum, one container, cold)."""
    from accessions.specimens import add_specimen

    def run(actor=None, **values):
        values.setdefault("accession_id", accession.pk)
        values.setdefault("subject", subject.pk)
        values.setdefault("specimen_type", serum.pk)
        values.setdefault("coolant_state", "cold")
        if "type_shown" not in values:
            chosen = values["specimen_type"]
            values["type_shown"] = SpecimenType.objects.get(pk=getattr(chosen, "pk", chosen)).name
        reason = values.get("rejection_reason")
        if reason is not None and "reason_shown" not in values:
            values["reason_shown"] = RejectionReason.objects.get(
                pk=getattr(reason, "pk", reason)
            ).label
        return add_specimen(actor=actor or cs, **values)

    return run


@pytest.fixture
def specimen(add):
    """An accepted serum specimen of the clinic's dog."""
    return add(decision="accepted")
