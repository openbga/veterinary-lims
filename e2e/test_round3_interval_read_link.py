"""Keep the original semantic read-only assertion for links rendered without an anchor."""

import pytest
import test_test_catalog as journey

pytestmark = pytest.mark.django_db(transaction=True)


def test_read_only_journey_detects_another_semantic_link(page, demo, view, monkeypatch):
    original = journey.expect
    inserted = []

    def check(locator):
        if not inserted and page.locator("#components-heading").count():
            region = page.get_by_role("region", name="Components")
            links = region.get_by_role("link")
            if links.count():
                links.first.evaluate("""link => {
                    const extra = document.createElement("button");
                    extra.setAttribute("role", "link");
                    extra.textContent = "Edit intervals";
                    extra.onclick = () => location.assign("/intervals/new/");
                    link.after(extra);
                }""")
                inserted.append(links.count())
        return original(locator)

    monkeypatch.setattr(journey, "expect", check)
    detected = False
    try:
        journey.test_a_role_that_only_reads_sees_no_controls_to_change(page, demo, view)
    except AssertionError:
        detected = True
    assert inserted == [2]
    assert detected, "The journey passed with a second link to an edit page"
