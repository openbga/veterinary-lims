"""Reports in the client portal: who sees which accession, version and PDF on every portal address
(a portal account of the submitting organization with whole-organization access, one narrowed to
a site, one narrowed to another site, one whose access has ended, one with no access, one of
another organization, staff, anonymous); the list and the accession page; each PDF served is an
access record; nothing unreleased is shown."""

import datetime
from urllib.parse import urlsplit

import pytest
from django.contrib.auth.models import AnonymousUser
from django.urls import reverse
from django.utils import timezone

from accessions.models import Accession
from accessions.tests.order_fixtures import place
from clients.models import ClientSite, PortalAccess
from core.models import AccessRecord
from reports.models import ReportVersion
from reports.tests.conftest import FULL_PANEL, release
from results.tests.conftest import complete, enter, review

SEEN_VALUE = "31.5"  # the panel's ALB as entered: a result, never shown on a portal page


def released(receive, add, tech, panel, value, releaser, animal, **details):
    """An accession of the clinic received with `details`, its panel reviewed and R1 released."""
    accession = receive(animals=[animal], **details)
    specimen = add(
        accession_id=accession.pk, subject=accession.subjects.get().pk, decision="accepted"
    )
    order = place(tech, specimen, panel)[0]
    enter(tech, order, dict(FULL_PANEL, HW=value("NEG").pk))
    complete(tech, order)
    review(releaser, order)
    return accession, release(releaser, accession).version


@pytest.fixture
def east(clinic):
    return ClientSite.objects.create(client=clinic, code="EAST", name="East clinic", kind="clinic")


@pytest.fixture
def work(receive, add, tech, panel, value, releaser, rex, rex2, site):
    """Two released accessions of the clinic: one submitted from its MAIN site, one with no
    site."""
    at_site, at_site_version = released(
        receive, add, tech, panel, value, releaser, rex, submitter_site=site
    )
    no_site, no_site_version = released(receive, add, tech, panel, value, releaser, rex2)
    return {
        "at_site": (at_site, at_site_version),
        "no_site": (no_site, no_site_version),
    }


def portal_account(make_user, name, client, *, whole=False, sites=(), ended=False, grant=True):
    account = make_user(name, client=client)
    if grant:
        access = PortalAccess.objects.create(
            user=account,
            client=client,
            whole_organization=whole,
            ends_at=timezone.now() - datetime.timedelta(days=1) if ended else None,
        )
        access.sites.set(sites)
    return account


AUDIENCES = (
    "whole",
    "narrowed",
    "other-site",
    "ended",
    "no-access",
    "other-organization",
    "staff",
    "anonymous",
)
# What each audience sees: the accessions (by key in `work`) it may open.
SEES = {
    "whole": {"at_site", "no_site"},
    "narrowed": {"at_site"},
    "other-site": set(),
    "ended": set(),
    "no-access": set(),
    "other-organization": set(),
}


@pytest.fixture(params=AUDIENCES)
def audience(request, make_user, clinic, other, site, east):
    name = request.param
    if name == "anonymous":
        return name, AnonymousUser()
    if name == "staff":
        return name, make_user("portal-staff", "technologist")
    return name, {
        "whole": lambda: portal_account(make_user, "p-whole", clinic, whole=True),
        "narrowed": lambda: portal_account(make_user, "p-narrow", clinic, sites=[site]),
        "other-site": lambda: portal_account(make_user, "p-east", clinic, sites=[east]),
        "ended": lambda: portal_account(make_user, "p-ended", clinic, whole=True, ended=True),
        "no-access": lambda: portal_account(make_user, "p-none", clinic, grant=False),
        "other-organization": lambda: portal_account(make_user, "p-other", other, whole=True),
    }[name]()


def test_every_portal_address_for_every_audience(client, work, audience):
    name, account = audience
    if account.is_authenticated:
        client.force_login(account)
    list_url = reverse("portal_reports:accessions")
    response = client.get(list_url)
    if name == "anonymous":
        assert response.status_code == 302
        assert urlsplit(response["Location"]).path == reverse("account_login")
    elif name == "staff":
        assert response.status_code == 403
    else:
        assert response.status_code == 200
        listed = {row.pk for row in response.context["page_obj"].object_list}
        expected = {work[key][0].pk for key in SEES[name]}
        if name == "whole":  # every accession of the clinic, the fixtures' own one included
            submitter = work["no_site"][0].submitter_id
            expected = set(
                Accession.objects.filter(submitter_id=submitter).values_list("pk", flat=True)
            )
        assert listed == expected
        assert SEEN_VALUE.encode() not in response.content
    for key, (accession, version) in work.items():
        for url in (
            reverse("portal_reports:accession", kwargs={"pk": accession.pk}),
            reverse("portal_reports:pdf", kwargs={"pk": version.pk}),
        ):
            response = client.get(url)
            if name == "anonymous":
                assert response.status_code == 302, url
            elif name == "staff":
                assert response.status_code == 403, url
            elif key in SEES[name]:
                assert response.status_code == 200, (name, url)
                assert SEEN_VALUE.encode() not in response.content or url.endswith("/pdf/")
            else:
                assert response.status_code == 404, (name, url)
                assert version.code.encode() not in response.content
    seen = sum(1 for key in SEES.get(name, ())) if name in SEES else 0
    assert AccessRecord.objects.filter(kind="file").count() == seen


def test_the_list_marks_the_current_report_and_the_accession_page_marks_replaced_ones(
    client, make_user, clinic, accession, reviewed_order, second, releaser, tech
):
    from reports.tests.conftest import finish

    first = release(releaser, accession).version
    finish(second, tech, releaser)
    final = release(releaser, accession).version
    account = portal_account(make_user, "p-reader", clinic, whole=True)
    client.force_login(account)
    page = client.get(reverse("portal_reports:accessions"))
    row = page.context["page_obj"].object_list[0]
    assert (row.report_pk, row.report_code, row.report_kind) == (final.pk, final.code, "final")
    assert reverse("portal_reports:pdf", kwargs={"pk": final.pk}).encode() in page.content
    detail = client.get(reverse("portal_reports:accession", kwargs={"pk": accession.pk}))
    assert [v.code for v in detail.context["versions"]] == [final.code, first.code]
    assert detail.context["current"].pk == final.pk
    content = detail.content.decode()
    final_row = content[content.index(f'<th scope="row"><span class="vr-id">{final.code}<') :]
    first_row = content[content.index(f'<th scope="row"><span class="vr-id">{first.code}<') :]
    assert "Current" in final_row[: final_row.index("</tr>")]
    assert "Replaced" in first_row[: first_row.index("</tr>")]
    assert final.code in first_row[: first_row.index("</tr>")]  # replaced by the final one
    assert SEEN_VALUE not in content
    # Ruled (Q6): the versions table has a name of its own, apart from its panel's "Reports".
    assert '<table class="table vr-table" aria-label="Report versions">' in content
    assert content.count("Report versions") == 1


def test_an_accession_with_nothing_released_shows_no_report(
    client, make_user, clinic, accession, reviewed_order
):
    account = portal_account(make_user, "p-early", clinic, whole=True)
    client.force_login(account)
    page = client.get(reverse("portal_reports:accessions"))
    assert [row.pk for row in page.context["page_obj"].object_list] == [accession.pk]
    assert b"Not released yet" in page.content
    detail = client.get(reverse("portal_reports:accession", kwargs={"pk": accession.pk}))
    assert detail.context["versions"] == [] and b"No report released yet" in detail.content
    assert b"The laboratory cancelled" not in detail.content
    assert SEEN_VALUE.encode() not in detail.content


def test_each_pdf_served_is_an_access_record_and_nothing_else_is(
    client, make_user, clinic, accession, reviewed_order, releaser
):
    version = ReportVersion.objects.get(pk=release(releaser, accession).version.pk)
    account = portal_account(make_user, "p-download", clinic, whole=True)
    client.force_login(account)
    url = reverse("portal_reports:pdf", kwargs={"pk": version.pk})
    response = client.get(url)
    assert response.content == bytes(version.pdf)
    assert response["Content-Type"] == "application/pdf"
    assert response["Content-Disposition"] == f'attachment; filename="{version.code}.pdf"'
    assert response["X-Content-Type-Options"] == "nosniff"
    record = AccessRecord.objects.get()
    assert (record.account_id, record.kind, record.capacity) == (account.pk, "file", "client")
    assert (record.object_type, record.object_id) == ("reports.reportversion", str(version.pk))
    assert client.head(url).status_code == 405  # a HEAD sends no file and records none
    client.get(reverse("portal_reports:accessions"))
    client.get(reverse("portal_reports:accession", kwargs={"pk": accession.pk}))
    client.get(reverse("portal_reports:pdf", kwargs={"pk": 999999}))
    assert AccessRecord.objects.count() == 1


def test_the_list_filters_and_searches_within_what_the_account_may_see(
    client, make_user, clinic, work
):
    account = portal_account(make_user, "p-search", clinic, whole=True)
    client.force_login(account)
    url = reverse("portal_reports:accessions")
    at_site = work["at_site"][0]
    response = client.get(url, {"q": at_site.number})
    assert [row.pk for row in response.context["page_obj"].object_list] == [at_site.pk]
    response = client.get(url, {"status": "final"})
    assert {row.pk for row in response.context["page_obj"].object_list} == {
        accession.pk for accession, _version in work.values()
    }
    response = client.get(url, {"status": "nonsense"})
    assert response.status_code == 200
    assert response.context["filter_form"].errors
    assert not response.context["page_obj"].object_list


def test_the_list_reads_a_fixed_number_of_queries(
    client, make_user, clinic, work, django_assert_max_num_queries
):
    account = portal_account(make_user, "p-queries", clinic, whole=True)
    client.force_login(account)
    with django_assert_max_num_queries(30):
        response = client.get(reverse("portal_reports:accessions"))
    assert response.context["page_obj"].paginator.count == 3  # the fixtures' own one too


def test_an_account_with_no_access_reads_that_it_has_none(client, make_user, clinic, work):
    account = portal_account(make_user, "p-nothing", clinic, grant=False)
    client.force_login(account)
    response = client.get(reverse("portal_reports:accessions"))
    assert b"The laboratory has not given this account access to any work" in response.content
