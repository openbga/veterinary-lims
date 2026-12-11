"""Laboratory-made specimens through their normal write and order services."""

import datetime

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connection, transaction
from django.utils import timezone

from accessions import derived
from accessions.days import laboratory_date, laboratory_today
from accessions.derived import add_derived_specimen, correct_derived_specimen
from accessions.order_selectors import offered_tests, specimen_orders
from accessions.services import cancel_accession, correct_accession
from accessions.specimen_models import DerivedKind, Specimen
from accessions.specimen_selectors import orderable_specimens
from accessions.specimens import correct_specimen, decide_specimen
from core.models import AuditEvent

from .order_fixtures import cancel, place

pytest_plugins = ["accessions.tests.order_fixtures"]


def derive(actor, parent, chosen_type, **changes):
    values = {
        "actor": actor,
        "parent_id": parent,
        "expected_revision": parent.revision,
        "specimen_type": chosen_type,
        "type_shown": chosen_type.name,
        "kind": DerivedKind.ALIQUOT,
        "made_on": laboratory_today(),
    }
    return add_derived_specimen(**(values | changes))


def edit(actor, child, **changes):
    values = {
        "actor": actor,
        "specimen_id": child,
        "expected_revision": child.revision,
        "parent_revision": child.parent.revision,
        "specimen_type": child.specimen_type,
        "type_shown": child.specimen_type.name,
        "kind": child.kind,
        "made_on": child.made_on,
        "reason": "Checked the bench record.",
    }
    return correct_derived_specimen(**(values | changes))


def events(child):
    return AuditEvent.objects.filter(object_type="accessions.specimen", object_id=str(child.pk))


@pytest.mark.django_db
@pytest.mark.parametrize("kind", DerivedKind.values)
def test_derivation_preserves_specimen_identity_and_omits_receipt_facts(cs, specimen, edta, kind):
    child = derive(cs, specimen, edta, kind=kind)
    child.refresh_from_db()
    assert (child.parent_id, child.accession_id, child.subject_id) == (
        specimen.pk,
        specimen.accession_id,
        specimen.subject_id,
    )
    assert (child.code, child.kind, child.made_on, child.specimen_type_id) == (
        f"{specimen.code}.1",
        kind,
        laboratory_today(),
        edta.pk,
    )
    assert child.is_testable and not child.is_pending
    assert (
        child.containers,
        child.collected_on,
        child.decision,
        child.decided_at,
        child.decided_by,
    ) == (None, None, None, None, None)
    assert (child.coolant_state, child.container_problems, child.deviation) == ("", [], "")
    event = events(child).get()
    assert event.action == "specimen.derived" and event.actor == cs
    assert event.after == {
        "code": child.code,
        "parent": specimen.code,
        "kind": kind,
        "made_on": child.made_on.isoformat(),
        "is_demonstration": False,
        "accession": specimen.accession.number,
        "subject": specimen.subject_id,
        "animal": specimen.subject.animal.number,
        "specimen_type": edta.pk,
        "specimen_type_name": edta.name,
        "specimen_type_code": edta.code,
    }


@pytest.mark.django_db
def test_distinct_sibling_series_and_rollback(cs, specimen, serum, add, monkeypatch):
    first = derive(cs, specimen, serum)
    nested = derive(cs, first, serum)
    with monkeypatch.context() as m:

        def fail(**kwargs):
            raise RuntimeError("audit unavailable")

        m.setattr(derived, "record_event", fail)
        with pytest.raises(RuntimeError, match="audit unavailable"):
            derive(cs, specimen, serum)
    second = derive(cs, specimen, serum)
    assert [row.code for row in (first, nested, second)] == [
        f"{specimen.code}.1",
        f"{specimen.code}.1.1",
        f"{specimen.code}.2",
    ]
    second_received = add(decision="accepted")
    assert second_received.code == f"{specimen.accession.number}-2"
    assert derive(cs, second_received, serum).code == f"{second_received.code}.1"


@pytest.mark.django_db
def test_identifiers_that_no_longer_fit_give_a_domain_error(cs, specimen, serum):
    tip = specimen
    while len(tip.code) + 2 <= Specimen._meta.get_field("code").max_length:
        tip = derive(cs, tip, serum)
    with pytest.raises(ValidationError, match="identifier exceeds"):
        derive(cs, tip, serum)
    assert not Specimen.objects.filter(parent=tip).exists()


@pytest.mark.django_db
@pytest.mark.parametrize("decision", ["pending", "rejected", "deviation"])
def test_receipt_eligibility_for_new_children(cs, add, serum, leaked, decision):
    details = {
        "deviation": {
            "deviation": "Warm on receipt.",
            "report_statement": "Consider the temperature.",
        },
        "rejected": {"rejection_reason": leaked, "rejection_note": "Container empty."},
    }
    parent = add(decision=decision, **details.get(decision, {}))
    if decision == "deviation":
        child = derive(cs, parent, serum)
        assert orderable_specimens().filter(pk=child.pk).exists()
    else:
        with pytest.raises(ValidationError, match="accepted specimen"):
            derive(cs, parent, serum)
        assert not Specimen.objects.filter(parent=parent).exists()


@pytest.mark.django_db
def test_rejecting_or_moving_parent_with_children_is_refused(
    cs, add, receive, rex, rex2, serum, leaked
):
    accession = receive(animals=[rex, rex2])
    subjects = list(accession.subjects.order_by("pk"))
    root = add(accession_id=accession.pk, subject=subjects[0], decision="accepted")
    derive(cs, root, serum)
    for changes in (
        {"subject": subjects[1]},
        {
            "decision": "rejected",
            "rejection_reason": leaked,
            "reason_shown": leaked.label,
            "rejection_note": "Container empty.",
        },
    ):
        with pytest.raises(ValidationError, match="Other specimens"):
            correct_specimen(
                actor=cs,
                specimen_id=root,
                expected_revision=root.revision,
                reason="Checked the log.",
                **changes,
            )
    root.refresh_from_db()
    assert root.revision == 1 and root.subject == subjects[0] and root.decision == "accepted"
    assert events(root).count() == 1


@pytest.mark.django_db
def test_correction_audits_before_and_after_and_requires_a_fresh_parent_and_child(
    cs, sup, specimen, serum, edta
):
    child = derive(cs, specimen, serum)
    updated = edit(sup, child, kind="block", specimen_type=edta, type_shown=edta.name)
    event = events(child).get(action="specimen.derived_corrected")
    assert event.actor == sup and event.reason == "Checked the bench record."
    assert (event.before["kind"], event.before["specimen_type_name"]) == ("aliquot", serum.name)
    assert (event.after["kind"], event.after["specimen_type_name"]) == ("block", edta.name)
    assert event.before["parent"] == event.after["parent"] == specimen.code
    assert child.revision + 1 == updated.revision
    with pytest.raises(ValidationError, match="changed"):
        edit(sup, child, kind="slide")
    correct_specimen(
        actor=cs,
        specimen_id=specimen,
        expected_revision=specimen.revision,
        containers=2,
        reason="Count checked.",
    )
    with pytest.raises(ValidationError, match="changed"):
        edit(sup, updated, kind="slide")
    assert events(child).count() == 2


@pytest.mark.django_db
def test_unchanged_or_blank_correction_refused_and_retired_held_type_can_stay(cs, specimen, serum):
    child = derive(cs, specimen, serum)
    with pytest.raises(ValidationError, match="Change at least"):
        edit(cs, child)
    with pytest.raises(ValidationError, match="required"):
        edit(cs, child, kind="slide", reason="\u001c\u00a0\u2007\u202f")
    serum.is_active = False
    serum.save()
    with pytest.raises(ValidationError, match="active"):
        derive(cs, specimen, serum)
    assert edit(cs, child, kind="slide").specimen_type_id == serum.pk


@pytest.mark.django_db
def test_demonstration_flag_is_typed_at_receipt_and_cannot_be_overridden_on_a_child(
    cs, add, specimen, serum
):
    # Ruled (Q2): only the received specimen accepts a demonstration flag.
    with pytest.raises(ValidationError, match="Give yes or no"):
        add(is_demonstration="yes")
    with pytest.raises(TypeError, match="is_demonstration"):
        derive(cs, specimen, serum, is_demonstration=True)
    assert not Specimen.objects.filter(parent=specimen).exists()


@pytest.mark.django_db
def test_a_type_rename_refuses_even_a_preselected_held_type(cs, specimen, serum):
    child = derive(cs, specimen, serum)
    serum.name = "Serum portion"
    serum.save()
    with pytest.raises(ValidationError, match="now called Serum portion"):
        edit(cs, child, kind="slide", type_shown="Serum")
    with pytest.raises(ValidationError, match="now called Serum portion"):
        derive(cs, specimen, serum, type_shown="Serum")


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("field", "bad"),
    [
        ("parent_id", True),
        ("expected_revision", 1.0),
        ("kind", "other"),
        ("made_on", None),
        ("made_on", timezone.now()),
        ("specimen_type", "1"),
        ("type_shown", None),
    ],
)
def test_service_boundary_rejects_malformed_arguments(cs, specimen, serum, field, bad):
    with pytest.raises(ValidationError):
        derive(cs, specimen, serum, **{field: bad})
    assert not Specimen.objects.filter(parent=specimen).exists()


@pytest.mark.django_db
def test_receipt_and_derived_services_cannot_change_each_others_rows(cs, specimen, edta):
    child = derive(cs, specimen, edta)
    with pytest.raises(ValidationError, match="derived specimen correction"):
        correct_specimen(
            actor=cs, specimen_id=child, expected_revision=1, containers=3, reason="Recounted."
        )
    with pytest.raises(ValidationError, match="no receipt decision"):
        decide_specimen(actor=cs, specimen_id=child, expected_revision=1, decision="accepted")
    with pytest.raises(ValidationError, match="made from another"):
        edit(cs, child, specimen_id=specimen, kind="block")
    assert events(child).count() == 1


@pytest.mark.django_db
@pytest.mark.parametrize(
    "role",
    [
        "admin",
        "supervisor",
        "technologist",
        "client_services",
        "billing",
        "pathologist",
        "",
        "portal",
        "inactive",
    ],
)
def test_services_enforce_existing_role_matrix(cs, make_user, clinic, specimen, serum, role):
    roles = () if not role else (("supervisor",) if role in ("portal", "inactive") else (role,))
    actor = make_user(
        "operator",
        *roles,
        client=clinic if role == "portal" else None,
        is_active=role != "inactive",
    )
    if role in ("admin", "supervisor", "technologist", "client_services"):
        child = derive(actor, specimen, serum)
    else:
        with pytest.raises(PermissionDenied):
            derive(actor, specimen, serum)
        child = derive(cs, specimen, serum)
    if role in ("admin", "supervisor", "client_services"):
        assert edit(actor, child, kind="slide").kind == "slide"
    else:
        with pytest.raises(PermissionDenied):
            edit(actor, child, kind="slide")


@pytest.mark.django_db
def test_orders_use_derived_type_and_original_species_and_only_its_own_orders(
    cs, specimen, edta, serum, chem, cbc, titre, cow_pcr
):
    child = derive(cs, specimen, edta)
    inside, outside = offered_tests(child)
    assert set(inside) == {chem, cbc}
    assert set(outside) == {titre, cow_pcr}
    (root_order,) = place(cs, specimen, chem)
    assert not specimen_orders(child).exists()
    (child_order,) = place(cs, child, chem)
    assert list(specimen_orders(child)) == [child_order]
    assert list(specimen_orders(specimen)) == [root_order]
    with pytest.raises(ValidationError, match="Already ordered"):
        place(cs, child, chem)
    with pytest.raises(ValidationError, match="Tests are ordered"):
        edit(cs, child, specimen_type=serum, type_shown=serum.name)
    cancel(cs, child_order)
    changed = edit(cs, child, specimen_type=serum, type_shown=serum.name)
    assert changed.specimen_type == serum
    place(cs, changed, chem)


@pytest.mark.django_db
def test_cancelled_accession_keeps_lineage_and_freezes_derived_writes(cs, specimen, serum, chem):
    child = derive(cs, specimen, serum)
    cancel_accession(
        actor=cs, accession_id=specimen.accession_id, expected_revision=1, reason="Duplicate."
    )
    for write in (
        lambda: derive(cs, specimen, serum),
        lambda: edit(cs, child, kind="slide"),
        lambda: place(cs, child, chem),
    ):
        with pytest.raises(ValidationError, match="cancelled"):
            write()
    assert not orderable_specimens().filter(pk=child.pk).exists()
    assert events(child).count() == 1


@pytest.mark.django_db
def test_lab_calendar_bounds_apply_in_both_directions(cs, add, receive, rex, serum):
    received = timezone.now() - datetime.timedelta(days=3)
    first_day = laboratory_date(received)
    accession = receive(animals=[rex], received_at=received, collected_on=first_day)
    root = add(accession_id=accession.pk, subject=accession.subjects.get(), decision="accepted")
    with pytest.raises(ValidationError, match="accession was received"):
        derive(cs, root, serum, made_on=first_day - datetime.timedelta(days=1))
    with pytest.raises(ValidationError, match="not come yet"):
        derive(cs, root, serum, made_on=laboratory_today() + datetime.timedelta(days=1))
    child = derive(cs, root, serum, made_on=first_day + datetime.timedelta(days=1))
    with pytest.raises(ValidationError, match="parent was made"):
        derive(cs, child, serum, made_on=first_day)
    grandchild = derive(cs, child, serum, made_on=child.made_on)
    with pytest.raises(ValidationError, match=grandchild.code):
        edit(cs, child, made_on=laboratory_today())
    with pytest.raises(ValidationError, match=child.code):
        correct_accession(
            actor=cs,
            accession_id=accession.pk,
            expected_revision=1,
            received_at=received + datetime.timedelta(days=2),
            reason="Checked receipt.",
        )
    accession.refresh_from_db()
    assert accession.received_at == received and accession.revision == 1


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("isolation", ["REPEATABLE READ", "SERIALIZABLE"])
def test_services_refuse_stricter_isolation(cs, specimen, serum, isolation):
    child = derive(cs, specimen, serum)
    for action in (lambda: derive(cs, specimen, serum), lambda: edit(cs, child, kind="cassette")):
        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute(f"SET TRANSACTION ISOLATION LEVEL {isolation}")
            with pytest.raises(ValidationError, match="READ COMMITTED"):
                action()
