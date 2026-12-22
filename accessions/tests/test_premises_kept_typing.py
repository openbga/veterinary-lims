"""Rule 29 on the forms this item changed: typing given back after a session limit is saved against
the record as it stood when it was typed (accounts.kept, `kept_revision`), and the collection
premises, whose claim of what the page showed is not kept with the copy, comes back unchosen.

Each test ends the session for real (its row moved past the inactivity limit, then a request),
sends what was typed to the keep address as the page's script does, lets another person save the
record, signs in again, opens the form (given back) and posts it as drawn."""

import json
import re
from datetime import timedelta

import pytest
from django.contrib.postgres.functions import TransactionNow
from django.urls import reverse

from accessions.services import ACCESSION_CHANGED, correct_accession
from accounts import kept
from accounts.models import AccountSession, KeptDraft
from clients.models import ClientSite
from clients.services import create_site, update_site

from .test_premises import claim_of
from .test_views import correct_data, drawn_value

INACTIVITY = timedelta(minutes=30)
TYPED = "Typed before the session limit: collected at the north gate."
SITE_CHANGED = "This site changed. Reload and review the current record."


def kept_token(response):
    found = re.search(rf'name="{kept.FIELD}" value="([^"]+)"', response.content.decode())
    assert found, "the form keeps no typing"
    return found.group(1)


def end_session_and_keep(client, user, token, values):
    """The session passes its inactivity limit; the page sends what was typed to the keep
    address, as static/js/session.js does once it learns that."""
    open_rows = AccountSession.objects.filter(user=user, ended_at__isnull=True)
    # The session check reads the transaction's clock, which in a test is when the test began,
    # so the last activity is set from that clock, not from this statement's.
    expired = TransactionNow() - INACTIVITY - timedelta(seconds=1)
    assert open_rows.update(last_active_at=expired) == 1
    assert client.get(reverse("dashboard")).status_code == 302  # the limit ends it: to sign in
    assert AccountSession.objects.filter(user=user).latest("pk").ended_at is not None
    answer = client.post(
        reverse("account-session-keep"),
        json.dumps({"forms": [{"token": token, "values": values}]}),
        content_type="application/json",
    )
    assert answer.json()["kept"] == 1
    assert KeptDraft.objects.filter(user=user).count() == 1


@pytest.fixture
def premises(cs, clinic):
    return create_site(actor=cs, client_id=clinic.pk, kind="premises", name="Synthetic north gate")


@pytest.fixture
def other_premises(cs, clinic):
    return create_site(actor=cs, client_id=clinic.pk, kind="premises", name="Synthetic south gate")


def test_a_correction_given_back_after_another_save_is_refused_with_the_typing_kept(
    client, cs, make_user, receive, rex, premises, other_premises
):
    record = receive(
        animals=[rex.pk], collection_premises=premises.pk, premises_shown=[premises.name, "", ""]
    )
    url = reverse("accessions:correct", args=[record.pk])
    client.force_login(cs)
    page = client.get(url)
    assert drawn_value(page, "expected_revision") == str(record.revision)
    end_session_and_keep(
        client,
        cs,
        kept_token(page),
        {"history": TYPED, "reason": "Typed reason", "collection_premises": str(other_premises.pk)},
    )
    # The premises is never kept: its claim cannot travel with the copy.
    assert "collection_premises" not in KeptDraft.objects.get().values

    keeper = make_user("second-receiver", "client_services")
    correct_accession(
        actor=keeper,
        accession_id=record.pk,
        expected_revision=record.revision,
        client_reference="REF-SYNTH-2",
        reason="Another person's correction",
    )

    client.force_login(cs)
    given_back = client.get(url)
    content = given_back.content.decode()
    assert TYPED in content and "This record changed after you typed it" in content
    form = given_back.context["form"]
    # Ruled (V06): the stored site also needs an explicit choice on a recovered form.
    assert not form["collection_premises"].value()
    assert "choose it again" in form["collection_premises"].help_text
    drawn = drawn_value(given_back, "expected_revision")
    assert drawn == str(record.revision)  # the revision the typing was against, not the current

    refused = client.post(
        url,
        correct_data(
            record,
            expected_revision=drawn,
            history=TYPED,
            reason="Typed reason",
            collection_premises=premises.pk,
            premises_claim=claim_of(given_back),
        ),
    )
    assert refused.status_code == 200
    assert ACCESSION_CHANGED in refused.context["form"].non_field_errors()
    assert TYPED in refused.content.decode()
    record.refresh_from_db()
    assert (record.revision, record.client_reference, record.history) == (2, "REF-SYNTH-2", "")


def test_a_site_form_given_back_after_another_save_is_refused_with_the_typing_kept(
    client, cs, make_user, clinic, premises
):
    url = reverse("clients:site-edit", args=[clinic.pk, premises.pk])
    client.force_login(cs)
    page = client.get(url)
    end_session_and_keep(
        client,
        cs,
        kept_token(page),
        {"name": "Synthetic typed gate", "location_identifier": "ZZ4321", "reason": "Typed"},
    )

    keeper = make_user("second-keeper", "client_services")
    update_site(
        actor=keeper,
        site_id=premises.pk,
        expected_revision=premises.revision,
        phone="555-0100",
        reason="Another person's change",
    )

    client.force_login(cs)
    given_back = client.get(url)
    content = given_back.content.decode()
    assert "Synthetic typed gate" in content and "ZZ4321" in content
    assert "This record changed after you typed it" in content
    drawn = drawn_value(given_back, "expected_revision")
    assert drawn == str(premises.revision)

    refused = client.post(
        url,
        {
            "name": "Synthetic typed gate",
            "code": "",
            "kind": "premises",
            "premises_number": "",
            "location_identifier": "ZZ4321",
            "is_active": "on",
            "phone": "555-0100",
            "expected_revision": drawn,
            "reason": "Typed",
        },
    )
    assert refused.status_code == 200
    assert SITE_CHANGED in str(refused.context["form"].errors)
    assert "Synthetic typed gate" in refused.content.decode()
    site = ClientSite.objects.get(pk=premises.pk)
    assert (site.name, site.location_identifier, site.revision) == ("Synthetic north gate", "", 2)
