"""One signed correction, independent re-review, release and portal history on a fresh demo."""

import json
import re

import pytest
from conftest import View
from helpers import contrast_failures, field, sign_in, sign_out, theme_samples
from playwright.sync_api import Page, expect
from test_phone_layout import check
from test_reports import accession_named, fits, open_accession, reports_panel, theme_is, versions_of

pytestmark = pytest.mark.django_db(transaction=True)

WHY = "The clinic confirmed the reference and a reading were transcribed incorrectly."
REFERENCE = "CAH-8904-B"


def intact_word(region):
    """The word Replaced must stay together even on the narrowest supported phone."""
    label = region.get_by_text("Replaced", exact=True).first
    expect(label).to_be_visible()
    assert label.evaluate("""label => {
        const range = document.createRange();
        const nodes = document.createTreeWalker(label, NodeFilter.SHOW_TEXT);
        while (nodes.nextNode()) {
            const node = nodes.currentNode, offset = node.data.indexOf("Replaced");
            if (offset === -1) continue;
            range.setStart(node, offset);
            range.setEnd(node, offset + "Replaced".length);
            return range.getClientRects().length === 1;
        }
        return false;
    }""")


def was_and_now(page: Page, view: View, base: dict) -> None:
    """What changed pairs each item with what the corrected version printed and what this one
    prints; on a phone each item is a card whose values carry their column's name."""
    changes = page.get_by_role("table", name="What changed")
    expect(changes.get_by_role("columnheader")).to_have_text(
        ["Where", "Field", "Was", "Now", "Kind"]
    )
    reference = changes.get_by_role("row").filter(has_text="Client's reference")
    earlier = base["accession"]["client_reference"] or "Not given"
    expect(reference.get_by_role("cell")).to_have_text(
        ["Client's reference", earlier, REFERENCE, "Detail"]
    )
    reading = changes.get_by_role("row").filter(has_text="(POST)")
    expect(reading.get_by_role("rowheader")).to_contain_text("BILE-ACIDS")
    cells = reading.get_by_role("cell")
    expect(cells.nth(1)).to_contain_text("41.5")
    expect(cells.nth(2)).to_contain_text("41.2")
    expect(cells.nth(3)).to_have_text("Result")
    section = page.locator("section", has=changes).last
    assert section.inner_text().index(WHY) < section.inner_text().index("What changed")
    if view.phone:
        expect(cells.nth(1)).to_have_attribute("data-vr-label", "Was")
        assert reading.evaluate("row => getComputedStyle(row).display") == "block"
        for width in (360, 430):
            page.set_viewport_size({**view.viewport, "width": width})
            assert page.evaluate("document.documentElement.scrollWidth") <= width
        page.set_viewport_size(view.viewport)


def test_a_supervisor_corrects_one_result_and_a_pathologist_releases_an_amendment(
    page: Page, demo, view: View
):
    accession = accession_named("CAH-8904")
    order = accession.orders.get(test__code="BILE-ACIDS")
    _, original = versions_of(accession)
    saved_pdf = bytes(original.pdf)
    sign_in(page, "demo_supervisor", demo.password)
    open_accession(page, accession)
    panel = reports_panel(page)
    intact_word(panel)
    panel.get_by_role("link", name="Open amendment").click()
    dialog = page.locator("#vr-form-dialog")
    expect(dialog).to_be_visible()
    theme_is(page, view)
    fits(page, view)
    expect(dialog).to_contain_text(original.code)
    selected = dialog.get_by_role("checkbox", name="BILE-ACIDS / POST")
    selected.check()
    dialog.get_by_role("button", name="Open amendment").click()
    reason = field(dialog, "Reason for amendment")
    expect(reason).to_have_attribute("aria-invalid", "true")
    expect(selected).to_be_checked()
    reason.fill(WHY)
    field(dialog, "Client's reference").fill(REFERENCE)
    problems = contrast_failures(theme_samples(page))
    if view.phone:
        check(page, "Open amendment", problems)
    assert not problems, problems
    dialog.get_by_role("button", name="Open amendment").click()
    expect(dialog).to_be_hidden()
    expect(panel).to_contain_text(WHY)
    expect(panel.get_by_role("link", name="Open amendment")).to_have_count(0)
    expect(panel.get_by_role("link", name=re.compile("Release report"))).to_have_count(0)
    panel.get_by_role("link", name="BILE-ACIDS / POST").click()
    expect(page).to_have_url(re.compile(rf"/results/orders/{order.pk}/$"))
    expect(page.get_by_role("link", name="Mark complete", exact=True)).to_have_count(0)
    page.get_by_role("link", name="Enter results", exact=True).click()
    expect(dialog).to_be_visible()
    expect(dialog.get_by_role("group", name=re.compile(r" PRE$"))).to_have_count(0)
    reading = field(dialog, "Bile acids, after a meal")
    expect(reading).to_have_value("41.5")
    reading.fill("41.2")
    field(dialog, "Reason for changing saved values").fill("Corrected against the original record.")
    dialog.get_by_role("button", name="Save results", exact=True).click()
    expect(dialog).to_be_hidden()
    page.get_by_role("link", name="Mark complete", exact=True).click()
    expect(dialog).to_be_visible()
    dialog.get_by_role("button", name="Mark complete", exact=True).click()
    expect(dialog).to_be_hidden()
    expect(page.get_by_role("main")).to_contain_text("41.2")
    assert order.results.get(component__code="PRE").revision == 1
    assert order.results.get(component__code="POST").revision == 2
    sign_out(page, who=r"^(Demo |Account)")

    sign_in(page, "demo_pathologist", demo.password)
    page.goto(f"/results/orders/{order.pk}/review/")
    expect(page.get_by_role("main")).to_contain_text(WHY)
    page.get_by_label("Accept the results", exact=True).check()
    page.get_by_role("button", name="Save review", exact=True).click()
    expect(page).to_have_url(re.compile(r"/results/review/$"))
    open_accession(page, accession)
    panel.get_by_role("link", name=re.compile("^Release report")).click()
    expect(page.get_by_role("main")).to_contain_text(f"Amendment to report {original.code}")
    expect(page.get_by_role("main")).to_contain_text("BILE-ACIDS / POST")
    page.get_by_role("button", name="Release report", exact=True).click()
    current = versions_of(accession)[-1]
    assert current.amendment.base == original and current.number == 3
    expect(page).to_have_url(re.compile(rf"/reports/versions/{current.pk}/$"))
    expect(page.get_by_role("main")).to_contain_text(WHY)
    expect(page.get_by_role("main")).to_contain_text("Amendment opened by")
    expect(page.get_by_role("main")).to_contain_text(REFERENCE)
    was_and_now(page, view, json.loads(original.content))
    fits(page, view)
    assert not contrast_failures(theme_samples(page))
    sign_out(page, who=r"^(Demo |Account)")

    sign_in(page, "demo_client", demo.password)
    page.goto(f"/portal/accessions/{accession.pk}/")
    expect(page.get_by_role("main")).to_contain_text("Amended (final)")
    expect(page.get_by_role("main")).to_contain_text(f"Replaced by {current.code}")
    expect(page.get_by_role("main")).to_contain_text(REFERENCE)
    if view.phone:
        for width in (360, 430):
            page.set_viewport_size({**view.viewport, "width": width})
            assert page.evaluate("document.documentElement.scrollWidth") <= width
            intact_word(page.get_by_role("main"))
    with page.expect_download() as download:
        page.get_by_role("link", name=f"PDF of {original.code}", exact=True).click()
    assert download.value.path().read_bytes() == saved_pdf
    assert page.console_errors == []


def test_a_corrected_collection_date_is_marked_as_changing_the_interval_basis(
    page: Page, demo, view: View
):
    """The dairy farm's amended report (reports.seed) is amended again, correcting the collection
    date: the reviewed BVDV PCR is named, as the date it is judged from changes, and its note is
    worked again unchanged. The new version marks the date as changing the interval basis and
    notes the note reads the same in print, on a phone too."""
    import datetime

    from accounts.models import User
    from reports.amendments import open_amendment, proposal
    from reports.seed import _release
    from results.tests.conftest import complete, review

    users = {
        user.username: user
        for user in User.objects.filter(
            username__in=["demo_supervisor", "demo_technologist", "demo_pathologist"]
        )
    }
    accession = accession_named("DF-0912")
    pcr = accession.orders.get(test__code="BVDV-PCR")
    note = pcr.results.get(component__code="BVDV-NOTE")
    open_amendment(
        actor=users["demo_supervisor"],
        accession_id=accession.pk,
        shown=proposal(accession.pk).claim,
        reason="The farm's signed submission gives the day before as the collection date.",
        results=[note.pk],
        details={"collected_on": accession.collected_on - datetime.timedelta(days=1)},
    )
    complete(users["demo_technologist"], pcr)
    review(users["demo_pathologist"], pcr)
    version = _release(users["demo_pathologist"], accession).version

    sign_in(page, "demo_technologist", demo.password)
    page.goto(f"/reports/versions/{version.pk}/")
    changes = page.get_by_role("table", name="What changed")
    dated = (
        changes.get_by_role("row")
        .filter(has=page.get_by_role("rowheader", name=re.compile("^Accession")))
        .filter(has_text="Collection date")
    )
    tag = dated.get_by_text("Changes the interval basis", exact=True)
    expect(tag).to_be_visible()
    expect(dated.get_by_role("cell").nth(1)).to_contain_text(str(accession.collected_on))
    reading = changes.get_by_role("row").filter(has_text="(BVDV-NOTE)")
    expect(reading.get_by_role("cell").nth(2)).to_contain_text("Reads the same in print")
    fits(page, view)
    if view.phone:
        for width in (360, 430):
            page.set_viewport_size({**view.viewport, "width": width})
            assert page.evaluate("document.documentElement.scrollWidth") <= width
            box, card = tag.bounding_box(), dated.bounding_box()
            assert card["x"] >= 0 and box["x"] + box["width"] <= card["x"] + card["width"] + 1
            assert box["x"] + box["width"] <= width
    assert not contrast_failures(theme_samples(page))
    assert page.console_errors == []


def reopened_report():
    """The accession of a released report whose amendment reopened every result it can and has no
    correction yet, so it can still be withdrawn."""
    from accounts.models import User
    from reports.amendments import open_amendment, proposal

    accession = accession_named("CAH-8904")
    shown = proposal(accession.pk)
    open_amendment(
        actor=User.objects.get(username="demo_supervisor"),
        accession_id=accession.pk,
        shown=shown.claim,
        reason="Synthetic request to check the readings again.",
        results=list(shown.candidates),
    )
    return accession.pk


@pytest.mark.parametrize("width", [360, 1366])
def test_reopened_orders_are_readable_to_the_last_code(page: Page, demo, width):
    """The specimen, test and codes of a reopened order wrap inside their box, on the accession,
    where the card would cut off what runs past its edge, and on Withdraw amendment."""
    pk = reopened_report()
    page.set_viewport_size({"width": width, "height": 860})
    sign_in(page, "demo_supervisor", demo.password)
    for address in (f"/accessions/{pk}/", f"/reports/accessions/{pk}/amend/withdraw/"):
        page.goto(address)
        line = page.get_by_role("main").get_by_role("listitem").filter(has_text="BILE-ACIDS / ")
        expect(line).to_be_visible()
        # The range's own boxes: every line of the text, whatever clips or scrolls around it.
        assert line.evaluate("""item => {
            const range = document.createRange();
            range.selectNodeContents(item);
            const box = item.getBoundingClientRect();
            return [...range.getClientRects()].every(r => r.right <= box.right + 1);
        }"""), address
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth"), address
    assert page.console_errors == []
