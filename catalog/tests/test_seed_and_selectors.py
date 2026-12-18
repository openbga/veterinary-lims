"""Forms offer only active sections, specimen types and units, plus the one a record already
names; setup_lab loads none of them; the demonstration seed shows each kind with one retired."""

import pytest
from django.core.management import call_command

from accounts.setup import setup_lab
from catalog.models import Section, SpecimenType, Unit
from catalog.seed import DEMO_SECTIONS, DEMO_SPECIMEN_TYPES, DEMO_UNITS, RETIRED
from catalog.selectors import (
    lead_candidates,
    offered_sections,
    offered_specimen_types,
    offered_units,
)
from core.models import AuditEvent

pytestmark = pytest.mark.django_db


def test_forms_offer_active_records_and_keep_a_retired_current_one(serology, serum, mmol):
    histo = Section.objects.create(code="HISTO", name="Histopathology", is_active=False)
    tissue = SpecimenType.objects.create(
        code="TISSUE", name="Tissue", coolant="ambient", is_active=False
    )
    old = Unit.objects.create(code="OLD", symbol="K/uL", is_active=False)
    assert list(offered_sections()) == [serology]
    assert list(offered_sections(current=histo)) == [histo, serology]
    assert list(offered_sections(current=histo.pk)) == [histo, serology]
    assert list(offered_specimen_types()) == [serum]
    assert list(offered_specimen_types(current=tissue)) == [serum, tissue]
    assert list(offered_units()) == [mmol]
    assert list(offered_units(current=old.pk)) == [old, mmol]


def test_lead_candidates_are_active_supervisors_and_admins(make_user, clinic):
    supervisor = make_user("sup", "supervisor")
    admin = make_user("adm", "admin")
    make_user("tech", "technologist")
    make_user("gone", "supervisor", is_active=False)
    former = make_user("former", "pathologist")
    make_user("portal", client=clinic)
    assert set(lead_candidates()) == {supervisor, admin}
    assert set(lead_candidates(current=former)) == {supervisor, admin, former}
    assert lead_candidates(current=admin.pk).count() == 2


def test_setup_lab_loads_no_sections_specimen_types_or_units():
    setup_lab(
        lab_name="Example Reference Laboratory",
        username="owner",
        email="owner@example.invalid",
        password="a-long-unique-passphrase-93",
    )
    assert not Section.objects.exists()
    assert not SpecimenType.objects.exists()
    assert not Unit.objects.exists()
    assert not AuditEvent.objects.filter(object_type__startswith="catalog.").exists()


def test_the_demonstration_seed_shows_each_kind_with_one_retired(monkeypatch):
    monkeypatch.setenv("DEMO_PASSWORD", "Synthetic-shared-fixture-4821")
    monkeypatch.setenv("DEMO_ADMIN_PASSWORD", "Synthetic-private-fixture-7713")
    call_command("seed_demo", verbosity=0)
    assert Section.objects.count() == len(DEMO_SECTIONS)
    body = SpecimenType.objects.get(code="BODY")
    assert body.is_active and body.divisible and body.name == "Body"
    original = SpecimenType.objects.exclude(pk=body.pk)
    assert original.count() == len(DEMO_SPECIMEN_TYPES)
    assert set(original.values_list("code", flat=True)) == {
        code for code, *_ in DEMO_SPECIMEN_TYPES
    }
    assert Unit.objects.count() == len(DEMO_UNITS)
    retired = {(model, code) for model, code, _reason in RETIRED}
    for model in (Section, SpecimenType, Unit):
        assert {
            (model, code)
            for code in model.objects.filter(is_active=False).values_list("code", flat=True)
        } == {pair for pair in retired if pair[0] is model}
    clinpath = Section.objects.get(code="CLINPATH")
    assert clinpath.lead.username == "demo_supervisor"
    assert Unit.objects.get(code="K-UL").symbol == "×10³/µL"
    assert not Unit.objects.exclude(ucum_code="").exists()  # the laboratory fills UCUM codes
    # The method register's demonstration approvals are the demonstration pathologist's.
    events = AuditEvent.objects.filter(object_type__startswith="catalog.").exclude(
        object_type__in=("catalog.method", "catalog.methodevidence", "catalog.methodcorrection")
    )
    assert {event.actor.username for event in events} == {"demo_supervisor"}
    kinds = ("catalog.section", "catalog.specimentype", "catalog.unit")
    assert events.filter(object_type__in=kinds, action__endswith=".updated").count() == len(RETIRED)
    counts = (Section.objects.count(), SpecimenType.objects.count(), Unit.objects.count())
    call_command("seed_demo", verbosity=0)  # a second run adds nothing
    assert (Section.objects.count(), SpecimenType.objects.count(), Unit.objects.count()) == counts
