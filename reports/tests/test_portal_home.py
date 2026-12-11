"""The client portal home with work and reports: New reports and At the laboratory, each count
equal to the Reports list it opens, from two aggregate queries over the accessions the account may
see; their wording at zero and without access; nothing named on the home page; and both
demonstration portal accounts showing both counts."""

import datetime

from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from accessions.days import laboratory_today
from reports.portal import home_figures
from reports.tests.conftest import finish, release
from reports.tests.test_portal import portal_account


def listed(client, show):
    response = client.get(reverse("portal_reports:accessions"), {"show": show})
    assert response.status_code == 200
    return response.context["page_obj"].paginator.count


def test_each_count_equals_the_list_it_opens(
    client, make_user, clinic, accession, reviewed_order, second, releaser, tech, receive, rex2
):
    receive(animals=[rex2])  # received, nothing released: at the laboratory
    release(releaser, accession)  # R1 preliminary: new, and at the laboratory with it
    account = portal_account(make_user, "p-home", clinic, whole=True)
    client.force_login(account)
    figures = home_figures(account)
    assert (figures.access, figures.new, figures.at_laboratory, figures.preliminary) == (
        True,
        1,
        2,
        1,
    )
    assert figures.new == listed(client, "new")
    assert figures.at_laboratory == listed(client, "laboratory")
    assert figures.preliminary == listed(client, "preliminary")
    finish(second, tech, releaser)
    release(releaser, accession)  # R2 final: no longer at the laboratory
    figures = home_figures(account)
    assert (figures.new, figures.at_laboratory, figures.preliminary) == (1, 1, 0)
    assert figures.at_laboratory == listed(client, "laboratory")


def test_a_report_opened_is_no_longer_new_and_the_window_is_thirty_laboratory_days(
    client, make_user, clinic, accession, reviewed_order, releaser
):
    version = release(releaser, accession).version
    account = portal_account(make_user, "p-window", clinic, whole=True)
    today = laboratory_today()
    assert home_figures(account, today + datetime.timedelta(days=29)).new == 1
    assert home_figures(account, today + datetime.timedelta(days=30)).new == 0
    client.force_login(account)
    client.get(reverse("portal_reports:pdf", kwargs={"pk": version.pk}))
    assert home_figures(account).new == 0
    assert listed(client, "new") == 0
    other = portal_account(make_user, "p-window-2", clinic, whole=True)
    assert home_figures(other).new == 1  # opened by another account: new for this one


def test_the_counts_come_from_two_aggregate_queries_whatever_the_records(
    make_user, clinic, accession, reviewed_order, releaser, receive, rex2
):
    account = portal_account(make_user, "p-queries", clinic, whole=True)

    def measured():
        with CaptureQueriesContext(connection) as queries:
            home_figures(account)
        aggregates = [q["sql"] for q in queries.captured_queries if "COUNT(" in q["sql"]]
        return len(queries.captured_queries), len(aggregates)

    few = measured()
    release(releaser, accession)
    for _ in range(3):
        receive(animals=[rex2])
    assert measured() == few
    assert few[1] == 2


def test_the_home_page_shows_both_counts_and_names_nothing(
    client, make_user, clinic, accession, reviewed_order, second, releaser, rex
):
    release(releaser, accession)  # R1 preliminary: the titre is pending
    account = portal_account(make_user, "p-page", clinic, whole=True)
    client.force_login(account)
    page = client.get(reverse("portal:home"))
    content = page.content.decode()
    work = content[content.index('id="portal-work-heading"') :]
    work = work[: work.index("</section>")]
    assert "1</strong> new report" in work
    assert "1</strong> at the laboratory" in work
    assert "1</strong> of them with a preliminary report" in work
    assert "?show=new" in work and "?show=laboratory" in work
    for named in (rex.name, "31.5", "Synthetic Owner"):
        assert named not in work


def test_zero_and_no_access_read_as_the_roadmap_says(client, make_user, clinic, other):
    with_access = portal_account(make_user, "p-zero", other, whole=True)
    client.force_login(with_access)
    page = client.get(reverse("portal:home")).content.decode()
    assert "No new reports" in page and "Nothing at the laboratory" in page
    without = portal_account(make_user, "p-without", clinic, grant=False)
    client.force_login(without)
    page = client.get(reverse("portal:home")).content.decode()
    work = page[page.index('id="portal-work-heading"') :]
    work = work[: work.index("</section>")]
    assert "The laboratory has not given this account access to any work" in work
    assert "No new reports" not in work and "new report" not in work
    assert home_figures(without).access is False


def test_a_narrowed_account_counts_only_its_sites(
    client, make_user, clinic, site, receive, rex, rex2, add, tech, panel, value, releaser
):
    from reports.tests.test_portal import released

    released(receive, add, tech, panel, value, releaser, rex, submitter_site=site)
    released(receive, add, tech, panel, value, releaser, rex2)  # no site: whole organization only
    narrowed = portal_account(make_user, "p-narrow-home", clinic, sites=[site])
    figures = home_figures(narrowed)
    assert figures.new == 1
    client.force_login(narrowed)
    assert listed(client, "new") == 1
