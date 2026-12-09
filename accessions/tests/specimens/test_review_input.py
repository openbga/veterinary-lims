"""Independent review (2026-12-08, specimens): malformed input on every form is a form error or a
404, never a server error (rule 9). Synthetic data only."""

import re

import pytest
from django.urls import reverse

from accessions.specimen_models import Specimen

HUGE = "9" * 25


def shown(client, url):
    page = client.get(url).content.decode()
    return re.search(r'name="shown" value="([^"]+)"', page).group(1)


@pytest.fixture
def specimen(add):
    return add()


@pytest.mark.django_db
def test_out_of_range_ids_and_malformed_values(client, sup, accession, specimen, leaked, serum):
    client.raise_request_exception = False
    client.force_login(sup)
    for name in (
        "accessions:specimen-detail",
        "accessions:specimen-decide",
        "accessions:specimen-correct",
        "accessions:rejection-reason-detail",
        "accessions:rejection-reason-edit",
        "accessions:specimen-add",
    ):
        url = reverse(name, args=[1]).replace("/1/", f"/{HUGE}/")
        assert client.get(url).status_code == 404, name
    add_url = reverse("accessions:specimen-add", args=[accession.pk])
    token = shown(client, add_url)
    base = {
        "subject": accession.subjects.get().pk,
        "specimen_type": serum.pk,
        "containers": "1",
        "collected_on": accession.collected_on.isoformat(),
        "coolant_state": "cold",
        "decision": "rejected",
        "rejection_reason": leaked.pk,
        "rejection_note": "n",
        "shown": token,
    }
    for field, value in (
        ("subject", HUGE),
        ("specimen_type", HUGE),
        ("rejection_reason", HUGE),
        ("containers", HUGE),
        ("collected_on", "99999-12-31"),
        ("container_problems", "\x00"),
        ("shown", "x" * 5000),
        ("subject", "1.5"),
    ):
        response = client.post(add_url, {**base, field: value})
        assert response.status_code == 200, (field, response.status_code)
    decide = reverse("accessions:specimen-decide", args=[specimen.pk])
    for revision in (HUGE, "-1", "x", ""):
        response = client.post(
            decide,
            {"decision": "accepted", "expected_revision": revision, "shown": shown(client, decide)},
        )
        assert response.status_code == 200, revision
    reasons = reverse("accessions:rejection-reason-list")
    for query in ("?active=maybe", "?sort=-nope", f"?page={HUGE}", "?q=%00"):
        assert client.get(reasons + query).status_code in (200, 404), query
    edit = reverse("accessions:rejection-reason-edit", args=[leaked.pk])
    response = client.post(
        edit, {"label": "x" * 500, "is_active": "on", "expected_revision": HUGE, "reason": "r"}
    )
    assert response.status_code == 200
    new = reverse("accessions:rejection-reason-create")
    for code in ("bad code", "ÄÖ", "", "X" * 200):
        assert client.post(new, {"label": "Fine wording", "code": code}).status_code == 200, code
    assert Specimen.objects.count() == 1
