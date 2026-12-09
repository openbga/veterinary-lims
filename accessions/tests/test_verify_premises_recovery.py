"""Independent verification of the forms' behavior after a real session limit."""

import json
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from html import unescape
from urllib.parse import urlsplit

import pytest
from django.db import connections
from django.db.models.functions import Now
from django.urls import reverse

from accessions.services import ACCESSION_CHANGED, correct_accession
from accounts import kept
from accounts.models import AccountSession, KeptDraft
from clients.services import create_site, update_site
from clients.tests.test_premises import edit_data, edit_url
from core.models import AuditEvent

from .conftest import PASSWORD
from .test_premises import claim_of
from .test_views import correct_data, drawn_value

pytestmark = pytest.mark.django_db

TYPED = "Synthetic draft for the north gate"


def sign_in(client, user):
    response = client.post(reverse("account_login"), {"login": user.username, "password": PASSWORD})
    assert response.status_code == 302
    assert AccountSession.objects.filter(user=user, ended_at__isnull=True).exists()


def keep_after_expiry(client, user, url, input_values):
    """Keep only the controls the page tells the browser's keep script to collect."""
    sign_in(client, user)
    page = client.get(url)
    marker = re.search(r'<input[^>]+name="_vr_kept"[^>]*>', page.content.decode()).group()
    token = re.search(r'value="([^"]+)"', marker)[1]
    field_names = json.loads(unescape(re.search(r'data-vr-kept-fields="([^"]+)"', marker)[1]))
    values = {name: str(value) for name, value in input_values.items() if name in field_names}
    assert (
        AccountSession.objects.filter(user=user, ended_at__isnull=True).update(
            last_active_at=Now() - timedelta(hours=1)
        )
        == 1
    )
    signed_out = client.get(url)
    assert signed_out.status_code == 302
    assert urlsplit(signed_out.url).path == reverse("account_login")
    assert AccountSession.objects.filter(user=user).latest("pk").ended_at is not None
    response = client.post(
        reverse("account-session-keep"),
        {"forms": [{"token": token, "values": values}]},
        content_type="application/json",
    )
    assert response.json()["kept"] == 1
    return page, KeptDraft.objects.get(user=user)


@pytest.fixture
def premises(cs, clinic):
    return create_site(actor=cs, client_id=clinic.pk, kind="premises", name="Synthetic North Site")


@pytest.fixture
def record(receive, rex):
    return receive(animals=[rex.pk])


@pytest.mark.parametrize("field", ["owner", "bill_to", "received_by"])
def test_correction_recovers_a_still_offered_remote_choice(
    client, cs, make_user, farm, record, field
):
    clerk = make_user("other-receiver", "client_services")
    changed_value = clerk.pk if field == "received_by" else farm.pk
    url = reverse("accessions:correct", args=[record.pk])

    normal_draft = {"history": TYPED, "reason": "Synthetic correction", field: changed_value}
    keep_after_expiry(client, cs, url, normal_draft)

    sign_in(client, cs)
    recovered = client.get(url)
    assert TYPED in recovered.content.decode()
    assert drawn_value(recovered, "expected_revision") == str(record.revision)
    form = recovered.context["form"]
    assert form.fields[field].queryset.filter(pk=changed_value).exists()
    assert str(form[field].value()) == str(changed_value), f"The recovered form lost {field}."


def test_site_recovers_the_typed_telephone_number(client, cs, premises):
    url = edit_url(premises)
    phone = "202-555-0147"
    keep_after_expiry(client, cs, url, {"name": TYPED, "phone": phone})

    sign_in(client, cs)
    recovered = client.get(url)
    assert TYPED in recovered.content.decode()
    assert recovered.context["form"]["phone"].value() == phone


@pytest.mark.parametrize("surface", ["correct-details", "site-edit"])
def test_recovery_uses_original_revision_with_local_choices_and_text(
    client, cs, make_user, record, premises, surface
):
    clerk = make_user("later-clerk", "client_services")
    reason = "Synthetic reason entered before expiry"
    if surface == "correct-details":
        url = reverse("accessions:correct", args=[record.pk])
        values = {"history": TYPED, "priority": "stat", "reason": reason}
        _, draft = keep_after_expiry(client, cs, url, values)
        correct_accession(
            actor=clerk,
            accession_id=record.pk,
            expected_revision=record.revision,
            reason="Synthetic concurrent correction",
            client_reference="NEW-REF",
        )
        expected_revision = record.revision
    else:
        url = edit_url(premises)
        values = {"name": TYPED, "kind": "office", "is_active": "", "reason": reason}
        _, draft = keep_after_expiry(client, cs, url, values)
        update_site(
            actor=clerk,
            site_id=premises.pk,
            expected_revision=premises.revision,
            reason="Synthetic concurrent site edit",
            instructions="New instructions",
        )
        expected_revision = premises.revision

    assert draft.revision == expected_revision
    sign_in(client, cs)
    recovered = client.get(url)
    assert "This record changed after you typed it" in recovered.content.decode()
    assert (revision := drawn_value(recovered, "expected_revision")) == str(expected_revision)
    for field, value in values.items():
        assert recovered.context["form"][field].value() == (
            False if field == "is_active" else value
        )
    if surface == "correct-details":
        data = correct_data(record, expected_revision=revision, **values)
        action = "accession.corrected"
        error = ACCESSION_CHANGED
    else:
        data = edit_data(premises, expected_revision=revision, **values)
        action = "site.updated"
        error = "This site changed. Reload and review the current record."
    before = list(AuditEvent.objects.filter(action=action).values_list("pk", flat=True))
    refused = client.post(url, data)
    assert refused.status_code == 200 and TYPED in refused.content.decode()
    assert error in str(refused.context["form"].errors)
    assert list(AuditEvent.objects.filter(action=action).values_list("pk", flat=True)) == before


@pytest.mark.parametrize("surface", ["correct-details", "site-edit"])
def test_failed_render_does_not_consume_the_recoverable_copy(
    client, cs, record, premises, surface, monkeypatch
):
    url, field = (
        (reverse("accessions:correct", args=[record.pk]), "history")
        if surface == "correct-details"
        else (edit_url(premises), "name")
    )
    _, draft = keep_after_expiry(client, cs, url, {field: TYPED})
    sign_in(client, cs)
    original = kept.prepare

    def fail_after_taking(*args, **kwargs):
        result = original(*args, **kwargs)
        assert result["restored"]
        raise RuntimeError("Synthetic render failure after recovery")

    with monkeypatch.context() as patch:
        patch.setattr(kept, "prepare", fail_after_taking)
        with pytest.raises(RuntimeError, match="Synthetic render failure after recovery"):
            client.get(url)
    draft.refresh_from_db()
    assert draft.values[field] == TYPED
    assert draft.taken_at is None
    assert TYPED in client.get(url).content.decode()


def test_recovered_premises_choice_keeps_its_original_claim_or_asks_for_a_new_choice(
    client, cs, clinic, receive, rex, premises
):
    record = receive(
        animals=[rex.pk], collection_premises=premises.pk, premises_shown=[premises.name, "", ""]
    )
    alternate = create_site(
        actor=cs, client_id=clinic.pk, kind="premises", name="Synthetic Alternate Site"
    )
    url = reverse("accessions:correct", args=[record.pk])
    original, _ = keep_after_expiry(
        client, cs, url, {"history": TYPED, "collection_premises": alternate.pk}
    )
    sign_in(client, cs)

    recovered = client.get(url)
    assert TYPED in recovered.content.decode()
    options = re.search(
        r'<select[^>]*name="collection_premises"[^>]*>(.*?)</select>',
        recovered.content.decode(),
        re.S,
    )[1]
    rendered_selection = re.search(r'<option\b[^>]*\bvalue="([^"]*)"[^>]*\bselected\b', options)
    selected = rendered_selection[1] if rendered_selection else ""
    recovered_claim = claim_of(recovered)
    if selected == str(premises.pk):
        # The current fallback preserves the stored association on save while losing the
        # user's intended replacement. Rule 29 concerns the recovered choice, not clearing it.
        response = client.post(
            url,
            correct_data(
                record,
                history=TYPED,
                collection_premises=selected,
                premises_claim=recovered_claim,
            ),
        )
        assert response.status_code == 302
        record.refresh_from_db()
        assert (record.collection_premises_id, record.history) == (premises.pk, TYPED)
    explanation = recovered.context["form"]["collection_premises"].help_text
    assert (selected == str(alternate.pk) and recovered_claim == claim_of(original)) or (
        not selected and "choose it again" in explanation
    ), "The recovered form selected the stored site again and accepted it without reselection."

    # Ruled (V06): submitting the recovered placeholder keeps the record intact.
    if not selected:
        data = correct_data(
            record, history=TYPED, collection_premises="", premises_claim=recovered_claim
        )
        refused = client.post(url, data)
        assert (
            refused.status_code == 200 and "collection_premises" in refused.context["form"].errors
        )
        record.refresh_from_db()
        assert record.collection_premises_id == premises.pk and record.history != TYPED
        assert not AuditEvent.objects.filter(
            action="accession.corrected", object_id=str(record.pk)
        ).exists()
        data.update(collection_premises="none", premises_claim=claim_of(refused))
        assert client.post(url, data).status_code == 302
        record.refresh_from_db()
        assert (record.collection_premises_id, record.history) == (None, TYPED)


@pytest.mark.django_db(transaction=True)
def test_recovered_correction_draws_choices_and_claim_from_the_same_reading(
    client, cs, make_user, record, premises, monkeypatch
):
    url = reverse("accessions:correct", args=[record.pk])
    _, draft = keep_after_expiry(
        client, cs, url, {"history": TYPED, "collection_premises": premises.pk}
    )
    assert "collection_premises" not in draft.values
    sign_in(client, cs)
    clerk = make_user("keeper-in-other-transaction", "client_services")

    def rename():
        try:
            update_site(
                actor=clerk,
                site_id=premises.pk,
                expected_revision=premises.revision,
                reason="Synthetic premises rename during recovery render",
                name="Synthetic Renamed Site",
            )
        finally:
            connections.close_all()

    model = type(premises)
    original_label = model.premises_label.fget
    changed = False

    def read_then_rename(site):
        nonlocal changed
        label = original_label(site)
        if site.pk == premises.pk and not changed:
            changed = True
            with ThreadPoolExecutor(1) as worker:
                worker.submit(rename).result(timeout=20)
        return label

    monkeypatch.setattr(model, "premises_label", property(read_then_rename))
    recovered = client.get(url)
    assert changed
    html = recovered.content.decode()
    assert TYPED in html and premises.name in html and "Synthetic Renamed Site" not in html
    field = recovered.context["form"]["collection_premises"]
    assert not field.value() and "choose it again" in field.help_text
    refused = client.post(
        url,
        correct_data(
            record,
            history=TYPED,
            collection_premises=premises.pk,
            premises_claim=claim_of(recovered),
        ),
    )
    assert refused.status_code == 200
    assert TYPED in refused.content.decode()
    assert "This premises changed after the page was drawn" in refused.content.decode()
    record.refresh_from_db()
    assert record.collection_premises_id is None and record.revision == draft.revision
