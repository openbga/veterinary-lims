import pytest
from django.urls import reverse

pytestmark = pytest.mark.django_db


def test_pages_render(client, cs, sup, add, accession):
    specimen = add()
    client.force_login(cs)
    page = client.get(reverse("labels:accession", args=[accession.pk]))
    assert page.status_code == 200, page.content[:2000]
    assert specimen.code in page.content.decode()
    shown = page.context["form"]["shown"].value()
    printed = client.post(
        reverse("labels:accession", args=[accession.pk]),
        {"specimens": [specimen.pk], "copies": "2", "shown": shown},
    )
    assert printed["Content-Type"] == "application/pdf", printed.content[:3000]
    scan = client.get(reverse("labels:scan"))
    assert scan.status_code == 200
    assert "camera=(self)" in scan["Permissions-Policy"]
    found = client.get(reverse("labels:scan"), {"code": f"  {specimen.code}\n"})
    assert found.status_code == 302
    assert found["Location"] == reverse("accessions:specimen-detail", args=[specimen.pk])
    missing = client.get(reverse("labels:scan"), {"code": "https://example.invalid/"})
    assert "No specimen has this identifier" in missing.content.decode()
    detail = client.get(reverse("accessions:detail", args=[accession.pk]))
    assert "Print labels" in detail.content.decode()
    client.force_login(sup)
    size = client.get(reverse("labels:size"))
    assert size.status_code == 200
    saved = client.post(
        reverse("labels:size"),
        {"width_mm": "57", "height_mm": "32", "reason": "New stock", "expected_revision": "0"},
    )
    assert saved.status_code == 302, saved.content.decode()[:3000]
