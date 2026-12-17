"""The author round on the review of premises on client sites (rulings P01, P03, P04, P07, P14):
what the reviewer's tests do not already prove.

- P03: the submitting site has the gap the collection premises had (accessions 0002 checks it only
  when the accession is written); the same rule (accessions_named_site_stays, migration 0021)
  keeps a site an accession names in its organization, whichever way it names it, also against a
  receipt under way, and the accession's rule reads the submitting site under lock.
- P14: installing 0021 also refuses a stored submitting site outside the submitter.
- P07: the receipt's and the correction's events keep the premises' names as they read then.
- P01, P04: the site form's boxes take more than a number, trims, refuses the rest; an explicit
  empty value on a current form still clears.

Every number here is invented."""

import pytest
from django.core.exceptions import ValidationError
from django.db import DatabaseError, IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.urls import reverse

from accessions.models import Accession
from accessions.services import SITE_NOT_OFFERED, correct_accession
from clients.models import ClientSite
from clients.premises import LID_LENGTH_MESSAGE, PIN_CHARACTERS
from clients.services import create_site
from core.models import AuditEvent

from .migration_helpers import current_subject_columns
from .test_premises import race
from .test_views import correct_data

ACCESSIONS_FIELD = ("accessions", "0020_accession_collection_premises")


def move(site, organization):
    with transaction.atomic():
        ClientSite.objects.filter(pk=site.pk).update(client=organization)


def premises(actor, organization, name, **values):
    return create_site(actor=actor, client_id=organization.pk, kind="premises", name=name, **values)


# --- P03: a site an accession names stays in its organization ----------------------------------


def test_a_submitting_site_named_by_an_accession_is_not_moved(receive, rex, site, other):
    receive(animals=[rex.pk], submitter_site=site.pk)
    with pytest.raises(IntegrityError, match="An accession names this site"):
        move(site, other)
    site.refresh_from_db()
    assert site.client_id != other.pk


def test_a_premises_of_a_cancelled_accession_is_not_moved_either(cs, receive, rex, clinic, other):
    from accessions.services import cancel_accession

    north = premises(cs, clinic, "Synthetic north gate")
    record = receive(
        animals=[rex.pk], collection_premises=north.pk, premises_shown=[north.name, "", ""]
    )
    cancel_accession(actor=cs, accession_id=record.pk, expected_revision=1, reason="Duplicate")
    with pytest.raises(IntegrityError, match="An accession names this site"):
        move(north, other)


def test_a_site_no_accession_names_may_be_moved(site, other):
    move(site, other)
    site.refresh_from_db()
    assert site.client_id == other.pk


@pytest.mark.django_db(transaction=True)
def test_a_move_waits_for_a_receipt_naming_the_site_and_is_then_refused(receive, rex, site, other):
    def moved():
        try:
            move(site, other)
        except IntegrityError as error:
            return error
        return None

    received, refusal = race(lambda: receive(animals=[rex.pk], submitter_site=site.pk), moved)
    assert isinstance(refusal, IntegrityError) and "An accession names this site" in str(refusal)
    assert Accession.objects.get(pk=received.pk).submitter_site_id == site.pk
    assert ClientSite.objects.get(pk=site.pk).client_id == received.submitter_id


@pytest.mark.django_db(transaction=True)
def test_a_receipt_waits_for_a_move_under_way_and_is_then_refused(receive, rex, site, other):
    def moved():
        ClientSite.objects.filter(pk=site.pk).update(client=other)

    _moved, refusal = race(moved, lambda: receive(animals=[rex.pk], submitter_site=site.pk))
    assert isinstance(refusal, ValidationError)
    assert refusal.message_dict == {"submitter_site": [SITE_NOT_OFFERED]}
    assert not Accession.objects.exists()


# --- P14: installing the rule checks the submitting sites stored too ----------------------------


@pytest.fixture
def restore_schema():
    yield
    executor = MigrationExecutor(connection)
    executor.migrate(executor.loader.graph.leaf_nodes())


@pytest.mark.django_db(transaction=True)
def test_installing_the_rule_refuses_a_stored_submitting_site_moved_away(
    restore_schema, receive, rex, site, other
):
    MigrationExecutor(connection).migrate([ACCESSIONS_FIELD])
    with current_subject_columns():
        record = receive(animals=[rex.pk], submitter_site=site.pk)
    ClientSite.objects.filter(pk=site.pk).update(client=other)  # no rule at 0020
    with pytest.raises(DatabaseError) as refusal:
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())
    assert record.number in str(refusal.value) and "manage.py migrate" in str(refusal.value)
    ClientSite.objects.filter(pk=site.pk).update(client=record.submitter_id)  # put right


# --- P07: the events keep the premises as named then ------------------------------------------


def test_the_events_keep_the_premises_and_its_organization_as_named_then(cs, receive, rex, clinic):
    north = premises(cs, clinic, "Synthetic north gate")
    south = premises(cs, clinic, "Synthetic south gate")
    record = receive(
        animals=[rex.pk], collection_premises=north.pk, premises_shown=[north.name, "", ""]
    )
    correct_accession(
        actor=cs,
        accession_id=record.pk,
        expected_revision=1,
        collection_premises=south.pk,
        premises_shown=[south.name, "", ""],
        reason="Collected at the south gate",
    )
    received = AuditEvent.objects.get(action="accession.received", object_id=str(record.pk))
    corrected = AuditEvent.objects.get(action="accession.corrected", object_id=str(record.pk))
    # Ruled (V04): the event records the account code with the organization name.
    organization = [clinic.name, clinic.account_number]
    assert received.after["collection_premises_named"] == [north.name, *organization]
    assert corrected.before["collection_premises_named"] == [north.name, *organization]
    assert corrected.after["collection_premises_named"] == [south.name, *organization]


def test_older_history_labels_distinguish_the_recorded_sites_without_an_account_code():
    from accessions.views import _premises

    names = {"collection_premises": {11: "Renamed gate", 12: "Renamed gate"}}
    old = {"collection_premises_named": ["North gate", "Example Clinic"]}
    for site_id in (11, 12):
        assert _premises({**old, "collection_premises": site_id}, names) == (
            f"North gate — Example Clinic (site #{site_id})"
        )
        assert (
            _premises({"collection_premises": site_id}, names) == f"Renamed gate (site #{site_id})"
        )


# --- P01, P04: the site form --------------------------------------------------------------------


def site_post(**values):
    return {
        "name": "Synthetic west yard",
        "code": "",
        "kind": "premises",
        "address_line1": "",
        "address_line2": "",
        "city": "",
        "state": "",
        "postal_code": "",
        "phone": "",
        "premises_number": "",
        "location_identifier": "",
        "instructions": "",
        **values,
    }


def test_the_site_form_takes_more_than_a_number_and_trims_it(client, cs, clinic):
    client.force_login(cs)
    url = reverse("clients:site-create", args=[clinic.pk])
    form = client.get(url).context["form"]
    for name in ("premises_number", "location_identifier"):
        # Ruled (V01): even a long paste must reach server validation intact.
        assert "maxlength" not in form.fields[name].widget.attrs
    saved = client.post(url, site_post(location_identifier="  zz789234  "))
    assert saved.status_code == 302
    assert ClientSite.objects.get(name="Synthetic west yard").location_identifier == "ZZ789234"


@pytest.mark.parametrize("typed", ["ZZ7892345", "  zz7892345  ", "ZZ789234 9"])
def test_the_site_form_refuses_whatever_is_not_one_whole_number(client, cs, clinic, typed):
    client.force_login(cs)
    refused = client.post(
        reverse("clients:site-create", args=[clinic.pk]), site_post(location_identifier=typed)
    )
    assert refused.status_code == 200
    assert refused.context["form"].errors["location_identifier"]
    assert not ClientSite.objects.filter(name="Synthetic west yard").exists()
    if typed.strip().isalnum():
        assert refused.context["form"].errors["location_identifier"] == [LID_LENGTH_MESSAGE]


@pytest.mark.parametrize(
    ("name", "value"),
    [("premises_number", "\u00a0ZZ3412X"), ("location_identifier", "ZZ789234\u2003")],
)
def test_the_site_form_submits_non_ascii_padding_to_the_classifier(client, cs, clinic, name, value):
    client.force_login(cs)
    refused = client.post(
        reverse("clients:site-create", args=[clinic.pk]), site_post(**{name: value})
    )
    assert refused.status_code == 200
    assert refused.context["form"].errors[name] == [PIN_CHARACTERS]
    assert not ClientSite.objects.filter(name="Synthetic west yard").exists()


def test_an_empty_number_on_a_current_site_form_still_clears_it(client, cs, clinic):
    north = premises(cs, clinic, "Synthetic north gate", location_identifier="ZZ3456")
    client.force_login(cs)
    saved = client.post(
        reverse("clients:site-edit", args=[clinic.pk, north.pk]),
        site_post(
            name=north.name,
            location_identifier="",
            is_active="on",
            expected_revision=north.revision,
            reason="Identifier withdrawn",
        ),
    )
    assert saved.status_code == 302
    assert ClientSite.objects.get(pk=north.pk).location_identifier == ""


def test_an_empty_choice_on_a_current_correction_still_clears_the_premises(
    client, cs, receive, rex, clinic
):
    north = premises(cs, clinic, "Synthetic north gate")
    record = receive(
        animals=[rex.pk], collection_premises=north.pk, premises_shown=[north.name, "", ""]
    )
    client.force_login(cs)
    saved = client.post(
        reverse("accessions:correct", args=[record.pk]),
        correct_data(record, collection_premises="", reason="No premises given"),
    )
    assert saved.status_code == 302
    assert Accession.objects.get(pk=record.pk).collection_premises_id is None
