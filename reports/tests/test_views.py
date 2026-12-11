"""The pages of released reports: who may open each address, the release page's claim and its
refusals, the version page, the PDF download and its record, and the accession's panel."""

from urllib.parse import urlsplit

import pytest
from django.contrib.auth.models import AnonymousUser
from django.urls import reverse

from core.models import AccessRecord
from reports import services
from reports.forms import claim_text, parse_claim
from reports.models import ReportVersion
from reports.services import ReleaseClaim
from reports.tests.conftest import claim_now, finish, release
from results.tests.conftest import grant_review

STAFF = ("admin", "supervisor", "technologist", "pathologist", "billing", "client_services")
AUDIENCES = (*STAFF, "releaser", "no-role", "capability-no-role", "own-portal", "other-portal")
AUDIENCES += ("inactive", "anonymous")


@pytest.fixture(params=AUDIENCES)
def audience(request, make_user, clinic, other):
    name = request.param
    if name == "anonymous":
        return name, AnonymousUser()
    if name == "inactive":
        return name, grant_review(make_user("r-inactive", "pathologist", is_active=False))
    if name == "releaser":
        return name, grant_review(make_user("r-releaser", "supervisor"))
    if name == "capability-no-role":
        return name, grant_review(make_user("r-capability"))
    if name == "own-portal":
        return name, make_user("r-own-portal", client=clinic)
    if name == "other-portal":
        return name, make_user("r-other-portal", client=other)
    return name, make_user(f"r-{name}", *((name,) if name in STAFF else ()))


def refused(response, name):
    if name in ("inactive", "anonymous"):
        assert response.status_code == 302
        assert urlsplit(response["Location"]).path == reverse("account_login")
    else:
        assert response.status_code == 403
    assert b"%PDF" not in response.content
    assert b"End of report" not in response.content


def test_every_address_for_every_audience(client, accession, reviewed_order, releaser, audience):
    name, account = audience
    version = release(releaser, accession).version
    if account.is_authenticated:
        client.force_login(account)
    release_url = reverse("reports:release", kwargs={"pk": accession.pk})
    version_url = reverse("reports:version", kwargs={"pk": version.pk})
    pdf_url = reverse("reports:version-pdf", kwargs={"pk": version.pk})
    staff = name in (*STAFF, "releaser")
    for url in (version_url, pdf_url):
        response = client.get(url)
        if staff:
            assert response.status_code == 200, (name, url)
        else:
            refused(response, name)
    response = client.get(release_url)
    if name == "releaser":
        assert response.status_code == 200
    else:
        refused(response, name)
    response = client.post(release_url, {"shown": "anything"})
    if name != "releaser":
        refused(response, name)
    assert ReportVersion.objects.count() == 1
    assert AccessRecord.objects.filter(kind="file").count() == (1 if staff else 0)


def test_the_release_page_releases_what_it_showed(
    client, accession, reviewed_order, second, releaser
):
    client.force_login(releaser)
    url = reverse("reports:release", kwargs={"pk": accession.pk})
    page = client.get(url)
    assert page.status_code == 200
    assert b"Release preliminary report" in page.content
    assert f"{accession.number}-R1".encode() in page.content
    shown = page.context["form"]["shown"].value()
    assert parse_claim(shown, accession.pk) == claim_now(accession)
    response = client.post(url, {"shown": shown})
    version = ReportVersion.objects.get()
    assert response.status_code == 302
    assert response["Location"] == reverse("reports:version", kwargs={"pk": version.pk})
    page = client.get(response["Location"])
    assert b"is released as the preliminary report" in page.content
    assert b"Antibody titre" in page.content


def test_a_page_drawn_before_a_review_is_refused_and_drawn_again(
    client, accession, reviewed_order, second, releaser, tech
):
    client.force_login(releaser)
    url = reverse("reports:release", kwargs={"pk": accession.pk})
    shown = client.get(url).context["form"]["shown"].value()
    finish(second, tech, releaser)
    response = client.post(url, {"shown": shown})
    assert response.status_code == 200
    assert services.CHANGED in response.context["form"].non_field_errors()
    assert not ReportVersion.objects.exists()
    # Drawn again from a new reading: now final, with the claim of what it shows now.
    assert response.context["is_final"]
    again = response.context["form"]["shown"].value()
    assert parse_claim(again, accession.pk) == claim_now(accession)
    assert client.post(url, {"shown": again}).status_code == 302
    assert ReportVersion.objects.get().kind == "final"


def test_a_claim_not_drawn_for_this_accession_is_refused(
    client, accession, reviewed_order, releaser, receive, rex2
):
    client.force_login(releaser)
    url = reverse("reports:release", kwargs={"pk": accession.pk})
    claim = claim_now(accession)
    other = receive(animals=[rex2])
    for shown in ("", "forged", claim_text(other.pk, claim), claim_text(accession.pk, claim) + "x"):
        response = client.post(url, {"shown": shown})
        assert response.status_code == 200
        assert services.SHOWN_MISSING in response.context["form"].non_field_errors()
    assert not ReportVersion.objects.exists()
    assert parse_claim(claim_text(accession.pk, ReleaseClaim("a", 0)), accession.pk) == (
        ReleaseClaim("a", 0)
    )


def test_a_release_refused_now_says_why_and_offers_no_button(client, accession, order, releaser):
    client.force_login(releaser)
    page = client.get(reverse("reports:release", kwargs={"pk": accession.pk}))
    assert page.status_code == 200
    assert services.NOTHING_TO_REPORT.encode() in page.content.replace(b"&#x27;", b"'")
    assert b'name="shown"' not in page.content  # no release form is drawn


def test_an_unknown_accession_or_version_is_not_found(client, releaser):
    client.force_login(releaser)
    assert client.get(reverse("reports:release", kwargs={"pk": 999999})).status_code == 404
    assert client.get(reverse("reports:version", kwargs={"pk": 999999})).status_code == 404
    assert client.get(reverse("reports:version-pdf", kwargs={"pk": 999999})).status_code == 404
    assert not AccessRecord.objects.exists()


def test_the_download_is_the_released_bytes_and_is_recorded(
    client, accession, reviewed_order, releaser, tech
):
    version = ReportVersion.objects.get(pk=release(releaser, accession).version.pk)
    client.force_login(tech)
    response = client.get(reverse("reports:version-pdf", kwargs={"pk": version.pk}))
    assert response["Content-Type"] == "application/pdf"
    assert response["Content-Disposition"] == f'attachment; filename="{version.code}.pdf"'
    assert response.content == bytes(version.pdf)
    assert response["X-Content-Type-Options"] == "nosniff"  # served as every download
    record = AccessRecord.objects.get()
    assert (record.kind, record.capacity, record.account_id) == ("file", "laboratory", tech.pk)
    assert (record.object_type, record.object_id) == ("reports.reportversion", str(version.pk))
    assert client.head(reverse("reports:version-pdf", kwargs={"pk": version.pk})).status_code == 405
    assert AccessRecord.objects.count() == 1


def test_the_accession_page_lists_the_versions_current_first(
    client, accession, reviewed_order, second, releaser, tech
):
    first = release(releaser, accession).version
    finish(second, tech, releaser)
    final = release(releaser, accession).version
    client.force_login(tech)
    page = client.get(reverse("accessions:detail", kwargs={"pk": accession.pk}))
    assert [version.code for version in page.context["report_versions"]] == [
        final.code,
        first.code,
    ]
    assert page.context["report_release_url"] == ""
    content = page.content.decode()
    assert content.index(final.code) < content.index(first.code)
    assert f'PDF<span class="visually-hidden"> of {first.code}</span>' in content


def test_the_release_link_is_for_a_releaser_while_the_accession_takes_one(
    client, accession, reviewed_order, releaser, tech, specimen, titre
):
    url = reverse("accessions:detail", kwargs={"pk": accession.pk})
    release_url = reverse("reports:release", kwargs={"pk": accession.pk})
    client.force_login(tech)
    assert client.get(url).context["report_release_url"] == ""
    client.force_login(releaser)
    assert client.get(url).context["report_release_url"] == release_url
    release(releaser, accession)  # final: offered again only once a test added since is reviewed
    assert client.get(url).context["report_release_url"] == ""
    from accessions.tests.order_fixtures import place

    added = place(tech, specimen, titre)[0]
    assert client.get(url).context["report_release_url"] == ""  # pending: nothing to report yet
    finish(added, tech, releaser)
    assert client.get(url).context["report_release_url"] == release_url


def test_the_version_page_reads_a_fixed_number_of_queries(
    client, accession, reviewed_order, second, releaser, tech, django_assert_max_num_queries
):
    first = release(releaser, accession).version
    finish(second, tech, releaser)
    release(releaser, accession)
    client.force_login(tech)
    with django_assert_max_num_queries(40):
        response = client.get(reverse("reports:version", kwargs={"pk": first.pk}))
    assert response.status_code == 200
    assert b"This version is replaced by" in response.content
