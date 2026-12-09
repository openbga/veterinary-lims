"""Registration and domain-boundary contracts from the accession fix rulings."""

import pytest
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

from accessions.models import Accession, AccessionSettings
from accessions.services import cancel_accession, numbering_settings
from clients.models import ClientSite
from core.models import AuditEvent


@pytest.mark.django_db(transaction=True)
def test_numbering_singleton_exists_on_initial_migration(receive, rex):
    # Ruling R2-07: the row is made, under lock, by the first receipt or prefix change (what L01
    # needed), not by the migration.
    executor = MigrationExecutor(connection)
    targets = executor.loader.graph.leaf_nodes()
    try:
        executor.migrate([("accessions", None)])
    finally:
        MigrationExecutor(connection).migrate(targets)
    assert not AccessionSettings.objects.exists()
    assert numbering_settings()._state.adding  # read as no prefix until then
    receive(animals=[rex.pk])
    assert list(AccessionSettings.objects.values_list("pk", "number_prefix", "revision")) == [
        (1, "", 1)
    ]
    assert not numbering_settings()._state.adding


@pytest.mark.django_db
@pytest.mark.parametrize("use", ["animal", "receiver", "submitter", "accession"])
def test_id_arguments_reject_a_different_record_type(cs, receive, clinic, rex, use):
    original = receive(animals=[rex.pk])
    key = {"animal": rex.pk, "receiver": cs.pk, "submitter": clinic.pk, "accession": original.pk}[
        use
    ]
    site = ClientSite.objects.create(pk=key, client=clinic, name="Worksheet site")
    with pytest.raises(ValidationError):
        if use == "accession":
            cancel_accession(actor=cs, accession_id=site, expected_revision=1, reason="Correction")
        elif use == "submitter":
            from accessions.services import receive_accession

            receive_accession(
                actor=cs,
                submitter_id=site,
                animals=[rex.pk],
                collected_on=original.collected_on,
                route="mail",
            )
        else:
            data = (
                {"animals": [site]}
                if use == "animal"
                else {"animals": [rex.pk], "received_by": site}
            )
            receive(**data)
    assert (
        Accession.objects.count() == 1
        and AuditEvent.objects.filter(action__startswith="accession.").count() == 1
    )


@pytest.mark.django_db
def test_independent_receipts_get_distinguishable_row_confirmations(
    client, cs, clinic, dog, rex, monkeypatch
):
    """Compare the two ordinary notices returned to the operator at the same moment."""
    import time

    from .test_round2_confirm import TAG_A, new_animal, receipt_form, saved_state
    from .test_views import drawn_value, receive_url

    rex.identifiers.create(scheme="tattoo", value=TAG_A)
    client.force_login(cs)
    moment = time.time()
    monkeypatch.setattr(time, "time", lambda: moment)
    before = saved_state()
    issued = []
    for index, reference, name in [(0, "SYN-West", "Juniper"), (1, "SYN-East", "Maple")]:
        entries = [None] * index + [new_animal(clinic, dog, name, TAG_A)]
        data = receipt_form(cs, clinic, *entries)
        data["client_reference"] = reference
        notice = client.post(receive_url(clinic), data)
        assert notice.status_code == 200
        assert notice.context["holders"]
        value = drawn_value(notice, f"animal-{index}-confirmation")
        assert value
        issued.append(value)
    assert saved_state() == before
    # Decision Q01: a confirmation follows the notice's facts alone (account, organization,
    # "new", identifier, holders). Two drafts with identical facts get the same token.
    assert len(set(issued)) == 1


@pytest.mark.django_db(transaction=True)
def test_refused_migration_leaves_full_schema_applied_before_fixture_teardown():
    from django.db import IntegrityError

    AccessionSettings.objects.create(pk=1, number_prefix="LAB")
    applied = set(MigrationExecutor(connection).loader.applied_migrations)
    with pytest.raises(IntegrityError, match="Accession records or their history exist") as refused:
        MigrationExecutor(connection).migrate([("animals", "0003_animals_and_identifiers")])
    # Ruling R2-02: this app's migrations, table and row are untouched; another app's migration
    # unapplied before the refusal is restored by migrate, as the refusal says.
    executor = MigrationExecutor(connection)
    ours = {name for name in applied if name[0] == "accessions"}
    assert {name for name in executor.loader.applied_migrations if name[0] == "accessions"} == ours
    assert AccessionSettings.objects.get().number_prefix == "LAB"
    assert "manage.py migrate" in str(refused.value)
    call_command("migrate", interactive=False, verbosity=0)
    executor = MigrationExecutor(connection)
    assert not executor.migration_plan(executor.loader.graph.leaf_nodes())
