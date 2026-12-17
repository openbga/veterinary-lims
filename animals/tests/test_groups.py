"""Group history, ownership, eligibility and competing changes on PostgreSQL."""

import pytest
from django.core import signing
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import DatabaseError, IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor

from animals.group_selectors import offered_groups
from animals.groups import CONFIRMATION_SALT, DuplicateGroup, create_group, update_group
from animals.models import AnimalGroup, GroupKind, GroupNumberCounter
from animals.services import CONFIRMATION_SALT as IDENTIFIER_SALT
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


# --- Same-named groups at one premises -----------------------------------------------------------


def confirmed(call, **values):
    """Run `call`; when it finds a same-named group, confirm the notice it issued and run it
    again, as a person ticking "save anyway" does."""
    try:
        return call(**values)
    except DuplicateGroup as notice:
        return call(**values, confirm_duplicates=True, confirmation=notice.confirmation)


@pytest.mark.parametrize(
    "name", ["West house", "west HOUSE", "  West   house ", "WEST\u00a0HOUSE", "Ｗｅｓｔ house"]
)
def test_same_name_at_the_same_premises_asks_and_saves_when_confirmed(values, keeper, name):
    first = create_group(**values)
    with pytest.raises(DuplicateGroup) as notice:
        create_group(**(values | {"name": name}))
    assert notice.value.holders == [first] and first.number in str(notice.value)
    assert AnimalGroup.objects.count() == 1 and GroupNumberCounter.objects.get().last == 1
    assert AuditEvent.objects.count() == 1
    second = create_group(
        **(values | {"name": name}),
        confirm_duplicates=True,
        confirmation=notice.value.confirmation,
    )
    assert second.number == "GR-000002" and second.name == name.strip()
    event = AuditEvent.objects.get(action="animal_group.created", object_id=str(second.pk))
    assert event.actor == keeper and event.after["confirmed_duplicate_of"] == [first.number]
    created = AuditEvent.objects.get(action="animal_group.created", object_id=str(first.pk))
    assert "confirmed_duplicate_of" not in created.after


def test_other_premises_client_name_or_an_inactive_group_does_not_match(values, clinic, keeper):
    first = create_group(**values)
    moved = ClientSite.objects.create(client=clinic, kind="premises", name="Green Brook")
    other = Client.objects.create(name="Other Example Farm")
    away = ClientSite.objects.create(client=other, kind="premises", name="Blue Meadow")
    saved = [
        create_group(**(values | {"premises_id": moved.pk})),
        create_group(**(values | {"client_id": other.pk, "premises_id": away.pk})),
        # Punctuation and the spaces between words still count.
        create_group(**(values | {"name": "West-house"})),
        create_group(**(values | {"name": "Westhouse"})),
    ]
    edit(first, is_active=False)
    saved.append(create_group(**values))
    assert len(saved) == 5 and AnimalGroup.objects.count() == 6
    assert not AuditEvent.objects.filter(after__has_key="confirmed_duplicate_of").exists()


@pytest.mark.parametrize("change", ["rename", "move", "reactivate"])
def test_rename_move_and_reactivation_ask_and_save_when_confirmed(values, clinic, change):
    moved = ClientSite.objects.create(client=clinic, kind="premises", name="Green Brook")
    first = create_group(**values)
    if change == "rename":
        subject = create_group(**(values | {"name": "East house"}))
        holder, changes = first, {"name": " west  HOUSE "}
    elif change == "move":
        subject = create_group(**(values | {"premises_id": moved.pk}))
        holder, changes = first, {"premises_id": first.premises_id}
    else:
        subject = edit(first, is_active=False)
        holder, changes = create_group(**values), {"is_active": True}
    with pytest.raises(DuplicateGroup) as notice:
        edit(subject, **changes)
    assert notice.value.holders == [holder]
    stored = AnimalGroup.objects.get(pk=subject.pk)
    assert (stored.revision, stored.name, stored.premises_id, stored.is_active) == (
        subject.revision,
        subject.name,
        subject.premises_id,
        subject.is_active,
    )
    saved = edit(
        subject, **changes, confirm_duplicates=True, confirmation=notice.value.confirmation
    )
    assert saved.revision == subject.revision + 1
    event = AuditEvent.objects.filter(action="animal_group.updated").latest("occurred_at")
    assert event.after["confirmed_duplicate_of"] == [holder.number]
    assert "confirmed_duplicate_of" not in event.before
    # Its name (apart from letter case and spacing) and premises stay: not asked again.
    kept = edit(saved, kind="pen", name=saved.name.upper(), production_class="Pullets")
    assert "confirmed_duplicate_of" not in AuditEvent.objects.latest("occurred_at").after
    assert not edit(kept, is_active=False).is_active


def test_a_group_with_the_name_added_after_the_notice_asks_again(values, make_user, keeper):
    first = create_group(**values)
    with pytest.raises(DuplicateGroup) as shown:
        create_group(**values)
    other = confirmed(create_group, **values)
    with pytest.raises(DuplicateGroup) as again:
        create_group(**values, confirm_duplicates=True, confirmation=shown.value.confirmation)
    assert again.value.holders == [first, other]
    assert again.value.confirmation != shown.value.confirmation
    assert AnimalGroup.objects.count() == 2
    colleague = make_user("colleague", "client_services")
    facts = signing.loads(again.value.confirmation, salt=CONFIRMATION_SALT)
    for actor, token in (
        (colleague, again.value.confirmation),  # another account's notice
        (keeper, "forged"),
        (keeper, ""),
        # The same facts signed as an identifier's confirmation.
        (keeper, signing.dumps(facts, salt=IDENTIFIER_SALT)),
    ):
        with pytest.raises(DuplicateGroup):
            create_group(**(values | {"actor": actor}), confirm_duplicates=True, confirmation=token)
    with pytest.raises(ValidationError, match="true or false"):
        create_group(**values, confirm_duplicates="yes", confirmation=again.value.confirmation)
    third = create_group(**values, confirm_duplicates=True, confirmation=again.value.confirmation)
    event = AuditEvent.objects.get(action="animal_group.created", object_id=str(third.pk))
    assert event.after["confirmed_duplicate_of"] == [first.number, other.number]


@pytest.mark.parametrize("role", ["billing", "pathologist", "portal", "none"])
def test_refused_roles_are_refused_before_the_name_is_compared(values, make_user, clinic, role):
    create_group(**values)
    east = create_group(**(values | {"name": "East house"}))
    with pytest.raises(DuplicateGroup) as notice:
        create_group(**values)
    actor = (
        make_user("portal", client=clinic)
        if role == "portal"
        else make_user(role, role)
        if role != "none"
        else make_user("none", is_superuser=True)
    )
    for confirm in ({}, {"confirm_duplicates": True, "confirmation": notice.value.confirmation}):
        with pytest.raises(PermissionDenied):
            create_group(**(values | {"actor": actor}), **confirm)
        with pytest.raises(PermissionDenied):
            edit(east, actor=actor, name="West house", **confirm)
    assert AnimalGroup.objects.count() == 2 and AuditEvent.objects.count() == 2
    assert AnimalGroup.objects.get(pk=east.pk).name == "East house"


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("change", ["create", "rename"])
def test_concurrent_same_name_waits_and_asks(values, change):
    other = create_group(**(values | {"name": "East house"})) if change == "rename" else None

    def save():
        if other is None:
            return create_group(**values)
        return edit(other, name="West house")

    with pytest.raises(DuplicateGroup) as notice:
        after_pending_change(lambda: create_group(**(values | {"name": "WEST HOUSE"})), save)
    (holder,) = notice.value.holders
    assert holder.name == "WEST HOUSE"
    assert AnimalGroup.objects.filter(name__iexact="west house").count() == 1
    if other is not None:
        assert AnimalGroup.objects.get(pk=other.pk).name == "East house"
