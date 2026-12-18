"""Rendered-page checks shared by the inventory and keyboard journeys."""

import re
from pathlib import Path
from urllib.parse import urlsplit

from django.urls import get_resolver, resolve, reverse
from helpers import contrast_failures, theme_samples
from playwright.sync_api import Page, expect
from test_phone_layout import PHONES

from core.form_surfaces import FORM_SURFACES
from core.page_docs import document_for_route, read_documents
from tests.test_page_docs import NON_PAGE_ROUTES, named_routes

PAGE_CHECKS = Path(__file__).with_suffix(".js").read_text()
NAMED_ROLES = {
    "alertdialog",
    "button",
    "checkbox",
    "combobox",
    "dialog",
    "heading",
    "image",
    "link",
    "listbox",
    "menuitem",
    "menuitemcheckbox",
    "menuitemradio",
    "radio",
    "searchbox",
    "slider",
    "spinbutton",
    "switch",
    "tab",
    "textbox",
    "toggleButton",
}


def page_inventory():
    """One target per URL name and matching guide. Shared guides still need each URL."""
    routes = named_routes(get_resolver().url_patterns) - NON_PAGE_ROUTES.keys()
    expected = {
        (name, guide["id"])
        for guide in read_documents()
        for name in guide["routes"]
        if name not in {"documentation:shared", "documentation:unavailable"}
    }
    assert {name for name, _ in expected} == routes
    return expected


def tree_problems(cdp, overlay):
    """Check actual exposed nodes, including icon buttons and enhanced controls."""
    mains = headings = 0
    problems = []
    for node in cdp.send("Accessibility.getFullAXTree")["nodes"]:
        if node["ignored"]:
            continue
        role = node["role"]["value"]
        if role == "main":
            mains += 1
        if role == "heading" and any(
            prop["name"] == "level" and prop["value"]["value"] == 1 for prop in node["properties"]
        ):
            headings += 1
        if role in NAMED_ROLES and not node.get("name", {}).get("value", "").strip():
            problems.append(f"Unnamed {role}")
    if not overlay and (mains != 1 or headings != 1):
        problems.append(f"{mains} main landmarks, {headings} level-one headings")
    return problems


class Review:
    def __init__(self, page: Page, view):
        self.page = page
        self.view = view
        self.cdp = page.context.new_cdp_session(page)
        self.visited = set()
        self.issues = []
        self.navigation_status = None
        page.on("response", self.record_navigation)

    def record_navigation(self, response):
        # Conditional forms reach their next page through a normal POST and redirect.
        if response.request.is_navigation_request() and response.frame == self.page.main_frame:
            self.navigation_status = response.status

    def visit(self, name, *args, path=None):
        path = path or reverse(name, args=args)
        response = self.page.goto(path)
        assert response.status == 200 and response.request.redirected_from is None, name
        assert response.headers["content-type"].startswith("text/html"), name
        assert urlsplit(self.page.url).path == urlsplit(path).path, name
        self.current(name)

    def current(self, name):
        page = self.page
        page.wait_for_load_state()
        assert self.navigation_status == 200, (name, self.navigation_status)
        match = resolve(urlsplit(page.url).path)
        assert match.view_name == name, (name, match.view_name)
        guide = document_for_route(name, match.kwargs)
        assert guide is not None
        if name in FORM_SURFACES:
            dialog = page.get_by_role("dialog", name=re.compile(r"\S")).and_(
                page.locator("#vr-form-dialog")
            )
            expect(dialog).to_be_visible()
            expect(dialog.locator('#vr-form-content[aria-busy="false"]')).to_be_visible()
            expect(dialog.get_by_role("main")).to_be_visible()
            expect(dialog).to_have_attribute("aria-modal", "true")
            assert dialog.evaluate("el => el.contains(document.activeElement)"), name
            page.keyboard.press("Tab")
            assert dialog.evaluate("el => el.contains(document.activeElement)"), name
        expect(page.get_by_role("main")).to_be_visible()
        expect(page.get_by_role("heading", level=1)).to_be_visible()
        self.inspect(name)
        self.help(guide["id"])
        self.visited.add((name, guide["id"]))

    def inspect(self, name, *, overlay=False):
        page = self.page
        if overlay:
            # An in-page modal can hide the background main and h1 from the tree.
            dialog = page.get_by_role("dialog", name=re.compile(r"\S")).or_(
                page.get_by_role("alertdialog", name=re.compile(r"\S"))
            )
            expect(dialog.and_(page.locator(":focus-within"))).to_be_visible()
        problems = tree_problems(self.cdp, overlay)
        problems.extend(self.layout_problems())
        if page.locator("html[data-bs-theme]").count():
            expect(page.locator("html")).to_have_attribute("data-bs-theme", self.view.theme)
            problems.extend(contrast_failures(theme_samples(page)))
        self.issues.extend(f"{name}: {issue}" for issue in problems)

    def layout_problems(self):
        page = self.page
        problems = page.evaluate(PAGE_CHECKS)
        if self.view.phone:
            for phone in PHONES:
                page.set_viewport_size(phone)
                # Allow resize handlers and the next paint before measuring. A closing
                # tooltip can briefly remain at the previous viewport's right edge.
                page.evaluate(
                    "() => new Promise(resolve => "
                    "requestAnimationFrame(() => requestAnimationFrame(resolve)))"
                )
                for problem in page.evaluate(PAGE_CHECKS):
                    problems.append(f"{phone['width']}px {problem}")
            page.set_viewport_size(self.view.viewport)
        return problems

    def help(self, expected):
        """Exercise the current page's Help control, also inside a focused dialog."""
        page = self.page
        active = page.locator("#vr-form-dialog.show")
        scope = active if active.count() else page
        opener = scope.get_by_role("button", name="Help", exact=True)
        opener.press("Enter")
        panel = page.get_by_role("dialog", name="Page documentation")
        expect(panel.locator("[data-vr-documentation-id]")).to_have_attribute(
            "data-vr-documentation-id", expected
        )
        expect(panel.get_by_role("heading", level=2)).to_be_focused()
        self.issues.extend(f"{expected} Help: {issue}" for issue in self.layout_problems())
        page.keyboard.press("Escape")
        expect(panel).to_be_hidden()
        expect(opener).to_be_focused()

    def finish(self):
        self.page.remove_listener("response", self.record_navigation)
        self.cdp.detach()
        assert not self.issues, "\n".join(self.issues)
