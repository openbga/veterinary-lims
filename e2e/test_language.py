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

    # Help opens in a panel named in Arabic; the page's help inside it is marked English.
    opener = page.get_by_role("button", name="مساعدة", exact=True)
    opener.press("Enter")
    panel = page.get_by_role("dialog", name="وثائق الصفحة")
    expect(panel.get_by_role("heading", level=2)).to_be_focused()
    article = panel.locator("[data-vr-documentation-content]")
    expect(article).to_have_attribute("lang", "en")
    expect(article).to_have_attribute("dir", "ltr")
    if not view.phone:
        grip = panel.get_by_role("separator", name="عرض لوحة الوثائق")
        grip.focus()
        page.keyboard.press("ArrowLeft")
        expect(grip).to_have_attribute("aria-valuetext", re.compile(r"^\d+ بكسل$"))
    page.keyboard.press("Escape")
    expect(panel).to_be_hidden()
    expect(opener).to_be_focused()

    open_language(page, re.compile(r"^(Demo |الحساب)"), "اللغة")
    page.get_by_role("radio", name="English").check()
    page.get_by_role("button", name="حفظ", exact=True).click()
    expect(page.get_by_text("Language saved.")).to_be_visible()
    assert root(page, "lang") == "en" and root(page, "dir") == "ltr"


WIDE_GRID = """
() => {
  const wrap = document.createElement("div");
  wrap.className = "vr-table-wrap";
  wrap.style.maxWidth = "320px";
  wrap.style.overflowX = "auto";
  const table = document.createElement("table");
  table.className = "vr-table";
  const row = table.createTBody().insertRow();
  const head = document.createElement("th");
  head.scope = "row";
  head.textContent = "AN-000123 sample";
  row.append(head);
  for (let i = 0; i < 8; i++) {
    const input = document.createElement("input");
    input.className = "form-control";
    input.setAttribute("aria-label", "v" + i);
    input.style.minWidth = "9rem";
    row.insertCell().append(input);
  }
  wrap.append(table);
  document.querySelector("#main").prepend(wrap);
}
"""

COVERED = """
() => {
  const field = document.activeElement.getBoundingClientRect();
  const frozen = document.querySelector('.vr-table-wrap th[scope="row"]').getBoundingClientRect();
  return Math.max(0, Math.min(field.right, frozen.right) - Math.max(field.left, frozen.left));
}
"""


def test_a_focused_field_stays_clear_of_the_frozen_column_right_to_left(page: Page, demo):
    """Tabbing along a grid wider than its card keeps each field beside the row's identifier,
    which sits at the right-hand edge in Arabic (static/js/app.js, focusin)."""
    sign_in(page, STAFF, demo.password)
    open_language(page, re.compile(r"^(Demo |Account)"), "Language")
    page.get_by_role("radio", name="العربية").check()
    page.get_by_role("button", name="Save", exact=True).click()
    expect(page).to_have_url(re.compile(r"/$"))
    page.evaluate(WIDE_GRID)
    page.get_by_role("textbox", name="v0").focus()
    for index in range(1, 8):
        page.keyboard.press("Tab")
        expect(page.get_by_role("textbox", name=f"v{index}")).to_be_focused()
        assert page.evaluate(COVERED) == 0, f"field v{index} is under the frozen column"
    assert page.evaluate("document.querySelector('.vr-table-wrap').scrollLeft") < 0


def test_a_calendar_opens_at_the_start_of_its_field_right_to_left(page: Page, demo):
    """Floating panels line up with their control's start edge, the right edge in Arabic
    (static/js/controls.js, place)."""
    sign_in(page, "demo_admin", demo.password)
    open_language(page, re.compile(r"^(Demo |Account)"), "Language")
    page.get_by_role("radio", name="العربية").check()
    page.get_by_role("button", name="Save", exact=True).click()
    expect(page).to_have_url(re.compile(r"/$"))
    page.goto("/lab/profile/")
    page.get_by_role("link", name="Add certificate", exact=True).first.click()
    dialog = page.locator("#vr-form-dialog")
    expect(dialog.locator('#vr-form-content[aria-busy="false"]')).to_be_visible()
    valid_from = dialog.get_by_role("textbox", name=re.compile("^Valid from"))
    valid_from.click()
    valid_from.press("Alt+ArrowDown")
    calendar = dialog.get_by_role("dialog", name="Choose a date")
    expect(calendar).to_be_visible()
    field_box, calendar_box = valid_from.bounding_box(), calendar.bounding_box()
    assert calendar_box["width"] < field_box["width"]
    field_end = field_box["x"] + field_box["width"]
    assert abs(calendar_box["x"] + calendar_box["width"] - field_end) <= 2


def test_cancel_closes_the_form_dialog_in_another_language(page: Page, demo):
    """The dialog knows a form's Cancel by its mark, not by its English text."""
    sign_in(page, "demo_admin", demo.password)
    open_language(page, re.compile(r"^(Demo |Account)"), "Language")
    page.get_by_role("radio", name="العربية").check()
    page.get_by_role("button", name="Save", exact=True).click()
    expect(page).to_have_url(re.compile(r"/$"))
    page.goto("/lab/profile/")
    page.get_by_role("link", name="Add certificate", exact=True).first.click()
    dialog = page.locator("#vr-form-dialog")
    expect(dialog.locator('#vr-form-content[aria-busy="false"]')).to_be_visible()
    page.evaluate("window.vrStayed = true")  # gone if Cancel loads a page instead
    dialog.locator("a[data-vr-form-cancel]").click()
    expect(dialog).to_be_hidden()
    expect(page).to_have_url(re.compile(r"/lab/profile/$"))
    assert page.evaluate("window.vrStayed") is True


def test_the_portal_home_and_preferences_in_arabic(page: Page, demo, view):
    """A portal account's home and Preferences are translated: <main> and the form dialog's title
    are in Arabic, the page mirrors without overflowing, and the saved message is Arabic."""
    sign_in(page, "demo_client", demo.password)
    open_language(page, re.compile(r"^(Demo |Account)"), "Language")
    page.get_by_role("radio", name="العربية").check()
    page.get_by_role("button", name="Save", exact=True).click()
    expect(page).to_have_url(re.compile(r"/portal/$"))
    main = page.locator("#main")
    expect(main).to_have_attribute("lang", "ar")
    expect(main.get_by_role("heading", level=2, name="مؤسستك")).to_be_visible()
    expect(main.get_by_role("heading", level=2, name="أعمالك في المختبر")).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")

    page.goto("/portal/preferences/")
    emails = page.get_by_role("checkbox", name="راسلني بالبريد الإلكتروني عندما يصبح التقرير جاهزًا")
    expect(emails).to_be_visible()
    if view.phone:  # the phone shows the form in its dialog, titled in the page's language
        expect(page.locator("#vr-form-title")).to_have_attribute("lang", "ar")
    emails.click()
    page.get_by_role("button", name="حفظ التفضيلات").click()
    expect(page).to_have_url(re.compile(r"/portal/$"))
    expect(page.get_by_text("لهذا الحساب.", exact=False)).to_be_visible()
    expect(page.get_by_role("button", name="إغلاق")).to_be_visible()
