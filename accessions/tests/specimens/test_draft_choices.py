"""Recovery at the session keep address and the offer drawn after a validation error."""

import json
import re
from datetime import timedelta
from html import unescape

import pytest
from django.core import signing
from django.db import connection
from django.db.models.functions import Now
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from accessions.specimen_forms import SHOWN_SALT
from accounts.kept import FIELD
from accounts.models import AccountSession, KeptDraft
from catalog.services import update_specimen_type

from .test_verify_recovery import RecordForm, sign_in
from .test_verify_render_snapshots import input_value, option_label


@pytest.mark.django_db
@pytest.mark.parametrize("missing_claim", [False, True])
def test_keep_address_restores_only_choices_with_their_original_meaning(
    client, cs, sup, accession, serum, leaked, missing_claim
):
    url = reverse("accessions:specimen-add", args=[accession.pk])
    session = sign_in(client, cs)
    html = client.get(url).content.decode()
    controls = RecordForm(html).values
    names = json.loads(unescape(re.search(r'data-vr-kept-fields="([^"]+)"', html)[1]))
    assert "shown" in names
    controls.update(specimen_type=str(serum.pk), rejection_reason=str(leaked.pk), containers="8")
    values = {
        name: controls.get(name, [] if name == "container_problems" else "") for name in names
    }
    if missing_claim:
        values["shown"] = "unverified"
    AccountSession.objects.filter(pk=session.pk).update(last_active_at=Now() - timedelta(hours=2))
    client.get(reverse("account-session"))
    response = client.post(
        reverse("account-session-keep"),
        {"forms": [{"token": controls[FIELD], "values": values}]},
        content_type="application/json",
    )
    assert response.json() == {"kept": 1, "held": [True]}
    stored = KeptDraft.objects.get(session=session).values
    assert stored.get("shown") == (None if missing_claim else controls["shown"])
    update_specimen_type(
        actor=sup,
        specimen_type_id=serum.pk,
        expected_revision=1,
        reason="Clarify the type",
        name="Serum aliquot",
    )
    sign_in(client, cs)
    page = client.get(url).content.decode()
    recovered = RecordForm(page).values
    assert recovered["containers"] == "8"
    assert recovered["specimen_type"] == ""
    assert "The original wording could not be confirmed" in page
    assert recovered["rejection_reason"] == ("" if missing_claim else str(leaked.pk))
    assert recovered["collected_on"] == ("" if missing_claim else controls["collected_on"])


@pytest.mark.django_db
@pytest.mark.parametrize("page", ["add", "decide", "correct"])
def test_invalid_post_draws_each_vocabulary_once(client, cs, accession, add, serum, leaked, page):
    pk = accession.pk if page == "add" else add().pk
    url = reverse(f"accessions:specimen-{page}", args=[pk])
    client.force_login(cs)
    with CaptureQueriesContext(connection) as queries:
        result = client.post(url, {})
    assert result.status_code == 200 and result.context["form"].errors
    html = result.content.decode()
    claim = signing.loads(input_value(html, "shown"), salt=SHOWN_SALT)
    fields = [("rejection_reason", "r", leaked)]
    if page != "decide":
        fields.append(("specimen_type", "t", serum))
    for name, key, row in fields:
        assert claim[key][str(row.pk)] == option_label(html, name, row.pk)
        assert sum(f'FROM "{row._meta.db_table}"' in q["sql"] for q in queries) == 1
