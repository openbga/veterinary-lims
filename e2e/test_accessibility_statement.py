"""Check the built public accessibility page without contacting external services."""

from urllib.parse import urlsplit

from accessibility import Review, page_inventory
from playwright.sync_api import Page, expect

from core.form_surfaces import FORM_SURFACES
from tools.website.build import build


def test_accessibility_statement(page: Page, view, tmp_path):
    site = build(tmp_path / "site")
    files = {
        "/" + path.relative_to(site).as_posix(): path for path in site.rglob("*") if path.is_file()
    }

    def serve(route):
        url = urlsplit(route.request.url)
        if url.hostname == "site.example.invalid" and url.path in files:
            route.fulfill(path=files[url.path])
        else:
            route.abort()

    page.route("**/*", serve)
    page.goto("https://site.example.invalid/index.html")
    page.get_by_role("link", name="Accessibility statement").press("Enter")
    expect(page.get_by_role("heading", name="Accessibility statement", level=1)).to_be_visible()
    page.evaluate("document.fonts.ready")
    review = Review(page, view)
    review.inspect("Accessibility statement")
    review.finish()
    page.keyboard.press("Tab")
    expect(page.get_by_role("link", name="Skip to main content")).to_be_focused()
    page.keyboard.press("Enter")
    page.keyboard.press("Tab")
    expect(page.get_by_role("link", name="Report an accessibility problem")).to_be_focused()
    page.keyboard.press("Enter")
    page.keyboard.press("Tab")
    expect(page.get_by_role("link", name="open an issue on GitHub")).to_be_focused()
    # When the route set changes, check the new examples and update the dated review.
    scope = page.get_by_role("region", name="What we checked")
    expect(scope).to_contain_text(f"{len({name for name, _ in page_inventory()})} named pages")
    expect(scope).to_contain_text(f"{len(FORM_SURFACES)} forms")
