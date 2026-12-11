"""Independent verification (review-portal, 2026-12-11) of the portal review's rulings at `3a5fa03`
(rulings.md beside the review): F1 (the home in one reading), Q3 (New follows the current version),
Q4 (At the laboratory follows the status), Q5 (a cancelled accession's wording), Q6 (the versions
table's own name), and the round on the train's registry rulings (T1-V2 to T1-V4), each with the
cases next to it. Synthetic data only."""

import datetime
import threading
from dataclasses import dataclass

import pytest
from django.db import connection
from django.urls import reverse

from accessions import dashboard as receipt
from accessions import orders
from accessions.days import day_start, laboratory_today
from accessions.models import Accession, Status
from accessions.orders import cancel_order
from accessions.registry import Registry
from accounts.models import User
from clients.models import PortalAccess
from core.dashboards import figures
from reports import portal_panels
from reports.portal import home_figures
from reports.tests.conftest import finish, release
from reports.tests.test_portal import portal_account
from reports.tests.test_review_portal import (  # noqa: F401 (fixtures)
    accessible_names,
    east,
    listed,
    listed_pks,
    spread,
    work_panel,
)
from reports.tests.test_train_registrations import board, deviation
from reports.tests.test_train_registrations import listed as listed_specimens

ABSENT = "synthetic_unused_extension"


def _counts_equal_lists(client, account):
    figures = home_figures(account)
    assert figures.new == len(listed_pks(client, show="new"))
    assert figures.at_laboratory == len(listed_pks(client, show="laboratory"))
    assert figures.preliminary == len(listed_pks(client, show="preliminary"))
    return figures


# --- F1: the home in one reading: ended, narrowed or widened meanwhile ----------------------------


def _elsewhere(change):
    """Run `change` on another connection, committed before this returns."""

    def run():
        try:
            change()
        finally:
            connection.close()

    thread = threading.Thread(target=run)
    thread.start()
    thread.join()


def _draw_home_changing_access_meanwhile(client, monkeypatch, account, change):
    """The home, with `change` committed on another connection after the page read the account
    and its access and before the work panel counts (and before the sites are listed)."""
    real = portal_panels.home_figures

    def changed_meanwhile(user, today=None):
        _elsewhere(change)
        return real(user, today)

    monkeypatch.setattr(portal_panels, "home_figures", changed_meanwhile)
    return client.get(reverse("portal:home")).content.decode()


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("change", ["narrowed", "widened"])
def test_the_home_is_one_state_when_the_access_is_narrowed_or_widened_meanwhile(
    client, make_user, clinic, site, request, monkeypatch, change
):
    """Ruled (F1): the page meta, the sites listed and the counts all come from the access as it
    was when the reading began, whichever way it changes on another connection while drawn."""
    east_site = request.getfixturevalue("east")
    request.getfixturevalue("spread")
    whole = change == "narrowed"
    account = portal_account(
        make_user, f"p-f1-{change}", clinic, whole=whole, sites=() if whole else [site]
    )
    client.force_login(account)
    before = home_figures(account)

    def narrow():
        access = PortalAccess.objects.get(user=account)
        access.whole_organization = False
        access.save(update_fields=["whole_organization"])
        access.sites.set([site])

    def widen():
        PortalAccess.objects.filter(user=account).update(whole_organization=True)

    page = _draw_home_changing_access_meanwhile(
        client, monkeypatch, account, narrow if whole else widen
    )
    after = home_figures(account)
    assert before.new != after.new  # the change matters to the count
    panel = work_panel(page)
    assert f"{before.new}</strong> new report" in panel, "the panel counted a later access"
    if whole:
        assert "<li>Whole organization</li>" in page
        assert east_site.name in page  # the sites listed: the whole organization's
    else:
        assert "<li>1 site</li>" in page
        assert east_site.name not in page


@pytest.mark.django_db(transaction=True)
def test_the_home_of_an_account_deactivated_meanwhile_is_drawn_whole_or_refused(
    client, make_user, clinic, request, monkeypatch
):
    """Next to F1: an account deactivated on another connection after the reading began is drawn
    as it stood then (one state); the next request is refused."""
    request.getfixturevalue("spread")
    account = portal_account(make_user, "p-f1-deactivated", clinic, whole=True)
    client.force_login(account)
    expected = home_figures(account).new
    page = _draw_home_changing_access_meanwhile(
        client,
        monkeypatch,
        account,
        lambda: User.objects.filter(pk=account.pk).update(is_active=False),
    )
    assert "<li>Whole organization</li>" in page
    assert f"{expected}</strong> new report" in work_panel(page)
    monkeypatch.undo()
    assert client.get(reverse("portal:home")).status_code in (302, 403)


# --- Q3: New follows the current version ----------------------------------------------------------


def test_opening_only_the_replaced_version_leaves_the_accession_new(
    client, make_user, clinic, accession, reviewed_order, second, releaser, tech
):
    """Ruled (Q3), the other side: the current version unopened keeps the accession new, even
    when the replaced one was opened after it was replaced."""
    first = release(releaser, accession).version
    finish(second, tech, releaser)
    latest = release(releaser, accession).version
    account = portal_account(make_user, "p-q3-old-only", clinic, whole=True)
    client.force_login(account)
    client.get(reverse("portal_reports:pdf", kwargs={"pk": first.pk}))
    assert _counts_equal_lists(client, account).new == 1
    assert accession.pk in listed_pks(client, show="new")
    client.get(reverse("portal_reports:pdf", kwargs={"pk": latest.pk}))
    assert _counts_equal_lists(client, account).new == 0


def test_the_current_version_opened_by_another_account_or_staff_stays_new(
    client, make_user, clinic, accession, reviewed_order, second, releaser, tech
):
    release(releaser, accession)
    finish(second, tech, releaser)
    latest = release(releaser, accession).version
    reader = portal_account(make_user, "p-q3-reader", clinic, whole=True)
    other = portal_account(make_user, "p-q3-other", clinic, whole=True)
    client.force_login(other)
    client.get(reverse("portal_reports:pdf", kwargs={"pk": latest.pk}))
    client.force_login(make_user("q3-staff", "technologist"))
    client.get(reverse("reports:version-pdf", kwargs={"pk": latest.pk}))
    client.force_login(reader)
    assert _counts_equal_lists(client, reader).new == 1


def test_the_thirty_days_are_the_current_versions(
    client, make_user, clinic, accession, reviewed_order, second, releaser, tech
):
    """The window applies to the current version: none new once it is 30 laboratory days old,
    whatever the replaced one."""
    release(releaser, accession)
    finish(second, tech, releaser)
    latest = release(releaser, accession).version
    account = portal_account(make_user, "p-q3-window", clinic, whole=True)
    day = laboratory_today()
    assert home_figures(account, day + datetime.timedelta(days=29)).new == 1
    assert home_figures(account, day + datetime.timedelta(days=30)).new == 0
    assert latest.number == 2


# --- Q4: At the laboratory follows the status -----------------------------------------------------


def test_reopened_by_an_order_alone_then_back_to_final_when_it_is_cancelled(
    client, make_user, clinic, accession, reviewed_order, releaser, tech, cs, specimen, titre
):
    """Ruled (Q4), next to the adopted case: a test ordered after the final version, nothing
    reviewed or released since, makes the accession Preliminary: at the laboratory, in the
    preliminary part, its receipt the oldest. Cancelling that order makes it Final again: not
    at the laboratory. The counts equal their lists throughout."""
    from accessions.tests.order_fixtures import place

    release(releaser, accession)  # R1 final
    account = portal_account(make_user, "p-q4-order", clinic, whole=True)
    client.force_login(account)
    assert _counts_equal_lists(client, account)[2:4] == (0, 0)
    order = place(tech, specimen, titre)[0]
    reopened = Accession.objects.get(pk=accession.pk)
    assert reopened.status == Status.PRELIMINARY
    figures = _counts_equal_lists(client, account)
    assert (figures.at_laboratory, figures.preliminary) == (1, 1)
    assert figures.oldest == reopened.received_at
    order.refresh_from_db()
    cancel_order(
        actor=cs, order_id=order.pk, expected_revision=order.revision, reason="Ordered twice."
    )
    assert Accession.objects.get(pk=accession.pk).status == Status.FINAL
    assert _counts_equal_lists(client, account)[2:4] == (0, 0)


# --- Q5: a cancelled accession's wording ----------------------------------------------------------


def test_a_cancelled_accessions_row_on_the_list_does_not_promise_a_report(
    client, make_user, clinic, cs, receive, rex2
):
    """Next to Q5 (the page now says the laboratory cancelled it): the same accession's row on the
    Reports list still says its report is "Not released yet", the promise the ruling removed from
    its page."""
    from accessions.services import cancel_accession

    cancelled = receive(animals=[rex2], client_reference="CL-Q5-ROW")
    cancel_accession(
        actor=cs, accession_id=cancelled.pk, expected_revision=cancelled.revision, reason="Mistake."
    )
    account = portal_account(make_user, "p-q5-row", clinic, whole=True)
    client.force_login(account)
    page = client.get(reverse("portal_reports:accession", kwargs={"pk": cancelled.pk}))
    assert b"The laboratory cancelled this accession" in page.content
    html = listed(client).content.decode()
    row = html[html.index("CL-Q5-ROW") :]
    row = row[: row.index("</tr>")]
    assert "Cancelled" in row
    assert "Not released yet" not in row, "the row promises a report the page says will not come"


# --- Q6: the versions table's own name ------------------------------------------------------------


def test_the_versions_table_has_a_name_no_other_region_has(
    client, make_user, clinic, accession, reviewed_order, second, releaser, tech
):
    release(releaser, accession)
    finish(second, tech, releaser)
    release(releaser, accession)
    account = portal_account(make_user, "p-q6", clinic, whole=True)
    client.force_login(account)
    html = client.get(
        reverse("portal_reports:accession", kwargs={"pk": accession.pk})
    ).content.decode()
    _links, regions = accessible_names(html)
    names = [name.casefold() for name, _where in regions]
    assert names.count("report versions") == 1
    assert ("Report versions", "table:Report versions") in regions
    assert 'aria-labelledby="portal-versions-heading"' not in html.split("<table", 1)[1][:200]


# --- T1-V2 to T1-V4: the registry, next to the adopted cases --------------------------------------


def test_an_installed_apps_latest_value_wins_over_an_absent_apps_registration_in_between():
    """T1-V2: installed `results` registers, an absent app registers the same key, `results`
    registers again: the installed app's latest value is used, the key is not switched off, and a
    key only the absent app registered is."""
    registry = Registry()
    registry.register("key", "first", app="results")
    registry.register("key", "absent", app=ABSENT)
    registry.register("key", "second", app="results")
    registry.register("only-absent", "x", app=ABSENT)
    assert registry.items() == [("key", "second")]
    assert registry.switched_off() == ["only-absent"]


@dataclass
class UnhashableRule:
    """A status rule with value equality, so without a hash."""

    answer: str = Status.FINAL

    def __call__(self, accession_id):
        return self.answer


def test_an_unhashable_status_rule_is_accepted_once_and_used(monkeypatch, accession):
    """T1-V4 for the other reader the registry holds (reports' status rule): accepted, registered
    twice and equal twice it is one registration, and it is asked."""
    monkeypatch.setattr(orders, "REPORTED_STATUS", Registry())
    rule = UnhashableRule()
    orders.register_reported_status(rule, app="reports")
    orders.register_reported_status(UnhashableRule(), app="reports")  # equal: the same rule
    orders.register_reported_status(UnhashableRule(Status.PRELIMINARY), app=ABSENT)
    assert orders.REPORTED_STATUS.values() == [rule]
    assert orders.reported_status(accession.pk) == Status.FINAL


@pytest.mark.parametrize("registration_order", [(0, 1), (1, 0)])
def test_two_narrowings_of_one_filter_from_one_app_both_hold_in_the_count(
    monkeypatch, registration_order, client, cs, add, receive, rex
):
    """Next to T1-V3 ("several from one app all apply"): two narrowings by the same Specimens
    filter, one from today and one from yesterday on. The definition names both; both holding
    leaves today's deviation only. The figure applies whichever was registered last."""
    figures()
    monkeypatch.setattr(receipt, "DEVIATION_FILTERS", Registry())
    today = laboratory_today()
    yesterday = today - datetime.timedelta(days=1)
    old = receive(animals=[rex], collected_on=yesterday, received_at=day_start(yesterday))
    deviation(add, accession_id=old.pk, subject=old.subjects.get().pk)
    deviation(add)
    client.force_login(cs)
    narrowings = [
        ({"received_from": today.isoformat()}, "were received today"),
        ({"received_from": yesterday.isoformat()}, "were received from yesterday on"),
    ]
    # Ruled (V2): a second narrowing of the same filter by the same app is refused when it is
    # registered, naming both; the first one registered holds, in the count and the definition.
    first, second = (narrowings[index] for index in registration_order)
    receipt.narrow_deviations(first[0], wording=first[1], app="reports")
    with pytest.raises(ValueError) as refused:
        receipt.narrow_deviations(second[0], wording=second[1], app="reports")
    assert first[1] in str(refused.value) and second[1] in str(refused.value)
    result = board(client)["accessions.deviation_unconsulted"]
    assert first[1] in str(result["definition"]) and second[1] not in str(result["definition"])
    assert result["count"] == len(listed_specimens(client, result["url"]))
    assert result["count"] == (1 if first[0]["received_from"] == today.isoformat() else 2)
