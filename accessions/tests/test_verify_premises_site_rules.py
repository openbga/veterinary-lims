"""Independent verification of the named-site invariant and the 0021 upgrade check."""

import time
from concurrent.futures import ThreadPoolExecutor
from queue import Queue

import pytest
from django.db import IntegrityError, connection, connections, transaction

from accessions.models import Accession
from accessions.services import cancel_accession
from clients.models import ClientSite
from clients.services import update_site

from .migration_helpers import current_subject_columns
from .test_review_premises_upgrade import (
    ACCESSIONS_FIELD,
    ACCESSIONS_RULE,
    applied_migrations,
    migrate,
)

SITE_FIELDS = ("submitter_site", "collection_premises")
MOVE_REFUSAL = "An accession names this site"
WAIT = 15


def sql(statement, params=()):
    with connection.cursor() as cursor:
        cursor.execute(statement, params)


def save_site(place, client):
    place.client = client
    place.save(update_fields=["client"])


def update_site_owner(place, client):
    ClientSite.objects.filter(pk=place.pk).update(client=client)


def bulk_update_site(place, client):
    place.client = client
    ClientSite.objects.bulk_update([place], ["client"])


def upsert_site(place, client):
    place.client = client
    ClientSite.objects.bulk_create(
        [place], update_conflicts=True, unique_fields=["id"], update_fields=["client"]
    )


def merge_site(place, client):
    sql(
        """
        MERGE INTO clients_clientsite AS site
        USING (VALUES (%s::bigint, %s::bigint)) AS moved(id, client_id)
        ON site.id = moved.id
        WHEN MATCHED THEN UPDATE SET client_id = moved.client_id
        """,
        [place.pk, client.pk],
    )


def name_site(record, field, place):
    Accession.objects.filter(pk=record.pk).update(**{field: place})


@pytest.fixture
def north(clinic):
    return ClientSite.objects.create(client=clinic, name="Example north barn", kind="premises")


@pytest.fixture
def stored(receive, rex, farm):
    return receive(animals=[rex.pk], owner=farm.pk)


@pytest.mark.parametrize("field", SITE_FIELDS)
@pytest.mark.parametrize(
    "write", [save_site, update_site_owner, bulk_update_site, upsert_site, merge_site]
)
def test_both_accession_references_keep_their_site_organization(stored, north, other, field, write):
    name_site(stored, field, north)
    with pytest.raises(IntegrityError, match=MOVE_REFUSAL), transaction.atomic():
        write(north, other)
    north.refresh_from_db()
    stored.refresh_from_db()
    assert north.client_id == stored.submitter_id
    assert getattr(stored, f"{field}_id") == north.pk


@pytest.mark.parametrize("field", SITE_FIELDS)
def test_cancelled_accessions_keep_their_sites_in_place_and_allow_ordinary_edits(
    stored, north, farm, cs, field
):
    name_site(stored, field, north)
    cancel_accession(actor=cs, accession_id=stored.pk, expected_revision=1, reason="Returned")
    updated = update_site(
        actor=cs,
        site_id=north.pk,
        expected_revision=1,
        reason="Farm office closed",
        name="Former farm office",
        kind="office",
        is_active=False,
    )
    assert (updated.name, updated.kind, updated.is_active) == (
        "Former farm office",
        "office",
        False,
    )
    with pytest.raises(IntegrityError, match=MOVE_REFUSAL), transaction.atomic():
        update_site_owner(north, farm)
    north.refresh_from_db()
    stored.refresh_from_db()
    assert north.client_id == stored.submitter_id
    assert getattr(stored, f"{field}_id") == north.pk


def overlap(first, second):
    """Hold the first write until the second finishes or PostgreSQL confirms it is waiting."""
    pid_queue = Queue()

    def follow():
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_backend_pid()")
                pid_queue.put(cursor.fetchone()[0])
            return second()
        except IntegrityError as refused:
            return refused
        finally:
            connections.close_all()

    with ThreadPoolExecutor(1) as pool:
        with transaction.atomic():
            first()
            pending = pool.submit(follow)
            pid = pid_queue.get(timeout=WAIT)
            deadline = time.monotonic() + WAIT
            while True:
                with connection.cursor() as cursor:
                    cursor.execute("SELECT pg_backend_pid() = ANY(pg_blocking_pids(%s))", [pid])
                    blocked = cursor.fetchone()[0]
                if blocked or pending.done():
                    break
                assert time.monotonic() < deadline, "concurrent write neither waited nor returned"
                time.sleep(0.01)
        return blocked, pending.result(timeout=WAIT)


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("field", SITE_FIELDS)
@pytest.mark.parametrize("move_first", [True, False])
def test_direct_site_move_and_accession_write_leave_a_consistent_link(
    stored, north, other, field, move_first
):
    def move():
        update_site_owner(north, other)

    def link():
        name_site(stored, field, north)

    waiting, refusal = overlap(move, link) if move_first else overlap(link, move)
    assert waiting
    assert isinstance(refusal, IntegrityError)
    stored.refresh_from_db()
    north.refresh_from_db()
    if move_first:
        assert "organization" in str(refusal)
        assert north.client_id == other.pk
        assert getattr(stored, f"{field}_id") is None
    else:
        assert MOVE_REFUSAL in str(refusal)
        assert north.client_id == stored.submitter_id
        assert getattr(stored, f"{field}_id") == north.pk


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("field", SITE_FIELDS)
def test_accession_write_checks_the_organization_after_a_move_into_scope(
    stored, north, other, field
):
    update_site_owner(north, other)
    waiting, outcome = overlap(
        lambda: update_site_owner(north, stored.submitter),
        lambda: name_site(stored, field, north),
    )
    north.refresh_from_db()
    assert north.client_id == stored.submitter_id
    if field == "submitter_site":
        # Ruled (V08): 0002 refuses the old organization immediately. Retry after commit.
        assert not waiting and isinstance(outcome, IntegrityError)
        assert outcome.__cause__.sqlstate == "23514"
        stored.refresh_from_db()
        assert stored.submitter_site_id is None
        name_site(stored, field, north)
    else:
        assert (waiting, outcome) == (True, None)
    stored.refresh_from_db()
    assert getattr(stored, f"{field}_id") == north.pk


def active_triggers():
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT tgname FROM pg_trigger WHERE tgenabled = 'O' AND tgname IN (%s, %s)",
            ["accessions_named_site_stays", "accessions_collection_premises_rules"],
        )
        return {name for (name,) in cursor.fetchall()}


@pytest.mark.django_db(transaction=True)
def test_rule_installation_waits_for_inflight_site_move_and_names_both_bad_references(
    receive, rex, north, site, other, farm
):
    migrate(ACCESSIONS_FIELD)
    with current_subject_columns():
        collected = receive(animals=[rex.pk], owner=farm.pk)
        name_site(collected, "collection_premises", north)
        submitted = receive(animals=[rex.pk], submitter_site=site.pk)
        valid_place = ClientSite.objects.create(
            client=farm, kind="premises", name="Other example barn"
        )
        valid = receive(animals=[rex.pk], owner=farm.pk)
        name_site(valid, "collection_premises", valid_place)
    update_site_owner(north, other)
    try:
        waiting, refusal = overlap(
            lambda: update_site_owner(site, other),
            lambda: migrate(ACCESSIONS_RULE),
        )
        assert waiting
        assert isinstance(refusal, IntegrityError)
        assert all(record.number in str(refusal) for record in (collected, submitted))
        assert valid.number not in str(refusal)
        assert "manage.py migrate" in str(refusal)
        assert ACCESSIONS_RULE not in applied_migrations()
        assert active_triggers() == set()
    finally:
        if ACCESSIONS_RULE not in applied_migrations():
            update_site_owner(site, submitted.submitter)
            update_site_owner(north, collected.submitter)
            migrate(ACCESSIONS_RULE)
    assert active_triggers() == {
        "accessions_named_site_stays",
        "accessions_collection_premises_rules",
    }


@pytest.mark.django_db(transaction=True)
def test_rule_installation_preserves_a_premises_that_changed_kind_at_0020(receive, rex, north, cs):
    migrate(ACCESSIONS_FIELD)
    with current_subject_columns():
        record = receive(
            animals=[rex.pk],
            collection_premises=north.pk,
            premises_shown=[north.name, "", ""],
        )
    update_site(
        actor=cs,
        site_id=north.pk,
        expected_revision=1,
        reason="Farm office closed",
        kind="office",
        is_active=False,
    )
    migrate(ACCESSIONS_RULE)
    record.refresh_from_db()
    assert record.collection_premises_id == north.pk
    assert record.collection_premises.kind == "office"
    assert not record.collection_premises.is_active
