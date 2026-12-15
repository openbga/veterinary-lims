"""Rule 29 on the panel edit form (ruling Q-6 of the panels review): typing given back after a
session limit is saved against the panel's revision when it was typed (`kept_revision`). After
another keeper's change, the given-back page says the record changed and the save is refused with
the typing kept and the panel as the other keeper left it.

The session ends for real, what was typed is sent to the keep address as the page's script does,
another keeper saves, the person signs in again, opens the form (given back) and posts it as
drawn."""

import pytest
from django.urls import reverse

from accessions.tests.test_premises_kept_typing import end_session_and_keep, kept_token
from accessions.tests.test_views import drawn_value
from catalog.models import Panel
from catalog.panels import PANEL_CHANGED, update_panel

from .test_panels import glucose, make_lab_test, urea, wellness  # noqa: F401  fixtures

pytestmark = pytest.mark.django_db
TYPED_NAME = "Canine wellness screen, typed before the session limit"


def test_a_panel_change_given_back_after_another_keepers_save_is_refused_with_the_typing_kept(
    client,
    keeper,
    make_user,
    wellness,  # noqa: F811
    glucose,  # noqa: F811
    dog,
):
    url = reverse("catalog:panel-edit", args=[wellness.pk])
    client.force_login(keeper)
    page = client.get(url)
    typed_against = drawn_value(page, "expected_revision")
    end_session_and_keep(
        client,
        keeper,
        kept_token(page),
        {
            "name": TYPED_NAME,
            "tests": [str(glucose.pk)],
            "species": [str(dog.pk)],
            "is_active": "on",
            "reason": "Typed reason",
        },
    )
    other = make_user("second-keeper", "supervisor")
    update_panel(
        actor=other,
        panel_id=wellness.pk,
        expected_revision=wellness.revision,
        reason="Another keeper's change",
        name="Canine screen, renamed meanwhile",
    )

    client.force_login(keeper)
    given_back = client.get(url)
    content = given_back.content.decode()
    assert "This record changed after you typed it" in content
    assert TYPED_NAME in content
    form = given_back.context["form"]
    assert [str(pk) for pk in form["tests"].value()] == [str(glucose.pk)]
    drawn = drawn_value(given_back, "expected_revision")
    assert drawn == typed_against  # the revision the typing was against, not the current one

    refused = client.post(
        url,
        {
            "name": TYPED_NAME,
            "tests": [glucose.pk],
            "species": [dog.pk],
            "is_active": "on",
            "reason": "Typed reason",
            "expected_revision": drawn,
        },
    )
    assert refused.status_code == 200
    assert PANEL_CHANGED in refused.content.decode()
    assert TYPED_NAME in refused.content.decode()
    panel = Panel.objects.get(pk=wellness.pk)
    assert panel.name == "Canine screen, renamed meanwhile"
    assert panel.current_revision.number == 2
