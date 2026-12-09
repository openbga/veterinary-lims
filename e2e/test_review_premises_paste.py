"""A valid eight-character LID with surrounding spaces, entered through the site form."""

import pytest
from django.urls import reverse
from helpers import field, pick

from clients.models import Client, ClientSite


@pytest.mark.django_db(transaction=True)
def test_whitespace_does_not_turn_eight_character_location_into_a_different_six_character_one(
    page, sign_in_as
):
    sign_in_as("client_services")
    org = Client.objects.get(account_number="EXDAIRY")
    page.goto(reverse("clients:site-create", args=[org.pk]))
    field(page, "Site name").fill("Synthetic west yard")
    pick(field(page, "Kind"), label="Farm, ranch or premises")
    field(page, "Location identifier (LID)").focus()
    page.keyboard.insert_text("  zz789234  ")
    page.get_by_role("button", name="Add site").click()
    page.get_by_text("Site saved.", exact=True).wait_for()
    site = ClientSite.objects.get(client=org, name="Synthetic west yard")
    assert site.location_identifier == "ZZ789234"
