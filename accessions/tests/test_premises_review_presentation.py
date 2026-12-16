"""Independent review of collection premises display, help, provenance and history."""

import re
from io import StringIO

import pytest
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.urls import reverse
from django.utils import timezone
from django.utils.html import escape

from accessions.models import Accession
from accessions.selectors import PrintedPremises, collection_premises, with_parties
from accessions.services import correct_accession
from clients.premises import clean_location_identifier, clean_premises_number, demonstration_number
from clients.services import create_site, update_site
from core.models import AuditEvent

from .test_views import drawn_value, receive_data, receive_url

PIN = demonstration_number("ZZ1268")
REVISED_PIN = demonstration_number("ZZ2648")
LID = "ZZ3421"
REVISED_LID = "ZZ782134"


@pytest.fixture
def staff(client, cs):
    client.force_login(cs)
    return client


@pytest.fixture
def north(cs, clinic):
    return new_premises(cs, clinic, "North gate", premises_number=PIN, location_identifier=LID)


@pytest.fixture
def accession(receive, rex, north):
    return receive(animals=[rex.pk], collection_premises=north.pk, premises_shown=shown(north))


@pytest.fixture
def seeded(db, monkeypatch):
    monkeypatch.setenv("DEMO_PASSWORD", "synthetic-test-password-only")
    monkeypatch.delenv("DEMO_ADMIN_PASSWORD", raising=False)
    call_command("seed_demo", verbosity=0, stdout=StringIO())


def new_premises(actor, organization, name, **values):
    return create_site(actor=actor, client_id=organization.pk, kind="premises", name=name, **values)


def shown(site):
    return [site.name, site.premises_number, site.location_identifier]


def edit_site(actor, site, reason, **changes):
    return update_site(
        actor=actor,
        site_id=site.pk,
        expected_revision=site.revision,
        reason=reason,
        **changes,
    )


def edit_accession(actor, record, site, reason):
    return correct_accession(
        actor=actor,
        accession_id=record.pk,
        expected_revision=record.revision,
        collection_premises=site.pk,
        premises_shown=shown(site),
        reason=reason,
    )


def page(client, route, *args):
    response = client.get(reverse(route, args=args))
    assert response.status_code == 200
    return response


def markup(response):
    return response.content.decode()


def details(response):
    return re.search(r"<dt>Collection premises</dt><dd>(.*?)</dd>", markup(response), re.S)[1]


def site_row(response, number):
    return next(
        row for row in re.findall(r"<tr>(.*?)</tr>", markup(response), re.S) if number in row
    )


def option(response, site):
    field = response.context["form"]["collection_premises"]
    return re.search(rf'<option value="{site.pk}"[^>]*>(.*?)</option>', str(field), re.S)[1]


def operator_help(response):
    return re.search(
        r"<template data-vr-documentation-source>(.*?)</template>", markup(response), re.S
    )[1]


@pytest.mark.parametrize(
    "role", ["admin", "supervisor", "client_services", "technologist", "pathologist", "billing"]
)
def test_review_staff_can_read_the_premises(client, make_user, clinic, accession, role):
    client.force_login(make_user(f"review-{role}", role))
    client_page = page(client, "clients:client-detail", clinic.pk)
    accession_page = page(client, "accessions:detail", accession.pk)
    assert f'PIN <span class="vr-id">{PIN}</span>' in markup(client_page)
    assert f'LID <span class="vr-id">{LID}</span>' in markup(client_page)
    assert PIN in details(accession_page) and LID in details(accession_page)


def test_review_premises_and_organization_names_are_escaped(staff, cs, clinic, farm, receive, rex):
    site_name = 'East <b data-review="name">& gate</b>'
    org_name = 'Farm <b data-review="org">& yard</b>'
    farm.name = org_name
    farm.save(update_fields=["name"])
    site = new_premises(cs, farm, site_name, premises_number=PIN, location_identifier=LID)
    record = receive(
        animals=[rex.pk], owner=farm.pk, collection_premises=site.pk, premises_shown=shown(site)
    )

    client_page = page(staff, "clients:client-detail", farm.pk)
    receipt = staff.get(receive_url(clinic, owner=farm.pk))
    correction = page(staff, "accessions:correct", record.pk)
    assert receipt.status_code == 200
    assert escape(site_name) in markup(client_page)
    assert escape(site_name) in details(page(staff, "accessions:detail", record.pk))
    for form in (receipt, correction):
        rendered = option(form, site)
        assert escape(site_name) in rendered and escape(org_name) in rendered
    for response in (client_page, receipt, correction):
        assert "<b data-review=" not in markup(response)


def test_review_readable_uniqueness_policy_matches_active_site_scope(
    staff, cs, clinic, farm, north
):
    same_place = new_premises(cs, farm, "Leased gate", premises_number=PIN, location_identifier=LID)
    assert shown(same_place)[1:] == shown(north)[1:]
    for field, number in (("premises_number", PIN), ("location_identifier", LID)):
        with pytest.raises(ValidationError) as refused:
            new_premises(cs, clinic, "Second gate", **{field: number.lower()})
        assert "Another active site of this organization" in refused.value.messages[0]
    inactive = edit_site(cs, north, "Closed the old site record", is_active=False)
    replacement = new_premises(
        cs, clinic, "Replacement gate", premises_number=PIN, location_identifier=LID
    )
    assert replacement.is_active
    with pytest.raises(ValidationError, match="Another active site of this organization"):
        edit_site(cs, inactive, "Tried reopening the old site record", is_active=True)
    help_html = operator_help(page(staff, "clients:site-edit", clinic.pk, north.pk))
    assert "an active site cannot repeat another active site" in help_html
    assert "Two organizations may record the same premises" in help_html
    assert "An inactive site" in help_html


def test_review_affected_help_drawers_describe_the_fields(staff, clinic, north, accession):
    receipt = staff.get(receive_url(clinic))
    assert receipt.status_code == 200
    pages = (
        (page(staff, "clients:client-detail", clinic.pk), "Premises numbers"),
        (
            page(staff, "clients:site-edit", clinic.pk, north.pk),
            "Premises identification number (PIN)",
        ),
        (page(staff, "accessions:detail", accession.pk), "Collection premises"),
        (receipt, "Collection premises"),
        (page(staff, "accessions:correct", accession.pk), "Collection premises"),
    )
    for response, label in pages:
        assert label in operator_help(response)


def test_review_current_form_help_says_released_reports_keep_the_premises(staff, clinic, accession):
    receipt = staff.get(receive_url(clinic))
    correction = page(staff, "accessions:correct", accession.pk)
    assert receipt.status_code == 200
    for response in (receipt, correction):
        field_help = response.context["form"]["collection_premises"].field.help_text
        assert escape(field_help) in markup(response)
        help_text = operator_help(response)
        assert "For a group, the report keeps the details recorded at receipt." in help_text
        # Official form fields: each released report keeps the premises as it read at release.
        assert "PIN and LID as they appeared at release" in help_text
        assert "The report prints" not in field_help, field_help


def test_review_demo_seed_numbers_are_valid_and_labelled_on_every_page(seeded, staff):
    for reference, code in (("AMB-2207", "NORTH"), ("SURV-26-031", "SOUTH")):
        record = Accession.objects.get(client_reference=reference)
        site = record.collection_premises
        assert site.client.account_number == "EXDAIRY" and site.code == code
        assert site.premises_number.startswith("ZZ") and site.premises_demo
        assert clean_premises_number(site.premises_number) == site.premises_number
        assert clean_location_identifier(site.location_identifier) == site.location_identifier
        assert collection_premises(record).demonstration
        client_page = page(staff, "clients:client-detail", site.client_id)
        assert "Demonstration values" in site_row(client_page, site.premises_number)
        assert "Demonstration values" in details(page(staff, "accessions:detail", record.pk))
        assert "invented for the demonstration" in markup(
            page(staff, "clients:site-edit", site.client_id, site.pk)
        )
        receipt = staff.get(receive_url(record.submitter, owner=record.owner_id))
        assert receipt.status_code == 200
        assert "(demonstration values)" in option(receipt, site)
        assert "(demonstration values)" in option(
            page(staff, "accessions:correct", record.pk), site
        )


@pytest.mark.parametrize(
    ("changed", "replacement", "retained"),
    [
        ("premises_number", REVISED_PIN, "location_identifier"),
        ("location_identifier", REVISED_LID, "premises_number"),
    ],
)
def test_review_a_retained_seed_number_is_still_labelled_after_partial_edit(
    seeded, staff, cs, changed, replacement, retained
):
    record = Accession.objects.get(client_reference="AMB-2207")
    site = record.collection_premises
    original_number = getattr(site, retained)
    assert original_number.startswith("ZZ") and site.premises_demo
    receive_page = receive_url(record.submitter, owner=record.owner_id)
    before_change = staff.get(receive_page)
    assert before_change.status_code == 200
    claim = drawn_value(before_change, "premises_claim")
    assert claim
    site = edit_site(cs, site, "Corrected one number only", **{changed: replacement})
    assert getattr(site, retained) == original_number

    client_page = page(staff, "clients:client-detail", site.client_id)
    client_row = site_row(client_page, original_number)
    record_fact = details(page(staff, "accessions:detail", record.pk))
    site_form = markup(page(staff, "clients:site-edit", site.client_id, site.pk)).split(
        "<template data-vr-documentation-source>"
    )[0]
    receipt = staff.get(receive_page)
    assert receipt.status_code == 200
    receipt_option = option(receipt, site)
    correction_option = option(page(staff, "accessions:correct", record.pk), site)
    fresh_record = Accession.objects.get(pk=record.pk)
    printed = collection_premises(fresh_record)
    assert getattr(printed, retained) == original_number
    received_at = timezone.now().replace(second=0, microsecond=0)
    refused = staff.post(
        receive_page,
        receive_data(
            cs,
            record.submitter,
            received_at,
            animals=[record.subjects.first().animal_id],
            collection_premises=site.pk,
            premises_claim=claim,
        ),
    )
    assert refused.status_code == 200
    [error] = refused.context["form"].errors["collection_premises"]
    assert "premises changed after the page was drawn" in error and original_number in error
    for rendered in (client_row, record_fact, site_form, receipt_option, correction_option):
        assert original_number in rendered
    unlabelled = [
        location
        for location, marked in (
            ("client site row", "Demonstration values" in client_row),
            ("accession fact", "Demonstration values" in record_fact),
            ("site edit form", "Demonstration values" in site_form),
            ("receipt option", "(demonstration values)" in receipt_option),
            ("correction option", "(demonstration values)" in correction_option),
            ("stale choice error", "(demonstration values)" in error),
            ("report selector", printed.demonstration),
        )
        if not marked
    ]
    assert not unlabelled, (
        f"Still-invented {retained} {original_number} was unlabelled in {unlabelled}"
    )


def test_review_live_selector_and_immutable_audit_snapshots(cs, clinic, north, accession):
    receipt = AuditEvent.objects.get(action="accession.received", object_id=str(accession.pk))
    assert receipt.actor_id == cs.pk and receipt.after["collection_premises"] == north.pk
    edit_site(
        cs,
        north,
        "Checked the site register",
        name="North loading gate",
        premises_number=REVISED_PIN,
        location_identifier=REVISED_LID,
    )
    fresh = with_parties(Accession.objects.filter(pk=accession.pk)).get()
    assert collection_premises(fresh) == PrintedPremises(
        "North loading gate", REVISED_PIN, REVISED_LID, False
    )
    assert fresh.revision == accession.revision

    event = AuditEvent.objects.get(action="site.updated", object_id=str(north.pk))
    assert event.actor_id == cs.pk and event.reason == "Checked the site register"
    assert event.before["name"] == "North gate" and event.after["name"] == "North loading gate"
    assert event.before["premises_number"] == PIN and event.after["premises_number"] == REVISED_PIN
    assert (
        event.before["location_identifier"] == LID
        and event.after["location_identifier"] == REVISED_LID
    )
    assert event.before["premises_demo"] is False and event.after["premises_demo"] is False

    south = new_premises(cs, clinic, "South gate")
    edit_accession(cs, accession, south, "Collection took place at south gate")
    correction = AuditEvent.objects.get(action="accession.corrected", object_id=str(accession.pk))
    assert (
        correction.actor_id == cs.pk and correction.reason == "Collection took place at south gate"
    )
    assert correction.before["collection_premises"] == north.pk
    assert correction.after["collection_premises"] == south.pk
    receipt.refresh_from_db()
    assert receipt.after["collection_premises"] == north.pk


def test_review_history_keeps_the_premises_names_seen_at_correction(
    staff, cs, clinic, north, accession
):
    south = new_premises(cs, clinic, "South gate")
    edit_accession(cs, accession, south, "Collection took place at south gate")
    before_rename = page(staff, "accessions:detail", accession.pk).context["history"][-1]["changes"]
    [(label, before, after)] = before_rename
    assert label == "Collection premises" and "North gate" in before and "South gate" in after
    edit_site(cs, north, "Renamed old site", name="North loading gate")
    edit_site(cs, south, "Renamed new site", name="South loading gate")
    after_rename = page(staff, "accessions:detail", accession.pk).context["history"][-1]["changes"]
    assert after_rename == before_rename


def test_review_history_distinguishes_same_named_sites_of_two_organizations(
    staff, cs, farm, north, receive, rex
):
    owner_site = new_premises(cs, farm, north.name)
    record = receive(
        animals=[rex.pk], owner=farm.pk, collection_premises=north.pk, premises_shown=shown(north)
    )
    edit_accession(cs, record, owner_site, "The owner operates the collection site")
    changes = page(staff, "accessions:detail", record.pk).context["history"][-1]["changes"]
    [(label, before, after)] = changes
    assert label == "Collection premises"
    assert before != after, f"Two different premises are both displayed as {before!r}"


def test_review_site_history_displays_the_previous_and_new_numbers(staff, cs, clinic, north):
    edit_site(
        cs,
        north,
        "Checked the site register",
        premises_number=REVISED_PIN,
        location_identifier=REVISED_LID,
    )
    response = page(staff, "clients:site-edit", clinic.pk, north.pk)
    history = markup(response).split('id="site-history-heading"', 1)[1].split("</section>", 1)[0]
    assert "Checked the site register" in history
    assert PIN in history and REVISED_PIN in history
    assert LID in history and REVISED_LID in history
