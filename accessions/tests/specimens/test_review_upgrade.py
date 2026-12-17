"""Independent review (2026-12-08, specimens): upgrade and reverse paths of migrations 0003 and
0004, including the way down through the catalog dependency (ruling R2-02: nothing of the
accessions app changes, the refusal says to run migrate, and migrate restores the rest).
Synthetic data only."""

import pytest
from django.core.management import call_command
from django.db import DatabaseError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.test import modify_settings

from accessions.models import Accession
from accessions.services import cancel_accession
from accessions.specimen_models import RejectionReason, Specimen
from accessions.specimens import CANCELLED, add_specimen
from core.models import AuditEvent

from ..migration_helpers import current_receipt_columns

GUARD = "Accession records or their history exist"
BEFORE = ("accessions", "0002_accession_database_rules")


def migrate(targets):
    executor = MigrationExecutor(connection)
    executor.loader.build_graph()
    executor.migrate(targets)


def applied():
    return set(MigrationExecutor(connection).loader.applied_migrations)


def triggers():
    with connection.cursor() as cursor:
        cursor.execute("SELECT tgname FROM pg_trigger WHERE tgname LIKE 'accessions_%'")
        return {name for (name,) in cursor.fetchall()}


@pytest.fixture
def restore(transactional_db):
    latest = MigrationExecutor(connection).loader.graph.leaf_nodes()
    yield
    MigrationExecutor(connection).migrate(latest)


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("kept", ["reason", "specimen-event", "specimen"])
@pytest.mark.parametrize(
    "target",
    [
        ("catalog", "0001_initial"),
        ("accessions", "0001_accessions_and_subjects"),
        ("accessions", None),
    ],
)
def test_ways_down_keep_the_accessions_app_whole(restore, add, sup, kept, target):
    if kept == "reason":
        RejectionReason.objects.create(code="DRY", label="Tube arrived dry")
    elif kept == "specimen":
        add()
    else:
        with transaction.atomic():
            AuditEvent.objects.create(
                actor=sup, action="specimen.added", object_type="accessions.specimen", object_id="7"
            )
    before = applied()
    rules = triggers()
    reasons = list(RejectionReason.objects.values())
    specimens = list(Specimen.objects.values())
    with pytest.raises(DatabaseError, match=GUARD) as refused:
        migrate([target])
    ours = {name for name in before if name[0] == "accessions"}
    assert {name for name in applied() if name[0] == "accessions"} == ours
    assert triggers() == rules
    assert list(RejectionReason.objects.values()) == reasons
    assert list(Specimen.objects.values()) == specimens
    assert "manage.py migrate" in str(refused.value)
    call_command("migrate", interactive=False, verbosity=0)
    assert before <= applied()


@pytest.mark.django_db(transaction=True)
def test_a_populated_accession_database_upgrades_and_keeps_its_rules(
    restore, receive, rex, cs, serum
):
    migrate([BEFORE])
    # Billing comes later in the graph, so the predecessor's cancellation records no charges.
    with current_receipt_columns(), modify_settings(INSTALLED_APPS={"remove": "billing"}):
        open_one = receive(animals=[rex])
        cancelled = receive(animals=[rex])
        cancel_accession(
            actor=cs,
            accession_id=cancelled.pk,
            expected_revision=cancelled.revision,
            reason="twice",
        )
    events = AuditEvent.objects.filter(object_type__startswith="accessions.").count()
    migrate(MigrationExecutor(connection).loader.graph.leaf_nodes())
    assert AuditEvent.objects.filter(object_type__startswith="accessions.").count() == events
    specimen = add_specimen(
        actor=cs,
        accession_id=open_one.pk,
        subject=open_one.subjects.get().pk,
        specimen_type=serum.pk,
        type_shown=serum.name,
        coolant_state="cold",
    )
    assert specimen.code == f"{open_one.number}-1"
    from django.core.exceptions import ValidationError

    with pytest.raises(ValidationError) as refused:
        add_specimen(
            actor=cs,
            accession_id=cancelled.pk,
            subject=cancelled.subjects.get().pk,
            specimen_type=serum.pk,
            type_shown=serum.name,
            coolant_state="cold",
        )
    assert CANCELLED in refused.value.messages
    assert Accession.objects.count() == 2


@pytest.mark.django_db(transaction=True)
def test_an_empty_database_goes_down_past_both_and_up_again(restore):
    migrate([("accessions", None)])
    assert "accessions_specimen" not in connection.introspection.table_names()
    assert not triggers()
    migrate(MigrationExecutor(connection).loader.graph.leaf_nodes())
    assert {"accessions_specimen", "accessions_rejectionreason"} <= set(
        connection.introspection.table_names()
    )
    assert {
        "accessions_specimen_rules",
        "accessions_rejectionreason_rules",
        "accessions_specimen_is_kept",
        "accessions_rejectionreason_is_kept",
    } <= triggers()
