"""Independent review (review-portal, 2026-12-11): each portal page's parts come from one reading
(rules from reviews 1 and 30; the handoff: "Every page reads in one reading", the home's counts
under rules 1 and 30). A second connection commits a change of the account's access while the page
is drawn, between two of its reads. Synthetic data."""

import datetime
import threading

import pytest
from django.db import connection
from django.urls import reverse
from django.utils import timezone

from clients.models import PortalAccess
from reports import portal_panels, portal_views
from reports.tests.test_portal import portal_account

pytestmark = pytest.mark.django_db(transaction=True)


def end_access_elsewhere(account):
    """End `account`'s portal access a day back, committed on another connection."""

    def run():
        try:
            PortalAccess.objects.filter(user=account).update(
                ends_at=timezone.now() - datetime.timedelta(days=1)
            )
        finally:
            connection.close()

    thread = threading.Thread(target=run)
    thread.start()
    thread.join()


def test_the_home_pages_access_and_its_counts_come_from_one_reading(
    client, make_user, clinic, monkeypatch
):
    """The home shows the access (page meta: Whole organization) and the work panel. The access
    ends on another connection after the page read it for the meta and before the panel reads it:
    drawn from one reading, the panel agrees with the meta (counts shown, here zero)."""
    account = portal_account(make_user, "p-reading-home", clinic, whole=True)
    client.force_login(account)
    real = portal_panels.home_figures

    def ended_meanwhile(user, today=None):
        end_access_elsewhere(account)
        return real(user, today)

    monkeypatch.setattr(portal_panels, "home_figures", ended_meanwhile)
    page = client.get(reverse("portal:home")).content.decode()
    panel = page[page.index('id="portal-work-heading"') :]
    panel = panel[: panel.index("</section>")]
    assert "<li>Whole organization</li>" in page  # the access as the page read it first
    assert "No new reports" in panel, "the panel read the access again, after it ended"


def test_the_reports_list_is_one_reading_sound(
    client, make_user, clinic, monkeypatch, receive, rex
):
    """Control: the list reads its rows and whether the account has access in one_reading, so an
    end committed between the two reads changes neither."""
    receive(animals=[rex])
    account = portal_account(make_user, "p-reading-list", clinic, whole=True)
    client.force_login(account)
    real = portal_views.has_access

    def ended_meanwhile(user):
        end_access_elsewhere(account)
        return real(user)

    monkeypatch.setattr(portal_views, "has_access", ended_meanwhile)
    response = client.get(reverse("portal_reports:accessions"))
    assert response.context["has_access"] is True
    assert response.context["page_obj"].paginator.count == 1
