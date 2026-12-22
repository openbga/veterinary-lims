"""A released report opens with the animal, the practice and what was found: the header's key
facts and the At a glance panel come before the frozen copy, and the release record moves to the
end of the page, at desktop and phone widths in both themes. The demonstration's recheck
(synthetic) has a preliminary version with one test pending and a final one."""

import json

import pytest
from conftest import View
from helpers import contrast_failures, sign_in, theme_samples
from playwright.sync_api import Page, expect
from test_phone_layout import check
from test_reports import RECHECK, accession_named, fits, theme_is, versions_of

pytestmark = pytest.mark.django_db(transaction=True)


def test_the_report_opens_with_the_animal_and_what_was_found(page: Page, demo, view: View):
    from django.urls import reverse

    from reports.display import moment

    accession = accession_named(RECHECK)
    preliminary, final = versions_of(accession)
    copy = json.loads(preliminary.content)
    pet = copy["animals"][0]
    sign_in(page, "demo_technologist", demo.password)
    page.goto(reverse("reports:version", args=[preliminary.pk]))
    theme_is(page, view)
    expect(page.get_by_role("heading", level=1, name=f"Report {preliminary.code}")).to_be_visible()

    # The header: the status first, then the accession, the practice and the animal.
    facts = page.locator(".vr-page-meta")
    expect(facts).to_contain_text("Preliminary")
    expect(facts).to_contain_text("Replaced")
    expect(facts).to_contain_text(f"Accession {accession.number}")
    expect(facts).to_contain_text(copy["submitter"]["organization"])
    expect(facts).to_contain_text(f"{pet['number']} {pet['name']}")
    tags = facts.get_by_role("list", name="Signalment at collection")
    expect(tags.get_by_role("listitem").first).to_have_text(pet["species"])
    expect(tags).to_contain_text(pet["sex"])

    # At a glance, before the copy: the counts and the release with what is pending.
    glance = page.get_by_role("region", name="At a glance")
    expect(glance).to_be_visible()
    expect(glance.get_by_text("Tests reviewed", exact=True)).to_be_visible()
    expect(glance).to_contain_text("1 test pending: Fecal flotation")
    released = moment(json.loads(preliminary.release)["released_at"])
    expect(glance).to_contain_text(f"Preliminary report released {released}")
    glance_top = glance.bounding_box()["y"]
    copy_top = page.get_by_role("heading", level=2, name="What the report holds").bounding_box()
    assert glance_top < copy_top["y"]
    if view.phone:
        # The panel starts within the first screen on a phone.
        assert glance_top < view.viewport["height"]
    fits(page, view)
    if view.phone:  # every control a finger must hit is 44px high (test_phone_layout)
        problems = []
        check(page, "version", problems)
        assert problems == []
    assert not contrast_failures(theme_samples(page))

    # The release record is at the end, reached from At a glance.
    glance.get_by_role("link", name="Release record", exact=True).click()
    record = page.get_by_role("region", name="Release record")
    expect(record).to_be_in_viewport()
    expect(record).to_contain_text(preliminary.pdf_sha256)
    expect(record).to_contain_text(final.code)

    # The links go to the accession's sections, which this reader opens.
    page.get_by_role("link", name=f"Results of accession {accession.number}").click()
    expect(page.get_by_role("heading", level=1, name=accession.number)).to_be_visible()
    expect(page.get_by_role("region", name="Results", exact=True)).to_be_visible()
    assert page.console_errors == []
