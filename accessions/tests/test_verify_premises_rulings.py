"""Verification of older forms after validation and the predecessor migration test's schema."""

from html.parser import HTMLParser

import pytest
from django.db import connection
from django.urls import reverse

from clients.models import ClientSite
from clients.tests.test_premises import edit_data, edit_url

from .specimens import test_specimen_upgrade
from .test_views import correct_data


class BrowserValues(HTMLParser):
    """Read the named text/hidden inputs and a single-select as a browser would submit them."""

    def __init__(self):
        super().__init__()
        self.values = {}
        self.select = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "input" and "name" in attrs:
            self.values[attrs["name"]] = attrs.get("value", "")
        if tag == "select":
            self.select = attrs.get("name")
        if tag == "option" and self.select:
            if self.select not in self.values or "selected" in attrs:
                self.values[self.select] = attrs.get("value", "")

    def handle_endtag(self, tag):
        if tag == "select":
            self.select = None


@pytest.mark.django_db
@pytest.mark.parametrize("form_kind", ["site", "correct"])
def test_old_form_can_correct_a_missing_reason_without_clearing_undisplayed_details(
    form_kind, client, cs, clinic, rex, receive
):
    site = ClientSite.objects.create(
        client=clinic,
        kind="premises",
        name="Synthetic yard",
        premises_number="ZZ3412X",
        location_identifier="ZZ3456",
    )
    record = receive(
        animals=[rex.pk],
        collection_premises=site,
        premises_shown=[site.name, site.premises_number, site.location_identifier],
    )
    client.force_login(cs)
    if form_kind == "site":
        url = edit_url(site)
        old_fields = edit_data(site, name="Synthetic north yard", reason="")
        del old_fields["premises_number"], old_fields["location_identifier"]
        new_controls = ("premises_number", "location_identifier")
    else:
        url = reverse("accessions:correct", args=[record.pk])
        old_fields = correct_data(record, history="Synthetic yard inspection", reason="")
        new_controls = ("collection_premises", "premises_claim")

    refused = client.post(url, old_fields)
    assert refused.status_code == 200 and "reason" in refused.context["form"].errors
    drawn = BrowserValues()
    drawn.feed(refused.content.decode())
    # The operator supplies only the missing reason. Preserve however the page rendered
    # all the fields that did not exist in the original form.
    retry = {**old_fields, "reason": "Corrected synthetic record"}
    retry.update({key: drawn.values[key] for key in new_controls if key in drawn.values})
    response = client.post(url, retry)
    assert response.status_code == 302, response.context["form"].errors
    site.refresh_from_db()
    record.refresh_from_db()
    if form_kind == "site":
        assert site.name == "Synthetic north yard"
        assert (site.premises_number, site.location_identifier) == ("ZZ3412X", "ZZ3456")
    else:
        assert record.history == "Synthetic yard inspection"
        assert record.collection_premises_id == site.pk


@pytest.mark.django_db(transaction=True)
def test_committed_reason_reverse_runs_with_the_predecessors_physical_schema(
    monkeypatch, make_user
):
    from accessions.specimens import create_rejection_reason

    observed = {}
    race = test_specimen_upgrade.race

    def inspect_then_run(writer, **kwargs):
        with connection.cursor() as cursor:
            observed["accessions_leaf"] = test_specimen_upgrade.applied()[-1]
            columns = connection.introspection.get_table_description(cursor, "accessions_accession")
            observed["has_0020_column"] = any(c.name == "collection_premises_id" for c in columns)
            cursor.execute(
                "SELECT tgname FROM pg_trigger WHERE tgname IN "
                "('accessions_collection_premises_rules', 'accessions_named_site_stays') "
                "AND NOT tgisinternal ORDER BY tgname"
            )
            observed["0021_triggers"] = [name for (name,) in cursor.fetchall()]
        return race(writer, **kwargs)

    actor = make_user("verify_keeper", "supervisor")

    def write_reason():
        return create_rejection_reason(actor=actor, code="VERIFY", label="Synthetic reason")

    monkeypatch.setattr(test_specimen_upgrade, "race", inspect_then_run)
    # The predecessor's context manager restores the ledger before we check the captured schema.
    test_specimen_upgrade.test_a_reason_committed_while_the_guard_waits_refuses_the_reverse(
        None, write_reason
    )
    assert observed == {
        "accessions_leaf": "0004_specimen_database_rules",
        "has_0020_column": False,
        "0021_triggers": [],
    }


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("side", ["before", "after"])
@pytest.mark.parametrize("flag", ["premises_number_replaced", "location_identifier_replaced"])
def test_new_provenance_keys_alone_prevent_the_client_reverse(cs, clinic, flag, side):
    from django.db import DatabaseError, transaction

    from core.audit import record_event

    from .test_review_premises_upgrade import (
        ACCESSIONS_BEFORE,
        CLIENTS_BEFORE,
        applied_migrations,
        migrate,
    )

    try:
        # Report notices and animal groups depend on the sites' premises numbers, so they go first.
        migrate(
            ACCESSIONS_BEFORE,
            ("reports", "0002_report_rules"),
            ("animals", "0005_species_and_breed_keep_their_ids"),
        )
        site = ClientSite.objects.create(client=clinic, kind="premises", name="Synthetic gate")
        with transaction.atomic():
            record_event(
                actor=cs,
                action="site.updated",
                obj=site,
                **{side: {flag: True}},
                reason="Recorded a change of provenance",
            )
        before = applied_migrations()
        with pytest.raises(DatabaseError, match="manage.py migrate"):
            migrate(CLIENTS_BEFORE)
        assert applied_migrations() == before
    finally:
        migrate()
