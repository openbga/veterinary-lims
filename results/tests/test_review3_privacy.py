"""Third review (2026-12-10): nothing sensitive in what results writes beside its records.

Audit payloads name records, not a person's details or the values (rule 21; services docstring:
"Values are history, not audit payload"); the request log holds no values or names; page titles
of the results pages name no owner, client or contact."""

import json
import logging
import re

import pytest
from django.urls import reverse

from core.models import AuditEvent
from results.tests.test_views import post_data

pytestmark = pytest.mark.django_db

OWNER = "Synthetic Owner Personname"
NOTE = "Synthetic-result-marker-QX7"
GLU = "456.78"


@pytest.fixture
def detailed(receive, rex, vet, site, tech, panel, add):
    from accessions.tests.order_fixtures import place

    accession = receive(animals=[rex], owner_name=OWNER, veterinarian=vet.pk, site=site.pk)
    specimen = add(
        accession_id=accession.pk, subject=accession.subjects.get().pk, decision="accepted"
    )
    return place(tech, specimen, panel)[0]


def sensitive(clinic, vet):
    return [OWNER, clinic.name, vet.name, vet.email, "Rex", clinic.account_number]


def test_audit_log_and_titles_hold_no_names_or_values(
    client, caplog, tech, clinic, vet, value, detailed, clinpath
):
    order = detailed
    caplog.set_level(logging.INFO)
    before = set(AuditEvent.objects.values_list("pk", flat=True))  # Ruled (ids are UUIDs)
    client.force_login(tech)
    pages = [
        reverse("results:worklists"),
        reverse("results:worklist", args=[clinpath.pk]),
        reverse("results:order", args=[order.pk]),
        reverse("results:enter", args=[order.pk]),
        reverse("results:comment", args=[order.pk]),
    ]
    values = {"ALB": "4.0", "GLU": GLU, "RATIO": "1", "HW": value("NEG").pk, "NOTE": NOTE}
    assert client.post(pages[3], post_data(order, values)).status_code == 302
    comment = {"expected_revision": "0", "text": "Synthetic lipemic sample."}
    assert client.post(pages[4], comment).status_code == 302
    order.refresh_from_db()
    complete_url = reverse("results:complete", args=[order.pk])
    assert client.post(complete_url, {"expected_revision": order.revision}).status_code == 302
    changed = post_data(order, {**values, "GLU": "456.79"}, reason="Synthetic recheck.")
    assert client.post(pages[3], changed).status_code == 302
    pages.append(complete_url)

    titles = []
    for url in pages:
        html = client.get(url).content.decode()
        titles.append(re.search(r"<title>(.*?)</title>", html, re.S)[1])
    names = sensitive(clinic, vet)
    for title in titles:
        assert not [name for name in names if name in title], title

    events = AuditEvent.objects.exclude(pk__in=before)
    assert events.exists()
    for event in events:
        payload = json.dumps([event.before, event.after], default=str)
        found = [text for text in [*names, NOTE, GLU, "456.79"] if text in payload]
        assert not found, (event.action, found)

    log = "\n".join(record.getMessage() for record in caplog.records)
    assert "route=results/orders/<int:pk>/enter/" in log
    found = [text for text in [*names, NOTE, GLU, "456.79"] if text in log]
    assert not found, found
