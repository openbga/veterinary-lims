"""A record's History panel (core.history, static/js/history.js): the newest entry first, a filter
by kind with its count, the latest five then Show all, and the Oldest first order kept for the
account. On an invented animal with eight recorded entries, at a desktop and a phone width in
both themes (the `view` fixture)."""

import re

import pytest
from conftest import View
from helpers import pick, sign_in
from playwright.sync_api import Page, expect

pytestmark = pytest.mark.django_db(transaction=True)


def recorded_animal():
    """A dog with eight history entries: recorded, its microchip, five renames and a change of
    sex between the second and third rename (a correction to the interval basis)."""
    from accounts.models import User
    from animals.models import Animal, Species
    from animals.services import create_animal, update_animal
    from clients.models import Client

    actor = User.objects.get(username="demo_client_services")
    animal = create_animal(
        actor=actor,
        client_id=Client.objects.get(account_number="EXCAH").pk,
        identifiers=[("microchip", "985 112 000 777 001")],
        name="Fixture Name 0",
        species=Species.objects.get(code="DOG"),
        sex="male",
        reason="Synthetic fixture",
    )
    changes = [
        {"name": "Fixture Name 1"},
        {"name": "Fixture Name 2"},
        {"sex": "female"},
        {"name": "Fixture Name 3"},
        {"name": "Fixture Name 4"},
        {"name": "Fixture Name 5"},
    ]
    for change in changes:
        animal = Animal.objects.get(pk=animal.pk)
        update_animal(
            actor=actor,
            animal_id=animal.pk,
            expected_revision=animal.revision,
            reason="Synthetic correction",
            **change,
        )
    return animal


def fits(page: Page, view: View) -> None:
    assert page.evaluate("document.documentElement.scrollWidth") <= view.viewport["width"]


def test_history_newest_first_filtered_shown_in_full_and_ordered_oldest_first(
    page: Page, demo, view: View
):
    from accounts.models import User
    from core.models import UserPreference

    animal = recorded_animal()
    sign_in(page, "demo_client_services", demo.password)
    page.goto(f"/animals/{animal.pk}/")
    history = page.get_by_role("region", name="History", exact=True)
    expect(history.get_by_role("heading", level=2, name="History")).to_be_visible()
    entries = history.locator("li.vr-history-item")
    expect(entries).to_have_count(8)

    # Newest first, the latest five in view, then Show all.
    expect(entries.first).to_contain_text("Fixture Name 5")
    expect(entries.first).to_contain_text("by ")
    expect(history.locator("li.vr-history-item:visible")).to_have_count(5)
    expect(entries.nth(5)).to_be_hidden()
    more = history.get_by_role("button", name="Show all 8 entries")
    expect(more).to_be_visible()
    sexed = entries.nth(3)
    expect(sexed).to_contain_text("Changes the interval basis")
    expect(sexed.get_by_role("table")).to_contain_text("Was")
    expect(sexed.get_by_role("table")).to_contain_text("Female")
    expect(sexed).to_contain_text("Reason")
    expect(entries.first).not_to_contain_text("Changes the interval basis")
    fits(page, view)

    # A filter: pressed, announced, its latest five, focus stays on it.
    filters = history.get_by_role("group", name="Show entries of one kind")
    everything = filters.get_by_role("button", name=re.compile(r"^All 8$"))
    corrections = filters.get_by_role("button", name=re.compile(r"^Corrections 6$"))
    expect(everything).to_have_attribute("aria-pressed", "true")
    expect(filters.get_by_role("button", name=re.compile(r"^Decisions 0$"))).to_be_visible()
    corrections.click()
    expect(corrections).to_have_attribute("aria-pressed", "true")
    expect(everything).to_have_attribute("aria-pressed", "false")
    expect(corrections).to_be_focused()
    status = history.get_by_role("status")
    expect(status).to_have_text("Corrections: the latest 5 of 6 entries")
    expect(history.locator("li.vr-history-item:visible")).to_have_count(5)
    expect(history.get_by_text("Animal recorded")).to_be_hidden()
    more = history.get_by_role("button", name="Show all 6 entries")

    # Show all: every correction, focus on the first entry it revealed.
    more.click()
    expect(history.locator("li.vr-history-item:visible")).to_have_count(6)
    expect(more).to_be_hidden()
    revealed = entries.nth(5)
    expect(revealed).to_contain_text("Fixture Name 1")
    expect(revealed).to_be_focused()
    expect(status).to_have_text("Corrections: 6 entries")
    everything.click()
    expect(history.locator("li.vr-history-item:visible")).to_have_count(8)
    fits(page, view)

    # A filter that matches nothing says so and leads back to every kind.
    decisions = filters.get_by_role("button", name=re.compile(r"^Decisions 0$"))
    decisions.click()
    expect(history.locator("li.vr-history-item:visible")).to_have_count(0)
    expect(history.get_by_text("No entries of this kind.")).to_be_visible()
    expect(status).to_have_text("Decisions: no entries")
    history.get_by_role("button", name="Show every kind").click()
    expect(everything).to_have_attribute("aria-pressed", "true")
    expect(everything).to_be_focused()
    expect(history.get_by_text("No entries of this kind.")).to_be_hidden()
    expect(history.locator("li.vr-history-item:visible")).to_have_count(8)

    # Oldest first applies at once and is saved for the account.
    with page.expect_response(
        lambda response: response.url.endswith("/preferences/history-order/")
    ) as saved:
        pick(history.get_by_label("Order", exact=True), label="Oldest first")
    assert saved.value.status == 204
    expect(entries.first).to_contain_text("Animal recorded")
    expect(entries.last).to_contain_text("Fixture Name 5")
    user = User.objects.get(username="demo_client_services")
    assert UserPreference.objects.get(user=user, key="history.order").value == "oldest"
    expect(history.get_by_role("button", name="Show", exact=True)).to_be_hidden()

    # It holds on the next page: oldest first, the latest five at the end.
    page.reload()
    expect(entries.first).to_contain_text("Animal recorded")
    expect(entries.first).to_be_hidden()
    expect(entries.last).to_be_visible()
    expect(history.locator("li.vr-history-item:visible")).to_have_count(5)
    expect(history.get_by_role("button", name="Show all 8 entries")).to_be_visible()
    fits(page, view)
    assert page.console_errors == []


def test_without_javascript_every_entry_shows_and_the_form_saves_the_order(
    browser, live_server, demo
):
    from accounts.models import User
    from core.models import UserPreference

    animal = recorded_animal()
    context = browser.new_context(base_url=live_server.url, java_script_enabled=False)
    try:
        page = context.new_page()
        sign_in(page, "demo_client_services", demo.password)
        page.goto(f"/animals/{animal.pk}/")
        history = page.get_by_role("region", name="History", exact=True)
        entries = history.locator("li.vr-history-item")
        expect(entries).to_have_count(8)
        expect(history.locator("li.vr-history-item:visible")).to_have_count(8)
        expect(history.get_by_role("group", name="Show entries of one kind")).to_be_hidden()
        expect(history.get_by_role("button", name=re.compile("^Show all"))).to_be_hidden()
        expect(entries.first).to_contain_text("Fixture Name 5")
        history.get_by_label("Order", exact=True).select_option("oldest")
        history.get_by_role("button", name="Show", exact=True).click()
        expect(page).to_have_url(re.compile(rf"/animals/{animal.pk}/#history-heading$"))
        expect(entries.first).to_contain_text("Animal recorded")
        user = User.objects.get(username="demo_client_services")
        assert UserPreference.objects.get(user=user, key="history.order").value == "oldest"
    finally:
        context.close()
