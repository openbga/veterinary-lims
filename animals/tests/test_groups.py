"""Group history, ownership, eligibility and competing changes on PostgreSQL."""

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import DatabaseError, IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor

from animals.group_selectors import offered_groups
from animals.groups import create_group, update_group
from animals.models import AnimalGroup, GroupKind, GroupNumberCounter
from animals.services import update_species
from animals.tests.test_review_animal_concurrency import after_pending_change
from clients.models import Client, ClientSite
from clients.services import update_client, update_site
from core.models import AuditEvent


@pytest.fixture
def premises(clinic):
    return ClientSite.objects.create(client=clinic, kind="premises", name="Blue Meadow")


@pytest.fixture
def values(keeper, clinic, premises, chicken):
    return dict(
        actor=keeper,
        client_id=clinic.pk,
        premises_id=premises.pk,
        species_id=chicken.pk,
        name=" West house ",
        kind="flock",
        production_class=" Layers ",
    )


def edit(group, **overrides):
    data = dict(
        actor=group.created_by,
        group_id=group.pk,
        expected_revision=group.revision,
        premises_id=group.premises_id,
        name=group.name,
        kind=group.kind,
        species_id=group.species_id,
        production_class=group.production_class,
        is_active=group.is_active,
        reason=" Correct the register ",
    )
    return update_group(**(data | overrides))


@pytest.mark.parametrize("kind", GroupKind.values)
def test_record_correct_retire_and_reactivate(values, kind, clinic, keeper, dog):
    group = create_group(**(values | {"kind": kind}))
    assert (group.number, group.name, group.production_class) == (
        "GR-000001",
        "West house",
        "Layers",
    )
    assert list(offered_groups([clinic.pk])) == [group]
    assert not offered_groups([Client.objects.create(name="Other").pk]).exists()
    created = AuditEvent.objects.get(action="animal_group.created")
    assert created.actor == keeper and created.object_id == str(group.pk)
    assert (
        created.after["number"] == group.number and created.after["premises_label"] == "Blue Meadow"
    )
    with pytest.raises(ValidationError, match="Change at least"):
        edit(group)
    with pytest.raises(ValidationError, match="reason"):
        edit(group, reason="  ", name="East")
    with pytest.raises(ValidationError, match="changed"):
        edit(group, expected_revision=True, name="East")
    moved = ClientSite.objects.create(client=clinic, kind="premises", name="Green Brook")
    new = edit(group, name="East", species_id=dog.pk, premises_id=moved.pk, is_active=False)
    assert new.number == group.number and new.revision == 2 and new.species == dog
    assert not offered_groups([clinic.pk]).exists()
    event = AuditEvent.objects.get(action="animal_group.updated")
    assert event.reason == "Correct the register" and event.actor == keeper
    assert event.before == created.after
    assert event.after["premises_label"] == moved.name
    with pytest.raises(ValidationError, match="changed"):
        edit(group, name="Wrong")
    assert edit(new, is_active=True).revision == 3
    assert AuditEvent.objects.count() == 3


@pytest.mark.parametrize(
    "field,value",
    [
        ("kind", "owner"),
        ("name", " \u2002 "),
        ("name", "x" * 81),
        ("production_class", "x" * 81),
        ("species_id", True),
        ("species_id", (1, 2)),
        ("client_id", 2**63),
        ("premises_id", -1),
    ],
)
def test_invalid_group_never_uses_a_number(values, field, value):
    with pytest.raises(ValidationError):
        create_group(**(values | {field: value}))
    assert not AnimalGroup.objects.exists() and not GroupNumberCounter.objects.exists()


def test_group_and_number_roll_back_with_audit(values, monkeypatch):
    def fail(**kwargs):
        raise RuntimeError("audit write failed")

    with monkeypatch.context() as patch:
        patch.setattr("animals.groups.record_event", fail)
        with pytest.raises(RuntimeError, match="audit"):
            create_group(**values)
    assert not GroupNumberCounter.objects.exists() and not AnimalGroup.objects.exists()
    group = create_group(**values)
    with monkeypatch.context() as patch:
        patch.setattr("animals.groups.record_event", fail)
        with pytest.raises(RuntimeError, match="audit"):
            edit(group, name="East")
    group.refresh_from_db()
    assert group.name == "West house" and group.revision == 1
    assert AuditEvent.objects.count() == 1


@pytest.mark.parametrize("role", ["billing", "pathologist", "portal", "none"])
def test_service_refuses_read_only_and_portal_accounts(values, make_user, clinic, role):
    actor = (
        make_user("portal", client=clinic)
        if role == "portal"
        else make_user(role, role)
        if role != "none"
        else make_user("none", is_superuser=True)
    )
    with pytest.raises(PermissionDenied):
        create_group(**(values | {"actor": actor}))
    group = create_group(**values)
    with pytest.raises(PermissionDenied):
        edit(group, actor=actor, is_active=False)
    assert AuditEvent.objects.count() == 1


def test_same_organization_premises_and_identity_are_database_rules(
    values, premises, clinic, keeper
):
    other = Client.objects.create(name="Other")
    away = ClientSite.objects.create(client=other, kind="premises", name="Elsewhere")
    office = ClientSite.objects.create(client=clinic, kind="office", name="Office")
    for site in [office, away]:
        with pytest.raises(ValidationError, match="premises"):
            create_group(**(values | {"premises_id": site.pk}))
    group = create_group(**values)
    for changes in (
        {"id": group.pk + 1},
        {"number": "GR-222222"},
        {"client": other},
        {"premises": away},
        {"premises": office},
        {"kind": "farm"},
        {"name": "\u2002"},
    ):
        with pytest.raises(IntegrityError), transaction.atomic():
            AnimalGroup.objects.filter(pk=group.pk).update(**changes)
    for changes in ({"client": other}, {"kind": "office"}):
        with pytest.raises(IntegrityError), transaction.atomic():
            ClientSite.objects.filter(pk=premises.pk).update(**changes)
    with pytest.raises(ValidationError, match="Move the group"):
        update_site(
            actor=keeper, site_id=premises.pk, expected_revision=1, reason="Edit", kind="office"
        )
    with pytest.raises(IntegrityError), transaction.atomic():
        group.delete()
    with pytest.raises(IntegrityError), transaction.atomic():
        GroupNumberCounter.objects.update(last=0)


@pytest.mark.parametrize("what", ["client", "site", "species"])
def test_retired_choice_may_stay_but_cannot_be_chosen_again(
    values, clinic, premises, chicken, what
):
    group = create_group(**values)
    source = {"client": clinic, "site": premises, "species": chicken}[what]
    source.is_active = False
    source.save()
    with pytest.raises(ValidationError):
        create_group(**values)
    assert not offered_groups([clinic.pk]).exists()
    inactive = edit(group, is_active=False)
    with pytest.raises(ValidationError):
        edit(inactive, is_active=True)


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("pending", ["client", "site", "species", "role", "group"])
def test_group_waits_and_rechecks(pending, values, keeper, clinic, premises, chicken):
    group = create_group(**values) if pending == "group" else None

    def change():
        args = dict(actor=keeper, expected_revision=1, is_active=False, reason="Retire")
        if pending == "client":
            update_client(client_id=clinic.pk, **args)
        elif pending == "site":
            update_site(site_id=premises.pk, **args)
        elif pending == "species":
            update_species(species_id=chicken.pk, **args)
        elif pending == "role":
            keeper.groups.clear()
        else:
            edit(group, name="East")

    with pytest.raises(PermissionDenied if pending == "role" else ValidationError):
        after_pending_change(
            change, lambda: edit(group, name="South") if group else create_group(**values)
        )
    if group:
        assert AnimalGroup.objects.get().name == "East"
        assert AuditEvent.objects.filter(action="animal_group.updated").count() == 1
    else:
        assert not AnimalGroup.objects.exists()


@pytest.mark.django_db(transaction=True)
def test_group_upgrade_and_refused_reversal(values):
    try:
        executor = MigrationExecutor(connection)
        executor.migrate([("animals", "0005_species_and_breed_keep_their_ids")])
        assert AnimalGroup._meta.db_table not in connection.introspection.table_names()
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())
        group = create_group(**values)
        with pytest.raises(DatabaseError, match="Refusing to unapply animals.0006"):
            MigrationExecutor(connection).migrate(
                [("animals", "0005_species_and_breed_keep_their_ids")]
            )
        assert AnimalGroup.objects.get() == group
        assert AuditEvent.objects.filter(object_type="animals.animalgroup").exists()
    finally:
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())
