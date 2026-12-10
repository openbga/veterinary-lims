"""The browser must submit the entire pasted premises identifier."""

import pytest
from django.urls import reverse
from helpers import field, pick

from clients.models import Client, ClientSite


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(
    ("pasted", "expected"),
    [(" " * 18 + "zz789234", "ZZ789234"), ("zz789234" + " " * 16 + "9", None)],
    ids=["valid-eight-character-number", "invalid-number-with-suffix"],
)
def test_long_paste_does_not_save_the_browser_truncated_prefix(page, sign_in_as, pasted, expected):
    sign_in_as("client_services")
    organization = Client.objects.get(account_number="EXDAIRY")
    url = reverse("clients:site-create", args=[organization.pk])
    page.goto(url)
    field(page, "Site name").fill("Synthetic loading yard")
    pick(field(page, "Kind"), label="Farm, ranch or premises")
    field(page, "Location identifier (LID)").focus()
    page.keyboard.insert_text(pasted)

    with page.expect_response(lambda response: response.request.method == "POST") as submitted:
        page.get_by_role("button", name="Add site").click()
    submitted.value.finished()
    saved = (
        ClientSite.objects.filter(client=organization, name="Synthetic loading yard")
        .values_list("location_identifier", flat=True)
        .first()
    )
    assert saved == expected
