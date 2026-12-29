"""Specimen labels: client services prints an accession's labels (choosing specimens and copies, the
PDF itself, earlier prints), a rejected specimen takes no label, a refused print keeps what was
typed, a specimen's own page opens the labels page with that specimen chosen, anyone on staff finds
a specimen by typing or scanning its identifier (the text is looked up, never followed), and a
supervisor sets the label size. Run at a desktop and a phone width in both themes where a person
does the work (the `view` fixture).

The camera cannot be driven in the test browser (it has no BarcodeDetector and no camera): the
Scan page is checked there as it is where the browser cannot read codes, and static/js/scan.js is
run against a stand-in detector and camera in the last tests."""

import json
import re
from urllib.parse import urlsplit

import pypdfium2
import pytest
from conftest import View
from helpers import field, sign_in
from playwright.sync_api import Page, expect

# Ruled (26): seeded as before result entry; the mark runs before the demo fixture seeds.
pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.usefixtures("seed_before_results"),
]

NOT_FOUND = "No specimen has this identifier"
REASON = "The label stock changed to the narrower roll."


def fits(page: Page, view: View) -> None:
    assert page.evaluate("document.documentElement.scrollWidth") <= view.viewport["width"]


def accession_named(reference: str):
    from accessions.models import Accession

    return Accession.objects.get(client_reference=reference, status="received")


def specimens_of(accession):
    return list(accession.specimens.order_by("pk"))


def open_labels(page: Page, accession) -> None:
    page.goto(f"/labels/accessions/{accession.pk}/")
    expect(
        page.get_by_role("heading", level=1, name=f"Labels for {accession.number}")
    ).to_be_visible()


def specimen_rows(page: Page):
    return page.get_by_role("region", name=re.compile("^Specimens")).locator("tbody tr")


def earlier_prints(page: Page):
    panel = page.get_by_role("region", name=re.compile("^Earlier prints"))
    return panel, panel.locator("tbody tr")


def pick_box(page: Page, specimen):
    return page.locator(f"#label-pick-{specimen.code}")


def pdf_pages(data: bytes) -> int:
    assert data.startswith(b"%PDF"), data[:20]
    document = pypdfium2.PdfDocument(data)
    try:
        return len(document)
    finally:
        document.close()


def print_and_capture(page: Page) -> tuple[bytes, dict]:
    """Press Print labels and return the PDF the browser received and the response's headers. A
    headless browser has no PDF viewer: an inline PDF becomes a download."""
    with (
        page.expect_response(
            lambda r: r.request.method == "POST" and "/labels/accessions/" in r.url
        ) as sent,
        page.expect_download() as download,
    ):
        page.get_by_role("button", name="Print labels", exact=True).click()
    path = download.value.path()
    with open(path, "rb") as handle:
        return handle.read(), sent.value.headers


def test_client_services_prints_chosen_specimens_and_the_print_is_recorded(
    page: Page, demo, view: View
):
    from labels.models import LabelPrint
    from labels.selectors import print_counts

    accession = accession_named("CAH-8821")
    serum, urine = specimens_of(accession)
    before = print_counts([serum.pk, urine.pk])
    assert serum.pk in before and urine.pk in before  # the demonstration printed both
    prints_before = LabelPrint.objects.filter(accession=accession).count()
    sign_in(page, "demo_client_services", demo.password)
    page.goto(f"/accessions/{accession.pk}/")
    expect(page.get_by_role("heading", level=1, name=accession.number)).to_be_visible()
    panel = page.get_by_role("region", name=re.compile("^Specimens"))
    expect(page.get_by_role("link", name="Print labels", exact=True)).to_have_count(1)
    panel.get_by_role("link", name="Print labels", exact=True).click()
    expect(page).to_have_url(re.compile(rf"/labels/accessions/{accession.pk}/$"))
    expect(
        page.get_by_role("heading", level=1, name=f"Labels for {accession.number}")
    ).to_be_visible()
    expect(page.get_by_text("Label size 50.8 × 25.4 mm")).to_be_visible()

    # Each specimen with what its label says and how often it was printed; none ticked to begin
    # with (a person ticks what is printed), and the heading's box ticks them all.
    rows = specimen_rows(page)
    expect(rows).to_have_count(2)
    for specimen in (serum, urine):
        row = rows.filter(has_text=specimen.code)
        times, labels, _last = before[specimen.pk]
        expect(row).to_contain_text(specimen.specimen_type.name)
        expect(row).to_contain_text(specimen.subject.animal.number)
        expect(row).to_contain_text(
            f"{times} time{'s' if times != 1 else ''}, {labels} label{'s' if labels != 1 else ''}"
        )
        expect(pick_box(page, specimen)).not_to_be_checked()
    expect(page.get_by_text("tick the specimens again")).to_be_visible()
    _prints, prints = earlier_prints(page)
    expect(prints).to_have_count(prints_before)
    fits(page, view)

    page.get_by_label("Select all specimens that take a label", exact=True).check()
    for specimen in (serum, urine):
        expect(pick_box(page, specimen)).to_be_checked()
    pick_box(page, urine).uncheck()
    field(page, "Copies of each label").fill("2")
    fits(page, view)
    data, headers = print_and_capture(page)
    assert headers["content-type"].startswith("application/pdf")
    assert pdf_pages(data) == 2  # one specimen ticked, two copies

    # The print is recorded: in Earlier prints, and the ticked specimen's counts go up.
    page.reload()
    expect(
        page.get_by_role("heading", level=1, name=f"Labels for {accession.number}")
    ).to_be_visible()
    _prints, prints = earlier_prints(page)
    expect(prints).to_have_count(prints_before + 1)
    newest = prints.first
    expect(newest).to_contain_text(serum.code)
    expect(newest).not_to_contain_text(urine.code)
    expect(newest).to_contain_text("Demo Client services")
    expect(newest).to_contain_text("50.8 × 25.4 mm")
    expect(newest.locator("td").nth(2)).to_have_text("2")
    after = print_counts([serum.pk, urine.pk])
    assert after[serum.pk][:2] == (before[serum.pk][0] + 1, before[serum.pk][1] + 2)
    assert after[urine.pk][:2] == before[urine.pk][:2]
    times, labels, _last = after[serum.pk]
    expect(specimen_rows(page).filter(has_text=serum.code)).to_contain_text(
        f"{times} times, {labels} labels"
    )
    fits(page, view)
    assert page.console_errors == []


def test_printing_every_specimen_gives_a_page_for_each_label(page: Page, demo):
    accession = accession_named("CAH-8821")
    sign_in(page, "demo_technologist", demo.password)
    open_labels(page, accession)
    field(page, "Copies of each label").fill("3")
    page.get_by_label("Select all specimens that take a label", exact=True).check()
    data, headers = print_and_capture(page)
    assert headers["content-type"].startswith("application/pdf")
    assert pdf_pages(data) == 6  # two specimens, three copies each


def test_a_rejected_specimen_takes_no_label_and_a_refused_print_keeps_what_was_typed(
    page: Page, demo, view: View
):
    from accessions.specimen_models import Decision
    from labels.models import LabelPrint

    accession = accession_named("AMB-2207")
    specimens = specimens_of(accession)
    rejected = next(s for s in specimens if s.decision == Decision.REJECTED)
    taken = [s for s in specimens if s.pk != rejected.pk]
    assert taken
    prints_before = LabelPrint.objects.filter(accession=accession).count()
    sign_in(page, "demo_client_services", demo.password)
    open_labels(page, accession)
    row = specimen_rows(page).filter(has_text=rejected.code)
    expect(row).to_contain_text("No label")
    expect(row).to_contain_text("Rejected")
    checkbox = page.get_by_label(f"No label for {rejected.display_code}", exact=True)
    expect(checkbox).to_be_disabled()
    for specimen in taken:
        expect(pick_box(page, specimen)).not_to_be_checked()
    fits(page, view)

    # Nothing ticked: refused with the copies as typed, and nothing printed.
    field(page, "Copies of each label").fill("4")
    page.get_by_role("button", name="Print labels", exact=True).click()
    expect(page.get_by_text("Choose at least one specimen.").first).to_be_visible()
    expect(page.get_by_role("alert").first).to_be_visible()
    expect(field(page, "Copies of each label")).to_have_value("4")
    for specimen in taken:
        expect(pick_box(page, specimen)).not_to_be_checked()
    expect(page.get_by_label(f"No label for {rejected.display_code}", exact=True)).to_be_disabled()
    expect(
        page.get_by_role("heading", level=1, name=f"Labels for {accession.number}")
    ).to_be_visible()
    fits(page, view)
    assert LabelPrint.objects.filter(accession=accession).count() == prints_before

    # A copies number out of range is refused the same way, the ticks kept.
    pick_box(page, taken[0]).check()
    field(page, "Copies of each label").fill("0")
    page.get_by_role("button", name="Print labels", exact=True).click()
    expect(page.get_by_text("Give a number of copies from 1 to").first).to_be_visible()
    expect(pick_box(page, taken[0])).to_be_checked()
    assert LabelPrint.objects.filter(accession=accession).count() == prints_before

    # Corrected, it prints: the rejected specimen is not in the PDF.
    field(page, "Copies of each label").fill("1")
    data, headers = print_and_capture(page)
    assert headers["content-type"].startswith("application/pdf")
    assert pdf_pages(data) == 1
    assert LabelPrint.objects.filter(accession=accession).count() == prints_before + 1
    assert page.console_errors == []


def test_a_specimen_that_takes_no_label_has_an_unchecked_disabled_box(page: Page, demo):
    from accessions.specimen_models import Decision

    accession = accession_named("AMB-2207")
    rejected = next(s for s in specimens_of(accession) if s.decision == Decision.REJECTED)
    sign_in(page, "demo_client_services", demo.password)
    open_labels(page, accession)
    checkbox = page.get_by_label(f"No label for {rejected.display_code}", exact=True)
    expect(checkbox).to_be_disabled()
    expect(checkbox).not_to_be_checked()


def test_print_labels_from_a_specimen_opens_the_labels_page_with_its_row_marked_nothing_ticked(
    page: Page, demo, view: View
):
    accession = accession_named("CAH-8821")
    serum, urine = specimens_of(accession)
    sign_in(page, "demo_client_services", demo.password)
    page.goto(f"/accessions/specimens/{urine.pk}/")
    expect(page.get_by_role("heading", level=1, name=urine.code)).to_be_visible()
    page.get_by_role("link", name="Print labels", exact=True).click()
    expect(page).to_have_url(
        re.compile(rf"/labels/accessions/{accession.pk}/\?specimen={urine.pk}$")
    )
    expect(specimen_rows(page).filter(has_text=urine.code)).to_have_attribute(
        "aria-current", "true"
    )
    expect(pick_box(page, urine)).not_to_be_checked()
    expect(pick_box(page, serum)).not_to_be_checked()
    fits(page, view)
    pick_box(page, urine).check()
    data, _headers = print_and_capture(page)
    assert pdf_pages(data) == 1
    assert page.console_errors == []


def open_scan_from_menu(page: Page, view: View) -> None:
    page.goto("/")
    expect(page.get_by_role("heading", level=1, name="Dashboard")).to_be_visible()
    if view.phone:
        page.get_by_role("button", name="Menu", exact=True).click()
    nav = page.locator("#vr-nav")
    expect(nav).to_be_visible()
    nav.get_by_role("link", name="Scan a specimen", exact=True).click()
    expect(page.get_by_role("heading", level=1, name="Scan a specimen")).to_be_visible()


def test_typing_an_identifier_shows_the_specimen_and_anything_else_is_not_found(
    page: Page, demo, view: View
):
    accession = accession_named("CAH-8821")
    specimen = specimens_of(accession)[0]
    requested = []
    page.on("request", lambda request: requested.append(request.url))
    # Chromium on some systems has a BarcodeDetector; this journey is about one that has none.
    page.add_init_script("delete window.BarcodeDetector;")
    sign_in(page, "demo_client_services", demo.password)
    open_scan_from_menu(page, view)
    origin = urlsplit(page.url)
    scan_path = origin.path
    box = field(page, "Specimen identifier")
    expect(box).to_be_focused()
    fits(page, view)

    # A browser with no barcode detection says so plainly, and offers no camera.
    assert page.evaluate("'BarcodeDetector' in window") is False
    expect(page.locator("[data-scan-status]")).to_have_text(
        "This browser cannot read codes with the camera."
    )
    expect(page.locator("[data-scan-start]")).to_be_hidden()
    expect(page.get_by_role("button", name="Use the camera")).to_have_count(0)

    # An identifier nobody has, and an address: the same answer, on our own page. Each answer is a
    # card of its own on top of the earlier ones, so wait for that card.
    cards = page.locator("[data-scan-card]")
    for answers, text in enumerate(("ZZZ-9999-9", "https://example.invalid/x"), start=1):
        field(page, "Specimen identifier").fill(text)
        field(page, "Specimen identifier").press("Enter")
        expect(cards).to_have_count(answers)
        expect(cards.first).to_contain_text(text)
        expect(cards.first).to_contain_text(NOT_FOUND)
        now = urlsplit(page.url)
        assert (now.scheme, now.netloc, now.path) == (origin.scheme, origin.netloc, scan_path)
        expect(page.get_by_role("heading", level=1, name="Scan a specimen")).to_be_visible()
        expect(field(page, "Specimen identifier")).to_have_value(text)
        fits(page, view)

    # The identifier typed with spaces around it, as a scanner or a keyboard may leave it: the
    # specimen shows as a card on top of the recent scans, and the box is ready for the next one.
    field(page, "Specimen identifier").fill(f"   {specimen.code}  ")
    field(page, "Specimen identifier").press("Enter")
    expect(cards.first).to_contain_text(specimen.code)
    expect(cards.first.get_by_role("link", name="Open specimen")).to_be_visible()
    expect(field(page, "Specimen identifier")).to_have_value("")
    expect(field(page, "Specimen identifier")).to_be_focused()
    assert urlsplit(page.url).path == scan_path
    fits(page, view)

    # The next tube goes on top; the earlier ones stay below while the page is open.
    other = specimens_of(accession)[-1]
    field(page, "Specimen identifier").fill(other.code)
    field(page, "Specimen identifier").press("Enter")
    expect(cards).to_have_count(4)  # two not found, two specimens
    expect(cards.first).to_contain_text(other.code)
    expect(cards.nth(1)).to_contain_text(specimen.code)
    expect(page.locator("#scan-not-found")).to_have_count(0)
    fits(page, view)

    cards.nth(1).get_by_role("link", name="Open specimen").click()
    expect(page).to_have_url(re.compile(rf"/accessions/specimens/{specimen.pk}/$"))
    expect(page.get_by_role("heading", level=1, name=specimen.code)).to_be_visible()
    assert {urlsplit(url).netloc for url in requested} == {origin.netloc}, requested
    assert page.console_errors == []


def test_a_microchip_scanned_names_the_animal_and_its_open_specimens(page: Page, demo, view: View):
    from animals.models import AnimalIdentifier

    chip = AnimalIdentifier.objects.select_related("animal").get(
        animal__name="Biscuit", scheme="microchip", is_active=True
    )
    page.add_init_script("delete window.BarcodeDetector;")
    sign_in(page, "demo_technologist", demo.password)
    page.goto("/labels/scan/")
    field(page, "Specimen identifier").fill(chip.value.replace(" ", ""))
    field(page, "Specimen identifier").press("Enter")
    card = page.locator("[data-scan-card]").first
    expect(card).to_contain_text("Not a specimen identifier")
    expect(card).to_contain_text(f"Microchip {chip.value}")
    expect(card.get_by_role("link", name="Biscuit")).to_be_visible()
    # The text stays, selected, so the next scan replaces it.
    expect(field(page, "Specimen identifier")).to_be_focused()
    fits(page, view)
    card.get_by_role("link", name="Biscuit").click()
    expect(page.get_by_role("heading", level=1, name=re.compile("Biscuit"))).to_be_visible()
    assert page.console_errors == []


def test_the_scan_page_lets_the_browser_use_the_camera_only_for_itself(page: Page, demo):
    sign_in(page, "demo_technologist", demo.password)
    response = page.goto("/labels/scan/")
    assert response.status == 200
    policy = response.headers["permissions-policy"]
    assert "camera=(self)" in policy
    assert "camera=()" not in policy
    # The other pages keep the camera off.
    other = page.goto("/labels/size/")
    assert other.status == 403
    assert "camera=()" in page.goto("/clients/").headers["permissions-policy"]


def stand_in_camera(identifier: str) -> str:
    """A BarcodeDetector that reads `identifier` and a camera that is a canvas stream: what a
    browser with a camera supplies to static/js/scan.js."""
    return """(() => {
        const text = IDENTIFIER;
        window.BarcodeDetector = class {
            static getSupportedFormats() { return Promise.resolve(['code_128', 'qr_code']); }
            constructor(options) { window.__detectorFormats = options.formats; }
            detect() { return Promise.resolve([{rawValue: text}]); }
        };
        const media = navigator.mediaDevices || {};
        const canvas = document.createElement('canvas');
        canvas.width = 32; canvas.height = 32;
        const context = canvas.getContext('2d');
        let shade = 0;
        // A stream only plays once it delivers frames: keep painting.
        setInterval(() => { shade = (shade + 40) % 256; context.fillStyle = `rgb(${shade},0,0)`;
            context.fillRect(0, 0, 32, 32); }, 50);
        media.getUserMedia = () => Promise.resolve(canvas.captureStream(5));
        if (!navigator.mediaDevices) {
            Object.defineProperty(navigator, 'mediaDevices', {value: media});
        }
    })();""".replace("IDENTIFIER", json.dumps(identifier))


def test_a_code_read_by_the_camera_is_looked_up_like_typed_text(page: Page, demo):
    accession = accession_named("CAH-8821")
    specimen = specimens_of(accession)[0]
    page.add_init_script(stand_in_camera(f"  {specimen.code}\n"))
    sign_in(page, "demo_client_services", demo.password)
    page.goto("/labels/scan/")
    expect(page.locator("[data-scan-status]")).to_have_text(
        "This browser can read the label's codes with the camera."
    )
    assert page.evaluate("window.__detectorFormats") == ["code_128", "qr_code"]
    page.get_by_role("button", name="Use the camera").click()
    card = page.locator("[data-scan-card]").first
    expect(card).to_contain_text(specimen.code)
    assert urlsplit(page.url).path == "/labels/scan/"
    card.get_by_role("link", name="Open specimen").click()
    expect(page).to_have_url(re.compile(rf"/accessions/specimens/{specimen.pk}/$"))
    expect(page.get_by_role("heading", level=1, name=specimen.code)).to_be_visible()
    assert page.console_errors == []


def test_an_address_read_by_the_camera_is_not_followed(page: Page, demo):
    hostile = "https://example.invalid/x"
    page.add_init_script(stand_in_camera(hostile))
    requested = []
    page.on("request", lambda request: requested.append(request.url))
    sign_in(page, "demo_client_services", demo.password)
    page.goto("/labels/scan/")
    page.get_by_role("button", name="Use the camera").click()
    expect(page.get_by_text(NOT_FOUND)).to_be_visible()
    assert urlsplit(page.url).path == "/labels/scan/"
    expect(field(page, "Specimen identifier")).to_have_value(hostile)
    assert {urlsplit(url).netloc for url in requested} == {urlsplit(page.url).netloc}, requested


def test_a_supervisor_sets_the_label_size_from_the_setup_menu(page: Page, demo, view: View):
    from labels.services import label_settings

    accession = accession_named("CAH-8821")
    sign_in(page, "demo_supervisor", demo.password)
    page.goto("/")
    expect(page.get_by_role("heading", level=1, name="Dashboard")).to_be_visible()
    if view.phone:
        page.get_by_role("button", name="Menu", exact=True).click()
    page.locator("#vr-nav").get_by_role("link", name="Label size", exact=True).click()
    dialog = page.locator("#vr-form-dialog")
    expect(dialog).to_be_visible()
    expect(dialog.locator("#vr-form-title")).to_have_text("Label size")
    fits(page, view)

    # The reason is needed, and a refused save keeps the sizes as typed.
    field(dialog, "Width (mm)").fill("57")
    field(dialog, "Height (mm)").fill("32")
    dialog.get_by_role("button", name="Save label size", exact=True).click()
    expect(field(dialog, "Reason for change")).to_have_attribute("aria-invalid", "true")
    expect(field(dialog, "Width (mm)")).to_have_value("57")
    expect(field(dialog, "Height (mm)")).to_have_value("32")
    assert label_settings().revision == 1  # the default labels.0001 makes, unchanged
    fits(page, view)

    field(dialog, "Reason for change").fill(REASON)
    dialog.get_by_role("button", name="Save label size", exact=True).click()
    expect(page.get_by_text("Label size saved: 57 × 32 mm.")).to_be_visible()
    saved = label_settings()
    assert (float(saved.width_mm), float(saved.height_mm)) == (57.0, 32.0)

    open_labels(page, accession)
    expect(page.get_by_text("Label size 57 × 32 mm")).to_be_visible()
    fits(page, view)
    assert page.console_errors == []


def test_saving_the_label_size_closes_the_dialog(page: Page, demo):
    sign_in(page, "demo_supervisor", demo.password)
    page.goto("/labels/scan/")
    page.locator("#vr-nav").get_by_role("link", name="Label size", exact=True).click()
    dialog = page.locator("#vr-form-dialog")
    expect(dialog).to_be_visible()
    field(dialog, "Width (mm)").fill("57")
    field(dialog, "Height (mm)").fill("32")
    field(dialog, "Reason for change").fill(REASON)
    dialog.get_by_role("button", name="Save label size", exact=True).click()
    expect(page.get_by_text("Label size saved: 57 × 32 mm.")).to_be_visible()
    expect(dialog).to_be_hidden()


def test_a_new_print_uses_the_label_size_in_force(page: Page, demo):
    from accounts.models import User
    from labels.services import label_settings, update_label_size

    row = label_settings()
    update_label_size(
        actor=User.objects.get(username="demo_supervisor"),
        expected_revision=row.revision,
        width_mm=57,
        height_mm=32,
        reason=REASON,
    )
    accession = accession_named("CAH-8821")
    sign_in(page, "demo_client_services", demo.password)
    open_labels(page, accession)
    page.get_by_label("Select all specimens that take a label", exact=True).check()
    data, _headers = print_and_capture(page)
    document = pypdfium2.PdfDocument(data)
    try:
        width, height = document[0].get_size()
    finally:
        document.close()
    assert (round(width / 72 * 25.4), round(height / 72 * 25.4)) == (57, 32)
    page.reload()
    _panel, prints = earlier_prints(page)
    expect(prints.first).to_contain_text("57 × 32 mm")
