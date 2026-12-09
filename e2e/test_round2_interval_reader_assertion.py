"""Exercise the changed read-only journey's link check with one extra control in the test page."""

import pytest
import test_test_catalog as catalog_journey

pytestmark = pytest.mark.django_db(transaction=True)


def test_read_only_journey_detects_an_extra_interval_edit_link(page, demo, view, monkeypatch):
    original = catalog_journey.expect
    inserted = []

    def expect_with_control(locator):
        # Alter only this browser's DOM at the components check, after normal navigation.
        if not inserted and page.locator("#components-heading").count():
            links = page.get_by_role("region", name="Components").get_by_role("link")
            if links.count():
                links.first.evaluate(
                    """readLink => {
                        const editLink = document.createElement("a");
                        editLink.textContent = "Reference intervals: edit";
                        editLink.href = "/intervals/new/";
                        readLink.after(editLink);
                    }"""
                )
                inserted.append(links.count())
        return original(locator)

    monkeypatch.setattr(catalog_journey, "expect", expect_with_control)
    detected = False
    try:
        catalog_journey.test_a_role_that_only_reads_sees_no_controls_to_change(page, demo, view)
    except AssertionError:
        detected = True
    assert inserted == [2]
    assert detected, "The candidate journey passed with both the read link and the edit link"
