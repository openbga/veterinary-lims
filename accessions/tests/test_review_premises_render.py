"""Check the agreement between the visible option, issued claim and accepted write."""

import re
from concurrent.futures import ThreadPoolExecutor

import pytest
from django.db import connections
from django.urls import reverse
from django.utils import timezone

from accessions.models import Accession
from clients.models import ClientSite
from clients.services import update_site

from .test_premises import claim_of
from .test_views import correct_data, receive_data, receive_url


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("action", ["receive", "correct"])
def test_signed_choice_matches_printed_label_during_site_change(
    action, client, cs, make_user, clinic, rex, receive, monkeypatch
):
    site = ClientSite.objects.create(
        client=clinic, kind="premises", name="Synthetic barn", location_identifier="ZZ3456"
    )
    keeper = make_user("second-clerk", "client_services")
    client.force_login(cs)
    if action == "receive":
        url = receive_url(clinic)
        data = receive_data(cs, clinic, timezone.now(), animals=[rex.pk])
    else:
        record = receive(animals=[rex.pk])
        url = reverse("accessions:correct", args=[record.pk])
        data = correct_data(record)

    def edit():
        try:
            update_site(
                actor=keeper,
                site_id=site.pk,
                expected_revision=site.revision,
                location_identifier="ZZ4567",
                reason="Corrected synthetic location",
            )
        finally:
            connections.close_all()

    # Commit a normal independent edit immediately after the option label has been read.
    # Neither the page's values nor its issued token are supplied by the test.
    original_label = ClientSite.premises_label
    edited = False

    def label(row):
        nonlocal edited
        value = original_label.fget(row)
        if row.pk == site.pk and not edited:
            edited = True
            with ThreadPoolExecutor(1) as pool:
                pool.submit(edit).result(timeout=20)
        return value

    monkeypatch.setattr(ClientSite, "premises_label", property(label))
    page = client.get(url)
    assert edited and b"LID ZZ3456" in page.content and b"LID ZZ4567" not in page.content
    response = client.post(
        url,
        {
            **data,
            "collection_premises": site.pk,
            "premises_claim": claim_of(page),
            "history": "Typed synthetic history",
        },
    )
    site.refresh_from_db()
    assert site.location_identifier == "ZZ4567"
    assert not Accession.objects.filter(collection_premises=site).exists(), (
        "Form showed ZZ3456, site now carries ZZ4567, and the submission committed."
    )
    assert response.status_code == 200 and b"Typed synthetic history" in response.content


@pytest.mark.django_db
def test_correction_from_previous_release_keeps_a_field_it_did_not_display(
    client, cs, clinic, rex, receive
):
    site = ClientSite.objects.create(client=clinic, kind="premises", name="Synthetic west yard")
    record = receive(animals=[rex.pk], collection_premises=site, premises_shown=[site.name, "", ""])
    client.force_login(cs)
    # A page drawn by a still-serving previous instance during a rolling deployment.
    previous_fields = correct_data(record, history="Synthetic review note")
    assert "collection_premises" not in previous_fields and "premises_claim" not in previous_fields
    response = client.post(reverse("accessions:correct", args=[record.pk]), previous_fields)
    assert response.status_code in (200, 302)
    record.refresh_from_db()
    assert record.collection_premises_id == site.pk


@pytest.mark.django_db
def test_correct_details_help_on_a_kept_premises_whose_name_changed(
    client, cs, clinic, rex, receive
):
    site = ClientSite.objects.create(client=clinic, kind="premises", name="Synthetic west yard")
    record = receive(animals=[rex.pk], collection_premises=site, premises_shown=[site.name, "", ""])
    client.force_login(cs)
    url = reverse("accessions:correct", args=[record.pk])
    page = client.get(url)
    update_site(
        actor=cs,
        site_id=site.pk,
        expected_revision=site.revision,
        name="Synthetic south yard",
        reason="Updated register",
    )
    response = client.post(
        url,
        correct_data(
            record,
            history="Synthetic review note",
            collection_premises=site.pk,
            premises_claim=claim_of(page),
        ),
    )
    record.refresh_from_db()
    # Ruled (P10): the claim check applies to a newly chosen site, as built; a premises the
    # accession already names is kept whatever changed on the site, and the help says so.
    assert record.revision == 2 and response.status_code == 302
    assert record.collection_premises_id == site.pk
    help_html = re.search(
        r"<template data-vr-documentation-source>(.*?)</template>", page.content.decode(), re.S
    )[1]
    assert "If you choose another premises and its name, PIN or LID changed" in help_html
    assert "already names is not checked against the page" in help_html


@pytest.mark.django_db
def test_site_form_from_previous_release_keeps_numbers_it_did_not_display(client, cs, clinic):
    from clients.tests.test_premises import edit_data, edit_url

    site = ClientSite.objects.create(
        client=clinic,
        kind="premises",
        name="Synthetic west yard",
        premises_number="ZZ3412X",
        location_identifier="ZZ3456",
    )
    client.force_login(cs)
    data = edit_data(site, name="Synthetic west entrance")
    del data["premises_number"], data["location_identifier"]
    response = client.post(edit_url(site), data)
    assert response.status_code in (200, 302)
    site.refresh_from_db()
    assert (site.premises_number, site.location_identifier) == ("ZZ3412X", "ZZ3456")


@pytest.mark.django_db
def test_site_and_accession_posts_ignore_fields_outside_the_form(client, cs, clinic, farm, rex):
    client.force_login(cs)
    page = client.post(
        reverse("clients:site-create", args=[clinic.pk]),
        {
            "name": "Synthetic west yard",
            "kind": "premises",
            "location_identifier": "ZZ3456",
            "client": farm.pk,
            "premises_demo": True,
            "is_active": False,
        },
    )
    assert page.status_code == 302
    site = ClientSite.objects.get(name="Synthetic west yard")
    assert site.client_id == clinic.pk and site.is_active and not site.premises_demo
    url = receive_url(clinic)
    form = client.get(url)
    data = receive_data(
        cs,
        clinic,
        timezone.now(),
        animals=[rex.pk],
        collection_premises=site.pk,
        premises_claim=claim_of(form),
    )
    page = client.post(url, {**data, "owner": farm.pk, "submitter": farm.pk, "status": "cancelled"})
    assert page.status_code == 302
    record = Accession.objects.get(collection_premises=site)
    assert record.submitter_id == clinic.pk and record.owner_id is None and not record.is_cancelled


@pytest.mark.django_db
def test_report_selector_reads_deactivated_premises_at_query_time(cs, clinic, rex, receive):
    from accessions.selectors import PrintedPremises, collection_premises, with_parties

    site = ClientSite.objects.create(
        client=clinic, kind="premises", name="Synthetic west yard", location_identifier="ZZ3456"
    )
    record = receive(
        animals=[rex.pk], collection_premises=site, premises_shown=[site.name, "", "ZZ3456"]
    )
    query = with_parties(Accession.objects.filter(pk=record.pk))
    previously_read = query.get()
    update_site(
        actor=cs,
        site_id=site.pk,
        expected_revision=site.revision,
        is_active=False,
        location_identifier="ZZ9876",
        reason="Updated before retirement",
    )
    assert collection_premises(query.get()) == PrintedPremises(site.name, "", "ZZ9876", False)
    assert collection_premises(previously_read) == PrintedPremises(site.name, "", "ZZ3456", False)
