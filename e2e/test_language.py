"""Choose your language (/account/language/): from the account menu, the frame in the chosen
language, mirrored right to left for Arabic, and back to English. Desktop and phone, both themes."""

import re

import pytest
from helpers import sign_in
from playwright.sync_api import Page, expect

pytestmark = pytest.mark.django_db(transaction=True)

STAFF = "demo_supervisor"


def open_language(page: Page, menu_name, link_name) -> None:
    page.get_by_role("button", name=menu_name).click()
    page.get_by_role("link", name=link_name).click()
    expect(page).to_have_url(re.compile(r"/account/language/$"))


def root(page: Page, attribute: str) -> str:
    return page.evaluate(f"document.documentElement.getAttribute('{attribute}')")


def test_choose_arabic_then_english_again(page: Page, demo, view):
    sign_in(page, STAFF, demo.password)
    open_language(page, re.compile(r"^(Demo |Account)"), "Language")
    expect(page.get_by_role("heading", level=1, name="Language")).to_be_visible()
    english = page.get_by_role("radio", name="English")
    expect(english).to_be_checked()

    page.get_by_role("radio", name="العربية").check()
    page.get_by_role("button", name="Save", exact=True).click()

    expect(page).to_have_url(re.compile(r"/$"))
    assert root(page, "lang") == "ar" and root(page, "dir") == "rtl"
    expect(page.get_by_text("تم حفظ اللغة.")).to_be_visible()
    if view.phone:
        bar = page.get_by_role("navigation", name="إجراءات سريعة")
        expect(bar.get_by_role("button", name="القائمة")).to_be_visible()
    else:
        # The menu sits at the right-hand edge, the page beside it on its left.
        menu = page.locator("#vr-nav").bounding_box()
        main = page.locator("#main").bounding_box()
        assert menu["x"] > main["x"]
        expect(page.locator("#vr-nav").get_by_role("link", name="المؤسسات العميلة")).to_be_visible()
    # The page reads without overflowing sideways in either direction.
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")

    open_language(page, re.compile(r"^(Demo |الحساب)"), "اللغة")
    page.get_by_role("radio", name="English").check()
    page.get_by_role("button", name="حفظ", exact=True).click()
    expect(page.get_by_text("Language saved.")).to_be_visible()
    assert root(page, "lang") == "en" and root(page, "dir") == "ltr"
