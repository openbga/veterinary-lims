"""Checks shared by the journeys of the lists that name whom a row is about under its identifier
(Send-outs, Report deliveries and Pathology cases, `vr-table-subjects`)."""

from playwright.sync_api import Locator, Page
from test_phone_layout import check


def check_names_layout(page: Page, view, header: Locator, where: str):
    """Whom the row is about sits on its own two lines under the identifier (the line of names,
    then the signalment tags): within the list's card at 1280px (ui-standards section 5, rule 2)
    and within the card on a phone, at 360, 430 and the view's width."""
    link = header.locator("a.vr-row-link")
    names = header.locator(":scope > div")
    tags = header.locator(":scope > ul.vr-signalment")
    if view.phone:
        problems = []
        for width in (360, 430, view.viewport["width"]):
            page.set_viewport_size({**view.viewport, "width": width})
            check(page, f"{where} {width}", problems)
        assert not problems, problems
    else:
        page.set_viewport_size({**view.viewport, "width": 1280})
        assert page.evaluate("document.documentElement.scrollWidth") <= 1280
        wrap = page.locator(".vr-table-wrap")
        assert wrap.evaluate("box => box.scrollWidth <= box.clientWidth"), where
    top, line, last = link.bounding_box(), names.first.bounding_box(), tags.bounding_box()
    assert top and line and last, where
    assert top["y"] + top["height"] <= line["y"] + 1, where
    assert line["y"] + line["height"] <= last["y"] + 1, where
    assert header.locator(":scope > :is(div, ul)").count() == 2, where  # two lines at most
    page.set_viewport_size(view.viewport)
