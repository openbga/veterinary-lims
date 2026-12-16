import csv
import io
import json
from urllib.parse import urlsplit

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from accessions.tests.order_fixtures import cancel
from clients.models import ClientSite
from core.models import AccessRecord, Lab
from reports.portal import home_figures
from reports.tests.conftest import finish, release
from reports.tests.test_portal import portal_account, released
from reports.tests.test_views import STAFF

FORMATS = {
    "json": (".json", "application/json"),
    "csv": ("-results.csv", "text/csv; charset=utf-8"),
}


def route(scope, file_format, pk):
    prefix = "reports:version-" if scope == "staff" else "portal_reports:"
    return reverse(f"{prefix}{file_format}", kwargs={"pk": pk})


def csv_rows(data):
    return list(csv.DictReader(io.StringIO(data.decode("utf-8-sig"), newline="")))


def downloads():
    return list(
        AccessRecord.objects.order_by("pk").values_list(
            "account_id", "capacity", "kind", "object_type", "object_id"
        )
    )


def record_for(account, capacity, version):
    return account.pk, capacity, "file", "reports.reportversion", str(version.pk)


@pytest.fixture
def owned(receive, add, tech, panel, value, releaser, rex, farm, site):
    return released(
        receive,
        add,
        tech,
        panel,
        value,
        releaser,
        rex,
        submitter_site=site,
        owner=farm,
        bill_to=farm,
    )


@pytest.mark.parametrize("format_name", FORMATS)
@pytest.mark.parametrize("role", STAFF)
def test_every_staff_role_gets_an_attachment_and_one_access_record(
    client,
    make_user,
    accession,
    reviewed_order,
    releaser,
    format_name,
    role,
):
    version = release(releaser, accession).version
    account = make_user("export-reader", role)
    url = route("staff", format_name, version.pk)
    anonymous = client.get(url)
    assert anonymous.status_code == 302
    assert urlsplit(anonymous["Location"]).path == reverse("account_login")

    client.force_login(account)
    for method in ("head", "post", "put", "delete", "options"):
        refusal = getattr(client, method)(url)
        assert refusal.status_code == 405
        assert refusal["Allow"] == "GET"
    assert client.get(route("staff", format_name, 10**30)).status_code == 404
    assert downloads() == []

    response = client.get(url)
    suffix, media_type = FORMATS[format_name]
    assert response.status_code == 200
    assert response["Content-Type"] == media_type
    assert response["Content-Disposition"] == f'attachment; filename="{version.code}{suffix}"'
    assert response["X-Content-Type-Options"] == "nosniff"
    assert response["Cross-Origin-Resource-Policy"] == "same-origin"
    assert response["Content-Security-Policy"] == "default-src 'none'; sandbox"
    assert response["Cache-Control"] == "private, no-store, max-age=0, no-cache, must-revalidate"
    assert int(response["Content-Length"]) == len(response.content)
    assert downloads() == [record_for(account, "laboratory", version)]


@pytest.mark.parametrize("format_name", FORMATS)
def test_portal_scope_matches_pdf_and_refusals_have_no_record(
    client,
    make_user,
    clinic,
    other,
    farm,
    site,
    tech,
    owned,
    format_name,
):
    _, version = owned
    wrong_site = ClientSite.objects.create(
        client=clinic, code="EAST", name="East clinic", kind="clinic"
    )
    url = route("portal", format_name, version.pk)
    assert client.get(url).status_code == 302
    client.force_login(tech)
    assert client.get(url).status_code == 403
    assert client.get(route("staff", format_name, version.pk)).status_code == 200

    no_role = make_user("export-no-role")
    client.force_login(no_role)
    assert client.get(route("staff", format_name, version.pk)).status_code == 403
    assert client.get(url).status_code == 403

    denied = (
        portal_account(make_user, "export-another-site", clinic, sites=[wrong_site]),
        portal_account(make_user, "export-expired", clinic, whole=True, ended=True),
        portal_account(make_user, "export-no-access", clinic, grant=False),
        portal_account(make_user, "export-no-scope", clinic),
        portal_account(make_user, "export-another-organization", other, whole=True),
        portal_account(make_user, "export-owner-and-bill-to", farm, whole=True),
    )
    for account in denied:
        client.force_login(account)
        assert client.get(url).status_code == 404, account.username
        assert client.get(route("staff", format_name, version.pk)).status_code == 403
    assert downloads() == [record_for(tech, "laboratory", version)]

    whole = portal_account(make_user, "export-whole", clinic, whole=True)
    narrowed = portal_account(make_user, "export-site", clinic, sites=[site])
    for account in (whole, narrowed):
        client.force_login(account)
        assert client.head(url).status_code == 405
        assert client.post(url).status_code == 405
        assert client.get(route("portal", format_name, 10**30)).status_code == 404
        assert client.get(url).status_code == 200
    assert downloads() == [
        record_for(tech, "laboratory", version),
        record_for(whole, "client", version),
        record_for(narrowed, "client", version),
    ]
    ClientSite.objects.filter(pk=site.pk).update(is_active=False)
    assert client.get(url).status_code == 404  # signed in with site access only
    assert len(downloads()) == 3


def test_old_bytes_and_pending_status_stay_frozen_after_later_work(
    client,
    make_user,
    clinic,
    tech,
    accession,
    reviewed_order,
    second,
    releaser,
    settings,
):
    r1 = release(releaser, accession).version
    client.force_login(tech)
    original = {fmt: client.get(route("staff", fmt, r1.pk)).content for fmt in FORMATS}
    old_data = json.loads(original["json"])
    old_tests = old_data["specimens"][0]["tests"]
    assert old_tests[1]["state"] == "pending" and "lines" not in old_tests[1]
    old_rows = csv_rows(original["csv"])
    assert old_rows[1]["result"] == "5.20"
    [animal] = old_data["animals"]
    assert (animal["place"], animal["number"], animal["name"]) == (1, "AN-000901", "Rex")
    for row in old_rows:
        assert row["specimen"] == old_data["specimens"][0]["code"]
        assert (row["animal_place"], row["animal_number"], row["animal_name"], row["species"]) == (
            "1",
            "AN-000901",
            "Rex",
            "Dog",
        )

    finish(second, tech, releaser, {"RESULT": '1:128,"recheck"\nConfirmed'})
    new_lab = "Renamed Synthetic Veterinary Laboratory"
    Lab.objects.filter(pk=1).update(name=new_lab)
    r2 = release(releaser, accession).version
    settings.TIME_ZONE = "Asia/Tokyo"

    portal = portal_account(make_user, "export-replaced", clinic, whole=True)
    for account, scope in ((tech, "staff"), (portal, "portal")):
        client.force_login(account)
        assert {fmt: client.get(route(scope, fmt, r1.pk)).content for fmt in FORMATS} == original
        current = client.get(route(scope, "json", r2.pk)).json()
        assert current["laboratory"]["name"] == new_lab
        assert current["report"]["replaces"] == [{"code": r1.code, "kind": "preliminary"}]
        assert current["report"]["code"] == r2.code
        latest = csv_rows(client.get(route(scope, "csv", r2.pk)).content)
        assert latest[-1]["result"] == '1:128,"recheck"\nConfirmed'


@pytest.mark.parametrize("format_name", FORMATS)
def test_downloading_clears_new_reports_for_only_that_account_and_current_version(
    client,
    make_user,
    clinic,
    tech,
    accession,
    reviewed_order,
    second,
    releaser,
    format_name,
):
    first = release(releaser, accession).version
    finish(second, tech, releaser)
    current = release(releaser, accession).version
    account = portal_account(make_user, "export-new-reader", clinic, whole=True)
    other = portal_account(make_user, "export-new-other", clinic, whole=True)
    client.force_login(tech)
    assert client.get(route("staff", format_name, current.pk)).status_code == 200
    assert home_figures(account).new == home_figures(other).new == 1
    client.force_login(account)
    assert client.get(route("portal", format_name, first.pk)).status_code == 200
    assert home_figures(account).new == 1
    assert client.get(route("portal", format_name, current.pk)).status_code == 200
    assert home_figures(account).new == 0
    assert home_figures(other).new == 1
    reports = reverse("portal_reports:accessions")
    assert not client.get(reports, {"show": "new"}).context["page_obj"].object_list
    assert downloads() == [
        record_for(tech, "laboratory", current),
        record_for(account, "client", first),
        record_for(account, "client", current),
    ]


def test_cancelled_order_is_only_named_and_csv_is_header_only(
    client,
    tech,
    cs,
    accession,
    order,
    releaser,
):
    cancel(cs, order)
    version = release(releaser, accession).version
    client.force_login(tech)
    report = client.get(route("staff", "json", version.pk)).json()
    [test] = report["specimens"][0]["tests"]
    assert test["state"] == "cancelled"
    assert set(test) == {"code", "name", "state", "panel"}
    response = client.get(route("staff", "csv", version.pk))
    assert response.status_code == 200
    [header] = list(csv.reader(io.StringIO(response.content.decode("utf-8-sig"), newline="")))
    assert header[:4] == ["report_number", "version", "kind", "released_at"]
    assert header[5:10] == ["animal_place", "animal_number", "animal_name", "species", "specimen"]
    assert "result" in header and "note" in header


@pytest.mark.parametrize("format_name", FORMATS)
def test_each_download_reads_only_the_frozen_columns_of_one_version(
    client,
    tech,
    make_user,
    clinic,
    owned,
    format_name,
):
    _, version = owned
    portal = portal_account(make_user, "export-projection", clinic, whole=True)
    for account, scope in ((tech, "staff"), (portal, "portal")):
        client.force_login(account)
        with CaptureQueriesContext(connection) as seen:
            response = client.get(route(scope, format_name, version.pk))
        assert response.status_code == 200
        [query] = [entry["sql"] for entry in seen if 'FROM "reports_reportversion"' in entry["sql"]]
        projection = query.split(' FROM "reports_reportversion"')[0]
        assert '"reports_reportversion"."content"' in projection
        assert '"reports_reportversion"."release"' in projection
        assert projection.count('"reports_reportversion".') == 2
        assert not any(
            table in entry["sql"]
            for entry in seen
            for table in ('"accessions_orderedtest"', '"results_result"', '"catalog_test"')
        )


@pytest.mark.parametrize("first_download", FORMATS)
def test_amended_downloads_show_only_printed_corrections_and_keep_every_earlier_copy(
    client, make_user, clinic, site, owned, tech, sup, releaser, first_download
):
    from reports.tests.test_amendments import REASON, amend, line
    from results.tests.conftest import complete, enter, review

    accession, original = owned
    order = accession.orders.get()
    account = portal_account(make_user, "amended-data", clinic, sites=[site])
    other = portal_account(make_user, "unopened-data", clinic, whole=True)
    sup.first_name, sup.last_name = "Private", "Opener"
    sup.save(update_fields=["first_name", "last_name"])

    def files(scope, version):
        return {fmt: client.get(route(scope, fmt, version.pk)).content for fmt in FORMATS}

    client.force_login(account)
    frozen = files("portal", original)
    assert json.loads(frozen["json"])["schema"] == "vl.report-data/1"
    assert home_figures(account).new == 0
    amend(sup, accession, line(order), details={"client_reference": "New reference"})
    enter(tech, order, {"ALB": "32.0"}, reason="Private entry correction")
    complete(tech, order)
    review(releaser, order)
    assert files("portal", original) == frozen
    assert home_figures(account).new == 0
    revised = release(releaser, accession).version
    assert home_figures(account).new == home_figures(other).new == 1
    assert files("portal", original) == frozen
    assert home_figures(account).new == 1
    url = route("portal", first_download, revised.pk)
    recorded = downloads()
    assert client.head(url).status_code == 405 and downloads() == recorded
    assert client.get(url).status_code == 200
    assert downloads() == [*recorded, record_for(account, "client", revised)]
    assert home_figures(account).new == 0 and home_figures(other).new == 1
    current = files("portal", revised)
    data = json.loads(current["json"])
    assert data["schema"] == "vl.report-data/2"
    assert data["report"]["amendment"] == {
        "base": original.code,
        "reason": REASON,
        "changes": [
            "Accession — Client's reference",
            f"{order.specimen.display_code} — BIOPANEL / ALB",
        ],
    }
    assert data["report"]["replaces"] == [{"code": original.code, "kind": "final"}]
    assert data["accession"]["client_reference"] == "New reference"
    assert data["specimens"][0]["tests"][0]["lines"][0]["value"] == "32.0"
    rows = csv_rows(current["csv"])
    assert rows[0]["result"] == "32.0" and csv_rows(frozen["csv"])[0]["result"] == "31.5"
    assert {row["report_number"] for row in rows} == {revised.code}
    assert list(rows[0]) == list(csv_rows(frozen["csv"])[0])
    for attachment in current.values():
        assert b"Private Opener" not in attachment and b"Private entry correction" not in attachment

    amend(sup, accession, details={"client_reference": "Next reference"})
    latest = release(releaser, accession).version
    assert home_figures(account).new == 1
    for reader, scope in ((tech, "staff"), (account, "portal")):
        client.force_login(reader)
        assert files(scope, original) == frozen
        assert files(scope, revised) == current
        assert home_figures(account).new == 1
        new = client.get(route(scope, "json", latest.pk)).json()
        assert new["report"]["amendment"]["base"] == revised.code
        assert new["report"]["amendment"]["changes"] == ["Accession — Client's reference"]

    ClientSite.objects.filter(pk=site.pk).update(is_active=False)
    recorded = downloads()
    for version in (original, revised, latest):
        for fmt in FORMATS:
            assert client.get(route("portal", fmt, version.pk)).status_code == 404
    assert downloads() == recorded


def test_an_ordinary_final_release_after_a_preliminary_correction_keeps_the_original_schema(
    client, accession, reviewed_order, second, tech, sup, releaser
):
    from reports.tests.test_amendments import amend

    original = release(releaser, accession).version
    amend(sup, accession, details={"client_reference": "Updated reference"})
    revised = release(releaser, accession).version
    finish(second, tech, releaser)
    final = release(releaser, accession).version
    client.force_login(tech)
    first, amendment, last = [
        client.get(route("staff", "json", version.pk)).json()
        for version in (original, revised, final)
    ]
    assert first["schema"] == last["schema"] == "vl.report-data/1"
    assert amendment["schema"] == "vl.report-data/2"
    assert amendment["report"]["kind"] == "preliminary"
    assert "amendment" not in last["report"] and last["report"]["kind"] == "final"
    assert [row["code"] for row in last["report"]["replaces"]] == [original.code, revised.code]
