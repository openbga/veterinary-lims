"""Rule 29 on the order-a-panel form (ruling Q-6 of the panels review): typing given back after a
session limit is saved against what the page showed when it was typed. The form's kept revision is
the digest of its claim (the specimen, the panels and their tests drawn), so after another person
changes the panel the given-back page says the record changed and the save is refused with the
typing kept and nothing ordered.

The session ends for real (its row moved past the inactivity limit, then a request), what was
typed is sent to the keep address as the page's script does, the panel is changed by someone else,
the person signs in again, opens the form (given back) and posts it as drawn."""

import pytest
from django.urls import reverse

from accessions.order_forms import SHOWN_STALE
from accessions.order_models import OrderedTest
from accounts.models import KeptDraft

from .test_order_panels import change_panel, make_panel, screen  # noqa: F401  fixtures
from .test_premises_kept_typing import end_session_and_keep, kept_token
from .test_views import drawn_value

pytest_plugins = ["accessions.tests.order_fixtures"]
pytestmark = pytest.mark.django_db
TYPED = "Typed before the session limit: the submitter asked by telephone."


def test_an_order_of_a_panel_given_back_after_the_panel_changed_is_refused_with_the_typing_kept(
    client,
    cs,
    sup,
    specimen,
    screen,  # noqa: F811
):
    url = reverse("accessions:order-panel", args=[specimen.pk])
    client.force_login(cs)
    page = client.get(url)
    typed_against = drawn_value(page, "expected_revision")
    end_session_and_keep(
        client,
        cs,
        kept_token(page),
        {
            "panel": str(screen.pk),
            "priority": "stat",
            "requested_by": "laboratory",
            "outside_reason": TYPED,
        },
    )
    # Another person's save in between: the panel the typing chose is renamed.
    change_panel(sup, screen, name="Renamed screening panel")

    client.force_login(cs)
    given_back = client.get(url)
    content = given_back.content.decode()
    assert "This record changed after you typed it" in content
    form = given_back.context["form"]
    # Every choice the form uses comes back as typed, the panel's radio included.
    assert str(form["panel"].value()) == str(screen.pk)
    assert form["priority"].value() == "stat" and form["requested_by"].value() == "laboratory"
    assert TYPED in content
    drawn = drawn_value(given_back, "expected_revision")
    assert drawn == typed_against  # the claim digest the typing was against, not the current one

    refused = client.post(
        url,
        {
            "panel": screen.pk,
            "priority": "stat",
            "requested_by": "laboratory",
            "outside_reason": TYPED,
            "expected_revision": drawn,
            "shown": drawn_value(given_back, "shown"),
        },
    )
    assert refused.status_code == 200
    assert SHOWN_STALE in refused.content.decode()
    assert TYPED in refused.content.decode()
    assert not OrderedTest.objects.exists()
    assert KeptDraft.objects.count() <= 1
