"""Run the real forward and reverse operations on private pytest PostgreSQL databases."""

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import DatabaseError, connection
from django.db.migrations.executor import MigrationExecutor

from accessions.tests.migration_helpers import current_subject_columns
from accounts.models import User
from animals.models import Animal, AnimalIdentifier, AnimalNumberCounter, Species
from animals.services import create_animal
from clients.models import Client
from core import demo
from core.management.commands.reset_demo import Command
from core.models import AuditEvent, Lab


@pytest.fixture(autouse=True)
def seed_before_panels(monkeypatch):
    """Rule 26: these releases' demonstrations had no panels (the panels item); seed without them,
    so the order seed orders the panel's tests one by one as before."""
    monkeypatch.setattr("catalog.demo_panels.seed_demo_panels", lambda ctx: None)
    monkeypatch.setattr("accessions.order_seed.seed_panel_order", lambda *args, **kwargs: None)


pytestmark = pytest.mark.django_db(transaction=True)
PREVIOUS = "0002_database_rules"
TABLES = "0003_animals_and_identifiers"
# The latest animals migration: every rule applied (0005 keeps species and breed ids).
RULES = "0005_species_and_breed_keep_their_ids"


def migrate(name):
    executor = MigrationExecutor(connection)
    executor.migrate([("animals", name)])


@pytest.fixture
def demo_env(monkeypatch):
    monkeypatch.setenv("DEMO_PASSWORD", "review-demo-password-1234")
    monkeypatch.setenv("DEMO_ADMIN_PASSWORD", "review-admin-password-1234")
    monkeypatch.setenv("ALLOW_DEMO_RESET", "true")


def seed_state():
    return (
        list(
            Animal.objects.order_by("number").values_list(
                "number", "name", "client__account_number"
            )
        ),
        list(
            AnimalIdentifier.objects.order_by("pk").values_list(
                "animal__number", "value", "is_active"
            )
        ),
        list(AnimalNumberCounter.objects.values_list("key", "last")),
    )


def test_populated_previous_schema_upgrades_without_changing_records():
    try:
        migrate(PREVIOUS)
        loader = MigrationExecutor(connection).loader
        previous = [node for node in loader.graph.leaf_nodes() if node[0] != "animals"]
        old = loader.project_state([*previous, ("animals", PREVIOUS)]).apps
        clinic = old.get_model("clients", "Client").objects.create(name="Synthetic upgrade clinic")
        dog = old.get_model("animals", "Species").objects.create(
            code="DOG",
            group="canine",
            common_name="Dog",
        )
        migrate(RULES)
        assert Client.objects.get(pk=clinic.pk).name == clinic.name
        assert Species.objects.get(pk=dog.pk).code == dog.code
        assert not Animal.objects.exists() and not AnimalNumberCounter.objects.exists()
        with pytest.raises(CommandError, match="not empty"):
            Command()._require_demo_laboratory()
    finally:
        migrate(RULES)


def _seed_before_groups():
    # Exercise the 0005 reversal guard with its own schema. Restore the original
    # columns before attempting reversal and use the current demo on reset.
    migrate(RULES)
    with pytest.MonkeyPatch.context() as prior, current_subject_columns():
        prior.setattr("reports.group_seed.example", lambda ctx, accounts: None)
        call_command("seed_demo", verbosity=0)


def test_sealed_demo_can_reverse_restore_and_reset(demo_env):
    assert not demo.nonempty_tables()
    _seed_before_groups()
    state = seed_state()
    assert all(state)
    count = AuditEvent.objects.count()
    _seed_before_groups()
    assert seed_state() == state and AuditEvent.objects.count() == count
    try:
        # Ruling AN-04 and round two, ruling 3: with animals recorded, every unapply (to 0003, to
        # 0004 or further) refuses at 0005, keeping every rule and every row.
        for target in (TABLES, "0004_animal_database_rules", PREVIOUS):
            with pytest.raises(DatabaseError, match="Refusing to unapply animals.0005"):
                migrate(target)
            assert seed_state() == state
        assert Animal._meta.db_table in connection.introspection.table_names()
        assert seed_state() == state
    finally:
        migrate(RULES)
    assert demo.is_sealed(Lab.objects.get())
    Command()._require_demo_laboratory()
    executor = MigrationExecutor(connection)
    executor.migrate(executor.loader.graph.leaf_nodes())
    call_command("reset_demo", interactive=False, verbosity=0)
    assert seed_state() == state
    assert demo.is_sealed(Lab.objects.get())


@pytest.mark.django_db(transaction=True, reset_sequences=True)
def test_reapplied_schema_keeps_old_audit_history_off_new_patient(demo_env):
    _seed_before_groups()
    # Ruling AN-04: the reverse is refused (at 0005, round two), so the earlier patients and
    # their events stay.
    try:
        with pytest.raises(DatabaseError, match="Refusing to unapply animals.0005"):
            migrate(PREVIOUS)
    finally:
        migrate(RULES)
    new = create_animal(
        actor=User.objects.get(username="demo_client_services"),
        client_id=Client.objects.get(account_number="EXCAH").pk,
        species=Species.objects.get(code="DOG"),
        name="New synthetic patient",
    )
    creations = AuditEvent.objects.filter(
        action="animal.created", object_type="animals.animal", object_id=str(new.pk)
    ).order_by("pk")
    assert [event.after["name"] for event in creations] == [new.name]


def test_seed_after_setup_keeps_existing_lab_and_custom_catalog(demo_env):
    from accounts.setup import setup_lab
    from core.management.commands.seed_demo import DEMO_LAB_NAME

    setup_lab(
        lab_name=DEMO_LAB_NAME,
        username="synthetic_administrator",
        email="review-operator@example.invalid",
        password="Alpine-violet-river-8231",
    )
    assert Species.objects.exists() and not Animal.objects.exists()
    dog = Species.objects.get(code="DOG")
    original = (dog.pk, dog.common_name, dog.revision)
    _seed_before_groups()
    dog.refresh_from_db()
    assert (dog.pk, dog.common_name, dog.revision) == original
    assert not demo.is_sealed(Lab.objects.get())


def test_unchanged_previous_demo_notice_reflects_new_animal_write_access(demo_env, monkeypatch):
    from core.management.commands import seed_demo
    from core.models import Announcement

    previous = {
        "demo_supervisor": (
            "laboratory supervisor: client organizations, sites, contacts, portal access, "
            "species and breeds"
        ),
        "demo_client_services": (
            "client services: client organizations, sites, contacts, portal access"
        ),
        "demo_technologist": "technologist: reads client organizations and species",
    }
    previous_rows = [
        (name, previous.get(name, description))
        for name, description in seed_demo.ANNOUNCED_ACCOUNTS
    ]
    with monkeypatch.context() as before:
        before.setattr(seed_demo, "ANNOUNCED_ACCOUNTS", previous_rows)
        call_command("seed_demo", announce_accounts=True, verbosity=0)
    call_command("seed_demo", announce_accounts=True, verbosity=0)
    # Ruling AN-12: seed_demo posts the accounts announcement once and has no way to refresh an
    # unchanged one (an administrator may have edited it), and none is built. The posted text is
    # kept; the next reset_demo (daily on the hosted demonstration) posts the current wording.
    body = Announcement.objects.get(
        title=seed_demo.ACCOUNTS_ANNOUNCEMENT, show_on_sign_in=True
    ).body
    for name, description in previous.items():
        assert f"**{name}**: {description}" in body.splitlines()
    call_command("reset_demo", interactive=False, announce_accounts=True, verbosity=0)
    body = Announcement.objects.get(
        title=seed_demo.ACCOUNTS_ANNOUNCEMENT, show_on_sign_in=True
    ).body
    for name in previous:
        line = next(line for line in body.splitlines() if line.startswith(f"**{name}**"))
        assert "animals" in line
