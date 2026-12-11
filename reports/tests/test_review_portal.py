"""Independent review (review-portal, 2026-12-11) of Reports in the client portal and Client portal
home with work and reports: who sees which accession, version and file on every portal address,
nothing unreleased, the downloads, the two counts, the seed and the names a screen reader reads.
Synthetic data only. Each test states the rule it holds the application to."""

import datetime
import hashlib
import re
from urllib.parse import urlsplit

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from accessions.days import laboratory_date
from accessions.models import Accession
from accessions.services import cancel_accession
from accessions.tests.conftest import READERS
from accounts.models import User
from clients.models import Client, ClientSite, PortalAccess
from core.models import AccessRecord
from reports import portal
from reports.models import ReportVersion
from reports.portal import home_figures
from reports.tests.conftest import finish, release
from reports.tests.test_portal import SEEN_VALUE, portal_account, released

OWNER_PERSON = "Synthetic Owner Person"
HISTORY = "Synthetic history: coughing for two weeks."


def urls_of(accession, version):
    return (
        reverse("portal_reports:accession", kwargs={"pk": accession.pk}),
        reverse("portal_reports:pdf", kwargs={"pk": version.pk}),
    )


def listed(client, **params):
    response = client.get(reverse("portal_reports:accessions"), params)
    assert response.status_code == 200, params
    return response


def work_panel(page):
    """The portal home's work and reports panel (page help elsewhere on the page names both)."""
    panel = page[page.index('id="portal-work-heading"') :]
    return panel[: panel.index("</section>")]


def listed_pks(client, **params):
    return {row.pk for row in listed(client, **params).context["page_obj"].object_list}


EVERY_LIST_QUERY = (
    {},
    {"show": "new"},
    {"show": "laboratory"},
    {"show": "preliminary"},
    {"status": "received"},
    {"status": "in_progress"},
    {"status": "preliminary"},
    {"status": "final"},
    {"status": "cancelled"},
    {"sort": "number"},
    {"sort": "-number"},
    {"sort": "received"},
    {"sort": "-received"},
    {"sort": "reference"},
    {"sort": "-reference"},
    {"sort": "status"},
    {"sort": "-status"},
)


# --- 1. Whose accessions --------------------------------------------------------------------------


@pytest.fixture
def east(clinic):
    return ClientSite.objects.create(client=clinic, code="EAST", name="East clinic", kind="clinic")


@pytest.fixture
def owned(receive, add, tech, panel, value, releaser, rex, farm, site):
    """The clinic's accession of its own dog, the farm named as owner and as bill-to: released."""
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
        client_reference="CL-OWNED",
    )


def test_owner_and_bill_to_organizations_that_did_not_submit_see_nothing(
    client, make_user, farm, owned
):
    """Open decision 4 (default): the submitting organization only; an owner or bill-to
    organization's portal account sees the accession on no address, in no count."""
    accession, version = owned
    account = portal_account(make_user, "p-farm", farm, whole=True)
    client.force_login(account)
    for params in EVERY_LIST_QUERY + ({"q": accession.number}, {"q": "CL-OWNED"}):
        assert accession.pk not in listed_pks(client, **params), params
    for url in urls_of(accession, version):
        assert client.get(url).status_code == 404, url
    figures = home_figures(account)
    assert (figures.new, figures.at_laboratory, figures.preliminary) == (0, 0, 0)
    assert not AccessRecord.objects.exists()


def _volatile(name):
    return name.lower() in {"date", "expires", "x-request-id", "set-cookie"}


def _unmasked(content):
    """The page without its per-answer CSRF token (masked anew on every answer)."""
    return re.sub(rb"[A-Za-z0-9]{64}", b"TOKEN", content)


@pytest.mark.parametrize("kind", ["accession", "pdf"])
def test_another_organizations_record_answers_exactly_as_a_missing_one(
    client, make_user, other, owned, kind
):
    """docs/product.md Client portal rules: another organization's accession answers as not
    found: the same status, body and headers as an id that names nothing."""
    accession, version = owned
    account = portal_account(make_user, "p-other", other, whole=True)
    client.force_login(account)
    real = accession.pk if kind == "accession" else version.pk
    missing = 10**9
    name = "portal_reports:accession" if kind == "accession" else "portal_reports:pdf"
    seen = client.get(reverse(name, kwargs={"pk": real}))
    none = client.get(reverse(name, kwargs={"pk": missing}))
    assert seen.status_code == none.status_code == 404
    assert _unmasked(seen.content) == _unmasked(none.content)
    assert {k: v for k, v in seen.items() if not _volatile(k)} == {
        k: v for k, v in none.items() if not _volatile(k)
    }
    assert not AccessRecord.objects.exists()


@pytest.mark.parametrize("name", ["portal_reports:accession", "portal_reports:pdf"])
def test_an_id_beyond_the_column_is_not_found_not_a_server_error(client, make_user, clinic, name):
    """Rules from reviews 9: no malformed input is a 500 (ids by URL converters)."""
    account = portal_account(make_user, "p-big", clinic, whole=True)
    client.force_login(account)
    client.raise_request_exception = False
    response = client.get(reverse(name, kwargs={"pk": 10**30}))
    assert response.status_code == 404


def test_the_list_never_lists_another_sites_or_organizations_accessions_under_any_filter(
    client, make_user, clinic, other, site, east, owned
):
    """Every filter, sort and search of the list starts from the account's scope."""
    accession, _version = owned  # submitted from MAIN
    for account in (
        portal_account(make_user, "p-east", clinic, sites=[east]),
        portal_account(make_user, "p-other2", other, whole=True),
    ):
        client.force_login(account)
        for params in EVERY_LIST_QUERY + ({"q": accession.number}, {"q": "Rex"}):
            assert accession.pk not in listed_pks(client, **params), (account, params)


def _end_by_last_day(account, clinic):
    # A day back: the end is read by the database's clock at the start of the transaction, and
    # the test's transaction began before this line.
    PortalAccess.objects.filter(user=account).update(
        ends_at=timezone.now() - datetime.timedelta(days=1)
    )


def _remove_grant(account, clinic):
    PortalAccess.objects.filter(user=account).delete()


def _grant_nothing(account, clinic):
    access = PortalAccess.objects.get(user=account)
    access.whole_organization = False
    access.save()
    access.sites.clear()


def _move_account(account, clinic):
    User.objects.filter(pk=account.pk).update(
        client=Client.objects.create(name="Example Moved To", account_number="EXMOVED")
    )


def _only_site_deactivated(account, clinic):
    ClientSite.objects.filter(client=clinic, code="MAIN").update(is_active=False)


ENDINGS = {
    "last-day-passed": _end_by_last_day,
    "grant-removed": _remove_grant,
    "grant-reset-to-nothing": _grant_nothing,
    "moved-to-another-organization": _move_account,
}


@pytest.mark.parametrize("ending", list(ENDINGS))
def test_an_access_that_ends_shows_nothing_on_any_address(
    client, make_user, clinic, site, owned, ending
):
    """docs/product.md: after its last day an access grants nothing; current_access: none set,
    ended, moved or granting nothing all mean no access. Each address then shows nothing of the
    work, the counts give way to the sentence, and no download is recorded."""
    accession, version = owned
    account = portal_account(make_user, "p-ends", clinic, sites=[site])
    client.force_login(account)
    assert listed_pks(client) == {accession.pk}
    ENDINGS[ending](account, clinic)
    for params in EVERY_LIST_QUERY:
        assert not listed_pks(client, **params), params
    for url in urls_of(accession, version):
        assert client.get(url).status_code == 404, url
    home = client.get(reverse("portal:home"))
    if home.status_code == 200:
        panel = work_panel(home.content.decode())
        assert "The laboratory has not given this account access to any work" in panel
        assert "?show=" not in panel
    figures = home_figures(User.objects.get(pk=account.pk))
    assert (figures.new, figures.at_laboratory) == (0, 0)
    assert not AccessRecord.objects.exists()


def test_question_an_access_whose_only_site_was_deactivated(client, make_user, clinic, site, owned):
    """Records behaviour for a question: the list and the pages show nothing of the site's work,
    but the access is still "in force" (current_access counts inactive listed sites), so the home
    shows zero counts and the list an empty table instead of the no-access sentence."""
    accession, version = owned
    account = portal_account(make_user, "p-site-off", clinic, sites=[site])
    client.force_login(account)
    _only_site_deactivated(account, clinic)
    assert not listed_pks(client)
    for url in urls_of(accession, version):
        assert client.get(url).status_code == 404, url
    panel = work_panel(client.get(reverse("portal:home")).content.decode())
    assert "No new reports" in panel and "Nothing at the laboratory" in panel


def test_a_deactivated_account_reaches_no_portal_address(client, make_user, clinic, owned):
    accession, version = owned
    account = portal_account(make_user, "p-off", clinic, whole=True)
    client.force_login(account)
    User.objects.filter(pk=account.pk).update(is_active=False)
    for url in (
        reverse("portal_reports:accessions"),
        reverse("portal:home"),
        *urls_of(accession, version),
    ):
        response = client.get(url)
        assert response.status_code == 302, url
        assert urlsplit(response["Location"]).path == reverse("account_login")
    assert not AccessRecord.objects.exists()


def test_question_an_inactive_organizations_portal_account(client, make_user, clinic, owned):
    """The brief counts "the organization made inactive" as an access that has ended; no
    document says so (client-detail.json: an account's Active is kept apart from the
    organization's). Records what the application does: reported as a question, not a finding."""
    accession, version = owned
    account = portal_account(make_user, "p-inactive-org", clinic, whole=True)
    client.force_login(account)
    Client.objects.filter(pk=clinic.pk).update(is_active=False)
    assert accession.pk in listed_pks(client)  # still listed
    assert client.get(urls_of(accession, version)[1]).status_code == 200  # still served
    assert home_figures(account).access is True


@pytest.mark.parametrize("role", [*READERS, "superuser"])
def test_staff_of_every_role_are_refused_on_every_portal_address(client, make_user, owned, role):
    accession, version = owned
    if role == "superuser":
        account = make_user("staff-super", is_superuser=True, is_staff=True)
    else:
        account = make_user(f"staff-{role}", role)
    client.force_login(account)
    for url in (
        reverse("portal_reports:accessions"),
        reverse("portal:home"),
        *urls_of(accession, version),
    ):
        response = client.get(url)
        assert response.status_code == 403, (role, url)
        assert version.code.encode() not in response.content
    assert not AccessRecord.objects.exists()


def test_portal_accounts_are_refused_on_the_staff_report_addresses(
    client, make_user, clinic, owned
):
    accession, version = owned
    account = portal_account(make_user, "p-staffside", clinic, whole=True)
    client.force_login(account)
    for url in (
        reverse("reports:version", kwargs={"pk": version.pk}),
        reverse("reports:version-pdf", kwargs={"pk": version.pk}),
        reverse("reports:release", kwargs={"pk": accession.pk}),
        reverse("accessions:detail", kwargs={"pk": accession.pk}),
    ):
        response = client.get(url)
        assert response.status_code in (403, 404), url
        assert not response.content.startswith(b"%PDF"), url
    assert not AccessRecord.objects.exists()


def test_anonymous_is_sent_to_sign_in_on_every_portal_address(client, owned):
    accession, version = owned
    for url in (reverse("portal_reports:accessions"), *urls_of(accession, version)):
        response = client.get(url)
        assert response.status_code == 302 and "/pdf" not in response.get("Content-Type", "")
        assert urlsplit(response["Location"]).path == reverse("account_login")


# --- 2. Nothing unreleased; the list shows what the roadmap lists ---------------------------------


@pytest.fixture
def cases(
    receive,
    add,
    tech,
    panel,
    value,
    releaser,
    rex,
    rex2,
    cs,
    second,
    accession,
    reviewed_order,
    site,
):
    """An accession with each state: none (received, nothing released), preliminary (R1 with the
    titre pending), final (R1 final), cancelled before any version."""
    preliminary = release(releaser, accession).version  # the fixture's accession: titre pending
    final_accession, final_version = released(receive, add, tech, panel, value, releaser, rex2)
    nothing = receive(
        animals=[rex], owner_name=OWNER_PERSON, history=HISTORY, client_reference="CL-NONE"
    )
    cancelled = receive(animals=[rex2], client_reference="CL-CANCEL")
    cancel_accession(
        actor=cs,
        accession_id=cancelled.pk,
        expected_revision=cancelled.revision,
        reason="Sent to us by mistake.",
    )
    return {
        "preliminary": (accession, preliminary),
        "final": (final_accession, final_version),
        "nothing": (nothing, None),
        "cancelled": (Accession.objects.get(pk=cancelled.pk), None),
    }


def test_each_state_reads_as_the_roadmap_says_on_the_list_the_page_and_the_counts(
    client, make_user, clinic, cases
):
    account = portal_account(make_user, "p-states", clinic, whole=True)
    client.force_login(account)
    page = listed(client)
    rows = {row.pk: row for row in page.context["page_obj"].object_list}
    assert set(rows) == {accession.pk for accession, _ in cases.values()}
    content = page.content.decode()
    for key, (accession, version) in cases.items():
        row = content[content.index(f">{accession.number}</a>") :]
        row = row[: row.index("</tr>")]
        if version is None and key == "cancelled":
            # Ruled (V1): the cancelled accession's row says no report was released, as its
            # page does, and promises none.
            assert "No report released: cancelled" in row and "/pdf/" not in row, key
            assert "Not released yet" not in row, key
        elif version is None:
            assert "Not released yet" in row and "/pdf/" not in row, key
        else:
            assert reverse("portal_reports:pdf", kwargs={"pk": version.pk}) in row, key
        if key == "cancelled":
            assert "Cancelled" in row
        detail = client.get(reverse("portal_reports:accession", kwargs={"pk": accession.pk}))
        assert detail.status_code == 200
        assert [v.pk for v in detail.context["versions"]] == ([version.pk] if version else [])
        assert SEEN_VALUE.encode() not in detail.content
    assert set(listed_pks(client, show="laboratory")) == {
        cases["preliminary"][0].pk,
        cases["nothing"][0].pk,
    }
    assert set(listed_pks(client, show="preliminary")) == {cases["preliminary"][0].pk}
    assert set(listed_pks(client, show="new")) == {cases["preliminary"][0].pk, cases["final"][0].pk}
    figures = home_figures(account)
    assert (figures.new, figures.at_laboratory, figures.preliminary) == (2, 2, 1)
    assert figures.oldest == min(cases[key][0].received_at for key in ("preliminary", "nothing"))


def test_the_list_and_page_show_no_owner_name_history_or_result(client, make_user, clinic, cases):
    """Roadmap: each row shows number, client reference, animals, date received and status; no
    owner name (a person) or the submitter's history anywhere in the portal's report pages."""
    account = portal_account(make_user, "p-names", clinic, whole=True)
    client.force_login(account)
    nothing = cases["nothing"][0]
    for response in (
        listed(client),
        client.get(reverse("portal_reports:accession", kwargs={"pk": nothing.pk})),
        client.get(reverse("portal:home")),
    ):
        assert OWNER_PERSON.encode() not in response.content
        assert HISTORY.encode() not in response.content
        assert SEEN_VALUE.encode() not in response.content


def test_the_home_page_names_no_animal_owner_or_result(client, make_user, clinic, cases, rex):
    account = portal_account(make_user, "p-home-names", clinic, whole=True)
    client.force_login(account)
    page = client.get(reverse("portal:home")).content.decode()
    for named in (rex.name, "Scout", OWNER_PERSON, SEEN_VALUE, "1:64"):
        assert named not in page, named


def test_a_version_released_while_the_list_is_open_is_served_as_released(
    client, make_user, clinic, accession, reviewed_order, second, releaser, tech
):
    """Decided at the moment of the request: the link drawn for R1 still serves R1's own bytes
    after R2 is released, and the list drawn again links R2."""
    first = release(releaser, accession).version
    account = portal_account(make_user, "p-open", clinic, whole=True)
    client.force_login(account)
    link = reverse("portal_reports:pdf", kwargs={"pk": first.pk})
    assert link in listed(client).content.decode()
    finish(second, tech, releaser)
    latest = release(releaser, accession).version
    served = client.get(link)
    assert served.status_code == 200
    assert served.content == bytes(ReportVersion.objects.get(pk=first.pk).pdf)
    assert (
        reverse("portal_reports:pdf", kwargs={"pk": latest.pk}) in listed(client).content.decode()
    )


def test_an_access_narrowed_while_a_link_is_on_screen_is_decided_at_the_request(
    client, make_user, clinic, site, east, owned
):
    accession, version = owned
    account = portal_account(make_user, "p-narrowing", clinic, whole=True)
    client.force_login(account)
    link = reverse("portal_reports:pdf", kwargs={"pk": version.pk})
    assert link in listed(client).content.decode()
    access = PortalAccess.objects.get(user=account)
    access.whole_organization = False
    access.save()
    access.sites.set([east])
    assert client.get(link).status_code == 404
    assert not AccessRecord.objects.exists()


# --- 3. Downloads ---------------------------------------------------------------------------------


def test_the_file_served_is_the_stored_pdf_byte_for_byte_with_the_download_headers(
    client, make_user, clinic, owned
):
    accession, version = owned
    stored = ReportVersion.objects.get(pk=version.pk)
    account = portal_account(make_user, "p-bytes", clinic, whole=True)
    client.force_login(account)
    response = client.get(reverse("portal_reports:pdf", kwargs={"pk": version.pk}))
    assert response.status_code == 200
    assert response.content == bytes(stored.pdf)
    assert hashlib.sha256(response.content).hexdigest() == stored.pdf_sha256
    assert int(response["Content-Length"]) == stored.pdf_size == len(response.content)
    assert response["Content-Type"] == "application/pdf"
    disposition = response["Content-Disposition"]
    assert re.fullmatch(r'attachment; filename="[A-Z]{0,4}\d{2}-\d{6}-R\d+\.pdf"', disposition)
    assert response["X-Content-Type-Options"] == "nosniff"
    cache = {part.strip().split("=")[0] for part in response["Cache-Control"].split(",")}
    assert {"no-store", "private"} <= cache
    assert "sandbox" in response["Content-Security-Policy"]
    assert "ETag" not in response and "Last-Modified" not in response
    assert "Accept-Ranges" not in response or response["Accept-Ranges"] == "none"


@pytest.mark.parametrize("method", ["post", "put", "patch", "delete", "options", "head"])
def test_only_get_serves_the_file_and_nothing_else_is_recorded(
    client, make_user, clinic, owned, method
):
    accession, version = owned
    account = portal_account(make_user, "p-methods", clinic, whole=True)
    client.force_login(account)
    response = getattr(client, method)(reverse("portal_reports:pdf", kwargs={"pk": version.pk}))
    assert response.status_code == 405
    assert not response.content.startswith(b"%PDF")
    assert not AccessRecord.objects.exists()


@pytest.mark.parametrize(
    "headers",
    [
        {"HTTP_RANGE": "bytes=0-99"},
        {"HTTP_RANGE": "bytes=-50"},
        {"HTTP_IF_NONE_MATCH": "*"},
        {"HTTP_IF_MODIFIED_SINCE": "Fri, 01 Jan 2100 00:00:00 GMT"},
        {"HTTP_IF_RANGE": '"x"', "HTTP_RANGE": "bytes=0-10"},
    ],
)
def test_a_range_or_conditional_request_gets_this_versions_whole_file_or_nothing(
    client, make_user, clinic, accession, reviewed_order, second, releaser, tech, headers
):
    first = release(releaser, accession).version
    finish(second, tech, releaser)
    latest = release(releaser, accession).version
    account = portal_account(make_user, "p-range", clinic, whole=True)
    client.force_login(account)
    for version in (first, latest):
        response = client.get(reverse("portal_reports:pdf", kwargs={"pk": version.pk}), **headers)
        stored = bytes(ReportVersion.objects.get(pk=version.pk).pdf)
        assert response.status_code in (200, 304), headers
        if response.status_code == 200:
            assert response.content == stored
        else:
            assert response.content == b""


def test_each_serve_is_one_access_record_of_that_account(client, make_user, clinic, owned):
    accession, version = owned
    account = portal_account(make_user, "p-twice", clinic, whole=True)
    other_account = portal_account(make_user, "p-twice-2", clinic, whole=True)
    url = reverse("portal_reports:pdf", kwargs={"pk": version.pk})
    client.force_login(account)
    client.get(url)
    client.get(url)
    client.force_login(other_account)
    client.get(url)
    records = list(
        AccessRecord.objects.order_by("pk").values_list(
            "account_id", "kind", "object_type", "object_id", "capacity"
        )
    )
    assert records == [
        (account.pk, "file", "reports.reportversion", str(version.pk), "client"),
        (account.pk, "file", "reports.reportversion", str(version.pk), "client"),
        (other_account.pk, "file", "reports.reportversion", str(version.pk), "client"),
    ]


def test_an_access_record_holds_nothing_beyond_what_it_is_for(client, make_user, clinic, owned):
    """core.access: the account, capacity, kind, the record (label and id), the request id and
    the time; never a file name, code or content."""
    accession, version = owned
    account = portal_account(make_user, "p-record", clinic, whole=True)
    client.force_login(account)
    client.get(reverse("portal_reports:pdf", kwargs={"pk": version.pk}))
    record = AccessRecord.objects.values().get()
    for value in record.values():
        assert version.code not in str(value) and accession.number not in str(value)
        assert ".pdf" not in str(value)


# --- 4. The two counts ----------------------------------------------------------------------------


@pytest.fixture
def spread(receive, add, tech, panel, value, releaser, rex, rex2, site, east, cs):
    """Work of the clinic over its sites: MAIN released (new), EAST released, no site released,
    MAIN received only, EAST received only, MAIN cancelled."""
    return {
        "main-released": released(
            receive, add, tech, panel, value, releaser, rex, submitter_site=site
        )[0],
        "east-released": released(
            receive, add, tech, panel, value, releaser, rex2, submitter_site=east
        )[0],
        "none-released": released(receive, add, tech, panel, value, releaser, rex)[0],
        "main-received": receive(animals=[rex], submitter_site=site),
        "east-received": receive(animals=[rex2], submitter_site=east),
    }


def test_each_count_equals_its_list_for_several_accounts_at_once(
    client, make_user, clinic, other, site, east, spread
):
    accounts = {
        "whole": portal_account(make_user, "p-c-whole", clinic, whole=True),
        "main": portal_account(make_user, "p-c-main", clinic, sites=[site]),
        "east": portal_account(make_user, "p-c-east", clinic, sites=[east]),
        "both": portal_account(make_user, "p-c-both", clinic, sites=[site, east]),
        "other": portal_account(make_user, "p-c-other", other, whole=True),
    }
    # One account opens one of the reports: it stays new for every other account.
    main_version = ReportVersion.objects.get(accession=spread["main-released"])
    client.force_login(accounts["main"])
    client.get(reverse("portal_reports:pdf", kwargs={"pk": main_version.pk}))
    for name, account in accounts.items():
        client.force_login(account)
        figures = home_figures(account)
        assert figures.new == len(listed_pks(client, show="new")), name
        assert figures.at_laboratory == len(listed_pks(client, show="laboratory")), name
        assert figures.preliminary == len(listed_pks(client, show="preliminary")), name
        waiting = Accession.objects.filter(pk__in=listed_pks(client, show="laboratory"))
        assert figures.oldest == min((a.received_at for a in waiting), default=None), name
    expected_new = {"whole": 3, "main": 0, "east": 1, "both": 2, "other": 0}
    for name, count in expected_new.items():
        assert home_figures(accounts[name]).new == count, name


def test_a_newer_version_is_new_again_after_the_earlier_one_was_opened(
    client, make_user, clinic, accession, reviewed_order, second, releaser, tech
):
    first = release(releaser, accession).version
    account = portal_account(make_user, "p-again", clinic, whole=True)
    client.force_login(account)
    client.get(reverse("portal_reports:pdf", kwargs={"pk": first.pk}))
    assert home_figures(account).new == 0
    finish(second, tech, releaser)
    latest = release(releaser, accession).version
    assert home_figures(account).new == 1
    client.get(reverse("portal_reports:pdf", kwargs={"pk": latest.pk}))
    assert home_figures(account).new == 0


def test_question_a_replaced_version_never_opened_no_longer_keeps_the_accession_new(
    client, make_user, clinic, accession, reviewed_order, second, releaser, tech
):
    """Ruled (Q3): an accession is new while its current version, released in the last 30
    laboratory days, has not been downloaded by this account. R1 and R2 both released within 30
    days, the account opens the current R2 (the list's one-tap link): the accession is no longer
    new, though the replaced R1 was never opened."""
    release(releaser, accession)
    finish(second, tech, releaser)
    latest = release(releaser, accession).version
    account = portal_account(make_user, "p-replaced", clinic, whole=True)
    client.force_login(account)
    client.get(reverse("portal_reports:pdf", kwargs={"pk": latest.pk}))
    assert home_figures(account).new == 0  # Ruled (Q3)
    assert accession.pk not in listed_pks(client, show="new")  # Ruled (Q3): the one rule


def test_the_thirty_days_are_the_laboratorys_days_not_utc_days(
    client, make_user, clinic, accession, reviewed_order, releaser, settings, monkeypatch
):
    """Rules 13 and 15: the window's edge is the start of a laboratory day, in the laboratory's
    zone. A zone is chosen whose date at the release differs from the UTC date."""
    version = ReportVersion.objects.get(pk=release(releaser, accession).version.pk)
    released_at = version.released_at
    settings.TIME_ZONE = (
        "Pacific/Kiritimati" if released_at.astimezone(datetime.UTC).hour >= 10 else "Etc/GMT+12"
    )
    day = laboratory_date(released_at)
    assert day != released_at.astimezone(datetime.UTC).date()
    account = portal_account(make_user, "p-edge", clinic, whole=True)
    client.force_login(account)
    for today, expected in (
        (day + datetime.timedelta(days=29), 1),
        (day + datetime.timedelta(days=30), 0),
    ):
        assert home_figures(account, today).new == expected, (settings.TIME_ZONE, today)
        monkeypatch.setattr(portal, "laboratory_today", lambda today=today: today)
        assert len(listed_pks(client, show="new")) == expected, (settings.TIME_ZONE, today)


def _measure(account):
    with CaptureQueriesContext(connection) as queries:
        home_figures(account)
    sql = [q["sql"] for q in queries.captured_queries]
    return len(sql), sum(1 for s in sql if "COUNT(" in s)


def test_two_aggregate_queries_whatever_the_records_for_a_narrowed_account(
    make_user, clinic, site, receive, rex
):
    account = portal_account(make_user, "p-n-queries", clinic, sites=[site])
    few = _measure(account)
    for _ in range(4):
        receive(animals=[rex], submitter_site=site)
    assert _measure(account) == few
    assert few[1] == 2


def test_no_access_shows_neither_count_and_the_roadmaps_sentence(client, make_user, clinic, spread):
    account = portal_account(make_user, "p-c-none", clinic, grant=False)
    client.force_login(account)
    page = work_panel(client.get(reverse("portal:home")).content.decode())
    assert "The laboratory has not given this account access to any work" in page
    for absent in (
        "No new reports",
        "Nothing at the laboratory",
        "new report",
        "?show=new",
        "?show=laboratory",
    ):
        assert absent not in page, absent


# --- 5. Phone first: names a screen reader reads --------------------------------------------------


def accessible_names(html):
    """(links, regions): lists of (name, href or role) read from `html`."""
    links, regions = [], []
    ids = {}
    for match in re.finditer(r'<([a-z0-9]+)\b[^>]*\sid="([^"]+)"[^>]*>', html):
        tag, start = match.group(1), match.end()
        end = html.find(f"</{tag}>", start)
        inner = html[start:end] if end != -1 else ""
        ids[match.group(2)] = " ".join(re.sub(r"<[^>]+>", " ", inner).split())
    for match in re.finditer(r"<a\b([^>]*)>(.*?)</a>", html, re.S):
        attrs, inner = match.groups()
        label = re.search(r'aria-label="([^"]*)"', attrs)
        name = label.group(1) if label else " ".join(re.sub(r"<[^>]+>", " ", inner).split())
        href = re.search(r'href="([^"]*)"', attrs)
        links.append((name, href.group(1) if href else None))
    for match in re.finditer(r"<(section|nav|aside|main|form|table)\b([^>]*)>", html):
        tag, attrs = match.groups()
        label = re.search(r'aria-label="([^"]*)"', attrs)
        by = re.search(r'aria-labelledby="([^"]*)"', attrs)
        if label:
            regions.append((label.group(1), f"{tag}:{label.group(1)}"))
        elif by:
            # A table labelled by its own panel's heading is the platform's pattern (orders,
            # worklists, staff versions): one name source, counted once.
            regions.append((" ".join(ids.get(i, "?") for i in by.group(1).split()), by.group(1)))
    return links, regions


def _duplicates(pairs):
    seen = {}
    for name, where in pairs:
        seen.setdefault(name.casefold(), set()).add(where)
    return {name: where for name, where in seen.items() if len(where) > 1}


def test_each_link_and_region_of_the_portal_pages_has_its_own_name(
    client, make_user, clinic, accession, reviewed_order, second, releaser, tech, receive, rex2
):
    """Brief scope 5: each link and region has an accessible name nothing else on the page has
    (two links to the same address may share one)."""
    release(releaser, accession)
    finish(second, tech, releaser)
    release(releaser, accession)
    receive(animals=[rex2])
    receive(animals=[rex2])  # a second row without a report
    account = portal_account(make_user, "p-names-a11y", clinic, whole=True)
    client.force_login(account)
    problems = {}
    for url in (
        reverse("portal:home"),
        reverse("portal_reports:accessions"),
        reverse("portal_reports:accession", kwargs={"pk": accession.pk}),
    ):
        html = client.get(url).content.decode()
        links, regions = accessible_names(html)
        if dup := _duplicates(links):
            problems[(url, "links")] = dup
        if dup := _duplicates(regions):
            problems[(url, "regions")] = dup
        assert all(name for name, _ in links), (url, [link for link in links if not link[0]])
    assert not problems, problems


# --- 1 (continued). Ids of the other kind, and the work a refusal does ----------------------------


def test_every_id_in_every_address_serves_only_what_the_account_may_see(
    client, make_user, clinic, other, site, east, spread
):
    """Brief scope 1: identifiers of real records of the other kind (accession ids in the PDF
    address, version ids in the accession address, and everything around them) answer 200 only
    for the account's own scope, and 404 otherwise."""
    from django.db.models import Max

    top = max(
        Accession.objects.aggregate(top=Max("pk"))["top"],
        ReportVersion.objects.aggregate(top=Max("pk"))["top"],
    )
    for account in (
        portal_account(make_user, "p-sweep-main", clinic, sites=[site]),
        portal_account(make_user, "p-sweep-other", other, whole=True),
    ):
        client.force_login(account)
        own = set(portal.portal_accessions(account).values_list("pk", flat=True))
        own_versions = set(
            ReportVersion.objects.filter(accession__in=own).values_list("pk", flat=True)
        )
        for pk in range(1, top + 3):
            page = client.get(reverse("portal_reports:accession", kwargs={"pk": pk}))
            assert page.status_code == (200 if pk in own else 404), (account, "accession", pk)
            pdf = client.get(reverse("portal_reports:pdf", kwargs={"pk": pk}))
            assert pdf.status_code == (200 if pk in own_versions else 404), (account, "pdf", pk)
        recorded = set(
            AccessRecord.objects.filter(account_id=account.pk).values_list("object_id", flat=True)
        )
        assert recorded == {str(pk) for pk in own_versions}


@pytest.mark.parametrize("name", ["portal_reports:accession", "portal_reports:pdf"])
def test_a_refusal_does_the_same_work_as_a_missing_record(client, make_user, other, owned, name):
    """No timing of a different kind: the same queries for another organization's record as for
    an id that names nothing."""
    accession, version = owned
    account = portal_account(make_user, "p-timing", other, whole=True)
    client.force_login(account)
    real = accession.pk if name.endswith("accession") else version.pk
    client.get(reverse(name, kwargs={"pk": 10**9}))  # warm the session and caches alike

    def queries(pk):
        with CaptureQueriesContext(connection) as captured:
            assert client.get(reverse(name, kwargs={"pk": pk})).status_code == 404
        return [re.sub(r"\b\d+\b", "N", q["sql"]) for q in captured.captured_queries]

    assert queries(real) == queries(10**9)


def test_question_work_ordered_after_a_final_report_is_at_the_laboratory_again(
    client,
    make_user,
    clinic,
    accession,
    reviewed_order,
    releaser,
    tech,
    specimen,
    titre,
    make_test,
    clinpath,
    dog,
):
    """Ruled (Q4): "At the laboratory" follows the accession's status: neither Cancelled nor
    Final, the part with status Preliminary. After R1 final, two tests are ordered and one
    reviewed; R2 is preliminary (the other still pending), the accession reads Preliminary, and it
    is At the laboratory again, in the part with a preliminary report."""
    from accessions.tests.order_fixtures import place

    release(releaser, accession)  # R1 final
    first = place(tech, specimen, titre)[0]
    other_test = make_test("QA4", "Fourth test", clinpath, [dog], [specimen.specimen_type])
    place(tech, specimen, other_test)
    finish(first, tech, releaser)
    reopened = release(releaser, accession).version
    assert reopened.kind == "preliminary"
    account = portal_account(make_user, "p-after-final", clinic, whole=True)
    client.force_login(account)
    assert Accession.objects.get(pk=accession.pk).status == "preliminary"
    assert accession.pk in listed_pks(client, show="laboratory")  # Ruled (Q4)
    assert accession.pk in listed_pks(client, show="preliminary")  # Ruled (Q4)
    figures = home_figures(account)
    assert (figures.at_laboratory, figures.preliminary) == (1, 1)  # Ruled (Q4)
    panel = work_panel(client.get(reverse("portal:home")).content.decode())
    assert "1</strong> at the laboratory" in panel  # Ruled (Q4)


def test_question_a_cancelled_accessions_page_says_it_was_cancelled(
    client, make_user, clinic, cases
):
    """Ruled (Q5): the page of an accession cancelled before any version says it was cancelled,
    not that the laboratory releases the report once tests are reviewed."""
    account = portal_account(make_user, "p-cancel-words", clinic, whole=True)
    client.force_login(account)
    cancelled = cases["cancelled"][0]
    page = client.get(reverse("portal_reports:accession", kwargs={"pk": cancelled.pk}))
    assert b"The laboratory releases the report once tests are reviewed" not in page.content
    assert b"The laboratory cancelled this accession" in page.content  # Ruled (Q5)


def test_an_invalid_show_or_status_lists_nothing_and_is_no_error(client, make_user, clinic, cases):
    """Rules from reviews 9: the Show filter is a form choice; an invalid value shows no rows."""
    account = portal_account(make_user, "p-invalid", clinic, whole=True)
    client.force_login(account)
    for params in (
        {"show": "everything"},
        {"show": "new'"},
        {"status": "x"},
        {"sort": "pdf"},
        {"page": "abc"},
        {"page": "999"},
    ):
        response = listed(client, **params)
        if "show" in params or "status" in params:
            assert response.context["filter_form"].errors, params
            assert not response.context["page_obj"].object_list, params
