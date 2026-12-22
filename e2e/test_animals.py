"""Animal pages: client services records animals under a practice (with a duplicate microchip
confirmed, and a malformed AIN refused inline), changes, deactivates and re-identifies them, the
list finds them by identifier written without spaces and filters by species, and a role that only
reads sees no controls to change them. Run at a desktop and a phone width in both themes (the
`view` fixture)."""

import re
from datetime import timedelta

import pytest
from conftest import View
from helpers import field, grid_search, native_select, pick, sign_in
from playwright.sync_api import Page, expect
from test_phone_layout import check, open_filter_sheet

pytestmark = pytest.mark.django_db(transaction=True)

CONTROLS = ("New animal", "Edit animal", "Add identifier", "Add animal")
OWNER = "Quincy Placeholder"
NEW_OWNER = "Rowan Placeholder"
CHIP = "985 112 000 444 555"
AIN_SCHEME = "Official animal identification number (AIN)"


def fits(page: Page, view: View) -> None:
    assert page.evaluate("document.documentElement.scrollWidth") <= view.viewport["width"]


def submit(page: Page, name: str) -> None:
    """Save the open form dialog and wait for it to close."""
    dialog = page.locator("#vr-form-dialog")
    dialog.get_by_role("button", name=name, exact=True).click()
    expect(dialog).to_be_hidden()


def open_add_animal(page: Page, clinic):
    page.goto(f"/clients/{clinic.pk}/")
    expect(page.get_by_role("heading", level=1, name=clinic.name)).to_be_visible()
    page.get_by_role("link", name="Add animal", exact=True).click()
    dialog = page.locator("#vr-form-dialog")
    expect(dialog).to_be_visible()
    expect(dialog.locator("#vr-form-title")).to_have_text("New animal")
    return dialog


def fill_dog(dialog, *, name: str, chip: str, owner: str = OWNER, born: str | None = None):
    field(dialog, "Animal name").fill(name)
    field(dialog, "Owner's name").fill(owner)
    pick(field(dialog, "Species"), label="Dog")
    pick(field(dialog, "Breed"), label="Beagle")
    pick(field(dialog, "Sex"), label="Spayed female")
    if born:
        field(dialog, "Date of birth").fill(born)
        field(dialog, "Animal name").click()  # leave the date field: it commits on change
    pick(field(dialog, "Identifier scheme"), label="Microchip")
    field(dialog, "Identifier").fill(chip)


def make_animal(name: str, chip: str, *, born=None):
    """A dog under the demo's companion-animal hospital, through the domain service."""
    from accounts.models import User
    from animals.models import Species
    from animals.services import create_animal
    from clients.models import Client

    return create_animal(
        actor=User.objects.get(username="demo_client_services"),
        client_id=Client.objects.get(account_number="EXCAH").pk,
        identifiers=[("microchip", chip)],
        name=name,
        species=Species.objects.get(code="DOG"),
        sex="male",
        birth_date=born,
        reason="Synthetic fixture",
    )


def test_client_services_records_an_animal_from_the_practice_page(page: Page, demo, view: View):
    from animals.models import Animal
    from clients.models import Client

    clinic = Client.objects.get(account_number="EXCAH")
    born = page_today() - timedelta(days=3 * 366 + 30)
    sign_in(page, "demo_client_services", demo.password)
    dialog = open_add_animal(page, clinic)
    # The organization is preset from the page the link came from.
    expect(native_select(field(dialog, "Client organization"))).to_have_value(str(clinic.pk))
    fill_dog(dialog, name="Fixture Rex", chip=CHIP, born=born.isoformat())
    submit(page, "Record animal")

    animal = Animal.objects.get(name="Fixture Rex")
    assert animal.client_id == clinic.pk
    expect(page).to_have_url(re.compile(rf"/animals/{animal.pk}/$"))
    expect(page.get_by_role("heading", level=1, name="Fixture Rex")).to_be_visible()
    expect(page.get_by_text(f"Fixture Rex recorded as {animal.number}.")).to_be_visible()
    assert re.fullmatch(r"AN-\d{6,}", animal.number)
    facts = page.get_by_role("region", name="Animal", exact=True)
    expect(facts).to_contain_text(animal.number)
    expect(facts).to_contain_text("Beagle")
    expect(facts).to_contain_text("Spayed female")
    expect(facts).to_contain_text(OWNER)
    expect(facts.get_by_text("Age today").locator("xpath=following-sibling::dd[1]")).to_have_text(
        "3 years"
    )
    identifiers = page.get_by_role("region", name=re.compile("^Identifiers"))
    expect(identifiers).to_contain_text(CHIP)
    expect(identifiers).to_contain_text("Microchip")
    expect(identifiers).to_contain_text("Active")
    # The history records the animal and the identifier, and never the owner's name.
    history = page.get_by_role("region", name=re.compile("History"))
    expect(history).to_contain_text("Animal recorded")
    expect(history).to_contain_text(f"Identifier added: Microchip {CHIP}")
    expect(history).not_to_contain_text(OWNER)
    fits(page, view)

    # The organization's page lists it.
    page.goto(f"/clients/{clinic.pk}/")
    panel = page.get_by_role("region", name=re.compile("^Animals"))
    expect(panel).to_contain_text(animal.number)
    expect(panel).to_contain_text("Fixture Rex")
    expect(panel).to_contain_text(CHIP)
    fits(page, view)
    assert page.console_errors == []


def test_the_same_microchip_in_one_organization_asks_to_confirm(page: Page, demo, view: View):
    from animals.models import Animal
    from clients.models import Client

    clinic = Client.objects.get(account_number="EXCAH")
    first = make_animal("Fixture First", CHIP)
    sign_in(page, "demo_client_services", demo.password)
    dialog = open_add_animal(page, clinic)
    # The identifier is typed with other spacing; it is still the same chip.
    fill_dog(dialog, name="Fixture Second", chip=CHIP.replace(" ", ""))
    dialog.get_by_role("button", name="Record animal", exact=True).click()
    notice = dialog.get_by_text(re.compile("is held by")).first
    expect(notice).to_be_visible()
    expect(dialog).to_contain_text(first.number)
    expect(dialog).to_contain_text("Fixture First")
    assert not Animal.objects.filter(name="Fixture Second").exists()
    expect(field(dialog, "Animal name")).to_have_value("Fixture Second")
    expect(field(dialog, "Owner's name")).to_have_value(OWNER)
    confirm = field(dialog, "This is a different animal: save anyway")
    expect(confirm).not_to_be_checked()
    confirm.check()
    submit(page, "Record animal")

    second = Animal.objects.get(name="Fixture Second")
    expect(page).to_have_url(re.compile(rf"/animals/{second.pk}/$"))
    history = page.get_by_role("region", name=re.compile("History"))
    expect(history).to_contain_text(re.compile(r"Confirmed as a different animal from AN-\d+"))
    expect(history).to_contain_text(first.number)
    fits(page, view)
    assert page.console_errors == []


def test_a_malformed_ain_is_refused_inline_and_keeps_what_was_typed(page: Page, demo, view: View):
    from animals.models import Animal
    from clients.models import Client

    clinic = Client.objects.get(account_number="EXCAH")
    sign_in(page, "demo_client_services", demo.password)
    dialog = open_add_animal(page, clinic)
    field(dialog, "Animal name").fill("Fixture Ain")
    pick(field(dialog, "Species"), label="Dog")
    pick(field(dialog, "Identifier scheme"), label=AIN_SCHEME)
    field(dialog, "Identifier").fill("840 003 123 456 78")  # 14 digits
    dialog.get_by_role("button", name="Record animal", exact=True).click()
    expect(dialog).to_contain_text("An official animal identification number is 15 digits")
    expect(dialog).to_be_visible()
    expect(field(dialog, "Animal name")).to_have_value("Fixture Ain")
    expect(field(dialog, "Identifier")).to_have_value("840 003 123 456 78")
    expect(field(dialog, "Identifier")).to_have_attribute("aria-invalid", "true")
    assert not Animal.objects.filter(name="Fixture Ain").exists()
    # Correcting it records the animal.
    field(dialog, "Identifier").fill("840 003 123 456 789")
    submit(page, "Record animal")
    expect(page.get_by_role("heading", level=1, name="Fixture Ain")).to_be_visible()
    assert Animal.objects.get(name="Fixture Ain").identifiers.get().value == "840 003 123 456 789"
    fits(page, view)
    assert page.console_errors == []


def test_the_new_animal_form_reads_the_age_back_and_shows_who_holds_the_chip(
    page: Page, demo, view: View
):
    from clients.models import Client

    clinic = Client.objects.get(account_number="EXCAH")
    first = make_animal("Fixture Ranger", CHIP)
    sign_in(page, "demo_client_services", demo.password)
    dialog = open_add_animal(page, clinic)
    readback = dialog.locator("[data-age-readback]")

    # The age: only the chosen way's fields show, and the line under the choice reads it back.
    expect(dialog.get_by_label("Date of birth known", exact=True)).to_be_checked()
    expect(field(dialog, "Estimated age")).to_be_hidden()
    dialog.get_by_label("Estimated age only", exact=True).check()
    expect(field(dialog, "Date of birth")).to_be_hidden()
    field(dialog, "Estimated age").fill("7")
    pick(field(dialog, "Age unit"), label="Years")
    expect(readback).to_have_text(f"About 7 years, as given on {page_today().isoformat()}.")
    dialog.get_by_label("Date of birth known", exact=True).check()
    field(dialog, "Date of birth").fill((page_today() - timedelta(days=125)).isoformat())
    field(dialog, "Animal name").click()  # leave the date field: it commits on change
    expect(readback).to_have_text("4 months old today.")

    # The schemes usual for a dog come first, and the chip's digits are counted as typed.
    pick(field(dialog, "Species"), label="Dog")
    groups = native_select(field(dialog, "Identifier scheme")).locator("optgroup")
    expect(groups.first).to_have_attribute("label", "Usual for dog")
    pick(field(dialog, "Identifier scheme"), label="Microchip")
    field(dialog, "Identifier").fill("985 112")
    expect(dialog.locator("[data-identifier-typed]")).to_have_text("6 of 9 to 15 digits.")

    # The chip another animal of the practice holds: shown side by side before any save.
    field(dialog, "Identifier").fill(CHIP.replace(" ", ""))
    expect(dialog.locator("[data-identifier-typed]")).to_have_text(f"15 digits, read as {CHIP}.")
    held = dialog.locator("[data-identifier-holders]")
    expect(held).to_contain_text("Already held in this organization")
    expect(held.get_by_role("link", name=f"Use {first.number} Fixture Ranger")).to_be_visible()
    fits(page, view)
    assert page.console_errors == []


def test_changing_re_identifying_and_deactivating_an_animal(page: Page, demo, view: View):
    from animals.models import Animal

    born = page_today() - timedelta(days=800)
    made = make_animal("Fixture Edit", "985 112 000 444 565", born=born)
    made.owner_name = OWNER
    made.save(update_fields=["owner_name"])
    sign_in(page, "demo_client_services", demo.password)
    page.goto(f"/animals/{made.pk}/")
    dialog = page.locator("#vr-form-dialog")

    # An estimated age in place of the date of birth, and a changed owner's name.
    page.get_by_role("link", name="Edit animal", exact=True).click()
    expect(dialog).to_be_visible()
    # Choosing the estimate hides the date of birth, which is then not sent.
    dialog.get_by_label("Estimated age only", exact=True).check()
    expect(field(dialog, "Date of birth")).to_be_hidden()
    field(dialog, "Estimated age").fill("3")
    pick(field(dialog, "Age unit"), label="Years")
    field(dialog, "Owner's name").fill(NEW_OWNER)
    field(dialog, "Reason for change").fill("Birth certificate not found; age estimated")
    submit(page, "Save changes")
    expect(page.get_by_text("Changes recorded with their reason.")).to_be_visible()
    facts = page.get_by_role("region", name="Animal", exact=True)
    expect(facts.get_by_text("Age today").locator("xpath=following-sibling::dd[1]")).to_have_text(
        "about 3 years"
    )
    expect(facts).to_contain_text(NEW_OWNER)
    animal = Animal.objects.get(pk=made.pk)
    assert animal.birth_date is None and str(animal.estimated_age_value) == "3.00"

    # The identifier typed wrongly is deactivated with a reason, and the right one added.
    identifiers = page.get_by_role("region", name=re.compile("^Identifiers"))
    identifiers.get_by_role("link", name=re.compile("985 112 000 444 565")).click()
    expect(dialog).to_be_visible()
    expect(field(dialog, "Active")).to_be_checked()
    field(dialog, "Active").uncheck()
    field(dialog, "Reason for change").fill("Two digits swapped when typed")
    submit(page, "Save changes")
    expect(identifiers.get_by_text("Inactive")).to_be_visible()
    page.get_by_role("link", name="Add identifier", exact=True).click()
    expect(dialog).to_be_visible()
    pick(field(dialog, "Scheme"), label="Microchip")
    field(dialog, "Identifier").fill("985 112 000 444 556")
    submit(page, "Add identifier")
    expect(page.get_by_text("Identifier added.")).to_be_visible()
    expect(identifiers).to_contain_text("985 112 000 444 556")
    assert animal.identifiers.filter(is_active=True).count() == 1

    # The animal itself is deactivated.
    page.get_by_role("link", name="Edit animal", exact=True).click()
    field(dialog, "Active").uncheck()
    field(dialog, "Reason for change").fill("Moved away from the practice")
    submit(page, "Save changes")
    expect(page.get_by_text(re.compile("^This animal is inactive"))).to_be_visible()
    expect(page.get_by_role("link", name="Add identifier")).to_have_count(0)
    expect(page.get_by_text("Reactivate the animal to add identifiers.")).to_be_visible()
    assert not Animal.objects.get(pk=made.pk).is_active

    # The history shows each change with its reason, and not the owner's name.
    history = page.get_by_role("region", name=re.compile("History"))
    for text in (
        "Animal changed",
        "Birth certificate not found; age estimated",
        "Estimated age",
        "Identifier deactivated: Microchip 985 112 000 444 565",
        "Two digits swapped when typed",
        "Identifier added: Microchip 985 112 000 444 556",
        "Moved away from the practice",
        "Owner's name",
    ):
        expect(history).to_contain_text(text)
    expect(history).not_to_contain_text(OWNER)
    expect(history).not_to_contain_text(NEW_OWNER)
    fits(page, view)
    assert page.console_errors == []


def test_the_list_finds_an_identifier_typed_without_spaces_and_filters_by_species(
    page: Page, demo, view: View
):
    sign_in(page, "demo_technologist", demo.password)
    page.goto("/animals/")
    page.goto("/")
    if view.phone:
        page.get_by_role("navigation", name="Quick actions").get_by_role(
            "button", name="Menu"
        ).click()
    page.locator("#vr-nav").get_by_role("link", name="Animals", exact=True).click()
    expect(page.get_by_role("heading", level=1, name="Animals")).to_be_visible()
    rows = page.locator("table.vr-table tbody tr")
    expect(rows.first).to_be_visible()
    total = rows.count()
    assert total >= 8

    scope = open_filter_sheet(page) if view.phone else page
    grid_search(scope, re.compile("^Filter")).fill("985112004271336")  # Biscuit's chip, spaced
    scope.get_by_role("button", name="Apply").click()
    expect(page).to_have_url(re.compile(r"q=985112004271336"))
    expect(rows).to_have_count(1)
    expect(rows.first).to_contain_text("Biscuit")
    expect(rows.first).to_contain_text("985 112 004 271 336")

    page.goto("/animals/")
    scope = open_filter_sheet(page) if view.phone else page
    pick(field(scope, "Species"), label="Horse")
    scope.get_by_role("button", name="Apply").click()
    expect(page).to_have_url(re.compile(r"species=\d+"))
    expect(rows).to_have_count(2)
    for index in range(2):
        expect(rows.nth(index)).to_contain_text("Horse")
    expect(page.get_by_role("main")).not_to_contain_text("Biscuit")
    fits(page, view)
    assert page.console_errors == []


def test_a_role_that_only_reads_sees_no_controls_to_change_animals(page: Page, demo, view: View):
    from animals.models import Animal
    from clients.models import Client

    animal = Animal.objects.filter(name="Biscuit").get()
    clinic = Client.objects.get(account_number="EXCAH")
    sign_in(page, "demo_pathologist", demo.password)
    page.goto("/animals/")
    expect(page.locator("table.vr-table tbody tr").first).to_be_visible()
    for label in CONTROLS:
        expect(page.get_by_role("link", name=label)).to_have_count(0)
    page.locator("table.vr-table tbody").get_by_role("link", name=animal.number).click()
    expect(page.get_by_role("heading", level=1, name="Biscuit")).to_be_visible()
    for label in CONTROLS:
        expect(page.get_by_role("link", name=label)).to_have_count(0)
    identifiers = page.get_by_role("region", name=re.compile("^Identifiers"))
    expect(identifiers).to_contain_text("985 112 004 271 336")
    expect(identifiers.get_by_role("link")).to_have_count(0)
    fits(page, view)
    page.goto(f"/clients/{clinic.pk}/")
    expect(page.get_by_role("region", name=re.compile("^Animals"))).to_contain_text("Biscuit")
    expect(page.get_by_role("link", name="Add animal")).to_have_count(0)
    for path in (
        "/animals/new/",
        f"/animals/{animal.pk}/edit/",
        f"/animals/{animal.pk}/identifiers/new/",
    ):
        assert page.goto(path).status == 403, path


@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize("phone", [{"width": 360, "height": 780}, {"width": 430, "height": 900}])
def test_animal_pages_fit_a_phone(page: Page, demo, phone, scheme):
    from animals.models import Animal

    animal = Animal.objects.filter(name="Pepper").get()
    identifier = animal.identifiers.order_by("pk").first()
    page.set_viewport_size(phone)
    page.emulate_media(color_scheme=scheme)
    problems = []
    sign_in(page, "demo_client_services", demo.password)
    for url in (
        "/animals/",
        f"/animals/{animal.pk}/",
        f"/animals/{animal.pk}/edit/",
        f"/animals/{animal.pk}/identifiers/new/",
        f"/animals/{animal.pk}/identifiers/{identifier.pk}/",
        f"/animals/new/?client={animal.client_id}",
        f"/clients/{animal.client_id}/",
    ):
        page.goto(url)
        expect(page.get_by_role("heading", level=1).first).to_be_visible()
        check(page, url, problems)
    assert not problems, "\n".join(problems)


def page_today():
    from django.utils import timezone

    return timezone.localdate()
