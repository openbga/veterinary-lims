"""Record a supplied list and correct its order through the staff dialogs."""

import os
from pathlib import Path

import pytest
from conftest import View
from django.urls import reverse
from helpers import field, pick
from playwright.sync_api import Page, expect
from test_bulk_animals import dialog_help, example_column
from test_premises import fits

pytestmark = pytest.mark.django_db(transaction=True)


def originals():
    from accessions.bulk_models import BulkReceipt

    receipt = BulkReceipt.objects.latest("accession_id")
    return [row.specimen for row in receipt.rows.select_related("specimen")]


def example_pool():
    from accessions.tests.pool_fixtures import store
    from accounts.models import User

    return store(User.objects.get(username="demo_client_services"), originals())


def show(page, view, stage):
    fits(page, view, stage)
    if stage != "history":
        body = page.locator("#vr-form-dialog .modal-body")
        assert body.evaluate("el => el.scrollWidth <= el.clientWidth")
    if folder := os.environ.get("POOL_SHOTS"):
        if stage == "entry":
            body.evaluate("el => el.scrollTo({top: 0, behavior: 'instant'})")
            reference = field(page.locator("#vr-form-dialog"), "External pool identifier")
            expect(reference).to_be_in_viewport()
        if stage == "history" and view.phone:
            page.locator("#pool-heading").evaluate(
                "el => scrollBy({top: el.getBoundingClientRect().top - 90, behavior:'instant'})"
            )
        width = "phone" if view.phone else "desktop"
        page.screenshot(
            path=Path(folder) / f"pool-{stage}-{width}-{view.theme}.png", animations="disabled"
        )


def test_pool_membership(page: Page, view: View, sign_in_as):
    from accessions.pool_models import Pool
    from animals.models import Species
    from clients.models import Client

    sign_in_as("client_services")
    example_column(
        Client.objects.get(name="Example Companion Animal Hospital"),
        Species.objects.get(code="DOG"),
    )
    first, second = originals()
    page.goto(reverse("accessions:detail", args=[first.accession_id]))
    page.get_by_role("link", name="Record pool", exact=True).press("Enter")
    dialog = page.locator("#vr-form-dialog")
    dialog_help(dialog, "accessions-pool-add")
    field(dialog, "External pool identifier").fill("EXT-REF")
    pick(field(dialog, "Member specimens"), value=[str(second.pk), str(first.pk)])
    pick(field(dialog, "Specimen type"), value=str(first.specimen_type_id))
    field(dialog, "Containers").fill("1")
    pick(field(dialog, "Coolant on arrival"), value="none")
    dialog.get_by_label("Accepted", exact=True).check()
    show(page, view, "entry")
    dialog.get_by_role("button", name="Record pool", exact=True).press("Enter")
    correct = page.get_by_role("link", name="Correct pool membership", exact=True)
    expect(correct).to_be_visible()
    pool = Pool.objects.get(reference="EXT-REF")

    def roster():
        return list(pool.revisions.latest("number").members.values_list("specimen_id", flat=True))

    assert roster() == [second.pk, first.pk]
    correct.press("Enter")
    dialog_help(dialog, "accessions-pool-correct")
    members = field(dialog, "Member specimens")
    members.press("Backspace")
    members.press("Backspace")
    pick(members, value=[str(first.pk), str(second.pk)])
    field(dialog, "Reason for correction").fill("Restored supplied order")
    show(page, view, "correct")
    dialog.get_by_role("button", name="Save correction", exact=True).press("Enter")
    # The reason stands with the membership it made and, under its label, in the History.
    panel = page.get_by_role("region", name="Pool membership")
    expect(panel.get_by_text("Restored supplied order", exact=True)).to_have_count(1)
    expect(page.locator(".vr-history-reason", has_text="Restored supplied order")).to_have_count(1)
    assert roster() == [first.pk, second.pk]
    expect(page.locator("#pool-heading")).to_contain_text("Pool membership")
    page.locator("#pool-heading").scroll_into_view_if_needed()
    show(page, view, "history")
