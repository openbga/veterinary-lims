"""The collection premises of an accession: the services that check it (receipt, correction,
cancellation), the database rule (migration 0021), what the report prints (the selector), the
receipt and correction pages with their signed claim, a site change racing a receipt or a
correction on PostgreSQL, and the reverse of migrations 0020 and 0021.

Every number here is invented: a PIN is built with demonstration_number from a base starting ZZ."""

import datetime
import html
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from django.core.exceptions import ValidationError
from django.db import DatabaseError, IntegrityError, connection, connections, transaction
from django.db.migrations.executor import MigrationExecutor
from django.urls import reverse
from django.utils import timezone

from accessions.forms import PREMISES_SALT
from accessions.models import Accession, AccessionCounter
from accessions.selectors import PrintedPremises, collection_premises, with_parties
from accessions.services import (
    ACCESSION_CHANGED,
    CANCELLED,
    NO_CHANGE,
    PREMISES_CHANGED,
    PREMISES_KEEPS_OWNER,
    PREMISES_NOT_OFFERED,
    PREMISES_SHOWN_MISSING,
    cancel_accession,
    correct_accession,
    receive_accession,
)
from clients.models import ClientSite
from clients.premises import demonstration_number
from clients.services import update_site
from core.audit import record_event
from core.models import AuditEvent

from .migration_helpers import current_subject_columns
from .test_views import correct_data, receive_data, receive_url

PIN = demonstration_number("ZZ1234")
PIN_2 = demonstration_number("ZZ5678")
PIN_3 = demonstration_number("ZZ0001")
LID = "ZZ1234"
LID_2 = "ZZ123456"
WAIT = 15


# --- Fixtures ------------------------------------------------------------------------------------


def shown(site):
    """What a form shows of a site as collection premises: its name and its numbers."""
    return [site.name, site.premises_number, site.location_identifier]


def premises_site(client, name, **values):
    values.setdefault("kind", "premises")
    return ClientSite.objects.create(client=client, name=name, **values)


@pytest.fixture
def north(clinic):
    """The submitting clinic's premises."""
    return premises_site(
        clinic, "North barn", code="NORTH", premises_number=PIN, location_identifier=LID
    )


@pytest.fixture
def south(farm):
    """The owner organization's premises."""
    return premises_site(
        farm, "South pasture", code="SOUTH", premises_number=PIN_2, location_identifier=LID_2
    )


@pytest.fixture
def strange(other):
    """Another organization's premises: neither the submitter's nor the owner's."""
    return premises_site(other, "Strange farm", premises_number=PIN_3)


@pytest.fixture
def retired(clinic):
    return premises_site(clinic, "Old barn", is_active=False)


@pytest.fixture
def received_at():
    now = timezone.now().replace(second=0, microsecond=0)
    moment = now - datetime.timedelta(minutes=2)
    return moment if timezone.localdate(moment) == timezone.localdate(now) else now


@pytest.fixture
def at_north(receive, rex, north):
    """An accession of the clinic received with its own premises."""
    return receive(animals=[rex.pk], collection_premises=north.pk, premises_shown=shown(north))


@pytest.fixture
def at_south(receive, rex, farm, south):
    """An accession of the clinic for the farm, received with the farm's premises."""
    return receive(
        animals=[rex.pk], owner=farm.pk, collection_premises=south.pk, premises_shown=shown(south)
    )


def numbered_nothing():
    assert not Accession.objects.exists()
    assert not AccessionCounter.objects.filter(last__gt=0).exists()
    assert not AuditEvent.objects.filter(action="accession.received").exists()


def messages_of(call):
    with pytest.raises(ValidationError) as refused:
        call()
    return (
        refused.value.message_dict
        if hasattr(refused.value, "error_dict")
        else {"": refused.value.messages}
    )


def alter_site(actor, site, **values):
    site.refresh_from_db()
    return update_site(
        actor=actor,
        site_id=site.pk,
        expected_revision=site.revision,
        reason="Corrected",
        **values,
    )


def leave_premises(actor, site):
    """Take a site out of kind premises (its numbers are cleared with it)."""
    return alter_site(actor, site, kind="clinic", premises_number="", location_identifier="")


# --- Receipt -------------------------------------------------------------------------------------


def test_a_receipt_names_the_submitters_premises(at_north, north):
    at_north.refresh_from_db()
    assert at_north.collection_premises_id == north.pk
    event = AuditEvent.objects.get(action="accession.received")
    assert event.after["collection_premises"] == north.pk


def test_a_receipt_names_the_owners_premises(at_south, south):
    assert Accession.objects.get(pk=at_south.pk).collection_premises_id == south.pk


def test_a_receipt_takes_the_site_itself_as_well_as_its_id(receive, rex, north):
    record = receive(animals=[rex.pk], collection_premises=north, premises_shown=shown(north))
    assert record.collection_premises_id == north.pk


def test_a_receipt_may_name_no_premises(receive, rex):
    record = receive(animals=[rex.pk])
    assert record.collection_premises_id is None
    assert AuditEvent.objects.get(action="accession.received").after["collection_premises"] is None
    assert receive(animals=[rex.pk], collection_premises=None).collection_premises_id is None
    assert receive(animals=[rex.pk], collection_premises="").collection_premises_id is None


@pytest.mark.parametrize("name", ["strange", "site", "retired", "south"])
def test_a_receipt_refuses_premises_it_does_not_offer(request, receive, rex, name):
    # another organization's premises; a clinic-kind site; an inactive premises site; the farm's
    # premises when the farm is neither submitter nor owner of this receipt
    chosen = request.getfixturevalue(name)
    errors = messages_of(
        lambda: receive(
            animals=[rex.pk], collection_premises=chosen.pk, premises_shown=shown(chosen)
        )
    )
    assert errors == {"collection_premises": [PREMISES_NOT_OFFERED]}
    numbered_nothing()
    # Nothing was used up: the next receipt is the first of the series.
    assert receive(animals=[rex.pk]).number.endswith("-000001")


def test_a_receipt_refuses_an_id_given_as_text_or_a_flag(receive, rex, north):
    for value in (str(north.pk), True, 1.0, [north.pk]):
        errors = messages_of(
            lambda value=value: receive(
                animals=[rex.pk], collection_premises=value, premises_shown=shown(north)
            )
        )
        assert list(errors) == ["collection_premises"]
    numbered_nothing()


def test_a_receipt_refuses_a_record_of_another_kind(receive, rex, clinic, north):
    errors = messages_of(
        lambda: receive(animals=[rex.pk], collection_premises=clinic, premises_shown=shown(north))
    )
    assert list(errors) == ["collection_premises"]
    numbered_nothing()


def test_a_receipt_with_an_id_nothing_has_is_refused(receive, rex, north):
    errors = messages_of(
        lambda: receive(animals=[rex.pk], collection_premises=999999, premises_shown=shown(north))
    )
    assert errors == {"collection_premises": [PREMISES_NOT_OFFERED]}
    numbered_nothing()


def test_a_receipt_needs_the_claim_of_what_was_shown(receive, rex, north):
    errors = messages_of(lambda: receive(animals=[rex.pk], collection_premises=north.pk))
    assert errors == {"collection_premises": [PREMISES_SHOWN_MISSING]}
    numbered_nothing()


@pytest.mark.parametrize(
    "claim",
    [
        "North barn",
        ["North barn"],
        ["North barn", PIN],
        ["North barn", PIN, LID, "extra"],
        ["North barn", PIN, None],
        ["North barn", 1234567, LID],
        {"name": "North barn"},
        42,
    ],
)
def test_a_claim_that_is_not_three_strings_is_refused(receive, rex, north, claim):
    errors = messages_of(
        lambda: receive(animals=[rex.pk], collection_premises=north.pk, premises_shown=claim)
    )
    assert errors == {"collection_premises": [PREMISES_SHOWN_MISSING]}
    numbered_nothing()


def test_a_claim_of_a_tuple_is_read_as_a_list(receive, rex, north):
    record = receive(
        animals=[rex.pk], collection_premises=north.pk, premises_shown=tuple(shown(north))
    )
    assert record.collection_premises_id == north.pk


@pytest.mark.parametrize("change", ["premises_number", "location_identifier", "name"])
def test_a_receipt_refuses_a_site_that_changed_after_the_page_was_drawn(
    receive, rex, north, cs, change
):
    claim = shown(north)
    new = {"premises_number": PIN_2, "location_identifier": LID_2, "name": "North barn 2"}[change]
    alter_site(cs, north, **{change: new})
    north.refresh_from_db()
    errors = messages_of(
        lambda: receive(animals=[rex.pk], collection_premises=north.pk, premises_shown=claim)
    )
    assert errors == {"collection_premises": [PREMISES_CHANGED.format(label=north.premises_label)]}
    numbered_nothing()
    # Shown as it now stands, the same receipt goes through.
    assert (
        receive(
            animals=[rex.pk], collection_premises=north.pk, premises_shown=shown(north)
        ).collection_premises_id
        == north.pk
    )


def test_a_receipt_needs_no_claim_without_premises(receive, rex):
    assert receive(animals=[rex.pk], premises_shown=None).collection_premises_id is None


def test_a_receipt_of_the_owner_organization_names_its_premises_in_the_same_series(
    receive, rex, cow, farm, south, north
):
    first = receive(
        animals=[rex.pk, cow.pk],
        owner=farm.pk,
        collection_premises=south.pk,
        premises_shown=shown(south),
    )
    second = receive(animals=[rex.pk], collection_premises=north.pk, premises_shown=shown(north))
    assert (first.collection_premises_id, second.collection_premises_id) == (south.pk, north.pk)
    assert first.number.endswith("-000001") and second.number.endswith("-000002")


# --- Correction and cancellation -----------------------------------------------------------------


def correct(cs, record, **changes):
    record.refresh_from_db()
    return correct_accession(
        actor=cs,
        accession_id=record.pk,
        expected_revision=record.revision,
        reason="Corrected",
        **changes,
    )


@pytest.fixture
def plain(receive, rex):
    return receive(animals=[rex.pk], client_reference="REF-OLD")


def test_a_correction_sets_the_premises_with_a_reason(cs, plain, north):
    corrected = correct(cs, plain, collection_premises=north.pk, premises_shown=shown(north))
    assert corrected.collection_premises_id == north.pk and corrected.revision == 2
    event = AuditEvent.objects.get(action="accession.corrected")
    assert event.reason == "Corrected"
    assert (event.before["collection_premises"], event.after["collection_premises"]) == (
        None,
        north.pk,
    )


def test_a_correction_changes_the_premises_from_the_owners_to_the_submitters(cs, at_south, north):
    corrected = correct(cs, at_south, collection_premises=north.pk, premises_shown=shown(north))
    assert corrected.collection_premises_id == north.pk
    event = AuditEvent.objects.get(action="accession.corrected")
    assert event.before["collection_premises"] != event.after["collection_premises"]


def test_a_correction_clears_the_premises_without_a_claim(cs, at_north):
    corrected = correct(cs, at_north, collection_premises=None)
    assert corrected.collection_premises_id is None
    event = AuditEvent.objects.get(action="accession.corrected")
    assert event.after["collection_premises"] is None


@pytest.mark.parametrize("name", ["strange", "site", "retired"])
def test_a_correction_refuses_premises_it_does_not_offer(request, cs, plain, name):
    chosen = request.getfixturevalue(name)
    errors = messages_of(
        lambda: correct(cs, plain, collection_premises=chosen.pk, premises_shown=shown(chosen))
    )
    assert errors == {"collection_premises": [PREMISES_NOT_OFFERED]}
    plain.refresh_from_db()
    assert plain.collection_premises_id is None and plain.revision == 1
    assert not AuditEvent.objects.filter(action="accession.corrected").exists()


def test_a_correction_refuses_an_id_given_as_text(cs, plain, north):
    errors = messages_of(
        lambda: correct(cs, plain, collection_premises=str(north.pk), premises_shown=shown(north))
    )
    assert list(errors) == ["collection_premises"]
    plain.refresh_from_db()
    assert plain.collection_premises_id is None and plain.revision == 1


def test_a_correction_needs_the_claim_for_a_new_choice_only(cs, plain, north):
    errors = messages_of(lambda: correct(cs, plain, collection_premises=north.pk))
    assert errors == {"collection_premises": [PREMISES_SHOWN_MISSING]}
    correct(cs, plain, collection_premises=north.pk, premises_shown=shown(north))
    # Kept, it needs none: only another detail changes.
    kept = correct(cs, plain, collection_premises=north.pk, client_reference="REF-NEW")
    assert kept.collection_premises_id == north.pk and kept.client_reference == "REF-NEW"


def test_a_correction_refuses_a_claim_whose_number_differs_and_saves_nothing(cs, plain, north):
    claim = shown(north)
    alter_site(cs, north, premises_number=PIN_2)
    north.refresh_from_db()
    errors = messages_of(
        lambda: correct(cs, plain, collection_premises=north.pk, premises_shown=claim)
    )
    assert errors == {"collection_premises": [PREMISES_CHANGED.format(label=north.premises_label)]}
    plain.refresh_from_db()
    assert plain.collection_premises_id is None and plain.revision == 1
    assert not AuditEvent.objects.filter(action="accession.corrected").exists()


def test_a_correction_that_names_the_same_premises_changes_nothing(cs, at_north, north):
    errors = messages_of(
        lambda: correct(cs, at_north, collection_premises=north.pk, premises_shown=shown(north))
    )
    assert errors == {"": [NO_CHANGE]}


def test_a_stale_correction_is_refused(cs, plain, north):
    with pytest.raises(ValidationError) as refused:
        correct_accession(
            actor=cs,
            accession_id=plain.pk,
            expected_revision=7,
            reason="Late",
            collection_premises=north.pk,
            premises_shown=shown(north),
        )
    assert refused.value.messages == [ACCESSION_CHANGED]
    plain.refresh_from_db()
    assert plain.collection_premises_id is None


def test_the_history_shows_the_site_name_under_collection_premises(client, cs, plain, north):
    correct(cs, plain, collection_premises=north.pk, premises_shown=shown(north))
    correct(cs, plain, collection_premises=None)
    client.force_login(cs)
    history = client.get(reverse("accessions:detail", args=[plain.pk])).context["history"]
    # Ruled (V09): history identifies the organization and account as well as the site.
    label = "North barn — Example Clinic (EXCLIN)"
    assert history[1]["changes"] == [("Collection premises", "—", label)]
    assert history[2]["changes"] == [("Collection premises", label, "—")]


@pytest.mark.parametrize("how", ["deactivated", "left premises"])
def test_a_kept_premises_stays_when_the_site_is_deactivated_or_changes_kind(
    cs, at_north, north, how
):
    if how == "deactivated":
        alter_site(cs, north, is_active=False)
    else:
        leave_premises(cs, north)
    # Another detail is corrected, the premises kept as it is, with no claim.
    corrected = correct(cs, at_north, collection_premises=north.pk, client_reference="REF-NEW")
    assert corrected.collection_premises_id == north.pk and corrected.client_reference == "REF-NEW"
    cancelled = cancel_accession(
        actor=cs, accession_id=at_north.pk, expected_revision=corrected.revision, reason="Void"
    )
    assert cancelled.collection_premises_id == north.pk and cancelled.is_cancelled


@pytest.mark.parametrize("how", ["deactivated", "left premises"])
def test_a_kept_premises_is_not_offered_again_once_it_is_cleared(cs, at_north, north, how):
    if how == "deactivated":
        alter_site(cs, north, is_active=False)
    else:
        leave_premises(cs, north)
    correct(cs, at_north, collection_premises=None)
    errors = messages_of(
        lambda: correct(cs, at_north, collection_premises=north.pk, premises_shown=shown(north))
    )
    assert errors == {"collection_premises": [PREMISES_NOT_OFFERED]}


@pytest.mark.parametrize("change", [None, "other"])
def test_an_owner_correction_that_leaves_the_premises_outside_is_refused(
    cs, other, at_south, south, change
):
    errors = messages_of(lambda: correct(cs, at_south, owner=None if change is None else other.pk))
    assert errors == {"collection_premises": [PREMISES_KEEPS_OWNER]}
    at_south.refresh_from_db()
    assert at_south.owner_id == south.client_id and at_south.revision == 1


def test_an_owner_correction_may_go_with_a_new_choice_of_premises(
    cs, at_south, other, north, strange
):
    corrected = correct(
        cs, at_south, owner=other.pk, collection_premises=strange.pk, premises_shown=shown(strange)
    )
    assert (corrected.owner_id, corrected.collection_premises_id) == (other.pk, strange.pk)
    cleared = correct(
        cs, corrected, owner=None, collection_premises=north.pk, premises_shown=shown(north)
    )
    assert cleared.collection_premises_id == north.pk and cleared.owner_id is None


def test_an_owner_correction_keeps_the_submitters_premises(cs, at_north, farm):
    corrected = correct(cs, at_north, owner=farm.pk)
    assert (
        corrected.owner_id == farm.pk
        and corrected.collection_premises_id == at_north.collection_premises_id
    )


def test_a_cancelled_accession_refuses_a_correction_of_its_premises(cs, plain, north):
    cancel_accession(actor=cs, accession_id=plain.pk, expected_revision=1, reason="Void")
    errors = messages_of(
        lambda: correct(cs, plain, collection_premises=north.pk, premises_shown=shown(north))
    )
    assert errors == {"": [CANCELLED]}
    plain.refresh_from_db()
    assert plain.collection_premises_id is None


# --- The database rule ---------------------------------------------------------------------------

SET_PREMISES = "UPDATE accessions_accession SET collection_premises_id = %s WHERE id = %s"
SET_OWNER = "UPDATE accessions_accession SET owner_id = %s WHERE id = %s"
NOT_PREMISES = "The collection premises is a site of kind premises"
NOT_OFFERED = "The collection premises is a site of the submitting or the owner organization"


def sql(statement, params=()):
    with transaction.atomic(), connection.cursor() as cursor:
        cursor.execute(statement, params)


def refused(statement, params, message):
    with pytest.raises(IntegrityError, match=message):
        sql(statement, params)


def stored_premises(record):
    return Accession.objects.values_list("collection_premises_id", flat=True).get(pk=record.pk)


def test_the_database_refuses_a_clinic_kind_site_as_the_premises(plain, site):
    refused(SET_PREMISES, [site.pk, plain.pk], NOT_PREMISES)
    assert stored_premises(plain) is None


def test_the_database_refuses_another_organizations_site_as_the_premises(plain, strange, south):
    refused(SET_PREMISES, [strange.pk, plain.pk], NOT_OFFERED)
    refused(SET_PREMISES, [south.pk, plain.pk], NOT_OFFERED)  # the farm is not the owner here
    assert stored_premises(plain) is None


def test_the_database_takes_the_submitters_premises_and_clearing_it(plain, north):
    sql(SET_PREMISES, [north.pk, plain.pk])
    assert stored_premises(plain) == north.pk
    sql(SET_PREMISES, [None, plain.pk])
    assert stored_premises(plain) is None


def test_the_database_takes_the_owners_premises_only_while_the_farm_is_the_owner(
    plain, farm, south
):
    refused(SET_PREMISES, [south.pk, plain.pk], NOT_OFFERED)
    sql(SET_OWNER, [farm.pk, plain.pk])
    sql(SET_PREMISES, [south.pk, plain.pk])
    assert stored_premises(plain) == south.pk


def test_the_database_names_a_site_that_is_not_there(plain):
    with pytest.raises(IntegrityError):
        sql(SET_PREMISES, [999999, plain.pk])


def test_the_database_refuses_an_owner_change_that_leaves_the_premises_outside(at_south, other):
    refused(SET_OWNER, [None, at_south.pk], NOT_OFFERED)
    refused(SET_OWNER, [other.pk, at_south.pk], NOT_OFFERED)
    assert Accession.objects.values_list("owner_id", flat=True).get(pk=at_south.pk) is not None


def test_the_database_takes_an_owner_change_that_keeps_the_premises_inside(at_north, farm, other):
    sql(SET_OWNER, [farm.pk, at_north.pk])
    sql(SET_OWNER, [other.pk, at_north.pk])  # the submitter's premises stay the submitter's
    sql(SET_OWNER, [None, at_north.pk])
    assert stored_premises(at_north) is not None


def test_the_database_takes_a_change_of_another_column_after_the_site_changed_kind(
    cs, at_north, north, farm
):
    leave_premises(cs, north)
    sql("UPDATE accessions_accession SET client_reference = 'REF-RAW' WHERE id = %s", [at_north.pk])
    sql(SET_PREMISES, [north.pk, at_north.pk])  # the same premises written again: no change
    # Only belonging is checked when the owner changes with the premises kept.
    sql(SET_OWNER, [farm.pk, at_north.pk])
    stored = Accession.objects.get(pk=at_north.pk)
    assert (stored.client_reference, stored.collection_premises_id) == ("REF-RAW", north.pk)
    # Naming it afresh is checked as new: it is no longer of kind premises.
    sql(SET_PREMISES, [None, at_north.pk])
    refused(SET_PREMISES, [north.pk, at_north.pk], NOT_PREMISES)


def test_the_database_takes_a_change_of_another_column_after_the_site_was_deactivated(
    cs, at_north, north
):
    alter_site(cs, north, is_active=False)
    sql("UPDATE accessions_accession SET history = 'Raw edit' WHERE id = %s", [at_north.pk])
    sql(SET_PREMISES, [None, at_north.pk])
    sql(SET_PREMISES, [north.pk, at_north.pk])  # whether a site is active is the services' rule
    assert stored_premises(at_north) == north.pk


def test_the_database_checks_a_premises_on_insert(plain, site, strange, north):
    def insert(premises, number):
        copy = Accession.objects.get(pk=plain.pk)
        copy.pk = None
        copy.sequence += number
        copy.number = f"{copy.year % 100:02}-{copy.sequence:06d}"
        copy.collection_premises_id = premises
        with transaction.atomic():
            copy.save()

    with pytest.raises(IntegrityError, match=NOT_PREMISES):
        insert(site.pk, 10)
    with pytest.raises(IntegrityError, match=NOT_OFFERED):
        insert(strange.pk, 11)
    insert(north.pk, 12)
    assert Accession.objects.filter(collection_premises=north).count() == 1


@pytest.mark.django_db(transaction=True)
def test_the_database_refuses_the_setting_at_repeatable_read(plain, north):
    with pytest.raises(IntegrityError, match="READ COMMITTED"):
        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
            cursor.execute(SET_PREMISES, [north.pk, plain.pk])
    assert stored_premises(plain) is None
    with transaction.atomic(), connection.cursor() as cursor:
        cursor.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
        cursor.execute(SET_PREMISES, [north.pk, plain.pk])
    assert stored_premises(plain) == north.pk


@pytest.mark.django_db(transaction=True)
def test_the_database_lets_other_columns_change_at_repeatable_read(at_north):
    with transaction.atomic(), connection.cursor() as cursor:
        cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        cursor.execute(
            "UPDATE accessions_accession SET client_reference = 'REF-RR' WHERE id = %s",
            [at_north.pk],
        )
    assert Accession.objects.get(pk=at_north.pk).client_reference == "REF-RR"


@pytest.mark.django_db(transaction=True)
def test_the_services_refuse_a_correction_at_repeatable_read(cs, plain, north):
    with pytest.raises(ValidationError, match="READ COMMITTED"):
        with transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
            correct(cs, plain, collection_premises=north.pk, premises_shown=shown(north))
    assert stored_premises(plain) is None


# --- What the report prints ----------------------------------------------------------------------


def test_the_selector_gives_what_the_report_prints(at_north, north):
    printed = collection_premises(Accession.objects.get(pk=at_north.pk))
    assert printed == PrintedPremises(
        site_name="North barn", premises_number=PIN, location_identifier=LID, demonstration=False
    )


def test_the_selector_gives_none_without_premises(plain):
    assert collection_premises(plain) is None
    assert collection_premises(Accession.objects.get(pk=plain.pk)) is None


def test_the_selector_follows_the_sites_numbers_as_they_stand(cs, at_north, north):
    alter_site(cs, north, premises_number=PIN_2, location_identifier="")
    printed = collection_premises(Accession.objects.get(pk=at_north.pk))
    assert (printed.premises_number, printed.location_identifier) == (PIN_2, "")
    assert printed.site_name == "North barn"
    # The accession itself was not changed by the site's correction.
    assert Accession.objects.get(pk=at_north.pk).revision == 1


def test_the_selector_keeps_the_name_of_a_site_that_left_premises(cs, at_north, north):
    leave_premises(cs, north)
    assert collection_premises(Accession.objects.get(pk=at_north.pk)) == PrintedPremises(
        site_name="North barn", premises_number="", location_identifier="", demonstration=False
    )


def test_the_selector_reports_demonstration_numbers(receive, rex, clinic):
    demo = premises_site(
        clinic,
        "Demo barn",
        premises_number=PIN,
        location_identifier=LID,
        premises_demo=True,
    )
    record = receive(animals=[rex.pk], collection_premises=demo.pk, premises_shown=shown(demo))
    printed = collection_premises(Accession.objects.get(pk=record.pk))
    assert printed.demonstration is True and printed.premises_number == PIN


def test_the_selector_reads_no_more_when_the_parties_were_read_along(
    at_north, django_assert_num_queries
):
    loaded = with_parties(Accession.objects.filter(pk=at_north.pk)).get()
    # The pages and the report pass the subjects they have read, which show any group.
    subjects = list(loaded.subjects.all())
    with django_assert_num_queries(0):
        assert collection_premises(loaded, subjects=subjects).site_name == "North barn"


# --- The pages -----------------------------------------------------------------------------------


@pytest.fixture
def signed_in(client, cs):
    client.force_login(cs)
    return client


def text(response):
    return html.unescape(response.content.decode())


def claim_of(response):
    """The signed claim the page carries, as a browser would post it back."""
    tag = re.search(r'<input[^>]*name="premises_claim"[^>]*>', response.content.decode())
    assert tag, "the page carries no premises claim"
    value = re.search(r'value="([^"]*)"', tag.group(0))
    assert value
    return html.unescape(value.group(1))


def tampered(claim):
    return claim[:-4] + ("AAAA" if claim[-4:] != "AAAA" else "BBBB")


def post_receipt(client, clinic, rex, received_at, cs, *, owner=None, **changes):
    url = receive_url(clinic, **({"owner": owner.pk} if owner else {}))
    data = receive_data(cs, clinic, received_at, animals=[rex.pk], **changes)
    return client.post(url, data)


def correction_data(record, **changes):
    changes.setdefault("collection_premises", record.collection_premises_id or "")
    return correct_data(record, **changes)


def test_the_receipt_form_offers_the_active_premises_of_the_submitter_and_the_owner(
    signed_in, clinic, farm, north, south, strange, retired, site
):
    farm_closed = premises_site(farm, "Closed pasture", is_active=False)
    farm_office = ClientSite.objects.create(client=farm, name="Farm office", kind="office")
    page = signed_in.get(receive_url(clinic, owner=farm.pk))
    field = page.context["form"].fields["collection_premises"]
    assert {offered.pk for offered in field.queryset} == {north.pk, south.pk}
    assert not {strange.pk, retired.pk, site.pk, farm_closed.pk, farm_office.pk} & {
        offered.pk for offered in field.queryset
    }
    select = html.unescape(str(page.context["form"]["collection_premises"]))
    assert "North barn" in select and "South pasture" in select
    assert PIN in select and LID_2 in select and "Example Farm" in select
    for hidden in ("Strange farm", "Old barn", "Main clinic", "Closed pasture", "Farm office"):
        assert hidden not in select
    assert claim_of(page)


def test_the_receipt_form_without_an_owner_offers_the_submitters_premises_only(
    signed_in, clinic, farm, north, south
):
    page = signed_in.get(receive_url(clinic))
    offered = {site.pk for site in page.context["form"].fields["collection_premises"].queryset}
    assert offered == {north.pk}


def test_a_receipt_through_the_page_names_the_premises_and_the_record_shows_its_numbers(
    signed_in, cs, clinic, rex, north, received_at
):
    claim = claim_of(signed_in.get(receive_url(clinic)))
    response = post_receipt(
        signed_in,
        clinic,
        rex,
        received_at,
        cs,
        collection_premises=north.pk,
        premises_claim=claim,
    )
    assert response.status_code == 302
    record = Accession.objects.get()
    assert record.collection_premises_id == north.pk
    page = text(signed_in.get(reverse("accessions:detail", args=[record.pk])))
    assert "Collection premises" in page and "North barn" in page
    assert PIN in page and LID in page


def test_the_record_page_says_when_no_premises_is_named_and_marks_inactive_ones(
    signed_in, cs, receive, rex, north
):
    plain = receive(animals=[rex.pk])
    page = text(signed_in.get(reverse("accessions:detail", args=[plain.pk])))
    assert "Not named" in page and PIN not in page
    named = correct(cs, plain, collection_premises=north.pk, premises_shown=shown(north))
    alter_site(cs, north, is_active=False)
    page = text(signed_in.get(reverse("accessions:detail", args=[named.pk])))
    assert "North barn" in page and PIN in page and "Inactive" in page


def test_the_record_page_marks_demonstration_numbers(signed_in, receive, rex, clinic):
    demo = premises_site(
        clinic, "Demo barn", premises_number=PIN, location_identifier=LID, premises_demo=True
    )
    record = receive(animals=[rex.pk], collection_premises=demo.pk, premises_shown=shown(demo))
    page = text(signed_in.get(reverse("accessions:detail", args=[record.pk])))
    assert re.search(
        r'<span class="vr-status[^"]*" data-tone="warning"[^>]*>(?:(?!</span>).)*'
        r"Demonstration values</span>",
        page,
        re.S,
    )


def test_a_posted_id_of_a_site_the_form_did_not_offer_is_refused_with_the_typing_kept(
    signed_in, cs, clinic, rex, strange, received_at
):
    claim = claim_of(signed_in.get(receive_url(clinic)))
    response = post_receipt(
        signed_in,
        clinic,
        rex,
        received_at,
        cs,
        collection_premises=strange.pk,
        premises_claim=claim,
        client_reference="TYPED-REF",
        history="Typed history",
    )
    assert response.status_code == 200
    assert response.context["form"].errors["collection_premises"] == [PREMISES_NOT_OFFERED]
    page = text(response)
    assert PREMISES_NOT_OFFERED in page
    assert 'value="TYPED-REF"' in page and "Typed history" in page
    numbered_nothing()


def test_a_receipt_post_of_a_site_of_the_submitter_that_is_not_premises_is_refused(
    signed_in, cs, clinic, rex, site, received_at
):
    response = post_receipt(
        signed_in,
        clinic,
        rex,
        received_at,
        cs,
        collection_premises=site.pk,
        premises_claim=claim_of(signed_in.get(receive_url(clinic))),
        client_reference="TYPED-REF",
    )
    assert response.status_code == 200
    assert response.context["form"].errors["collection_premises"] == [PREMISES_NOT_OFFERED]
    assert 'value="TYPED-REF"' in text(response)
    numbered_nothing()


@pytest.mark.parametrize("how", ["tampered", "absent", "unsigned", "other page", "other salt"])
def test_a_claim_that_is_not_the_pages_own_is_refused_with_the_typing_kept(
    signed_in, cs, clinic, farm, rex, north, received_at, how
):
    from django.core import signing

    claim = claim_of(signed_in.get(receive_url(clinic)))
    data = {
        "tampered": tampered(claim),
        "absent": None,
        "unsigned": '{"k": ["r", 1, null], "p": {}}',
        "other page": claim_of(signed_in.get(receive_url(clinic, owner=farm.pk))),
        "other salt": signing.dumps(
            {"k": ["r", clinic.pk, None], "p": {str(north.pk): shown(north)}}, salt="other"
        ),
    }[how]
    extra = {} if data is None else {"premises_claim": data}
    response = post_receipt(
        signed_in,
        clinic,
        rex,
        received_at,
        cs,
        collection_premises=north.pk,
        client_reference="TYPED-REF",
        **extra,
    )
    assert response.status_code == 200
    assert response.context["form"].errors["collection_premises"] == [PREMISES_SHOWN_MISSING]
    assert 'value="TYPED-REF"' in text(response)
    numbered_nothing()


def test_a_claim_signed_for_the_page_but_without_the_chosen_site_is_refused(
    signed_in, cs, clinic, rex, north, received_at
):
    claim = claim_of(signed_in.get(receive_url(clinic)))
    later = premises_site(clinic, "Later barn")
    response = post_receipt(
        signed_in,
        clinic,
        rex,
        received_at,
        cs,
        collection_premises=later.pk,
        premises_claim=claim,
        client_reference="TYPED-REF",
    )
    assert response.status_code == 200
    assert response.context["form"].errors["collection_premises"] == [PREMISES_NOT_OFFERED]
    assert 'value="TYPED-REF"' in text(response)
    numbered_nothing()


def test_a_premises_that_changed_after_the_page_was_drawn_is_refused_with_the_typing_kept(
    signed_in, cs, clinic, rex, north, received_at
):
    claim = claim_of(signed_in.get(receive_url(clinic)))
    alter_site(cs, north, premises_number=PIN_2)
    north.refresh_from_db()
    response = post_receipt(
        signed_in,
        clinic,
        rex,
        received_at,
        cs,
        collection_premises=north.pk,
        premises_claim=claim,
        client_reference="TYPED-REF",
    )
    message = PREMISES_CHANGED.format(label=north.premises_label)
    assert response.status_code == 200
    assert response.context["form"].errors["collection_premises"] == [message]
    page = text(response)
    assert message in page and 'value="TYPED-REF"' in page
    numbered_nothing()
    # Drawn again, the page shows it as it stands and the receipt goes through.
    again = post_receipt(
        signed_in,
        clinic,
        rex,
        received_at,
        cs,
        collection_premises=north.pk,
        premises_claim=claim_of(signed_in.get(receive_url(clinic))),
    )
    assert again.status_code == 302 and Accession.objects.get().collection_premises_id == north.pk


def test_a_receipt_page_posted_without_premises_needs_no_claim(
    signed_in, cs, clinic, rex, received_at
):
    response = post_receipt(signed_in, clinic, rex, received_at, cs, collection_premises="")
    assert response.status_code == 302
    assert Accession.objects.get().collection_premises_id is None


def test_the_correction_form_sets_the_premises_with_its_claim(signed_in, cs, plain, north):
    url = reverse("accessions:correct", args=[plain.pk])
    claim = claim_of(signed_in.get(url))
    response = signed_in.post(
        url,
        correction_data(plain, collection_premises=north.pk, premises_claim=claim),
        follow=True,
    )
    assert response.redirect_chain[-1][0] == reverse("accessions:detail", args=[plain.pk])
    plain.refresh_from_db()
    assert plain.collection_premises_id == north.pk and plain.revision == 2
    history = response.context["history"]
    # Ruled (V09): the correction shows the same account-qualified history label.
    assert history[-1]["changes"] == [
        ("Collection premises", "—", "North barn — Example Clinic (EXCLIN)")
    ]
    assert "North barn" in text(response)


@pytest.mark.parametrize("how", ["tampered", "absent", "unsigned"])
def test_a_correction_claim_that_is_not_the_pages_own_is_refused_with_the_typing_kept(
    signed_in, plain, north, how
):
    url = reverse("accessions:correct", args=[plain.pk])
    claim = claim_of(signed_in.get(url))
    extra = {
        "tampered": {"premises_claim": tampered(claim)},
        "absent": {},
        "unsigned": {"premises_claim": '{"k": ["c", 1], "p": {}}'},
    }[how]
    response = signed_in.post(
        url,
        correction_data(plain, collection_premises=north.pk, client_reference="TYPED-REF", **extra),
    )
    assert response.status_code == 200
    assert response.context["form"].errors["collection_premises"] == [PREMISES_SHOWN_MISSING]
    assert 'value="TYPED-REF"' in text(response)
    plain.refresh_from_db()
    assert plain.collection_premises_id is None and plain.revision == 1


def test_a_correction_claim_drawn_for_another_accession_is_refused(
    signed_in, cs, plain, receive, rex, north
):
    second = receive(animals=[rex.pk])
    claim = claim_of(signed_in.get(reverse("accessions:correct", args=[second.pk])))
    response = signed_in.post(
        reverse("accessions:correct", args=[plain.pk]),
        correction_data(plain, collection_premises=north.pk, premises_claim=claim),
    )
    assert response.status_code == 200
    assert response.context["form"].errors["collection_premises"] == [PREMISES_SHOWN_MISSING]
    plain.refresh_from_db()
    assert plain.collection_premises_id is None


def test_a_correction_page_refuses_a_premises_that_changed_after_it_was_drawn(
    signed_in, cs, plain, north
):
    url = reverse("accessions:correct", args=[plain.pk])
    claim = claim_of(signed_in.get(url))
    alter_site(cs, north, location_identifier=LID_2)
    north.refresh_from_db()
    response = signed_in.post(
        url,
        correction_data(
            plain, collection_premises=north.pk, premises_claim=claim, client_reference="TYPED-REF"
        ),
    )
    message = PREMISES_CHANGED.format(label=north.premises_label)
    assert response.status_code == 200 and message in text(response)
    assert 'value="TYPED-REF"' in text(response)
    plain.refresh_from_db()
    assert plain.collection_premises_id is None and plain.revision == 1


def test_a_correction_page_keeps_a_deactivated_premises_and_corrects_another_detail(
    signed_in, cs, at_north, north
):
    alter_site(cs, north, is_active=False)
    url = reverse("accessions:correct", args=[at_north.pk])
    page = signed_in.get(url)
    assert north.pk in {
        site.pk for site in page.context["form"].fields["collection_premises"].queryset
    }
    assert "Old barn" not in text(page)
    response = signed_in.post(
        url,
        correction_data(at_north, client_reference="REF-NEW", premises_claim=claim_of(page)),
    )
    assert response.status_code == 302
    at_north.refresh_from_db()
    assert at_north.collection_premises_id == north.pk and at_north.client_reference == "REF-NEW"


def test_the_correction_page_without_premises_in_the_post_clears_it(signed_in, at_north):
    url = reverse("accessions:correct", args=[at_north.pk])
    response = signed_in.post(
        url,
        correct_data(at_north, collection_premises="", client_reference="REF-NEW"),
    )
    assert response.status_code == 302
    at_north.refresh_from_db()
    assert at_north.collection_premises_id is None


def test_an_owner_correction_through_the_page_that_would_strand_the_premises_is_refused(
    signed_in, at_south, south
):
    url = reverse("accessions:correct", args=[at_south.pk])
    response = signed_in.post(
        url, correction_data(at_south, owner="", client_reference="TYPED-REF")
    )
    assert response.status_code == 200
    assert response.context["form"].errors["collection_premises"] == [PREMISES_KEEPS_OWNER]
    assert PREMISES_KEEPS_OWNER in text(response)
    assert 'value="TYPED-REF"' in text(response)
    at_south.refresh_from_db()
    assert at_south.owner_id == south.client_id


def test_the_signed_claim_is_signed_with_its_own_salt(signed_in, plain, north):
    from django.core import signing

    claim = claim_of(signed_in.get(reverse("accessions:correct", args=[plain.pk])))
    loaded = signing.loads(claim, salt=PREMISES_SALT)
    assert loaded["k"] == ["c", plain.pk]
    assert loaded["p"] == {str(north.pk): shown(north)}
    with pytest.raises(signing.BadSignature):
        signing.loads(claim, salt="accessions.other")


# --- A site change racing a receipt or a correction (PostgreSQL, real threads) -------------------


def in_thread(pool, work):
    def run():
        try:
            return work()
        finally:
            connections.close_all()

    return pool.submit(run)


def backend_pid():
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_backend_pid()")
        return cursor.fetchone()[0]


def waiting_behind(pid, blocker, seconds=WAIT):
    """Whether backend `pid` is waiting on a lock the backend `blocker` holds: PostgreSQL says it
    waits on a lock (pg_stat_activity), has a lock request not granted (pg_locks) and is blocked
    by that backend (pg_blocking_pids)."""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT a.wait_event_type = 'Lock', "
                "EXISTS (SELECT 1 FROM pg_locks l WHERE l.pid = a.pid AND NOT l.granted), "
                "%s = ANY (pg_blocking_pids(a.pid)) "
                "FROM pg_stat_activity a WHERE a.pid = %s",
                [blocker, pid],
            )
            row = cursor.fetchone()
        if row and all(row):
            return True
        time.sleep(0.02)
    return False


def race(first, second):
    """`first` runs in a transaction kept open; `second` starts meanwhile in another thread and is
    seen waiting for a lock `first` holds; then `first` commits. Returns what each returned (a
    ValidationError of `second` is returned, not raised)."""
    held, release = threading.Event(), threading.Event()
    pids = {}

    def hold():
        pids["first"] = backend_pid()
        with transaction.atomic():
            outcome = first()
            held.set()
            assert release.wait(WAIT)
        return outcome

    def follow():
        pids["second"] = backend_pid()
        try:
            return second()
        except ValidationError as error:
            return error

    with ThreadPoolExecutor(2) as pool:
        holder = in_thread(pool, hold)
        assert held.wait(WAIT), "the first change did not get under way"
        follower = in_thread(pool, follow)
        deadline = time.monotonic() + WAIT
        while "second" not in pids and time.monotonic() < deadline:
            time.sleep(0.01)
        try:
            assert waiting_behind(pids["second"], pids["first"]), (
                "the second change did not wait for the first"
            )
            assert not follower.done()
        finally:
            release.set()
        return holder.result(WAIT), follower.result(WAIT)


@pytest.fixture
def operations(cs, rex, plain, north):
    """The two ways a collection premises is named, as callables: a receipt and a correction,
    each with the claim of the premises as the page drew it."""

    def receipt():
        return receive_accession(
            actor=cs,
            submitter_id=north.client_id,
            animals=[rex.pk],
            collected_on=timezone.localdate(),
            route="courier",
            collection_premises=north.pk,
            premises_shown=shown(north),
        )

    def correction():
        return correct_accession(
            actor=cs,
            accession_id=plain.pk,
            expected_revision=1,
            reason="Premises named",
            collection_premises=north.pk,
            premises_shown=shown(north),
        )

    return {"receipt": receipt, "correction": correction}


def site_change(cs, north, how):
    def run():
        if how == "kind":
            return leave_premises(cs, north)
        if how == "deactivation":
            return alter_site(cs, north, is_active=False)
        return alter_site(cs, north, premises_number=PIN_2)

    return run


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("operation", ["receipt", "correction"])
@pytest.mark.parametrize("how", ["kind", "deactivation"])
def test_a_site_change_under_way_is_waited_for_and_the_premises_is_then_not_offered(
    cs, north, plain, operations, operation, how
):
    before = Accession.objects.count()
    _changed, outcome = race(site_change(cs, north, how), operations[operation])
    assert isinstance(outcome, ValidationError)
    assert outcome.message_dict == {"collection_premises": [PREMISES_NOT_OFFERED]}
    assert Accession.objects.count() == before
    plain.refresh_from_db()
    assert plain.collection_premises_id is None and plain.revision == 1
    north.refresh_from_db()
    assert (north.kind == "clinic") == (how == "kind") and north.is_active == (
        how != "deactivation"
    )


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("operation", ["receipt", "correction"])
def test_a_number_change_under_way_is_waited_for_and_the_claim_is_then_stale(
    cs, north, plain, operations, operation
):
    _changed, outcome = race(site_change(cs, north, "number"), operations[operation])
    north.refresh_from_db()
    assert isinstance(outcome, ValidationError)
    assert outcome.message_dict == {
        "collection_premises": [PREMISES_CHANGED.format(label=north.premises_label)]
    }
    plain.refresh_from_db()
    assert plain.collection_premises_id is None and plain.revision == 1
    assert Accession.objects.count() == 1  # only the fixture's accession
    assert not AccessionCounter.objects.filter(last__gt=1).exists()


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("operation", ["receipt", "correction"])
@pytest.mark.parametrize("how", ["kind", "deactivation", "number"])
def test_a_site_change_waits_for_a_receipt_or_correction_that_holds_the_site_and_both_succeed(
    cs, north, plain, operations, operation, how
):
    named, changed = race(operations[operation], site_change(cs, north, how))
    assert not isinstance(changed, ValidationError), changed
    record = Accession.objects.get(pk=named.pk)
    assert record.collection_premises_id == north.pk  # the accession keeps the site
    north.refresh_from_db()
    if how == "kind":
        assert north.kind == "clinic"
    elif how == "deactivation":
        assert not north.is_active
    else:
        assert north.premises_number == PIN_2
    # The accession is as it was named, whatever the site became.
    assert AuditEvent.objects.filter(action="site.updated", object_id=str(north.pk)).count() == 1


@pytest.mark.django_db(transaction=True)
def test_the_site_change_that_waited_was_decided_after_the_receipt_committed(
    cs, north, plain, operations
):
    """The site's update read the site only after the receipt let go: its revision shows it was
    saved once, from the revision the page held."""
    named, changed = race(operations["receipt"], site_change(cs, north, "kind"))
    north.refresh_from_db()
    assert north.revision == 2 and changed.revision == 2
    assert Accession.objects.get(pk=named.pk).collection_premises_id == north.pk


# --- The reverse of migrations 0020 and 0021 -----------------------------------------------------

BEFORE = ("accessions", "0006_ordered_test_database_rules")
AT_0020 = ("accessions", "0020_accession_collection_premises")
CLIENTS_BEFORE = ("clients", "0002_database_rules")
KEPT = "Accession records or their history exist"


def migrate(targets=None):
    executor = MigrationExecutor(connection)
    executor.loader.build_graph()
    executor.migrate(targets or executor.loader.graph.leaf_nodes())


def applied(app="accessions"):
    with connection.cursor() as cursor:
        cursor.execute("SELECT name FROM django_migrations WHERE app = %s ORDER BY name", [app])
        return [row[0] for row in cursor.fetchall()]


def has_trigger():
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT count(*) FROM pg_trigger WHERE tgname = 'accessions_collection_premises_rules'"
        )
        return cursor.fetchone()[0] == 1


def has_column():
    with connection.cursor() as cursor:
        return "collection_premises_id" in {
            column.name
            for column in connection.introspection.get_table_description(
                cursor, "accessions_accession"
            )
        }


@pytest.fixture
def restore():
    yield
    migrate()


@pytest.mark.django_db(transaction=True)
def test_an_empty_database_reverses_both_migrations_and_upgrades_again(restore):
    assert has_trigger() and has_column()
    migrate([AT_0020])
    assert applied()[-1] == "0020_accession_collection_premises"
    assert not has_trigger() and has_column()
    migrate([BEFORE])
    assert applied()[-1] == "0006_ordered_test_database_rules"
    assert not has_trigger() and not has_column()
    migrate()
    assert applied()[-12:] == [
        "0051_specimen_decided_at_index",
        "0052_amended_reports",
        "0052_group_subjects",
        "0053_add_on_tests",
        "0053_many_animals",
        "0054_pool_records",
        "0057_official_forms",
        "0058_merge_0052_amended_reports_0057_official_forms",
        "0059_merge_0053_add_on_tests_0058_merge",
        "0060_merge_0052_group_subjects_0059_merge",
        "0061_merge_0053_many_animals_0060_merge",
        "0062_merge_0054_pool_records_0061_merge",
    ]
    assert has_trigger() and has_column()


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("target", [AT_0020, BEFORE])
def test_each_premises_reverse_locks_the_order_table(restore, target):
    if target == BEFORE:
        migrate([AT_0020])
    with transaction.atomic():
        migrate([target])
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT EXISTS (SELECT 1 FROM pg_locks WHERE pid = pg_backend_pid() "
                "AND relation = 'accessions_orderedtest'::regclass AND granted "
                "AND mode = 'AccessExclusiveLock')"
            )
            assert cursor.fetchone() == (True,)


@pytest.mark.django_db(transaction=True)
def test_the_rule_is_refused_to_be_dropped_while_an_accession_exists(restore, plain):
    before = applied()
    with pytest.raises(DatabaseError, match=KEPT):
        migrate([AT_0020])
    assert applied() == before and has_trigger() and has_column()
    with pytest.raises(DatabaseError, match="manage.py migrate"):
        migrate([BEFORE])
    assert applied() == before and has_trigger() and has_column()
    assert Accession.objects.count() == 1


@pytest.mark.django_db(transaction=True)
def test_the_column_is_refused_to_be_dropped_while_an_accession_exists(restore, receive, rex):
    migrate([AT_0020])  # an empty database: only the rule goes
    with current_subject_columns():
        receive(animals=[rex.pk])
    before = applied()
    with pytest.raises(DatabaseError, match=KEPT):
        migrate([BEFORE])
    assert applied() == before and has_column()
    with pytest.raises(DatabaseError, match="manage.py migrate"):
        migrate([BEFORE])
    assert applied()[-1] == "0020_accession_collection_premises"


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("target", [AT_0020, BEFORE])
def test_a_history_event_of_an_accession_alone_refuses_the_reverse(restore, cs, target):
    with transaction.atomic():
        record_event(
            actor=cs, action="accession.received", obj=Accession(pk=987654), after={"n": 1}
        )
    assert not Accession.objects.exists()
    before = applied()
    with pytest.raises(DatabaseError, match=KEPT):
        migrate([target])
    assert applied() == before and has_trigger()


@pytest.mark.django_db(transaction=True)
def test_a_numbering_counter_alone_refuses_the_reverse(restore):
    AccessionCounter.objects.create(key="26", last=3)
    with pytest.raises(DatabaseError, match="manage.py migrate"):
        migrate([AT_0020])
    assert has_trigger()


@pytest.mark.django_db(transaction=True)
def test_the_premises_numbers_of_the_clients_app_wait_for_the_accessions_guard(restore, plain):
    before = applied()
    with pytest.raises(DatabaseError, match=KEPT):
        migrate([CLIENTS_BEFORE])
    assert applied() == before
    assert applied("clients")[-1] == "0003_site_premises_numbers"
