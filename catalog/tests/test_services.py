"""Changes to sections, specimen types and units: who may make them, what they record, and what is
refused."""

import pytest
from django.contrib.auth.models import AnonymousUser
from django.core.exceptions import PermissionDenied, ValidationError

from catalog.models import Section, SpecimenType, Unit
from catalog.services import (
    LEAD_REFUSED,
    SECTION_CHANGED,
    SPECIMEN_TYPE_CHANGED,
    UNIT_CHANGED,
    create_section,
    create_specimen_type,
    create_unit,
    update_section,
    update_specimen_type,
    update_unit,
)
from core.models import AuditEvent

from .conftest import KEEPERS, NOT_KEEPERS

pytestmark = pytest.mark.django_db


@pytest.mark.parametrize("role", KEEPERS)
def test_keepers_create_change_and_retire_each_kind(make_user, role):
    actor = make_user(f"actor-{role}", role)
    section = create_section(actor=actor, code=" clinpath ", name=" Clinical pathology ")
    assert (section.code, section.name, section.lead) == ("CLINPATH", "Clinical pathology", None)
    kind = create_specimen_type(
        actor=actor,
        code="wb-edta",
        name="Whole blood, EDTA",
        container=" Lavender-top tube ",
        coolant="cold_packs",
        divisible=False,
    )
    assert (kind.code, kind.container) == ("WB-EDTA", "Lavender-top tube")
    unit = create_unit(actor=actor, code="k-ul", symbol=" ×10³/µL ", ucum_code="10*3/uL")
    assert (unit.code, unit.symbol, unit.ucum_code) == ("K-UL", "×10³/µL", "10*3/uL")

    update_section(
        actor=actor, section_id=section.pk, expected_revision=1, reason="Rename", name="Clin path"
    )
    update_specimen_type(
        actor=actor,
        specimen_type_id=kind.pk,
        expected_revision=1,
        reason="Travels frozen",
        coolant="dry_ice",
    )
    update_unit(actor=actor, unit_id=unit.pk, expected_revision=1, reason="Retire", is_active=False)
    assert Section.objects.get().name == "Clin path"
    assert SpecimenType.objects.get().coolant == "dry_ice"
    assert not Unit.objects.get().is_active and Unit.objects.get().revision == 2
    events = {event.action: event for event in AuditEvent.objects.all()}
    assert set(events) == {
        "section.created",
        "specimentype.created",
        "unit.created",
        "section.updated",
        "specimentype.updated",
        "unit.updated",
    }
    assert all(event.actor == actor for event in events.values())
    assert events["section.updated"].reason == "Rename"
    assert events["section.updated"].before["name"] == "Clinical pathology"
    assert events["section.updated"].after["name"] == "Clin path"
    assert events["specimentype.updated"].before["coolant"] == "cold_packs"
    assert events["unit.updated"].after["is_active"] is False
    assert events["unit.created"].after["symbol"] == "×10³/µL"


def test_every_service_refuses_accounts_that_do_not_keep_the_catalog(
    make_user, serology, serum, mmol, clinic
):
    refused = [make_user(f"actor-{role}", role) for role in NOT_KEEPERS]
    refused += [
        make_user("owner", is_staff=True, is_superuser=True),  # no lab role: no access
        make_user("portal", client=clinic),
        AnonymousUser(),
    ]
    former = make_user("former", "supervisor")
    former.is_active = False
    former.save()
    refused.append(former)
    for actor in refused:
        calls = [
            lambda actor=actor: create_section(actor=actor, code="NEW", name="New"),
            lambda actor=actor: update_section(
                actor=actor, section_id=serology.pk, expected_revision=1, reason="x", name="No"
            ),
            lambda actor=actor: create_specimen_type(
                actor=actor, code="NEW", name="New", coolant="ambient"
            ),
            lambda actor=actor: update_specimen_type(
                actor=actor, specimen_type_id=serum.pk, expected_revision=1, reason="x", name="No"
            ),
            lambda actor=actor: create_unit(actor=actor, code="NEW", symbol="new"),
            lambda actor=actor: update_unit(
                actor=actor, unit_id=mmol.pk, expected_revision=1, reason="x", symbol="no"
            ),
        ]
        for call in calls:
            with pytest.raises(PermissionDenied):
                call()
    for obj in (serology, serum, mmol):
        obj.refresh_from_db()
        assert obj.revision == 1
    assert Section.objects.count() == SpecimenType.objects.count() == Unit.objects.count() == 1
    assert not AuditEvent.objects.exists()


def test_the_role_is_checked_before_the_reason(make_user, serology):
    """A role that may not change the catalog is refused as such, whatever else it sent."""
    with pytest.raises(PermissionDenied):
        update_section(
            actor=make_user("tech", "technologist"),
            section_id=serology.pk,
            expected_revision=1,
            reason="",
            name="No",
        )


def test_a_role_removed_before_the_change_is_held_refuses_it(make_user, serum):
    actor = make_user("leaving", "supervisor")
    actor.groups.clear()  # the instance the caller holds still has its cached groups unread
    with pytest.raises(PermissionDenied):
        update_specimen_type(
            actor=actor, specimen_type_id=serum.pk, expected_revision=1, reason="x", name="No"
        )
    assert not AuditEvent.objects.exists()


def test_a_stale_revision_is_refused(keeper, serology, serum, mmol):
    with pytest.raises(ValidationError, match=SECTION_CHANGED):
        update_section(
            actor=keeper, section_id=serology.pk, expected_revision=2, reason="x", name="New"
        )
    with pytest.raises(ValidationError, match=SPECIMEN_TYPE_CHANGED):
        update_specimen_type(
            actor=keeper, specimen_type_id=serum.pk, expected_revision=0, reason="x", name="New"
        )
    with pytest.raises(ValidationError, match=UNIT_CHANGED):
        update_unit(actor=keeper, unit_id=mmol.pk, expected_revision=3, reason="x", symbol="M")
    assert not AuditEvent.objects.exists()


def test_a_reason_is_required_and_a_save_that_changes_nothing_is_refused(keeper, serology, mmol):
    with pytest.raises(ValidationError) as missing:
        update_section(
            actor=keeper, section_id=serology.pk, expected_revision=1, reason=" ", name="New"
        )
    assert missing.value.message_dict == {"reason": ["A reason is required."]}
    with pytest.raises(ValidationError, match="Change at least one detail"):
        update_section(
            actor=keeper, section_id=serology.pk, expected_revision=1, reason="x", name="Serology"
        )
    with pytest.raises(ValidationError, match="Change at least one detail"):
        # Spaces around the symbol are not a change.
        update_unit(
            actor=keeper, unit_id=mmol.pk, expected_revision=1, reason="x", symbol=" mmol/L "
        )
    assert not AuditEvent.objects.exists()


def test_a_code_never_changes(keeper, serology, serum, mmol):
    for call in (
        lambda: update_section(
            actor=keeper, section_id=serology.pk, expected_revision=1, reason="x", code="SERO"
        ),
        lambda: update_specimen_type(
            actor=keeper, specimen_type_id=serum.pk, expected_revision=1, reason="x", code="SER"
        ),
        lambda: update_unit(
            actor=keeper, unit_id=mmol.pk, expected_revision=1, reason="x", code="MMOL"
        ),
    ):
        with pytest.raises(ValidationError) as refused:
            call()
        assert refused.value.message_dict == {"code": ["A code never changes once saved."]}
    # The same code, typed in lower case, is not a change of code.
    update_section(
        actor=keeper,
        section_id=serology.pk,
        expected_revision=1,
        reason="x",
        code="serology",
        name="Serology and immunology",
    )
    assert Section.objects.get().code == "SEROLOGY"


def test_codes_are_unique_and_names_unique_among_active_records(keeper, serology, serum, mmol):
    with pytest.raises(ValidationError, match="Another section already uses this code."):
        create_section(actor=keeper, code="serology", name="Other")
    with pytest.raises(ValidationError, match="Another active section already has this name."):
        create_section(actor=keeper, code="SERO2", name="SEROLOGY")
    with pytest.raises(ValidationError, match="Another specimen type already uses this code."):
        create_specimen_type(actor=keeper, code="SERUM", name="Other", coolant="ambient")
    with pytest.raises(ValidationError, match="Another active specimen type already has this"):
        create_specimen_type(actor=keeper, code="SER2", name="serum", coolant="ambient")
    with pytest.raises(ValidationError, match="Another unit already uses this code."):
        create_unit(actor=keeper, code="mmol-l", symbol="mmol/l")
    with pytest.raises(ValidationError, match="Another unit already has this symbol."):
        create_unit(actor=keeper, code="MMOL2", symbol="mmol/L")
    # A retired record's name is free for a new one; its code is not.
    update_section(
        actor=keeper, section_id=serology.pk, expected_revision=1, reason="x", is_active=False
    )
    create_section(actor=keeper, code="SERO2", name="Serology")
    with pytest.raises(ValidationError, match="Another active section already has this name."):
        update_section(
            actor=keeper, section_id=serology.pk, expected_revision=2, reason="x", is_active=True
        )


def test_a_unit_symbol_is_stored_exactly_as_written(keeper):
    """Case, micro signs and superscripts are kept: mg and Mg are two units, and the micro sign
    and the Greek mu are two characters."""
    milli = create_unit(actor=keeper, code="MG", symbol="mg")
    mega = create_unit(actor=keeper, code="MEGAG", symbol="Mg")
    micro_sign = create_unit(actor=keeper, code="UG-SIGN", symbol="µg")
    greek_mu = create_unit(actor=keeper, code="UG-MU", symbol="μg")
    superscript = create_unit(actor=keeper, code="E9-L", symbol="×10⁹/L")
    stored = {unit.pk: unit.symbol for unit in Unit.objects.all()}
    assert stored == {
        milli.pk: "mg",
        mega.pk: "Mg",
        micro_sign.pk: "µg",
        greek_mu.pk: "μg",
        superscript.pk: "×10⁹/L",
    }


@pytest.mark.parametrize("code", ["mmol/L", "10*3/uL", "[iU]/L", "%", "{cells}/uL", "g/dL"])
def test_a_ucum_code_of_ascii_characters_is_accepted(keeper, code):
    assert create_unit(actor=keeper, code="U1", symbol="any", ucum_code=code).ucum_code == code


@pytest.mark.parametrize("code", ["10 9/L", "µmol/L", "mmol/L\t", "×10*3"])
def test_a_ucum_code_with_spaces_or_other_characters_is_refused(keeper, code):
    with pytest.raises(ValidationError) as refused:
        create_unit(actor=keeper, code="U1", symbol="any", ucum_code=code.replace("\t", "\tx"))
    assert "ucum_code" in refused.value.message_dict
    assert not Unit.objects.exists()


def test_a_symbol_is_required(keeper):
    with pytest.raises(ValidationError) as refused:
        create_unit(actor=keeper, code="BLANK", symbol="   ")
    assert "symbol" in refused.value.message_dict


def test_a_section_lead_must_be_a_supervisor_now(make_user, keeper, serology, clinic):
    admin = make_user("head", "admin")
    tech = make_user("tech", "technologist")
    inactive = make_user("gone", "supervisor", is_active=False)
    portal = make_user("portal", client=clinic)
    for lead in (tech, inactive, portal):
        with pytest.raises(ValidationError) as refused:
            create_section(actor=keeper, code="NEW", name="New", lead=lead)
        assert refused.value.message_dict == {"lead": [LEAD_REFUSED]}
        with pytest.raises(ValidationError):
            update_section(
                actor=keeper, section_id=serology.pk, expected_revision=1, reason="x", lead=lead
            )
    assert create_section(actor=keeper, code="NEW", name="New", lead=admin).lead == admin
    section = update_section(
        actor=keeper, section_id=serology.pk, expected_revision=1, reason="Lead", lead=keeper
    )
    assert section.lead == keeper
    event = AuditEvent.objects.get(action="section.updated")
    assert (event.before["lead"], event.after["lead"]) == (None, keeper.pk)


def test_a_lead_who_lost_the_role_stays_until_changed(make_user, keeper, serology):
    """A lead already on the section is kept when other details change; choosing them again after
    they lost the role is refused."""
    lead = make_user("lead", "supervisor")
    update_section(
        actor=keeper, section_id=serology.pk, expected_revision=1, reason="Lead", lead=lead
    )
    lead.groups.clear()
    update_section(
        actor=keeper,
        section_id=serology.pk,
        expected_revision=2,
        reason="Rename",
        name="Serology and immunology",
        lead=lead,
    )
    assert Section.objects.get().lead == lead
    update_section(
        actor=keeper, section_id=serology.pk, expected_revision=3, reason="No lead", lead=None
    )
    with pytest.raises(ValidationError, match="Laboratory supervisor"):
        update_section(
            actor=keeper, section_id=serology.pk, expected_revision=4, reason="x", lead=lead
        )


def test_audit_payloads_hold_the_catalog_fields_only(keeper):
    """The audit event records the record's own fields; a lead is recorded by account id, never
    with contact details."""
    create_section(actor=keeper, code="CLINPATH", name="Clinical pathology", lead=keeper)
    event = AuditEvent.objects.get()
    assert set(event.after) == {"id", "code", "name", "lead", "is_active", "revision"}
    assert event.after["lead"] == keeper.pk
    assert keeper.email not in str(event.after)
