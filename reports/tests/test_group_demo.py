"""The actual synthetic group example is visible on staff pages and in its permitted portal."""

import json

import pytest
from django.urls import reverse

from accessions.models import Accession
from accessions.order_models import OrderedTest
from accounts.models import User
from reports.group_seed import REFERENCE
from reports.models import ReportVersion
from reports.tests.test_seed import run_seed


@pytest.fixture(autouse=True)
def laboratory():
    """The seed creates its own profile."""
    return None


@pytest.mark.django_db(transaction=True, reset_sequences=True)
def test_seeded_group_report_and_accession(client, monkeypatch):
    assert "Left out" not in run_seed(monkeypatch)
    case = Accession.objects.get(client_reference=REFERENCE)
    subject = case.subjects.get()
    version = ReportVersion.objects.get(accession=case)
    order = OrderedTest.objects.get(accession=case)
    assert order.specimen.subject == subject
    assert case.submitter_site_id == subject.group.premises_id == case.collection_premises_id
    assert (case.status, version.kind, version.number) == ("final", "final", 1)
    assert case.submitter_site.code == "NORTH"
    (group,) = json.loads(version.content)["groups"]
    assert (group["name"], group["total"], group["affected"], group["dead"]) == (
        "Willow herd",
        "48",
        "3",
        "0",
    )
    client.force_login(User.objects.get(username="demo_client_services"))
    for route, pk in (
        ("animal:group-detail", subject.group_id),
        ("accessions:detail", case.pk),
        ("reports:version", version.pk),
        ("accessions:order-detail", order.pk),
        ("accessions:specimen-detail", order.specimen_id),
        ("results:order", order.pk),
        ("labels:accession", case.pk),
    ):
        url = reverse(route, args=[pk])
        page = client.get(url)
        assert page.status_code == 200 and subject.name in page.content.decode()
    client.force_login(User.objects.get(username="demo_client_farm"))
    response = client.get(reverse("portal_reports:accession", args=[case.pk]))
    assert response.status_code == 200 and subject.number in response.content.decode()
    assert client.get(reverse("portal_reports:pdf", args=[version.pk])).content == bytes(
        version.pdf
    )
