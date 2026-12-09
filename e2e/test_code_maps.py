"""Code maps: a supervisor adds, refuses an overlap, ends and imports maps; the page of what is not
yet mapped leads to a prefilled form; a role that only reads sees no controls to change them. The
pages are checked at a desktop and a phone width in both themes (the `view` fixture).

Only invented codes are used (EX-0001 in a system named "Example terms")."""

import re
from datetime import timedelta

import pytest
from conftest import DESKTOP, View
from helpers import contrast_failures, field, native_select, pick, sign_in, theme_samples
from playwright.sync_api import Page, expect
from test_catalog import no_sideways_scroll, open_catalog, submit

pytestmark = pytest.mark.django_db(transaction=True)

SYSTEM = "Example terms"
LICENCE = "The product ships no codes of any external terminology."
DEMO_MARK = "Demonstration value"
CONTROLS = ("New map", "Correct or end")
# On a phone a cell is announced with the label it carries ("Local code CAT").
LOCAL_CAT = re.compile(r"^(Local code )?CAT$")
LOCAL_DOG = re.compile(r"^(Local code )?DOG$")
HEADER = "kind,local_code,system,code,display,release,valid_from,valid_to,note\r\n"


def laboratory_day():
    from terminology.services import today

    return today()


def set_system(dialog, text: str):
    """Type a code system into its suggestion field and leave it: the text is what is kept."""
    box = field(dialog, "Code system")
    box.fill(text)
    box.press("Tab")


def set_day(dialog, label: str, day):
    box = field(dialog, label)
    box.fill(day.isoformat())
    box.press("Tab")
    expect(native_select(box)).to_have_value(day.isoformat())


def fill_map(dialog, *, kind, local, system, code, display, release, first_day=None):
    pick(field(dialog, "Kind of record"), label=kind)
    field(dialog, "Local code").fill(local)
    set_system(dialog, system)
    field(
        dialog,
        "Code",
    ).fill(code)
    field(dialog, "Display text").fill(display)
    field(dialog, "Release").fill(release)
    if first_day is not None:
        set_day(dialog, "In use from", first_day)


def open_new_map(page: Page):
    dialog = page.locator("#vr-form-dialog")
    page.get_by_role("link", name="New map").first.click()
    expect(dialog).to_be_visible()
    expect(dialog.locator("#vr-form-title")).to_have_text("New code map")
    return dialog


def discard(page: Page, dialog):
    """Close a form dialog that holds typing, choosing to discard it."""
    dialog.locator("[data-vr-form-close]").click()
    page.get_by_role("dialog", name="Discard unsaved changes?").get_by_role(
        "button", name="Discard changes", exact=True
    ).click()
    expect(dialog).to_be_hidden()


def csv_file(*rows: str, name="maps.csv") -> dict:
    return {
        "name": name,
        "mimeType": "text/csv",
        "buffer": (HEADER + "".join(f"{row}\r\n" for row in rows)).encode(),
    }


def preview_file(page: Page, upload: dict):
    page.locator("input[type=file]").set_input_files(upload)
    page.get_by_role("button", name="Preview", exact=True).click()
    expect(page.get_by_role("region", name="Preview")).to_be_visible()


def test_supervisor_keeps_code_maps(page: Page, demo):
    from terminology.models import CodeMap

    today = laboratory_day()
    tomorrow = today + timedelta(days=1)
    sign_in(page, "demo_supervisor", demo.password)
    open_catalog(page, View(DESKTOP, "light"), "Code maps")
    expect(page.get_by_text(LICENCE)).to_be_visible()

    # 1. A map for a species: the page shows its facts, the record it points at and its history.
    dialog = open_new_map(page)
    expect(field(dialog, "In use from")).to_have_value(today.isoformat())
    fill_map(
        dialog,
        kind="Species",
        local="DOG",
        system=SYSTEM,
        code="EX-0001",
        display="Example dog term",
        release="Example release 1",
    )
    submit(page, "Add map")
    expect(page.get_by_role("heading", level=1, name=f"DOG in {SYSTEM}")).to_be_visible()
    expect(page.get_by_text(f"DOG mapped to EX-0001 in {SYSTEM}.")).to_be_visible()
    first = CodeMap.objects.get(code="EX-0001")
    assert (first.local_kind, first.local_code, first.system) == ("species", "DOG", SYSTEM)
    assert first.valid_from == today and first.valid_to is None and not first.is_demo
    laboratory = page.get_by_role("region", name="Laboratory record")
    expect(laboratory).to_contain_text("Species")
    expect(laboratory.get_by_role("link", name="Dog", exact=True)).to_have_attribute(
        "href", re.compile(r"/species/\d+/$")
    )
    code = page.get_by_role("region", name="External code")
    for text in (SYSTEM, "EX-0001", "Example dog term", "Example release 1", today.isoformat()):
        expect(code).to_contain_text(text)
    expect(code).to_contain_text("No end")
    expect(code).to_contain_text(LICENCE)
    expect(page.get_by_text("In use", exact=True).first).to_be_visible()
    expect(page.get_by_text(DEMO_MARK)).to_have_count(0)
    history = page.get_by_role("region", name=re.compile("History"))
    expect(history).to_contain_text("Map added")
    first_url = page.url

    # 2. A second map of the same record and system from a day that overlaps is refused; the
    # typed values stay in the form. The system is the same one written with other capitals.
    page.goto("/code-maps/")
    dialog = open_new_map(page)
    fill_map(
        dialog,
        kind="Species",
        local="DOG",
        system=SYSTEM.lower(),
        code="EX-0002",
        display="Another example dog term",
        release="Example release 2",
        first_day=tomorrow,
    )
    dialog.get_by_role("button", name="Add map", exact=True).click()
    expect(dialog).to_contain_text(f"already has a map in {SYSTEM} in use on some of these days")
    expect(dialog).to_contain_text("End that map first, or choose other days.")
    expect(dialog).to_be_visible()
    expect(field(dialog, "Code")).to_have_value("EX-0002")
    expect(field(dialog, "Local code")).to_have_value("DOG")
    expect(field(dialog, "Display text")).to_have_value("Another example dog term")
    expect(field(dialog, "Release")).to_have_value("Example release 2")
    expect(native_select(field(dialog, "Kind of record"))).to_have_value("species")
    expect(native_select(field(dialog, "Code system"))).to_have_value(SYSTEM.lower())
    expect(native_select(field(dialog, "In use from"))).to_have_value(tomorrow.isoformat())
    assert not CodeMap.objects.filter(code="EX-0002").exists()
    discard(page, dialog)

    # 3. End the first map with a reason: the end shows and the history records the change. (A
    # map whose first day is today cannot end today: it would never have been in use.)
    page.goto(first_url)
    page.get_by_role("link", name="Correct or end").click()
    dialog = page.locator("#vr-form-dialog")
    expect(dialog).to_be_visible()
    expect(field(dialog, "Code")).to_have_value("EX-0001")
    dialog.get_by_role("button", name="Save changes", exact=True).click()
    expect(dialog).to_be_visible()  # a change needs its reason
    set_day(dialog, "Ends on", tomorrow)
    field(dialog, "Reason for change").fill("The laboratory moves to the next release")
    submit(page, "Save changes")
    expect(page.get_by_text("Changes recorded with their reason.")).to_be_visible()
    first.refresh_from_db()
    assert first.valid_to == tomorrow and first.revision == 2
    expect(page.get_by_role("region", name="External code")).to_contain_text(tomorrow.isoformat())
    history = page.get_by_role("region", name=re.compile("History"))
    expect(history).to_contain_text("Map changed")
    expect(history).to_contain_text("The laboratory moves to the next release")
    expect(history).to_contain_text(tomorrow.isoformat())

    # The follow-up map from the day the first one ends is accepted and lists the first one.
    page.goto("/code-maps/")
    dialog = open_new_map(page)
    fill_map(
        dialog,
        kind="Species",
        local="DOG",
        system=SYSTEM,
        code="EX-0002",
        display="Another example dog term",
        release="Example release 2",
        first_day=tomorrow,
    )
    submit(page, "Add map")
    expect(page.get_by_role("heading", level=1, name=f"DOG in {SYSTEM}")).to_be_visible()
    expect(page.get_by_text("Not yet in use").first).to_be_visible()
    others = page.get_by_role("region", name=re.compile("^Other maps of this record"))
    expect(others.get_by_role("link", name="EX-0001")).to_be_visible()

    # An ended map reads Ended on the list (the demonstration lays one earlier map of a horse).
    page.goto("/code-maps/?status=ended")
    rows = page.locator("table.vr-table tbody tr")
    expect(rows.filter(has_text="HORSE")).to_have_count(1)
    expect(rows.filter(has_text="Ended")).to_have_count(1)

    # 4. Not yet mapped: the dog has a map in the system, a cat does not; its Map link prefills.
    page.goto("/code-maps/")
    page.get_by_role("link", name="Not yet mapped", exact=True).first.click()
    expect(page.get_by_role("heading", level=1, name="Not yet mapped")).to_be_visible()
    pick(field(page, "Kind of record"), label="Species")
    set_system(page, SYSTEM)
    page.get_by_role("button", name="Show records", exact=True).click()
    unmapped = page.get_by_role("region", name=re.compile("^Not yet mapped"))
    expect(unmapped.locator("tbody tr").first).to_be_visible()
    expect(unmapped.get_by_role("cell", name=LOCAL_CAT)).to_be_visible()
    expect(unmapped.get_by_role("cell", name=LOCAL_DOG)).to_have_count(0)
    unmapped.get_by_role("link", name=re.compile(r"^Map\s+Cat$")).click()
    dialog = page.locator("#vr-form-dialog")
    expect(dialog).to_be_visible()
    expect(native_select(field(dialog, "Kind of record"))).to_have_value("species")
    expect(field(dialog, "Local code")).to_have_value("CAT")
    expect(native_select(field(dialog, "Code system"))).to_have_value(SYSTEM)
    expect(field(dialog, "In use from")).to_have_value(today.isoformat())
    dialog.get_by_role("link", name="Cancel", exact=True).click()
    expect(dialog).to_be_hidden()

    # 5. Import: a file with a refused row is previewed with its reason and cannot be imported.
    page.goto("/code-maps/")
    page.get_by_role("link", name=re.compile(r"^Import")).click()
    expect(page.get_by_role("heading", level=1, name="Import code maps")).to_be_visible()
    good_cat = f"species,CAT,{SYSTEM},EX-0101,Example cat term,Example release 1,{today},,"
    good_cattle = f"species,CATTLE,{SYSTEM},EX-0102,Example cattle term,Example release 1,{today},,"
    bad = f"species,HORSE,{SYSTEM},EX-0103,Example horse term,Example release 1,31/12/2026,,"
    preview_file(page, csv_file(good_cat, bad))
    expect(page.get_by_text("1 of 2 rows cannot be imported, so nothing will be.")).to_be_visible()
    refused = page.locator("table.vr-table tbody tr").filter(has_text="Refused")
    expect(refused).to_have_count(1)
    expect(refused).to_contain_text("is not a date written as YYYY-MM-DD")
    expect(refused).to_contain_text("EX-0103")
    expect(page.get_by_role("button", name="Import maps")).to_have_count(0)
    assert not CodeMap.objects.filter(code__startswith="EX-01").exists()

    # The corrected file is previewed as maps to add, and the import adds them all.
    preview_file(page, csv_file(good_cat, good_cattle, name="corrected.csv"))
    expect(page.get_by_text("2 maps will be added.")).to_be_visible()
    expect(page.locator("table.vr-table tbody tr").filter(has_text="Will be added")).to_have_count(
        2
    )
    assert not CodeMap.objects.filter(code__startswith="EX-01").exists()
    page.get_by_role("button", name="Import maps", exact=True).click()
    expect(page.get_by_role("heading", level=1, name="Code maps")).to_be_visible()
    expect(page.get_by_text("2 code maps imported.")).to_be_visible()
    rows = page.locator("table.vr-table tbody tr")
    expect(rows.filter(has_text="EX-0101")).to_have_count(1)
    expect(rows.filter(has_text="EX-0102")).to_have_count(1)
    assert CodeMap.objects.filter(code__in=["EX-0101", "EX-0102"], system=SYSTEM).count() == 2
    assert page.console_errors == []


def test_the_demonstration_maps_carry_their_mark(page: Page, demo):
    """Rule 24: whatever the demonstration invented is marked wherever it is shown."""
    from terminology.models import CodeMap

    sign_in(page, "demo_supervisor", demo.password)
    page.goto("/code-maps/")
    rows = page.locator("table.vr-table tbody tr")
    dog = rows.filter(has_text="DEMO-SP-0001")
    expect(dog).to_have_count(1)
    expect(dog).to_contain_text(DEMO_MARK)
    assert CodeMap.objects.get(code="DEMO-SP-0001").is_demo
    dog.get_by_role("link", name="DOG").click()
    expect(page.get_by_role("heading", level=1, name=re.compile("^DOG in "))).to_be_visible()
    expect(page.get_by_text(DEMO_MARK).first).to_be_visible()
    expect(
        page.get_by_text("code system and code are invented for the demonstration")
    ).to_be_visible()
    # The earlier horse map of the same record lists its sibling with the mark as well.
    page.goto("/code-maps/?q=HORSE")
    page.locator("table.vr-table tbody").get_by_role("link", name="HORSE").first.click()
    others = page.get_by_role("region", name=re.compile("^Other maps of this record"))
    expect(others).to_contain_text(DEMO_MARK)
    assert page.console_errors == []


def test_a_role_that_only_reads_sees_no_controls_to_change(page: Page, demo, view: View):
    from terminology.models import CodeMap

    sign_in(page, "demo_technologist", demo.password)
    open_catalog(page, view, "Code maps")
    expect(page.get_by_text(LICENCE)).to_be_visible()
    expect(page.locator("table.vr-table tbody tr").first).to_be_visible()
    expect(page.get_by_role("link", name="Not yet mapped", exact=True).first).to_be_visible()
    for label in (*CONTROLS, "Import"):
        expect(page.get_by_role("link", name=re.compile(rf"^{label}"))).to_have_count(0)
    page.locator("table.vr-table tbody").get_by_role("link", name="DOG").first.click()
    expect(page.get_by_role("heading", level=1, name=re.compile("^DOG in "))).to_be_visible()
    expect(page.get_by_role("region", name="External code")).to_be_visible()
    expect(page.get_by_role("region", name=re.compile("History"))).to_be_visible()
    for label in CONTROLS:
        expect(page.get_by_role("link", name=label)).to_have_count(0)
    no_sideways_scroll(page, view)

    # Not yet mapped lists records but offers no Map link.
    page.goto("/code-maps/not-yet-mapped/?kind=species&system=Example+terms")
    expect(page.get_by_role("cell", name=LOCAL_CAT)).to_be_visible()
    expect(page.get_by_role("link", name=re.compile(r"^Map\s"))).to_have_count(0)

    pk = CodeMap.objects.first().pk
    for path in (
        "/code-maps/new/",
        f"/code-maps/{pk}/edit/",
        "/code-maps/import/",
        "/code-maps/import/template.csv",
    ):
        assert page.goto(path).status == 403, path


def test_code_map_pages_fit_every_view(page: Page, demo, view: View):
    """The list, a map, the form, the not-yet-mapped page and the import page: no sideways
    scrolling at a desktop or a phone width, and legible in both themes."""
    from terminology.models import CodeMap

    sign_in(page, "demo_supervisor", demo.password)
    pk = CodeMap.objects.get(code="DEMO-SP-0001").pk
    failures = []

    open_catalog(page, view, "Code maps")
    expect(page.locator("table.vr-table tbody tr").first).to_be_visible()
    no_sideways_scroll(page, view)
    failures += contrast_failures(theme_samples(page))

    page.goto(f"/code-maps/{pk}/")
    expect(page.get_by_role("heading", level=1, name=re.compile("^DOG in "))).to_be_visible()
    no_sideways_scroll(page, view)
    failures += contrast_failures(theme_samples(page))

    page.goto("/code-maps/not-yet-mapped/?kind=species&system=Example+terms")
    expect(page.get_by_role("cell", name=LOCAL_CAT)).to_be_visible()
    no_sideways_scroll(page, view)
    failures += contrast_failures(theme_samples(page))

    page.goto("/code-maps/import/")
    preview_file(
        page, csv_file(f"species,CAT,{SYSTEM},EX-0101,,,31/12/2026,,", f"bad,,{SYSTEM},,,,,,")
    )
    no_sideways_scroll(page, view)
    failures += contrast_failures(theme_samples(page))

    page.goto("/code-maps/new/")
    dialog = page.locator("#vr-form-dialog")
    expect(dialog).to_be_visible()
    no_sideways_scroll(page, view)
    failures += contrast_failures(theme_samples(page))
    assert page.console_errors == []
    assert not failures, "\n".join(dict.fromkeys(failures))
