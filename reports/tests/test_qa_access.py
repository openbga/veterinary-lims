"""Independent review (2026-12-11): who may do what on direct addresses, beyond the author's
audience sweep: the capability in every staff role releasing through the page, the Reports panel
and the Accessions list filter for every audience, and each staff download recorded once with who
and when.

Synthetic data only."""

from urllib.parse import urlsplit

import pytest
from django.contrib.auth.models import AnonymousUser
from django.urls import reverse
from django.utils import timezone

from core.models import AccessRecord
from reports.models import ReportVersion
from reports.tests.conftest import release
from results.tests.conftest import grant_review


def downloads():
    """Ruled (staff downloads): each staff download is a core.access File record of the version,
    as in the portal, not a row of the removed reports.Download table."""
    return AccessRecord.objects.filter(kind="file", object_type="reports.reportversion")


STAFF = ("admin", "supervisor", "technologist", "pathologist", "billing", "client_services")


@pytest.mark.parametrize("role", STAFF)
def test_the_capability_in_every_staff_role_releases_through_the_page(
    client, accession, reviewed_order, make_user, role
):
    holder = grant_review(make_user(f"qa-holder-{role}", role))
    client.force_login(holder)
    url = reverse("reports:release", kwargs={"pk": accession.pk})
    page = client.get(url)
    assert page.status_code == 200
    shown = page.context["form"]["shown"].value()
    response = client.post(url, {"shown": shown})
    assert response.status_code == 302, response.content[:500]
    version = ReportVersion.objects.get()
    assert version.released_by_id == holder.pk
    panel = client.get(reverse("accessions:detail", kwargs={"pk": accession.pk}))
    assert panel.status_code == 200
    assert [v.code for v in panel.context["report_versions"]] == [version.code]


@pytest.mark.parametrize("role", STAFF)
def test_the_same_role_without_the_capability_may_not_release_but_reads(
    client, accession, reviewed_order, releaser, make_user, role
):
    version = release(releaser, accession).version
    account = make_user(f"qa-plain-{role}", role)
    client.force_login(account)
    url = reverse("reports:release", kwargs={"pk": accession.pk})
    assert client.get(url).status_code == 403
    assert client.post(url, {"shown": "x"}).status_code == 403
    panel = client.get(reverse("accessions:detail", kwargs={"pk": accession.pk}))
    assert panel.status_code == 200
    assert panel.context["report_release_url"] == ""
    assert [v.code for v in panel.context["report_versions"]] == [version.code]
    listed = client.get(reverse("accessions:list") + "?report=unreleased")
    assert listed.status_code == 200
    assert ReportVersion.objects.count() == 1


@pytest.fixture(params=("no-role", "capability-no-role", "own-portal", "other-portal", "anonymous"))
def outsider(request, make_user, clinic, other):
    name = request.param
    if name == "anonymous":
        return name, AnonymousUser()
    if name == "capability-no-role":
        return name, grant_review(make_user("qa-capability"))
    if name == "own-portal":
        return name, grant_review(make_user("qa-own-portal", client=clinic))
    if name == "other-portal":
        return name, make_user("qa-other-portal", client=other)
    return name, make_user("qa-no-role")


def test_outsiders_get_nothing_of_reports_anywhere(
    client, accession, reviewed_order, releaser, outsider
):
    name, account = outsider
    version = release(releaser, accession).version
    if account.is_authenticated:
        client.force_login(account)
    for url in (
        reverse("accessions:detail", kwargs={"pk": accession.pk}),
        reverse("accessions:list") + "?report=unreleased",
        reverse("reports:release", kwargs={"pk": accession.pk}),
        reverse("reports:version", kwargs={"pk": version.pk}),
        reverse("reports:version-pdf", kwargs={"pk": version.pk}),
    ):
        response = client.get(url)
        if name == "anonymous":
            assert response.status_code == 302, url
            assert urlsplit(response["Location"]).path == reverse("account_login")
        else:
            assert response.status_code in (403, 404), (name, url, response.status_code)
        assert version.code.encode() not in response.content, (name, url)
        assert b"%PDF" not in response.content
    response = client.post(reverse("reports:release", kwargs={"pk": accession.pk}), {"shown": ""})
    assert response.status_code in (302, 403, 404)
    assert ReportVersion.objects.count() == 1
    assert not downloads().exists()  # Ruled (staff downloads)


def test_each_staff_download_is_recorded_once_with_who_and_when(
    client, accession, reviewed_order, releaser, tech, make_user
):
    version = release(releaser, accession).version
    billing = make_user("qa-billing", "billing")
    url = reverse("reports:version-pdf", kwargs={"pk": version.pk})
    for account, times in ((tech, 2), (billing, 1)):
        client.force_login(account)
        for _ in range(times):
            started = timezone.now()
            response = client.get(url)
            assert response.status_code == 200
            assert response.content == bytes(ReportVersion.objects.get(pk=version.pk).pdf)
            # Ruled (staff downloads): the access record, its time by the database's clock.
            latest = downloads().filter(account_id=account.pk).latest("occurred_at")
            assert started <= latest.occurred_at <= timezone.now()
    assert downloads().filter(account_id=tech.pk, object_id=str(version.pk)).count() == 2
    assert downloads().filter(account_id=billing.pk, object_id=str(version.pk)).count() == 1
    # Reading the version's page or the accession's panel is not a download.
    client.get(reverse("reports:version", kwargs={"pk": version.pk}))
    client.get(reverse("accessions:detail", kwargs={"pk": accession.pk}))
    assert downloads().count() == 3  # Ruled (staff downloads)


def test_the_list_filter_shows_only_accessions_with_a_reviewed_test_no_version_reports(
    client, accession, reviewed_order, second, releaser, tech
):
    from reports.tests.conftest import finish

    client.force_login(tech)
    url = reverse("accessions:list") + "?report=unreleased"
    assert accession.number in client.get(url).content.decode()
    release(releaser, accession)
    assert accession.number not in client.get(url).content.decode()
    finish(second, tech, releaser)
    assert accession.number in client.get(url).content.decode()


def test_out_of_range_and_malformed_inputs_are_never_a_server_error(
    client, accession, reviewed_order, releaser
):
    """Rule 9: an id beyond the database's integer range, or a filter value not offered."""
    client.force_login(releaser)
    client.raise_request_exception = False
    huge = 10**20
    for url in (
        reverse("reports:release", kwargs={"pk": huge}),
        reverse("reports:version", kwargs={"pk": huge}),
        reverse("reports:version-pdf", kwargs={"pk": huge}),
    ):
        assert client.get(url).status_code == 404, url
    response = client.post(reverse("reports:release", kwargs={"pk": huge}), {"shown": "x"})
    assert response.status_code in (200, 404)
    assert client.get(reverse("accessions:list") + "?report=nonsense").status_code == 200
    assert not downloads().exists()  # Ruled (staff downloads)


def test_a_head_request_is_not_recorded_as_a_download(client, accession, reviewed_order, releaser):
    """Each download is recorded once: a HEAD request sends no file, yet the view records a
    download for it (a link checker or download manager adds access records of downloads that
    never happened)."""
    version = release(releaser, accession).version
    client.force_login(releaser)
    client.head(reverse("reports:version-pdf", kwargs={"pk": version.pk}))
    assert not downloads().exists()  # Ruled (staff downloads)
