"""Independent review (review-portal, 2026-12-11), for the head that serves staff PDFs as every
download (f0b8584 and later): a staff download is an access record of that staff account in the
laboratory capacity, served with the same headers as the portal's, and it never clears a portal
account's New reports. Run against 772e086; on 8f3d865 the staff view still writes a Download row.
Synthetic data."""

import pytest
from django.urls import reverse

from core.models import AccessRecord
from reports.models import ReportVersion
from reports.portal import home_figures
from reports.tests.conftest import release
from reports.tests.test_portal import portal_account

HEADERS = (
    "Content-Type",
    "Content-Disposition",
    "X-Content-Type-Options",
    "Content-Security-Policy",
    "Cache-Control",
    "Cross-Origin-Resource-Policy",
)


@pytest.fixture
def version(accession, reviewed_order, releaser):
    return ReportVersion.objects.get(pk=release(releaser, accession).version.pk)


def test_staff_and_portal_downloads_are_the_same_answer_and_each_its_own_record(
    client, make_user, clinic, version
):
    account = portal_account(make_user, "p-vs-staff", clinic, whole=True)
    staff = make_user("staff-reader", "technologist")
    client.force_login(staff)
    staff_answer = client.get(reverse("reports:version-pdf", kwargs={"pk": version.pk}))
    assert staff_answer.status_code == 200
    assert home_figures(account).new == 1  # a staff download clears no portal account's report
    client.force_login(account)
    portal_answer = client.get(reverse("portal_reports:pdf", kwargs={"pk": version.pk}))
    assert staff_answer.content == portal_answer.content == bytes(version.pdf)
    assert {h: staff_answer[h] for h in HEADERS} == {h: portal_answer[h] for h in HEADERS}
    records = list(
        AccessRecord.objects.order_by("pk").values_list(
            "account_id", "capacity", "kind", "object_type", "object_id"
        )
    )
    assert records == [
        (staff.pk, "laboratory", "file", "reports.reportversion", str(version.pk)),
        (account.pk, "client", "file", "reports.reportversion", str(version.pk)),
    ]
    assert home_figures(account).new == 0


def test_a_portal_account_on_the_staff_pdf_is_refused_and_records_nothing(
    client, make_user, clinic, version
):
    account = portal_account(make_user, "p-staff-pdf", clinic, whole=True)
    client.force_login(account)
    response = client.get(reverse("reports:version-pdf", kwargs={"pk": version.pk}))
    assert response.status_code == 403
    assert not response.content.startswith(b"%PDF")
    assert client.head(reverse("reports:version-pdf", kwargs={"pk": version.pk})).status_code == 405
    assert not AccessRecord.objects.exists()


@pytest.mark.parametrize(
    "role", ["admin", "supervisor", "client_services", "technologist", "pathologist", "billing"]
)
def test_every_staff_role_downloads_with_one_record_and_a_head_or_refusal_records_none(
    client, make_user, version, role
):
    """f0b8584: GET only; a HEAD (405), a missing version (404) and anonymous (sign-in) record
    nothing; each served GET is one File record of that account in the laboratory capacity."""
    url = reverse("reports:version-pdf", kwargs={"pk": version.pk})
    assert client.get(url).status_code == 302  # anonymous: to sign in, no record
    staff = make_user(f"staff-{role}", role)
    client.force_login(staff)
    assert client.head(url).status_code == 405
    for method in ("post", "put", "delete", "options"):
        assert getattr(client, method)(url).status_code == 405, method
    assert client.get(reverse("reports:version-pdf", kwargs={"pk": 10**9})).status_code == 404
    assert not AccessRecord.objects.exists()
    response = client.get(url)
    assert response.status_code == 200 and response.content == bytes(version.pdf)
    assert int(response["Content-Length"]) == version.pdf_size
    assert list(
        AccessRecord.objects.values_list(
            "account_id", "capacity", "kind", "object_type", "object_id"
        )
    ) == [(staff.pk, "laboratory", "file", "reports.reportversion", str(version.pk))]


def test_nothing_refers_to_the_download_table():
    """f0b8584: reports.Download is gone with its table, and no model, route or service names it."""
    from django.apps import apps
    from django.db import connection

    from reports import models, services

    assert not hasattr(models, "Download") and not hasattr(services, "record_download")
    assert "download" not in {
        m._meta.model_name for m in apps.get_app_config("reports").get_models()
    }
    with connection.cursor() as cursor:
        cursor.execute("SELECT to_regclass('reports_download')")
        assert cursor.fetchone()[0] is None
