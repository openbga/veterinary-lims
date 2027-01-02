"""Choose your language (/account/language/): from the account menu, the frame in the chosen
language, mirrored right to left for Arabic, and back to English. Desktop and phone, both themes."""

import re

import pytest
from django.utils import translation
from helpers import field, native_select, pick, sign_in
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
    calendar = dialog.get_by_role("dialog", name="اختيار تاريخ", exact=True)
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


def test_the_form_dialog_in_arabic_around_an_english_form(page: Page, demo, view):
    """The dialog's controls, its failed-load message, the word before a field's error and the
    question about unsaved changes are in Arabic; the form it shows says it is English."""
    from django.utils import translation

    def ar(text):
        with translation.override("ar"):
            return translation.gettext(text)

    sign_in(page, "demo_admin", demo.password)
    open_language(page, re.compile(r"^(Demo |Account)"), "Language")
    page.get_by_role("radio", name="العربية").check()
    page.get_by_role("button", name="Save", exact=True).click()
    expect(page).to_have_url(re.compile(r"/$"))
    page.goto("/lab/profile/")
    dialog = page.locator("#vr-form-dialog")
    title = dialog.locator("#vr-form-title")
    add = page.get_by_role("link", name="Add certificate", exact=True).first

    failing = re.compile(r"/certificates/")
    page.route(failing, lambda route: route.fulfill(status=500, body="Unavailable"))
    add.click()
    failed = (
        "The request could not be completed. Your input was kept; "
        "check the connection and try again."
    )
    expect(dialog.get_by_text(ar(failed), exact=True)).to_be_visible()
    expect(dialog).to_have_attribute("lang", "ar")
    expect(title).to_have_text(ar("Loading form…"))
    page.unroute(failing)

    def with_an_action(route):
        """The form's page with an action in its header, which the dialog shows in its own."""
        answer = route.fetch()
        region = '<div class="vr-page-actions">'
        assert region in answer.text()
        action = f'{region}<a class="btn btn-sm" href="/lab/profile/">New version</a>'
        route.fulfill(response=answer, body=answer.text().replace(region, action))

    page.route(failing, with_an_action)
    dialog.get_by_role("button", name=ar("Try again"), exact=True).click()

    expect(dialog.locator('#vr-form-content[aria-busy="false"] form')).to_be_visible()
    expect(dialog.locator("[data-vr-form-page]")).to_have_attribute("lang", "en")
    expect(title).to_have_attribute("lang", "en")
    action = dialog.locator("[data-vr-form-tools]").get_by_role("link", name="New version")
    expect(action).to_have_attribute("lang", "en")
    page.unroute(failing)
    if not view.phone:  # a phone's dialog always fills the screen
        resize = dialog.locator("[data-vr-form-maximize]")
        expect(resize).to_have_text(ar("Maximize"))
        resize.click()
        expect(resize).to_have_text(ar("Restore size"))
        resize.click()
        expect(resize).to_have_text(ar("Maximize"))

    dialog.locator("form button[type=submit]").first.click()
    error = dialog.locator(".vr-field-errors li").first
    expect(error).to_be_visible()
    drawn = error.locator(".vr-error-prefix").evaluate(
        "node => getComputedStyle(node, '::before').content"
    )
    assert ar("Error:") in drawn, drawn
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")

    dialog.locator("form input[type=text]:visible").first.fill("Synthetic 1")
    dialog.get_by_role("button", name=ar("Close form"), exact=True).click()
    question = page.get_by_role("dialog", name=ar("Discard unsaved changes?"))
    expect(question.get_by_role("button", name=ar("Keep editing"), exact=True)).to_be_focused()
    question.get_by_role("button", name=ar("Discard changes"), exact=True).click()
    expect(dialog).to_be_hidden()
    expect(add).to_be_focused()


def test_the_dashboard_in_arabic(page: Page, demo, view):
    """Saving a language lands on a dashboard in that language: its groups, figures and Queue
    definitions, which opens and closes by the keyboard. The page mirrors without overflowing, names
    stay as entered, and a count still opens its list."""
    sign_in(page, "demo_client_services", demo.password)
    open_language(page, re.compile(r"^(Demo |Account)"), "Language")
    page.get_by_role("radio", name="العربية").check()
    page.get_by_role("button", name="Save", exact=True).click()
    expect(page).to_have_url(re.compile(r"/$"))
    main = page.locator("#main")
    expect(main).to_have_attribute("lang", "ar")
    expect(main.get_by_role("heading", level=1, name="لوحة المعلومات")).to_be_visible()
    waiting = main.get_by_role("region", name="بحاجة إليك الآن")
    expect(waiting).to_contain_text("عينات لم يُتخذ قرار بشأنها بعد")
    recent = main.get_by_role("region", name="مؤسسات أُضيفت حديثًا")
    expect(recent.get_by_role("link", name="Example Companion Animal Hospital")).to_be_visible()
    turnaround = main.get_by_role("region", name="زمن الإنجاز حسب القسم")
    expect(turnaround.get_by_role("rowheader", name="كل الأقسام")).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")

    opener = main.get_by_role("button", name="تعريفات قوائم الانتظار")
    opener.press("Enter")
    sheet = page.get_by_role("dialog", name="تعريفات قوائم الانتظار")
    expect(sheet).to_be_visible()
    expect(sheet).to_contain_text("سجلات استقبال حالتها مستلَم ولم تُسجَّل لها أي عينة.")
    expect(sheet.get_by_role("button", name="إغلاق تعريفات قوائم الانتظار")).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
    expect(sheet).to_be_focused()
    page.keyboard.press("Escape")
    expect(sheet).to_be_hidden()
    expect(opener).to_be_focused()

    waiting.locator('[data-figure="accessions.undecided"] a.vr-queue-link').click()
    expect(page).to_have_url(re.compile(r"/specimens/\?.*decision=pending"))


# Whether an element's first character is drawn to the left of its last one.
LEFT_TO_RIGHT = """
(element) => {
  const texts = [];
  const walker = document.createTreeWalker(element, NodeFilter.SHOW_TEXT);
  while (walker.nextNode()) if (walker.currentNode.data.trim()) texts.push(walker.currentNode);
  const at = (text, index) => {
    const range = document.createRange();
    range.setStart(text, index);
    range.setEnd(text, index + 1);
    return range.getBoundingClientRect().left;
  };
  const last = texts.at(-1);
  return at(texts[0], 0) < at(last, last.data.trimEnd().length - 1);
}
"""

# How many lines a status's words take: its box may be taller, as the link beside it is on a phone.
TEXT_LINES = """
(pill) => {
  const words = [...pill.childNodes].find((node) => node.nodeType === 3 && node.data.trim());
  const range = document.createRange();
  range.selectNodeContents(words);
  return range.getClientRects().length;
}
"""


def test_the_accessions_list_in_arabic(page: Page, demo, view):
    """A dashboard count opens the Accessions list in Arabic: its filters work in the phone's sheet
    and beside the search on a desktop, the chip names what was chosen, the records keep their
    order, and an accession opened from it says that its page is in English."""
    from accessions.models import Accession

    sign_in(page, "demo_client_services", demo.password)
    open_language(page, re.compile(r"^(Demo |Account)"), "Language")
    page.get_by_role("radio", name="العربية").check()
    page.get_by_role("button", name="Save", exact=True).click()
    expect(page).to_have_url(re.compile(r"/$"))
    page.locator('[data-figure="accessions.no_specimen"] a.vr-queue-link').click()
    expect(page).to_have_url(re.compile(r"/accessions/\?.*specimens=none"))
    main = page.locator("#main")
    expect(main).to_have_attribute("lang", "ar")
    expect(main.get_by_role("heading", level=1, name="سجلات الاستقبال")).to_be_visible()

    page.goto("/accessions/")
    expect(main.get_by_role("link", name="استلام إرسالية")).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
    scope = main
    if view.phone:
        main.get_by_role("button", name=re.compile("^التصفية والترتيب")).click()
        scope = page.get_by_role("dialog", name="التصفية والترتيب")
        expect(scope).to_be_visible()
    else:
        expect(main.get_by_role("columnheader", name="المؤسسة المرسِلة")).to_be_visible()
        expect(main.get_by_role("columnheader", name="الحيوانات والمجموعات")).to_be_visible()
    pick(scope.get_by_label("الأولوية", exact=True).first, label="STAT")
    scope.get_by_role("button", name="تطبيق", exact=True).click()
    expect(page).to_have_url(re.compile(r"priority=stat"))
    shown = main.locator(".vr-filter-summary" if view.phone else ".vr-chip")
    expect(shown).to_contain_text(re.compile(r"الأولوية:\s+STAT"))
    rows = main.locator("tbody tr")
    urgent = Accession.objects.filter(priority="stat").count()
    assert urgent
    expect(rows).to_have_count(urgent)
    expect(rows.filter(has_text="STAT")).to_have_count(urgent)
    # A date with its time reads as on an English page.
    received = rows.first.locator("time")
    assert re.fullmatch(r"\d{4}-\d\d-\d\d \d\d:\d\d", received.inner_text())
    assert received.evaluate(LEFT_TO_RIGHT)
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")

    # So do a date and a number among the active filters, after their Arabic labels.
    page.goto("/accessions/?received_from=2026-03-04&q=985+112+000")
    values = shown.locator(".vr-id-text")
    expect(values.filter(has_text="2026-03-04")).to_be_visible()
    expect(values.filter(has_text="985 112 000")).to_be_visible()
    for value in values.all():
        assert value.evaluate(LEFT_TO_RIGHT), value.inner_text()

    page.goto("/accessions/?q=nothing-like-this")
    expect(main.get_by_text("لا توجد سجلات استقبال تطابق عوامل التصفية هذه")).to_be_visible()
    page.goto("/accessions/")
    rows.first.locator("a.vr-row-link").click()
    expect(page).to_have_url(re.compile(r"/accessions/\d+/"))
    expect(main).to_have_attribute("lang", "en")
    assert page.console_errors == []


def test_the_specimens_list_in_arabic(page: Page, demo, view):
    """The dashboard's count of undecided specimens opens the Specimens list in Arabic, filtered:
    a decision chosen in the phone's sheet or beside the search on a desktop narrows it, records
    keep their order, and a row opens its specimen in Arabic."""
    from accessions.specimen_selectors import received_specimens

    sign_in(page, "demo_client_services", demo.password)
    open_language(page, re.compile(r"^(Demo |Account)"), "Language")
    page.get_by_role("radio", name="العربية").check()
    page.get_by_role("button", name="Save", exact=True).click()
    expect(page).to_have_url(re.compile(r"/$"))
    page.locator('[data-figure="accessions.undecided"] a.vr-queue-link').click()
    expect(page).to_have_url(re.compile(r"/specimens/\?.*decision=pending"))
    main = page.locator("#main")
    expect(main).to_have_attribute("lang", "ar")
    expect(main.get_by_role("heading", level=1, name="العينات")).to_be_visible()
    shown = main.locator(".vr-filter-summary" if view.phone else ".vr-chips")
    expect(shown).to_contain_text(re.compile(r"القرار:\s+لم يُتخذ القرار بعد"))

    page.goto("/accessions/specimens/")
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
    scope = main
    if view.phone:
        main.get_by_role("button", name=re.compile("^التصفية والترتيب")).click()
        scope = page.get_by_role("dialog", name="التصفية والترتيب")
        expect(scope).to_be_visible()
    else:
        expect(main.get_by_role("columnheader", name="الحيوان أو المجموعة")).to_be_visible()
    pick(scope.get_by_label("القرار", exact=True).first, label="مقبولة")
    scope.get_by_role("button", name="تطبيق", exact=True).click()
    expect(page).to_have_url(re.compile(r"decision=accepted"))
    accepted = received_specimens().filter(decision="accepted").count()
    assert accepted
    expect(main.locator(".vr-pagination p.vr-count")).to_contain_text(
        re.compile(rf"\b{accepted}\b.*عينات")
    )
    row = main.locator("tbody tr").first
    expect(row.locator(".vr-status")).to_have_text("مقبولة")
    # The note under a deviation stays inside its card or cell, below the decision.
    noted = main.locator("tbody td", has_text="لم يُستشر العميل").first
    page.goto("/accessions/specimens/?decision=deviation&consulted=no")
    pill, note = noted.locator(".vr-status").bounding_box(), noted.locator("small").bounding_box()
    cell = noted.bounding_box()
    assert note["y"] >= pill["y"] + pill["height"] - 1 and pill["height"] < 40
    for part in (pill, note):
        assert part["x"] >= cell["x"] - 1
        assert part["x"] + part["width"] <= cell["x"] + cell["width"] + 1
    # Identifiers and a date with its time read as on an English page.
    for value in (row.locator("a.vr-row-link .vr-id-text"), row.locator("time").first):
        assert value.evaluate(LEFT_TO_RIGHT), value.inner_text()
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")

    page.goto("/accessions/specimens/?q=nothing-like-this")
    expect(main.get_by_text("لا توجد عينات تطابق عوامل التصفية هذه")).to_be_visible()
    page.goto("/accessions/specimens/")
    main.locator("a.vr-row-link").first.click()
    expect(page).to_have_url(re.compile(r"/specimens/\d+/"))
    expect(main).to_have_attribute("lang", "ar")
    assert page.console_errors == []


def test_a_specimen_and_what_is_made_from_it_in_arabic(page: Page, demo, view):
    """Client services decides a waiting specimen from its page in Arabic and corrects it, records a
    block made from it and corrects its kind, in forms that are in Arabic and say what they refuse.
    Each time the page says so in Arabic and follows in its facts, lineage and history, with every
    record as entered and in order, on a phone too. On a narrow phone the page fits in Spanish."""
    from accessions.days import laboratory_date, laboratory_today
    from accessions.models import Specimen

    waiting = Specimen.objects.filter(decision="pending", is_demonstration=True).first()
    sign_in(page, "demo_client_services", demo.password)
    expect(page).to_have_url(re.compile(r"/$"))
    page.goto("/account/language/")
    page.get_by_role("radio", name="العربية").check()
    page.get_by_role("button", name="Save", exact=True).click()
    expect(page).to_have_url(re.compile(r"/$"))
    main, dialog = page.locator("#main"), page.locator("#vr-form-dialog")
    history = main.locator(".vr-history-item")
    notices = main.locator(".vr-messages")

    def follow(specimen, entries, latest):
        """The specimen's page is in Arabic, fits the screen and keeps records in order."""
        expect(dialog).to_be_hidden()
        expect(page).to_have_url(re.compile(rf"/specimens/{specimen.pk}/$"))
        expect(main).to_have_attribute("lang", "ar")
        name = main.get_by_role("heading", level=1)
        expect(name).to_have_text(re.compile(rf"^\s*{re.escape(specimen.code)} \(تجريبية\)\s*$"))
        expect(history).to_have_count(entries)
        expect(history.first).to_contain_text(latest)
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
        for record in main.locator(".vr-id-text, .vr-id, time").all():
            if not record.is_visible() or re.search("[\u0600-\u06ff]", record.inner_text()):
                continue  # not drawn, or a demonstration specimen, marked in Arabic
            drawn = record.evaluate(READS)
            assert not drawn["back"], f"drawn out of order: {drawn}"

    def in_form(title, *named):
        """The form's dialog is in Arabic, fits the screen and keeps records in order."""
        expect(dialog.locator('#vr-form-content[aria-busy="false"] form')).to_be_visible()
        expect(dialog.locator("#vr-form-title")).to_contain_text(title)
        expect(dialog.locator("[data-vr-form-page]")).to_have_attribute("lang", "ar")
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
        for specimen in named:
            code = dialog.locator(
                "p .vr-id-text", has_text=re.compile(rf"^{re.escape(specimen.code)}$")
            )
            expect(code).to_be_visible()
            drawn = code.evaluate(READS)
            assert not drawn["back"], f"drawn out of order: {drawn}"

    page.goto(f"/accessions/specimens/{waiting.pk}/")
    follow(waiting, 1, "سُجّلت العينة")
    expect(main.get_by_text("لا تُجرى فحوص على هذه العينة قبل قبولها.")).to_be_visible()
    main.get_by_role("link", name="تسجيل القرار", exact=True).click()
    in_form(f"اتخاذ القرار بشأن العينة {waiting.code}", waiting)
    dialog.get_by_label("مقبولة مع انحراف", exact=True).check()
    record = dialog.get_by_role("button", name="تسجيل القرار", exact=True)
    record.click()
    refused = dialog.get_by_role("listitem").filter(has_text="مطلوب لهذا القرار.")
    expect(refused).to_have_count(2)
    in_form(f"اتخاذ القرار بشأن العينة {waiting.code}", waiting)
    dialog.get_by_label("مقبولة", exact=True).check()
    record.click()
    follow(waiting, 2, "سُجّل القرار")
    expect(notices).to_contain_text(re.compile(rf"{re.escape(waiting.code)} \(تجريبية\): مقبولة"))
    expect(main.locator(".vr-page-meta .vr-status")).to_have_text("مقبولة")

    main.get_by_role("link", name="إضافة عينة مشتقة", exact=True).click()
    in_form("إضافة عينة مشتقة", waiting)
    pick(field(dialog, "نوع التحضير"), value="block")
    pick(field(dialog, "نوع العينة"), label="\u2066Serum\u2069")
    made_on = field(dialog, "تاريخ التحضير")
    made_on.fill("2020-01-01")
    made_on.press("Tab")
    record = dialog.get_by_role("button", name="تسجيل العينة المشتقة", exact=True)
    record.click()
    received = laboratory_date(waiting.accession.received_at).isoformat()
    refused = dialog.get_by_role("listitem").filter(has_text="استُلم سجل الاستقبال في")
    expect(refused.first).to_contain_text(received)
    in_form("إضافة عينة مشتقة", waiting)
    made_on.fill(laboratory_today().isoformat())
    made_on.press("Tab")
    record.click()
    expect(page).not_to_have_url(re.compile(rf"/specimens/{waiting.pk}/"))
    made = Specimen.objects.get(parent=waiting)
    follow(made, 1, "سُجّلت العينة المشتقة")
    expect(notices).to_contain_text(made.code)
    main.get_by_role("link", name="تصحيح العينة المشتقة", exact=True).click()
    in_form("تصحيح العينة المشتقة", waiting, made)
    pick(field(dialog, "نوع التحضير"), value="slide")
    field(dialog, "سبب التصحيح").fill("Checked the preparation log.")
    dialog.get_by_role("button", name="حفظ التصحيحات", exact=True).click()
    follow(made, 2, "صُحّحت العينة المشتقة")
    expect(history.first).to_contain_text("Checked the preparation log.")
    lineage = main.locator("section", has=page.locator("#lineage-heading"))
    lineage.get_by_role("link", name=re.compile(re.escape(waiting.code))).click()
    follow(waiting, 2, "سُجّل القرار")
    main.get_by_role("link", name="تصحيح العينة", exact=True).click()
    in_form(f"تصحيح العينة {waiting.code}", waiting)
    field(dialog, "الأوعية").fill("3")
    field(dialog, "سبب التصحيح").fill("Recounted the tubes.")
    dialog.get_by_role("button", name="حفظ التصحيحات", exact=True).click()
    follow(waiting, 3, "صُحّحت العينة")
    expect(history.first).to_contain_text("Recounted the tubes.")
    expect(lineage.get_by_role("link", name=re.compile(re.escape(made.code)))).to_be_visible()

    if view.phone:
        page.goto("/account/language/")
        page.get_by_role("radio", name="Español").check()
        page.get_by_role("button", name="حفظ", exact=True).click()
        expect(page).to_have_url(re.compile(r"/$"))
        page.set_viewport_size({"width": 320, "height": 800})
        for specimen in (waiting, made):
            page.goto(f"/accessions/specimens/{specimen.pk}/")
            expect(main).to_have_attribute("lang", "es")
            assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
    assert page.console_errors == []


def test_a_pool_recorded_and_corrected_in_arabic(page: Page, demo, view):
    """Client services records a pool from an accession's page and corrects its members' order, in
    forms that are in Arabic and say what they refuse. The members keep the order chosen and every
    record reads as entered, on a phone too. On a narrow phone the forms fit in Spanish."""
    from accessions.days import laboratory_today
    from accessions.models import Specimen
    from accessions.services import receive_accession
    from accessions.tests.pool_fixtures import source_records
    from accounts.models import User
    from animals.models import Animal
    from catalog.models import SpecimenType

    staff = User.objects.get(username="demo_client_services")
    dog = Animal.objects.filter(species__code="DOG", is_active=True).first()
    other = Animal.objects.create(
        number="AN-000914", client=dog.client, species=dog.species, sex="unknown"
    )
    accession = receive_accession(
        actor=staff,
        submitter_id=dog.client_id,
        collected_on=laboratory_today(),
        route="courier",
        animals=[dog, other],
    )
    serum = SpecimenType.objects.get(name="Serum")
    first, second = source_records(staff, accession, serum)
    sign_in(page, "demo_client_services", demo.password)
    expect(page).to_have_url(re.compile(r"/$"))
    page.goto("/account/language/")
    page.get_by_role("radio", name="العربية").check()
    page.get_by_role("button", name="Save", exact=True).click()
    expect(page).to_have_url(re.compile(r"/$"))
    main, dialog = page.locator("#main"), page.locator("#vr-form-dialog")

    def in_form(title, *records):
        """The form's dialog is in Arabic, fits the screen and keeps records in order."""
        expect(dialog.locator('#vr-form-content[aria-busy="false"] form')).to_be_visible()
        expect(dialog.locator("#vr-form-title")).to_have_text(title)
        expect(dialog.locator("[data-vr-form-page]")).to_have_attribute("lang", "ar")
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
        body = dialog.locator(".modal-body")
        assert body.evaluate("el => el.scrollWidth <= el.clientWidth")
        for record in records:
            exact = re.compile(rf"^\s*{re.escape(record)}\s*$")
            shown = dialog.locator("p .vr-id", has_text=exact)
            expect(shown).to_be_visible()
            drawn = shown.evaluate(READS)
            assert not drawn["back"], f"drawn out of order: {drawn}"

    def chosen():
        """The members as the field lists them: each reads left to right, as on its tube."""
        items = dialog.locator("[name=members] ~ .ts-wrapper .item")
        for item in items.all():
            drawn = item.evaluate(READS)
            assert not drawn["back"], f"drawn out of order: {drawn}"
        return [re.search(r"\d\d-\d{6}-\d", text).group() for text in items.all_inner_texts()]

    page.goto(f"/accessions/{accession.pk}/")
    main.get_by_role("link", name="Record pool", exact=True).click()
    in_form("تسجيل عينة مجمَّعة", accession.number)
    members = field(dialog, "العينات المكوِّنة")
    field(dialog, "المعرّف الخارجي للعينة المجمَّعة").fill("EXT-2026-A (pen 7)")
    pick(members, value=[str(second.pk)])
    pick(field(dialog, "نوع العينة"), label="\u2066Serum\u2069")
    field(dialog, "الأوعية").fill("1")
    pick(field(dialog, "التبريد عند الوصول"), value="none")
    dialog.get_by_label("مقبولة", exact=True).check()
    record = dialog.get_by_role("button", name="تسجيل عينة مجمَّعة", exact=True)
    record.click()
    refused = dialog.get_by_role("listitem").filter(has_text="اختر عينات صالحة للفحص")
    expect(refused.first).to_be_visible()
    in_form("تسجيل عينة مجمَّعة", accession.number)
    pick(members, value=[str(first.pk)])
    assert chosen() == [second.code, first.code]
    record.click()
    expect(dialog).to_be_hidden()
    expect(main.locator(".vr-messages")).to_contain_text("سُجّلت مكونات العينة المجمَّعة")
    pool = Specimen.objects.get(subject__kind="pool", accession=accession)
    expect(page).to_have_url(re.compile(rf"/specimens/{pool.pk}/$"))
    listed = main.locator("section", has=page.locator("#pool-heading")).locator("ol").first
    expect(listed.locator("li .vr-id")).to_have_text([second.code, first.code])

    main.get_by_role("link", name="تصحيح مكونات العينة المجمَّعة", exact=True).click()
    title = "تصحيح مكونات العينة المجمَّعة"
    in_form(title, accession.number, "EXT-2026-A (pen 7)", pool.code)
    assert chosen() == [second.code, first.code]
    field(dialog, "سبب التصحيح").fill("Read the list again.")
    save = dialog.get_by_role("button", name="حفظ التصحيح", exact=True)
    save.click()
    refused = dialog.get_by_role("listitem").filter(has_text="غيّر مكونات العينة المجمَّعة")
    expect(refused.first).to_be_visible()
    in_form(title, accession.number, "EXT-2026-A (pen 7)", pool.code)
    members.press("Backspace")
    members.press("Backspace")
    pick(members, value=[str(first.pk), str(second.pk)])
    assert chosen() == [first.code, second.code]
    save.click()
    expect(dialog).to_be_hidden()
    expect(listed.locator("li .vr-id")).to_have_text([first.code, second.code])
    expect(main.locator(".vr-history-item").first).to_contain_text("Read the list again.")

    if view.phone:
        page.goto("/account/language/")
        page.get_by_role("radio", name="Español").check()
        page.get_by_role("button", name="حفظ", exact=True).click()
        expect(page).to_have_url(re.compile(r"/$"))
        page.set_viewport_size({"width": 320, "height": 800})
        for url, heading in (
            (f"/accessions/{accession.pk}/pools/record/", "Registrar pool"),
            (
                f"/accessions/specimens/{pool.pk}/membership/correct/",
                "Corregir la composición del pool",
            ),
        ):
            page.goto(url)
            expect(dialog.locator('#vr-form-content[aria-busy="false"] form')).to_be_visible()
            expect(dialog.locator("#vr-form-title")).to_have_text(heading)
            body = dialog.locator(".modal-body")
            assert body.evaluate("el => el.scrollWidth <= el.clientWidth")
    assert page.console_errors == []


def test_receipt_decisions_at_the_bench_in_arabic(page: Page, demo, view):
    """A Technologist decides a waiting specimen and adds another at the bench in Arabic: the cards,
    the buttons and what the page confirms are in Arabic and every record keeps its order. On a
    narrow phone the long words of its French buttons stay on their cards."""
    from accessions.models import Specimen

    waiting = Specimen.objects.filter(decision="pending", is_demonstration=True).first()
    accession = waiting.accession
    sign_in(page, "demo_technologist", demo.password)
    page.goto("/account/language/")
    page.get_by_role("radio", name="العربية").check()
    page.get_by_role("button", name="Save", exact=True).click()
    expect(page).to_have_url(re.compile(r"/$"))
    url = f"/accessions/{accession.pk}/specimens/receipt/"
    page.goto(url)
    main, messages = page.locator("#main"), page.locator("#main .vr-messages")

    def reads_right():
        expect(main).to_have_attribute("lang", "ar")
        expect(main.get_by_role("heading", level=1)).to_contain_text(accession.number)
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
        for record in main.locator(".vr-id-text, .vr-id, time").all():
            if not record.is_visible() or re.search("[\u0600-\u06ff]", record.inner_text()):
                continue
            drawn = record.evaluate(READS)
            assert not drawn["back"], f"drawn out of order: {drawn}"

    reads_right()
    card = page.locator(f"#specimen-{waiting.pk}")
    card.get_by_label("مقبولة مع انحراف", exact=True).check()
    expect(card.locator('[data-vr-decision-section="deviation"]')).to_be_visible()
    save = card.get_by_role("button", name="حفظ والانتقال إلى العينة التالية", exact=True)
    save.click()
    expect(card.get_by_text("مطلوب لهذا القرار.")).to_have_count(2)
    reads_right()
    card.get_by_label("مقبولة", exact=True).check()
    save.click()
    expect(messages).to_contain_text(re.compile(rf"{re.escape(waiting.code)}.*: مقبولة"))
    reads_right()

    adding = page.locator("#add-specimen")
    pick(field(adding, "نوع العينة"), label="\u2066Serum\u2069")
    adding.get_by_role("button", name="وعاء واحد إضافي", exact=True).click()
    expect(field(adding, "الأوعية")).to_have_value("2")
    adding.get_by_label("أكياس تبريد، لا تزال باردة", exact=True).check()
    adding.get_by_label("لم يُتخذ القرار بعد", exact=True).check()
    adding.get_by_role("button", name="حفظ وإضافة عينة أخرى", exact=True).click()
    expect(messages).to_contain_text("سُجّلت العينة")
    made = accession.specimens.filter(parent__isnull=True).latest("pk")
    assert made.containers == 2 and made.coolant_state == "cold" and made.is_pending
    expect(messages).to_contain_text(made.code)
    reads_right()

    if view.phone:
        page.goto("/account/language/")
        page.get_by_role("radio", name="Français").check()
        page.get_by_role("button", name="حفظ", exact=True).click()
        expect(page).to_have_url(re.compile(r"/$"))
        page.set_viewport_size({"width": 320, "height": 800})
        page.goto(url)
        expect(main).to_have_attribute("lang", "fr")
        for button in main.locator(".vr-form-actions .btn").all():
            inside = button.evaluate(
                "e => { const b = e.getBoundingClientRect(),"
                " c = e.closest('.card').getBoundingClientRect();"
                " return b.left >= c.left && b.right <= c.right; }"
            )
            assert inside, button.inner_text()
    assert page.console_errors == []


def test_a_long_decision_stays_on_its_card_on_a_phone(page: Page, demo):
    """Spanish has the longest "Accepted with a deviation": it takes a second line instead of
    running off the card, with its note below it."""
    from accessions.models import Specimen
    from accessions.services import cancel_accession
    from accounts.models import User

    page.set_viewport_size({"width": 390, "height": 844})
    sign_in(page, "demo_client_services", demo.password)
    page.goto("/account/language/")
    page.get_by_role("radio", name="Español").check()
    page.get_by_role("button", name="Save", exact=True).click()
    expect(page).to_have_url(re.compile(r"/$"))
    page.goto("/accessions/specimens/?decision=deviation&consulted=no")
    row = page.locator("#main tbody tr").first
    pill, note = row.locator(".vr-status").first, row.locator("small")
    expect(pill).to_have_text("Aceptada con una desviación")
    expect(note).to_have_text("Cliente no consultado")
    card, pill, note = row.bounding_box(), pill.bounding_box(), note.bounding_box()
    assert note["y"] >= pill["y"] + pill["height"] - 1
    for part in (pill, note):
        assert part["x"] >= card["x"] and part["x"] + part["width"] <= card["x"] + card["width"]

    # A short status beside an identifier stays whole, on one line.
    specimen = Specimen.objects.filter(parent=None, accession__status="received").first()
    cancel_accession(
        actor=User.objects.get(username="demo_admin"),
        accession_id=specimen.accession_id,
        expected_revision=specimen.accession.revision,
        reason="Synthetic cancellation for a phone's card",
    )
    page.goto("/accessions/specimens/?cancelled=yes")
    pill = page.locator("#main tbody tr").first.locator(".vr-status", has_text="Cancelado")
    assert pill.evaluate(TEXT_LINES) == 1


def test_a_sections_worklist_in_arabic(page: Page, demo, view):
    """A technologist's dashboard opens a section's worklist in Arabic: STAT chosen in the phone's
    sheet or beside the search on a desktop narrows it, records read from the right and stay on
    their card, the breadcrumb opens Worklists, and an order's page says it is in English."""
    from accessions.order_selectors import section_worklist
    from catalog.models import Section

    section = Section.objects.get(code="CLINPATH")
    address = f"/accessions/worklists/{section.pk}/"
    sign_in(page, "demo_technologist", demo.password)
    open_language(page, re.compile(r"^(Demo |Account)"), "Language")
    page.get_by_role("radio", name="العربية").check()
    page.get_by_role("button", name="Save", exact=True).click()
    expect(page).to_have_url(re.compile(r"/$"))
    main = page.locator("#main")
    main.locator(f'a[href="{address}"]').first.click()
    expect(page).to_have_url(re.compile(re.escape(address) + "$"))
    expect(main).to_have_attribute("lang", "ar")
    title = main.get_by_role("heading", level=1, name="قائمة عمل Clinical pathology")
    expect(title).to_be_visible()
    count = section_worklist(section).count()
    urgent = section_worklist(section).filter(priority="stat").count()
    assert 0 < urgent < count
    rows = main.locator("tbody tr")
    expect(rows).to_have_count(count)
    expect(main.locator(".vr-pagination p.vr-count")).to_contain_text("أوامر فحص")
    # Each record is set apart, so the animal's name comes before its species from the right.
    row = rows.first
    name, species = (row.locator("bdi").nth(place).bounding_box() for place in (0, 1))
    assert name["x"] >= species["x"] + species["width"]
    # Nothing runs off its row or card.
    box = row.bounding_box()
    for part in row.locator(".vr-id, bdi, .vr-status").all():
        drawn = part.bounding_box()
        assert drawn["x"] >= box["x"] and drawn["x"] + drawn["width"] <= box["x"] + box["width"]
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")

    scope = main
    if view.phone:
        main.get_by_role("button", name=re.compile("^التصفية والترتيب")).click()
        scope = page.get_by_role("dialog", name="التصفية والترتيب")
        expect(scope).to_be_visible()
    else:
        expect(main.get_by_role("columnheader", name="الأيام منذ الاستلام")).to_be_visible()
    pick(scope.get_by_label("الأولوية", exact=True).first, label="STAT")
    scope.get_by_role("button", name="تطبيق", exact=True).click()
    expect(page).to_have_url(re.compile(r"priority=stat"))
    expect(rows).to_have_count(urgent)
    page.goto(f"{address}?q=nothing-like-this")
    expect(main.get_by_text("لا توجد أوامر فحص مفتوحة تطابق عوامل التصفية هذه")).to_be_visible()

    main.get_by_role("link", name="قوائم العمل", exact=True).click()
    expect(page).to_have_url(re.compile(r"/accessions/worklists/$"))
    expect(main).to_have_attribute("lang", "ar")
    expect(main.get_by_role("heading", level=2, name="الأقسام")).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
    main.get_by_role("link", name="Clinical pathology", exact=True).click()
    rows.first.locator("a.vr-row-link").click()
    expect(page).to_have_url(re.compile(r"/accessions/orders/\d+/"))
    expect(main).to_have_attribute("lang", "en")
    assert page.console_errors == []


@pytest.mark.parametrize("code", ["en", "fr"])
def test_a_demonstration_specimen_stays_on_its_card_on_a_phone(page: Page, demo, code):
    """The mark after a derived specimen's identifier takes the next line instead of running off
    the card."""
    from accessions.order_selectors import section_worklist
    from catalog.models import Section

    page.set_viewport_size({"width": 390, "height": 844})
    sign_in(page, "demo_technologist", demo.password)
    if code == "fr":
        page.goto("/account/language/")
        page.get_by_role("radio", name="Français").check()
        page.get_by_role("button", name="Save", exact=True).click()
        expect(page).to_have_url(re.compile(r"/$"))
    section = Section.objects.get(code="CLINPATH")
    derived = section_worklist(section).filter(specimen__parent__isnull=False).first()
    assert derived.specimen.is_demonstration
    for address in (
        f"/accessions/worklists/{section.pk}/",
        f"/turnaround/?q={derived.specimen.code}",
    ):
        page.goto(address)
        row = page.locator("#main tbody tr", has_text=derived.specimen.code).first
        cell = row.locator("td > div", has_text=derived.specimen.code)
        expect(cell).to_contain_text("(démonstration)" if code == "fr" else "(demonstration)")
        card = row.bounding_box()
        right = cell.evaluate(
            """(cell) => {
              const range = document.createRange();
              range.selectNodeContents(cell);
              return Math.max(...[...range.getClientRects()].map((box) => box.right));
            }"""
        )
        assert right <= card["x"] + card["width"], address


# Whether a date's first character is drawn to the left of its last, as on an English page.
YEAR_FIRST = """
(element) => {
  const text = element.firstChild;
  const left = (at) => {
    const range = document.createRange();
    range.setStart(text, at);
    range.setEnd(text, at + 1);
    return range.getBoundingClientRect().left;
  };
  return left(0) < left(text.length - 1);
}
"""


def test_turnaround_in_arabic(page: Page, demo, view):
    """A technologist's dashboard opens Turnaround in Arabic for the orders its figure counts; the
    orders without a target are chosen in the phone's sheet or beside the search on a desktop, each
    record and date stays on its card in its own order, and Monthly turnaround counts a month."""
    from accounts.models import User
    from turnaround.selectors import scheduled_orders

    reader = User.objects.get(username="demo_technologist")
    orders = scheduled_orders(reader)
    unscheduled = scheduled_orders(reader, deadline="unscheduled").count()
    assert 0 < unscheduled < orders.count()
    sign_in(page, reader.username, demo.password)
    open_language(page, re.compile(r"^(Demo |Account)"), "Language")
    page.get_by_role("radio", name="العربية").check()
    page.get_by_role("button", name="Save", exact=True).click()
    expect(page).to_have_url(re.compile(r"/$"))
    main = page.locator("#main")
    main.locator('a[href*="/turnaround/?"][href*="deadline=overdue"]').first.click()
    expect(page).to_have_url(re.compile(r"/turnaround/\?section=\d+&deadline=overdue$"))
    expect(main).to_have_attribute("lang", "ar")
    expect(main.get_by_role("heading", level=1, name="زمن الإنجاز")).to_be_visible()

    page.goto("/turnaround/?per_page=100")
    rows = main.locator("tbody tr")
    expect(rows).to_have_count(orders.count())
    expect(main.locator(".vr-pagination p.vr-count")).to_contain_text("أوامر فحص")
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
    dated = rows.filter(has=page.locator("time")).first
    box = dated.bounding_box()
    for part in dated.locator(".vr-id, bdi, time, .vr-status").all():
        drawn = part.bounding_box()
        assert drawn["x"] >= box["x"] and drawn["x"] + drawn["width"] <= box["x"] + box["width"]
    assert dated.locator("time").evaluate(YEAR_FIRST)

    scope = main
    if view.phone:
        main.get_by_role("button", name=re.compile("^التصفية والترتيب")).click()
        scope = page.get_by_role("dialog", name="التصفية والترتيب")
        expect(scope).to_be_visible()
    else:
        expect(main.get_by_role("columnheader", name="تاريخ الاستحقاق")).to_be_visible()
    pick(scope.get_by_label("الاستحقاق", exact=True).first, label="بلا مهلة")
    scope.get_by_role("button", name="تطبيق", exact=True).click()
    expect(page).to_have_url(re.compile(r"deadline=unscheduled"))
    expect(rows).to_have_count(unscheduled)
    expect(rows.first).to_contain_text("بلا تاريخ استحقاق")

    main.get_by_role("link", name="زمن الإنجاز الشهري", exact=True).click()
    expect(page).to_have_url(re.compile(r"/turnaround/monthly/$"))
    expect(main).to_have_attribute("lang", "ar")
    received = orders.first().accession.received_at
    assert main.locator(".form-text .vr-id-text", has_text="2026-12").evaluate(YEAR_FIRST)
    month = main.get_by_label("شهر الاستلام")
    month.fill(f"{received:%Y-%m}")
    main.get_by_role("button", name="عرض الأعداد", exact=True).click()
    expect(main.get_by_role("table", name="الأعداد الشهرية لزمن الإنجاز")).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
    month.fill("2020-01")
    main.get_by_role("button", name="عرض الأعداد", exact=True).click()
    expect(main.get_by_text("لا أوامر فحص لهذا الشهر")).to_be_visible()

    main.get_by_role("link", name="زمن الإنجاز", exact=True).click()
    expect(page).to_have_url(re.compile(r"/turnaround/$"))
    rows.first.locator("a.vr-row-link").click()
    expect(page).to_have_url(re.compile(r"/accessions/orders/\d+/"))
    expect(main).to_have_attribute("lang", "en")
    assert page.console_errors == []


def test_pathology_cases_in_arabic(page: Page, demo, view):
    """A pathologist's dashboard opens Pathology cases in Arabic for the cases its figure counts;
    another queue is chosen in the phone's sheet or beside the search on a desktop, each record
    keeps its order and stays on its card, and a case opens on its own page, still in English."""
    from accounts.models import User
    from results.pathology_forms import PATHOLOGY_CASES

    reader = User.objects.get(username="demo_pathologist")
    cases = PATHOLOGY_CASES.filtered(reader, {})
    waiting = PATHOLOGY_CASES.filtered(reader, {"queue": "unassigned"})
    assert 0 < waiting.count() < cases.count()
    sign_in(page, reader.username, demo.password)
    open_language(page, re.compile(r"^(Demo |Account)"), "Language")
    page.get_by_role("radio", name="العربية").check()
    page.get_by_role("button", name="Save", exact=True).click()
    expect(page).to_have_url(re.compile(r"/$"))
    main = page.locator("#main")
    main.locator('a[href*="/results/pathology/?queue=unassigned"]').first.click()
    expect(page).to_have_url(re.compile(r"/results/pathology/\?queue=unassigned$"))
    expect(main).to_have_attribute("lang", "ar")
    expect(main.get_by_role("heading", level=1, name="حالات علم الأمراض")).to_be_visible()
    rows = main.locator("tbody tr")
    expect(rows).to_have_count(waiting.count())
    expect(rows.first).to_contain_text("غير مسندة")

    page.goto("/results/pathology/?per_page=100")
    expect(rows).to_have_count(cases.count())
    expect(main.locator(".vr-pagination p.vr-count")).to_contain_text("أوامر فحص")
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
    for row in rows.all():
        box = row.bounding_box()
        for part in row.locator(".vr-id, bdi, time, .vr-status, .vr-signalment li").all():
            drawn = part.bounding_box()
            if drawn:  # a phone's card leaves out the columns of low priority
                right = drawn["x"] + drawn["width"]
                assert drawn["x"] >= box["x"] and right <= box["x"] + box["width"]
    # From the right: the species, then what follows it.
    species, breed = (rows.first.locator(".vr-signalment li").nth(n).bounding_box() for n in (0, 1))
    assert species["x"] > breed["x"]
    expect(rows.first.locator(".vr-signalment")).to_have_attribute(
        "aria-label", "أوصاف الحيوان عند الجمع"
    )

    scope = main
    if view.phone:
        main.get_by_role("button", name=re.compile("^التصفية والترتيب")).click()
        scope = page.get_by_role("dialog", name="التصفية والترتيب")
        expect(scope).to_be_visible()
    else:
        expect(main.get_by_role("columnheader", name="أوامر الأقسام الأخرى")).to_be_visible()
        received = rows.first.locator("time .vr-nowrap").first
        assert received.evaluate(YEAR_FIRST)
    pick(scope.get_by_label("الحالات", exact=True).first, label="حالاتك")
    scope.get_by_role("button", name="تطبيق", exact=True).click()
    expect(page).to_have_url(re.compile(r"queue=mine"))
    mine = PATHOLOGY_CASES.filtered(reader, {"queue": "mine"})
    expect(rows).to_have_count(mine.count())
    rows.first.locator("a.vr-row-link").click()
    expect(page).to_have_url(re.compile(r"/results/orders/\d+/"))
    expect(main).to_have_attribute("lang", "en")
    assert page.console_errors == []


def test_review_results_in_arabic(page: Page, demo, view):
    """A pathologist's dashboard opens Review results in Arabic; every complete order is chosen in
    the phone's sheet or beside the search on a desktop, each record keeps its order and stays on
    its card. An order opens on its review page, still in English, and once it is returned the queue
    says so in Arabic."""
    from accounts.models import User
    from results.models import Review
    from results.review_views import REVIEW_QUEUE

    reader = User.objects.get(username="demo_pathologist")
    mine = REVIEW_QUEUE.filtered(reader, {}).count()
    every = REVIEW_QUEUE.filtered(reader, {"reviewer": "any"}).count()
    assert 0 < mine <= every
    sign_in(page, reader.username, demo.password)
    open_language(page, re.compile(r"^(Demo |Account)"), "Language")
    page.get_by_role("radio", name="العربية").check()
    page.get_by_role("button", name="Save", exact=True).click()
    expect(page).to_have_url(re.compile(r"/$"))
    main = page.locator("#main")
    main.locator('a[href$="/results/review/"]').first.click()
    expect(page).to_have_url(re.compile(r"/results/review/$"))
    expect(main).to_have_attribute("lang", "ar")
    expect(main.get_by_role("heading", level=1, name="مراجعة النتائج")).to_be_visible()
    rows = main.locator("tbody tr")
    expect(rows).to_have_count(mine)

    scope = main
    if view.phone:
        main.get_by_role("button", name=re.compile("^التصفية والترتيب")).click()
        scope = page.get_by_role("dialog", name="التصفية والترتيب")
        expect(scope).to_be_visible()
    else:
        expect(main.get_by_role("columnheader", name="وقت الاكتمال")).to_be_visible()
    pick(scope.get_by_label("بانتظار", exact=True).first, label="أي مراجع")
    scope.get_by_role("button", name="تطبيق", exact=True).click()
    expect(page).to_have_url(re.compile(r"reviewer=any"))
    expect(rows).to_have_count(every)
    expect(main.locator(".vr-pagination p.vr-count")).to_contain_text("أوامر فحص")
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
    for row in rows.all():
        box = row.bounding_box()
        for part in row.locator(".vr-id, bdi, time, .vr-status").all():
            drawn = part.bounding_box()
            if drawn:
                right = drawn["x"] + drawn["width"]
                assert drawn["x"] >= box["x"] and right <= box["x"] + box["width"]
    assert rows.first.locator("time .vr-nowrap").first.evaluate(YEAR_FIRST)

    page.goto("/results/review/")
    order = REVIEW_QUEUE.filtered(reader, {}).get(frozen_code="HW-AG")
    link = rows.filter(has_text="HW-AG").locator("a.vr-row-link")
    expect(link).to_have_accessible_name(
        re.compile(rf"مراجعة HW-AG للعينة {re.escape(order.specimen.code)}")
    )
    link.click()
    expect(page).to_have_url(re.compile(rf"/results/orders/{order.pk}/review/$"))
    expect(main).to_have_attribute("lang", "en")
    page.get_by_label("Return them to the entrant", exact=True).check()
    page.get_by_label("Reason for returning").first.fill("Synthetic reason: read it again.")
    page.get_by_role("button", name="Save review", exact=True).click()
    expect(page).to_have_url(re.compile(r"/results/review/$"))
    said = main.locator(".vr-messages")
    expect(said).to_contain_text("إلى من أدخل النتائج.")
    expect(said.locator(".vr-id-text")).to_have_text(["HW-AG", order.specimen.code])
    expect(rows).to_have_count(mine - 1)
    if mine == 1:
        expect(main.get_by_text("لا شيء بانتظار المراجعة", exact=True)).to_be_visible()
    assert Review.objects.filter(order=order, decision="returned").exists()
    assert page.console_errors == []


def test_result_entry_in_arabic(page: Page, demo, view):
    """A technologist opens Result entry from the menu in Arabic and a section's list from it. The
    count above the list and the filter in the phone's sheet or beside the search on a desktop keep
    the orders ready to complete, each record stays on its card in its own order, and the form a
    row opens says it is in English. The breadcrumb goes back to Result entry."""
    from accounts.models import User
    from catalog.models import Section
    from results.selectors import entry_progress, filter_progress
    from turnaround.selectors import scheduled_orders

    reader = User.objects.get(username="demo_technologist")
    section = Section.objects.get(code="CLINPATH")
    orders = entry_progress(scheduled_orders(reader, section=section))
    ready, partly = (filter_progress(orders, state).count() for state in ("ready", "some"))
    assert 0 < ready < orders.count() and partly
    sign_in(page, reader.username, demo.password)
    open_language(page, re.compile(r"^(Demo |Account)"), "Language")
    page.get_by_role("radio", name="العربية").check()
    page.get_by_role("button", name="Save", exact=True).click()
    expect(page).to_have_url(re.compile(r"/$"))
    if view.phone:
        page.get_by_role("button", name="القائمة", exact=True).click()
    page.locator("#vr-nav").get_by_role("link", name="إدخال النتائج", exact=True).click()
    expect(page).to_have_url(re.compile(r"/results/worklists/$"))
    main = page.locator("#main")
    expect(main).to_have_attribute("lang", "ar")
    expect(main.get_by_role("heading", level=1, name="إدخال النتائج", exact=True)).to_be_visible()
    expect(main.get_by_role("heading", level=2, name="الأقسام")).to_be_visible()
    returned = main.get_by_role("link", name=re.compile("^النتائج المعادة"))
    expect(returned).to_have_attribute("href", "/results/returned/")
    expect(main.get_by_role("link", name=re.compile("^والمعادة إليك: 1$"))).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")

    main.get_by_role("link", name=section.name, exact=True).click()
    address = f"/results/worklists/{section.pk}/"
    expect(page).to_have_url(re.compile(re.escape(address) + "$"))
    expect(main).to_have_attribute("lang", "ar")
    title = f"إدخال النتائج: {section.name}"
    expect(main.get_by_role("heading", level=1, name=title, exact=True)).to_be_visible()
    rows = main.locator("tbody tr")
    expect(rows).to_have_count(orders.count())
    expect(main.locator(".vr-pagination p.vr-count")).to_contain_text("أوامر فحص")

    def inspect():
        for row in rows.all():
            box = row.bounding_box()
            for part in row.locator(
                ".vr-id, bdi, time, .vr-status, .vr-signalment li, .vr-progress, .btn"
            ).all():
                drawn = part.bounding_box()
                if drawn:
                    assert drawn["x"] >= box["x"] - 1
                    assert drawn["x"] + drawn["width"] <= box["x"] + box["width"] + 1
            for record in row.locator(".vr-id, bdi").all():
                if record.is_visible():
                    drawn = record.evaluate(READS)
                    assert not drawn["back"], f"drawn out of order: {drawn}"
            for day in row.locator("time .vr-nowrap").all():
                if day.is_visible():
                    assert day.evaluate(YEAR_FIRST)
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")

    inspect()
    if view.phone:
        # On a narrow phone the bar takes its own line, under its figures, instead of running off.
        wide = page.viewport_size
        page.set_viewport_size({"width": 320, "height": wide["height"]})
        inspect()
        page.set_viewport_size(wide)

    counts = main.get_by_role("navigation", name="أوامر الفحص المفتوحة حسب الاستحقاق والتقدم")
    counts.get_by_role("link", name=re.compile("^جاهزة للإكمال")).click()
    expect(page).to_have_url(re.compile(r"\?progress=ready$"))
    expect(rows).to_have_count(ready)
    expect(main.get_by_text("جاهز للإكمال", exact=True)).to_have_count(ready)
    scope = main
    if view.phone:
        main.get_by_role("button", name=re.compile("^التصفية والترتيب")).click()
        scope = page.get_by_role("dialog", name="التصفية والترتيب")
        expect(scope).to_be_visible()
    else:
        expect(main.get_by_role("columnheader", name="الأسطر المُدخلة")).to_be_visible()
    pick(scope.get_by_label("الأسطر المُدخلة", exact=True).first, label="مُدخلة جزئيًا")
    scope.get_by_role("button", name="تطبيق", exact=True).click()
    expect(page).to_have_url(re.compile(r"progress=some"))
    expect(rows).to_have_count(partly)
    enter = rows.first.get_by_role("link", name=re.compile("^إدخال النتائج"))
    enter.click()
    dialog = page.locator("#vr-form-dialog")
    expect(dialog).to_be_visible()
    expect(dialog.get_by_role("button", name="Save results", exact=True)).to_be_visible()
    expect(dialog.locator("[data-vr-form-page]")).to_have_attribute("lang", "en")
    expect(dialog.locator(":focus")).to_have_count(1)  # a key pressed sooner is lost
    page.keyboard.press("Escape")
    expect(enter).to_be_focused()

    page.goto(f"{address}?q=nothing-like-this")
    expect(main.get_by_text("لا توجد أوامر فحص مفتوحة تطابق عوامل التصفية هذه")).to_be_visible()
    main.get_by_role("link", name="إدخال النتائج", exact=True).click()
    expect(page).to_have_url(re.compile(r"/results/worklists/$"))
    assert page.console_errors == []


def test_returned_results_in_arabic(page: Page, demo, view):
    """A technologist's dashboard opens the orders returned to them in Arabic; everyone's are chosen
    in the phone's sheet or beside the search on a desktop, and the reviewer's reason and each
    record stay on their card in their own order. An order opens on its results page, still in
    English; once it is complete again the list says in Arabic that no returned order matches."""
    from accounts.models import User
    from results.review_views import RETURNED
    from results.tests.conftest import complete

    reader = User.objects.get(username="demo_technologist")
    (order,) = RETURNED.filtered(reader, {"entrant": "me"})
    every = RETURNED.filtered(reader, {}).count()
    sign_in(page, reader.username, demo.password)
    open_language(page, re.compile(r"^(Demo |Account)"), "Language")
    page.get_by_role("radio", name="العربية").check()
    page.get_by_role("button", name="Save", exact=True).click()
    expect(page).to_have_url(re.compile(r"/$"))
    main = page.locator("#main")
    main.locator('a[href*="/results/returned/"]').first.click()
    expect(page).to_have_url(re.compile(r"/results/returned/\?entrant=me$"))
    expect(main).to_have_attribute("lang", "ar")
    expect(main.get_by_role("heading", level=1, name="النتائج المعادة")).to_be_visible()
    rows = main.locator("tbody tr")
    expect(rows).to_have_count(1)

    scope = main
    if view.phone:
        main.get_by_role("button", name=re.compile("^التصفية والترتيب")).click()
        scope = page.get_by_role("dialog", name="التصفية والترتيب")
        expect(scope).to_be_visible()
    else:
        expect(main.get_by_role("columnheader", name="وقت الإعادة")).to_be_visible()
    pick(scope.get_by_label("معادة إلى", exact=True).first, label="أي شخص")
    scope.get_by_role("button", name="تطبيق", exact=True).click()
    expect(page).not_to_have_url(re.compile(r"entrant=me"))
    expect(rows).to_have_count(every)
    expect(main.locator(".vr-pagination p.vr-count")).to_contain_text("أوامر فحص")
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
    row = rows.filter(has_text=order.accession.number)
    reason = row.locator("bdi", has_text=order.return_reason)
    expect(reason).to_be_visible()
    assert reason.evaluate("e => getComputedStyle(e).direction") == "ltr"
    box = row.bounding_box()
    for part in row.locator(".vr-id, bdi, time, .vr-status").all():
        drawn = part.bounding_box()
        if drawn:
            right = drawn["x"] + drawn["width"]
            assert drawn["x"] >= box["x"] and right <= box["x"] + box["width"]
    assert row.locator("time .vr-nowrap").evaluate(YEAR_FIRST)

    link = row.locator("a.vr-row-link")
    expect(link).to_have_accessible_name(
        re.compile(rf"النتائج المعادة للفحص CBC للعينة {re.escape(order.specimen.code)}")
    )
    link.click()
    expect(page).to_have_url(re.compile(rf"/results/orders/{order.pk}/$"))
    expect(main).to_have_attribute("lang", "en")
    complete(reader, order)
    page.goto("/results/returned/?entrant=me")
    none_left = "لا توجد أوامر فحص معادة تطابق عوامل التصفية هذه"
    expect(main.get_by_text(none_left, exact=True)).to_be_visible()
    expect(rows).to_have_count(0)
    assert page.console_errors == []


def test_critical_results_in_arabic(page: Page, demo, view):
    """A technologist's dashboard opens the critical results nobody has called about in Arabic. A
    value above a limit keeps its sign, number and unit in order, and each record stays on its
    card. The call log it opens is still in English; once a call is recorded, the list says in
    Arabic that nothing is waiting."""
    from accounts.models import User
    from results.call_selectors import uncalled_results
    from results.calls import record_call
    from results.tests.conftest import enter
    from results.tests.test_critical_results import call_data

    reader = User.objects.get(username="demo_technologist")
    order = uncalled_results(reader).get().order
    enter(reader, order, {"WBC": ">21.40"}, reason="Synthetic reason: above the analyzer's range.")
    result = uncalled_results(reader).get()
    sign_in(page, reader.username, demo.password)
    open_language(page, re.compile(r"^(Demo |Account)"), "Language")
    page.get_by_role("radio", name="العربية").check()
    page.get_by_role("button", name="Save", exact=True).click()
    expect(page).to_have_url(re.compile(r"/$"))
    main = page.locator("#main")
    main.locator('a[href$="/results/critical/"]').first.click()
    expect(page).to_have_url(re.compile(r"/results/critical/$"))
    expect(main).to_have_attribute("lang", "ar")
    expect(main.get_by_role("heading", level=1, name="نتائج حرجة دون اتصال")).to_be_visible()
    rows = main.locator("tbody tr")
    expect(rows).to_have_count(1)
    row = rows.first
    expect(row.locator(".vr-status")).to_have_text("مرتفعة")
    expect(row).to_contain_text(f"النسخة {result.revision}")
    expect(main.locator(".vr-pagination p.vr-count")).to_contain_text("نتائج")
    if not view.phone:
        expect(main.get_by_role("columnheader", name="وقت التحديد")).to_be_visible()

    value = row.locator(".vr-id-text", has_text=">21.40")
    drawn = value.evaluate(READS)
    assert drawn["text"].startswith(">21.40 "), drawn
    assert not drawn["back"], f"drawn out of order: {drawn}"
    assert row.locator("time .vr-nowrap").evaluate(YEAR_FIRST)
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
    box = row.bounding_box()
    for part in row.locator(".vr-id, .vr-id-text, bdi, time, .vr-status, .btn").all():
        drawn = part.bounding_box()
        if drawn:
            right = drawn["x"] + drawn["width"]
            assert drawn["x"] >= box["x"] and right <= box["x"] + box["width"]

    named = rf"WBC للعينة {re.escape(order.specimen.code)}"
    expect(row.locator("a.btn")).to_have_accessible_name(re.compile(rf"^تسجيل اتصال ?: {named}"))
    link = row.locator("a.vr-row-link")
    expect(link).to_have_accessible_name(re.compile(rf"سجل اتصالات {named}"))
    link.click()
    expect(page).to_have_url(re.compile(rf"/accessions/{order.accession_id}/calls/$"))
    expect(main).to_have_attribute("lang", "en")
    record_call(**call_data(reader, result.revisions.get(number=result.revision)))
    page.goto("/results/critical/")
    expect(main.get_by_text("لا توجد نتائج حرجة بانتظار اتصال", exact=True)).to_be_visible()
    expect(rows).to_have_count(0)
    assert page.console_errors == []


def test_report_deliveries_in_arabic(page: Page, demo, view):
    """A dashboard count opens the versions with a copy still to mail in Arabic. Whom a version is
    about stays as it was released, on its card and in order, with its tags in Arabic. Another
    filter is chosen in the phone's sheet or beside the search on a desktop, and the delivery
    record that a row opens says that its page is in English."""
    from accessions.wording import SEX_NAMES
    from reports.tests.delivery_examples import pending_delivery

    version = pending_delivery().version
    subject = version.accession.subjects.order_by("sequence").first()
    sign_in(page, "demo_client_services", demo.password)
    open_language(page, re.compile(r"^(Demo |Account)"), "Language")
    page.get_by_role("radio", name="العربية").check()
    page.get_by_role("button", name="Save", exact=True).click()
    expect(page).to_have_url(re.compile(r"/$"))
    page.locator('[data-figure="reports.pending_deliveries"] a.vr-queue-link').click()
    expect(page).to_have_url(re.compile(r"/reports/deliveries/\?show=pending$"))
    main = page.locator("#main")
    expect(main).to_have_attribute("lang", "ar")
    expect(main.get_by_role("heading", level=1, name="تسليم التقارير")).to_be_visible()
    active = main.locator(".vr-filter-summary" if view.phone else ".vr-chips")
    expect(active).to_contain_text(re.compile(r"عرض:\s+بريد وفاكس لم يُسجَّلا"))
    rows = main.locator("tbody tr")
    expect(rows).to_have_count(1)
    expect(main.locator(".vr-pagination p.vr-count")).to_contain_text("إصدارات")
    row = rows.first
    expect(row.locator("bdi").first).to_have_text(version.accession.submitter.name)
    tags = row.locator(".vr-signalment")
    expect(tags).to_have_attribute("aria-label", "أوصاف الحيوان عند الجمع")
    with translation.override("ar"):
        expect(tags).to_contain_text(str(SEX_NAMES[subject.sex]))
    if not view.phone:
        expect(main.get_by_role("columnheader", name="مستلمون إضافيون")).to_be_visible()

    # The report number and the time keep their order; from the right, the species comes first.
    code = row.locator("a.vr-row-link").evaluate(READS)
    assert code["text"] == version.code and not code["back"], f"drawn out of order: {code}"
    assert row.locator("time").evaluate(YEAR_FIRST)
    species, breed = (tags.locator("li").nth(n).bounding_box() for n in (0, 1))
    assert species["x"] > breed["x"]
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
    box = row.bounding_box()
    for part in row.locator(".vr-id, bdi, time, .btn, .vr-signalment li").all():
        drawn = part.bounding_box()
        if drawn:
            right = drawn["x"] + drawn["width"]
            assert drawn["x"] >= box["x"] - 1 and right <= box["x"] + box["width"] + 1

    scope = main
    if view.phone:
        main.get_by_role("button", name=re.compile("^التصفية والترتيب")).click()
        scope = page.get_by_role("dialog", name="التصفية والترتيب")
        expect(scope).to_be_visible()
    pick(scope.get_by_label("عرض", exact=True).first, label="كل عمليات التسليم")
    scope.get_by_role("button", name="تطبيق", exact=True).click()
    expect(page).not_to_have_url(re.compile(r"show=pending"))
    expect(rows).to_have_count(1)
    page.goto("/reports/deliveries/?q=nothing-like-this")
    expect(main.get_by_text("لا توجد عمليات تسليم تطابق عوامل التصفية هذه")).to_be_visible()

    page.goto("/reports/deliveries/")
    record = row.locator("a.btn")
    expect(record).to_have_accessible_name(
        re.compile(rf"^سجل التسليم للتقرير {re.escape(version.code)}")
    )
    record.click()
    expect(page).to_have_url(re.compile(rf"#version-{version.pk}$"))
    expect(main).to_have_attribute("lang", "en")
    assert page.console_errors == []


def test_send_outs_in_arabic(page: Page, demo, view):
    """A dashboard count opens the send-outs not shipped yet in Arabic. Whom an order is about stays
    as entered, on its card and in order, with its stage, how late its report is and its tags in
    Arabic. Another stage is chosen in the phone's sheet or beside the search on a desktop, and a
    row opens its referral in Arabic."""
    from referrals.selectors import current

    row_shipped = current().get(shipped_on__isnull=False)
    order = row_shipped.order
    subject = order.specimen.subject
    sign_in(page, "demo_client_services", demo.password)
    open_language(page, re.compile(r"^(Demo |Account)"), "Language")
    page.get_by_role("radio", name="العربية").check()
    page.get_by_role("button", name="Save", exact=True).click()
    expect(page).to_have_url(re.compile(r"/$"))
    page.locator('[data-figure="referrals.unshipped"] a.vr-queue-link').click()
    expect(page).to_have_url(re.compile(r"/referrals/\?state=unshipped"))
    main = page.locator("#main")
    expect(main).to_have_attribute("lang", "ar")
    expect(main.get_by_role("heading", level=1, name="الإحالات الخارجية")).to_be_visible()
    active = main.locator(".vr-filter-summary" if view.phone else ".vr-chips")
    expect(active).to_contain_text(re.compile(r"عرض:\s+محالة ولم تُشحن"))
    rows = main.locator("tbody tr")
    expect(rows).to_have_count(1)
    expect(rows.locator(".vr-status").first).to_have_text("لم تُشحن")

    scope = main
    if view.phone:
        main.get_by_role("button", name=re.compile("^التصفية والترتيب")).click()
        scope = page.get_by_role("dialog", name="التصفية والترتيب")
        expect(scope).to_be_visible()
    pick(scope.get_by_label("عرض", exact=True).first, label="في انتظار تقرير")
    scope.get_by_role("button", name="تطبيق", exact=True).click()
    expect(page).to_have_url(re.compile(r"state=waiting"))
    expect(rows).to_have_count(1)
    expect(main.locator(".vr-pagination p.vr-count")).to_contain_text("أوامر فحص")
    row = rows.first
    expect(row.locator("bdi").first).to_have_text(order.accession.submitter.name)
    expect(row.locator("td bdi", has_text=row_shipped.laboratory_name)).to_be_visible()
    stage, late = (row.locator(".vr-status").nth(n) for n in (0, 1))
    expect(stage).to_have_text("في انتظار تقرير")
    expect(late).to_have_text(re.compile("التأخر"))
    tags = row.locator(".vr-signalment")
    expect(tags).to_have_attribute("aria-label", "أوصاف الحيوان عند الجمع")
    expect(tags.locator(".vr-signalment-species")).to_have_text(subject.species_name)
    if not view.phone:
        expect(main.get_by_role("columnheader", name="تاريخ الشحن")).to_be_visible()

    # Numbers and dates keep their order; from the right, the species comes first.
    for code in row.locator("a.vr-row-link, td .vr-id").all():
        drawn = code.evaluate(READS)
        assert not drawn["back"], f"drawn out of order: {drawn}"
    for day in row.locator("time .vr-nowrap").all():
        if day.is_visible():
            assert day.evaluate(YEAR_FIRST)
    species, kind = (tags.locator("li").nth(n).bounding_box() for n in (0, 1))
    assert species["x"] > kind["x"]
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
    box = row.bounding_box()
    for part in row.locator(".vr-id, bdi, time, .vr-status, .vr-signalment li").all():
        drawn = part.bounding_box()
        if drawn:
            right = drawn["x"] + drawn["width"]
            assert drawn["x"] >= box["x"] - 1 and right <= box["x"] + box["width"] + 1

    page.goto("/referrals/?q=nothing-like-this")
    expect(main.get_by_text("لا توجد إحالات خارجية تطابق عوامل التصفية هذه")).to_be_visible()
    page.goto("/referrals/?state=waiting")
    link = row.locator("a.vr-row-link")
    expect(link).to_have_accessible_name(
        re.compile(rf"{re.escape(order.test_code)} للعينة {re.escape(order.specimen.code)}")
    )
    link.click()
    expect(page).to_have_url(re.compile(rf"/referrals/{order.pk}/"))
    expect(main).to_have_attribute("lang", "ar")
    expect(main.locator(".vr-page-meta .vr-status")).to_have_text("في انتظار تقرير")
    assert page.console_errors == []


def test_a_referral_and_its_forms_in_arabic(page: Page, demo, view):
    """An order is referred, shipped, its report recorded and then withdrawn in Arabic, from the
    order's own page, which is in English. A refused form says why in Arabic and keeps what was
    typed. The referral's page follows each step in its facts and history, with the test,
    laboratory, numbers and reasons as entered and in order. On a narrow phone the page and a form
    fit in Spanish too, with a long tracking number."""
    from accessions.days import laboratory_today
    from accessions.order_models import OrderedTest
    from referrals.models import Laboratory

    order = OrderedTest.objects.filter(status="ordered", referral_history__isnull=True).first()
    laboratory, today = Laboratory.objects.get(), laboratory_today().isoformat()
    tracking, outside = "TRACK (7) 1Z 999 " + "X" * 60, "OUT (8) 2026-000001"
    sign_in(page, "demo_supervisor", demo.password)
    expect(page).to_have_url(re.compile(r"/$"))
    page.goto("/account/language/")
    page.get_by_role("radio", name="العربية").check()
    page.get_by_role("button", name="Save", exact=True).click()
    expect(page).to_have_url(re.compile(r"/$"))
    main, dialog = page.locator("#main"), page.locator("#vr-form-dialog")
    title = dialog.locator("#vr-form-title")

    def inspect(words):
        """The form is in Arabic under this title, fits its dialog and keeps records in order."""
        expect(title).to_have_text(words)
        expect(dialog.locator("[data-vr-form-page]")).to_have_attribute("lang", "ar")
        assert dialog.evaluate("(e) => e.scrollWidth <= e.clientWidth + 1")
        for record in dialog.locator(".vr-id-text, .vr-id").all():
            if re.search("[\u0600-\u06ff]", record.inner_text()):
                continue  # a demonstration specimen, marked in Arabic
            drawn = record.evaluate(READS)
            assert not drawn["back"], f"drawn out of order: {drawn}"

    def follow(stage, entries, latest):
        """The page is in Arabic at this stage, fits the screen and keeps records in order."""
        expect(dialog).to_be_hidden()
        expect(page).to_have_url(re.compile(rf"/referrals/{order.pk}/$"))
        expect(main).to_have_attribute("lang", "ar")
        expect(main.locator(".vr-page-meta .vr-status")).to_have_text(stage)
        history = main.locator(".vr-history-item")
        expect(history).to_have_count(entries)
        expect(history.first).to_contain_text(latest)
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
        for record in main.locator(".vr-id-text, .vr-id").all():
            if re.search("[\u0600-\u06ff]", record.inner_text()):
                continue  # a demonstration specimen, marked in Arabic
            drawn = record.evaluate(READS)
            assert not drawn["back"], f"drawn out of order: {drawn}"

    page.goto(f"/accessions/orders/{order.pk}/")
    expect(main).to_have_attribute("lang", "en")
    main.get_by_role("link", name="Refer order", exact=True).click()
    inspect("إحالة أمر الفحص")
    pick(field(dialog, "مختبر الإحالة"), label=f"\u2066{laboratory}\u2069")
    dialog.get_by_role("button", name="إحالة أمر الفحص", exact=True).click()
    follow("لم تُشحن", 1, "أُحيل أمر الفحص · النسخة 1")
    expect(main.locator(".vr-facts").first).to_contain_text(laboratory.name)

    main.get_by_role("link", name="تسجيل الشحن", exact=True).click()
    inspect("تسجيل الشحن")
    save = dialog.get_by_role("button", name="تسجيل الشحن", exact=True)
    shipped = field(dialog, "تاريخ الشحن")
    shipped.fill("2001-01-01")
    field(dialog, "رقم التتبع").fill(tracking)
    save.click()
    expect(dialog.get_by_text("استخدم تاريخًا", exact=False).first).to_be_visible()
    expect(field(dialog, "رقم التتبع")).to_have_value(tracking)
    inspect("تسجيل الشحن")
    shipped.fill(today)
    save.click()
    follow("في انتظار تقرير", 2, "سُجّل الشحن · النسخة 2")
    expect(main.locator(".vr-facts").first).to_contain_text(tracking)

    main.get_by_role("link", name="تسجيل التقرير", exact=True).click()
    inspect("تسجيل التقرير")
    field(dialog, "تاريخ استلام التقرير").fill(today)
    field(dialog, "رقم سجل الاستقبال لدى مختبر الإحالة").fill(outside)
    chosen = dialog.locator("input[type=file]")
    confirm = dialog.get_by_role("checkbox", name="تحققت من أن هذا التقرير يخص أمر الفحص هذا.")
    save = dialog.get_by_role("button", name="تسجيل التقرير", exact=True)
    chosen.set_input_files({"name": "scan.pdf", "mimeType": "application/pdf", "buffer": b"Text"})
    confirm.check()
    save.click()
    expect(dialog.get_by_text("هذا ليس ملف PDF.", exact=False).first).to_be_visible()
    expect(field(dialog, "رقم سجل الاستقبال لدى مختبر الإحالة")).to_have_value(outside)
    inspect("تسجيل التقرير")
    dialog.get_by_label("استبعاد الملفات المدرجة التي لا أختارها مرة أخرى").check()
    chosen.set_input_files({"name": "copy.txt", "mimeType": "text/plain", "buffer": b"Synthetic"})
    confirm.check()
    save.click()
    follow("استُلم التقرير", 3, "استُلم التقرير · النسخة 3")
    expect(main.get_by_role("link", name="تنزيل التقرير الوارد", exact=True)).to_be_visible()

    main.get_by_role("link", name="سحب التقرير", exact=True).click()
    inspect("سحب التقرير")
    field(dialog, "سبب السحب").fill("Wrong file (2).")
    dialog.get_by_role("button", name="سحب التقرير", exact=True).click()
    follow("سُحب التقرير", 4, "سُحب التقرير · النسخة 3")
    expect(main.locator(".vr-history-item").first).to_contain_text("Wrong file (2).")

    if view.phone:
        page.goto("/account/language/")
        page.get_by_role("radio", name="Español").check()
        page.get_by_role("button", name="حفظ", exact=True).click()
        expect(page).to_have_url(re.compile(r"/$"))
        page.set_viewport_size({"width": 320, "height": 800})
        page.goto(f"/referrals/{order.pk}/")
        expect(main).to_have_attribute("lang", "es")
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
        main.get_by_role("link", name="Sustituir informe", exact=True).click()
        expect(title).to_have_text("Sustituir informe")
        assert dialog.evaluate("(e) => e.scrollWidth <= e.clientWidth + 1")
    assert page.console_errors == []


def test_referral_laboratories_in_arabic(page: Page, demo, view):
    """A supervisor opens the register from Send-outs in Arabic, and a laboratory from it. Names and
    codes stay as entered, on the card and in order. The form that retires a laboratory asks in
    Arabic for the reason and keeps the rest; the page confirms the change, its history says what
    changed, and the breadcrumb goes back to the register, whose form refuses a code that is taken.
    A status is chosen in the phone's sheet or beside the search on a desktop."""
    from referrals.models import Laboratory

    laboratory = Laboratory.objects.get()
    Laboratory.objects.create(code="DEMO-N2", name="Example North Laboratory (2)")
    sign_in(page, "demo_supervisor", demo.password)
    open_language(page, re.compile(r"^(Demo |Account)"), "Language")
    page.get_by_role("radio", name="العربية").check()
    page.get_by_role("button", name="Save", exact=True).click()
    expect(page).to_have_url(re.compile(r"/$"))
    page.goto("/referrals/")
    main = page.locator("#main")
    main.get_by_role("link", name="مختبرات الإحالة", exact=True).click()
    expect(page).to_have_url(re.compile(r"/referrals/laboratories/$"))
    expect(main).to_have_attribute("lang", "ar")
    expect(main.get_by_role("heading", level=1, name="مختبرات الإحالة")).to_be_visible()
    rows = main.locator("tbody tr")
    expect(rows).to_have_count(2)
    expect(main.locator(".vr-pagination p.vr-count")).to_contain_text("مختبرات")
    expect(rows.last).to_contain_text("بلا مهلة")

    def in_order(scope):
        for record in scope.locator(".vr-id, .vr-id-text, bdi").all():
            if record.is_visible():
                drawn = record.evaluate(READS)
                assert not drawn["back"], f"drawn out of order: {drawn}"
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")

    in_order(main)
    for row in rows.all():
        box = row.bounding_box()
        for part in row.locator(".vr-id, bdi, .vr-status").all():
            drawn = part.bounding_box()
            assert drawn["x"] >= box["x"] - 1
            assert drawn["x"] + drawn["width"] <= box["x"] + box["width"] + 1

    rows.first.get_by_role("link", name=laboratory.name, exact=True).click()
    expect(page).to_have_url(re.compile(rf"/referrals/laboratories/{laboratory.pk}/"))
    expect(main).to_have_attribute("lang", "ar")
    expect(main.get_by_role("heading", level=1, name=laboratory.name, exact=True)).to_be_visible()
    expect(main.locator(".vr-page-meta")).to_contain_text("نشط")
    main.get_by_role("link", name="تعديل بيانات المختبر", exact=True).click()
    dialog = page.locator("#vr-form-dialog")
    expect(dialog).to_be_visible()
    expect(dialog.locator("[data-vr-form-page]")).to_have_attribute("lang", "ar")
    title = dialog.locator("#vr-form-title")
    expect(title).to_have_text(f"تعديل بيانات {laboratory.name}")
    in_order(dialog)
    dialog.get_by_label("نشط", exact=True).uncheck()
    save = dialog.get_by_role("button", name="حفظ التغييرات", exact=True)
    save.click()
    expect(dialog.locator(".vr-field-errors", has_text="هذا الحقل مطلوب")).to_have_count(1)
    expect(dialog.get_by_label("نشط", exact=True)).not_to_be_checked()
    field(dialog, "سبب التغيير").fill("Contract ended (July).")
    assert dialog.evaluate("(e) => e.scrollWidth <= e.clientWidth + 1")
    save.click()
    expect(dialog).to_be_hidden()
    expect(main.locator(".vr-messages")).to_contain_text("سُجّلت التغييرات مع سببها.")
    expect(main.locator(".vr-page-meta")).to_contain_text("متوقف")
    history = page.get_by_role("region", name="السجل", exact=True)
    entry = history.locator("li.vr-history-item", has_text="تعديل المختبر")
    expect(entry.locator(".vr-timeline-actor")).to_contain_text("بواسطة")
    expect(entry.locator(".vr-history-changes tbody th")).to_have_text("نشط")
    expect(entry.locator(".vr-history-changes tbody td")).to_have_text(["نعم", "لا"])
    expect(entry.locator(".vr-history-reason bdi")).to_have_text("Contract ended (July).")
    in_order(main)

    main.get_by_role("link", name="مختبرات الإحالة", exact=True).click()
    expect(page).to_have_url(re.compile(r"/referrals/laboratories/$"))
    main.get_by_role("link", name="مختبر إحالة جديد", exact=True).click()
    expect(dialog).to_be_visible()
    field(dialog, "الرمز").fill("demo-n2")
    field(dialog, "الاسم").fill("Example South Laboratory Inc.")
    dialog.get_by_role("button", name="إنشاء المختبر", exact=True).click()
    taken = dialog.locator(".vr-field-errors", has_text="يوجد بالفعل مختبر إحالة بهذا الرمز.")
    expect(taken).to_be_visible()
    expect(field(dialog, "الاسم")).to_have_value("Example South Laboratory Inc.")
    field(dialog, "الرمز").fill("demo-s1")
    dialog.get_by_role("button", name="إنشاء المختبر", exact=True).click()
    expect(dialog).to_be_hidden()
    added = "Example South Laboratory Inc."
    expect(main.locator(".vr-messages")).to_contain_text(f"أُضيف المختبر {added}.")
    main.get_by_role("link", name="تعديل بيانات المختبر", exact=True).click()
    expect(title).to_have_text(f"تعديل بيانات {added}")
    expect(title.locator(".vr-id-text")).to_have_text(added)
    in_order(title)  # the full stop stays at the end of the name
    expect(dialog.locator(":focus")).to_have_count(1)  # a key pressed sooner is lost
    page.keyboard.press("Escape")
    expect(dialog).to_be_hidden()
    main.get_by_role("link", name="مختبرات الإحالة", exact=True).click()
    expect(page).to_have_url(re.compile(r"/referrals/laboratories/$"))
    expect(rows).to_have_count(3)
    scope = main
    if view.phone:
        main.get_by_role("button", name=re.compile("^التصفية والترتيب")).click()
        scope = page.get_by_role("dialog", name="التصفية والترتيب")
        expect(scope).to_be_visible()
    pick(scope.get_by_label("الحالة", exact=True).first, label="متوقف")
    scope.get_by_role("button", name="تطبيق", exact=True).click()
    expect(page).to_have_url(re.compile(r"active=no"))
    expect(rows).to_have_count(1)
    expect(rows.first).to_contain_text(laboratory.code)
    page.goto("/referrals/laboratories/?q=nothing-like-this")
    expect(main.get_by_text("لا توجد مختبرات تطابق عوامل التصفية هذه")).to_be_visible()
    assert page.console_errors == []


def test_holds_in_arabic(page: Page, demo, view):
    """The dashboard's count opens the holds in force in Arabic with how many orders wait. What a
    hold applies to and its reference keep their order, another status is chosen in the phone's
    sheet or beside the search on a desktop, and the form that the list opens places a hold: a save
    without its fields says in Arabic what is missing and keeps the rest."""
    from datetime import timedelta

    from accessions.days import laboratory_today
    from accessions.order_models import OrderedTest
    from accounts.models import User
    from holds.tests.examples import place
    from runs.models import Run

    supervisor = User.objects.get(username=STAFF)
    order = OrderedTest.objects.filter(status="ordered").order_by("pk").first()
    run = Run.objects.filter(positions__order__isnull=False).order_by("pk").first()
    tomorrow = laboratory_today() + timedelta(days=1)
    on_order = place(supervisor, order, reference="NC-2026-0042 (2)")
    on_run = place(supervisor, run_id=run.pk, starts_on=tomorrow, ends_on=tomorrow)
    sign_in(page, STAFF, demo.password)
    open_language(page, re.compile(r"^(Demo |Account)"), "Language")
    page.get_by_role("radio", name="العربية").check()
    page.get_by_role("button", name="Save", exact=True).click()
    expect(page).to_have_url(re.compile(r"/$"))
    page.locator('[data-figure="holds.active"] a.vr-queue-link').click()
    expect(page).to_have_url(re.compile(r"/holds/\?state=active$"))
    main = page.locator("#main")
    expect(main).to_have_attribute("lang", "ar")
    expect(main.get_by_role("heading", level=1, name="الإيقافات")).to_be_visible()
    expect(main.locator(".vr-page-intro")).to_contain_text("أوامر الفحص الموقوفة: 1.")
    expect(main.get_by_role("link", name="التقارير المتأثرة")).to_be_visible()
    active = main.locator(".vr-filter-summary" if view.phone else ".vr-chips")
    expect(active).to_contain_text(re.compile(r"الحالة:\s+سارٍ"))
    rows = main.locator("tbody tr")
    expect(rows).to_have_count(1)

    def inspect(row, hold, status, scope):
        expect(row.get_by_role("link", name=f"إيقاف {hold.pk}", exact=True)).to_be_visible()
        expect(row.locator(".vr-status")).to_have_text(status)
        expect(row).to_contain_text(scope)
        for code in row.locator("td .vr-id, td bdi").all():
            drawn = code.evaluate(READS)
            assert not drawn["back"], f"drawn out of order: {drawn}"
        for day in row.locator("time .vr-nowrap").all():
            if day.is_visible():
                assert day.evaluate(YEAR_FIRST)
        box = row.bounding_box()
        for part in row.locator(".vr-id, bdi, time, .vr-status").all():
            drawn = part.bounding_box()
            if drawn:
                assert drawn["x"] >= box["x"] - 1
                assert drawn["x"] + drawn["width"] <= box["x"] + box["width"] + 1
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")

    inspect(rows.first, on_order, "سارٍ", f"{order.accession.number} · 1 أمر فحص")
    expect(rows.first.locator("td bdi")).to_have_text(on_order.reference)
    if not view.phone:
        expect(main.get_by_role("columnheader", name="ينطبق على")).to_be_visible()
    expect(main.locator(".vr-pagination p.vr-count")).to_contain_text("إيقافات")

    scope = main
    if view.phone:
        main.get_by_role("button", name=re.compile("^التصفية والترتيب")).click()
        scope = page.get_by_role("dialog", name="التصفية والترتيب")
        expect(scope).to_be_visible()
    pick(scope.get_by_label("الحالة", exact=True).first, label="مجدول")
    scope.get_by_role("button", name="تطبيق", exact=True).click()
    expect(page).to_have_url(re.compile(r"state=scheduled"))
    expect(rows).to_have_count(1)
    inspect(rows.first, on_run, "مجدول", f"دفعة التشغيل {run.number}")

    page.goto("/holds/?q=nothing-like-this")
    expect(main.get_by_text("لا توجد إيقافات تطابق عوامل التصفية هذه")).to_be_visible()
    new = main.get_by_role("link", name="إيقاف جديد لأوامر فحص", exact=True)
    new.click()
    dialog = page.locator("#vr-form-dialog")
    expect(dialog).to_be_visible()
    create = dialog.get_by_role("button", name="إنشاء الإيقاف", exact=True)
    expect(create).to_be_visible()
    expect(dialog.locator("[data-vr-form-page]")).to_have_attribute("lang", "ar")
    expect(dialog.locator(":focus")).to_have_count(1)  # a key pressed sooner is lost
    page.keyboard.press("Escape")
    expect(new).to_be_focused()

    new.click()
    expect(dialog).to_be_visible()
    field(dialog, "المرجع الخارجي").fill("NC-2026-0043 (3)")
    create.click()
    expect(dialog.locator(".vr-field-errors", has_text="هذا الحقل مطلوب")).to_have_count(3)
    expect(field(dialog, "المرجع الخارجي")).to_have_value("NC-2026-0043 (3)")
    named = f"{order.specimen.code} · {order.test_code} · {order.test_name}"
    choice = field(dialog, "أوامر الفحص")
    pick(choice, label=named)
    chosen = dialog.locator(".ts-wrapper .item", has_text=named)
    expect(chosen).to_be_visible()
    # A code that starts with digits stays first, in the choice and in the menu it comes from.
    drawn = chosen.evaluate(READS)
    assert not drawn["back"], f"drawn out of order: {drawn}"
    another = OrderedTest.objects.filter(status="ordered").exclude(pk=order.pk).first()
    choice.press_sequentially(another.specimen.code)
    offered = dialog.locator(".ts-dropdown .vr-ts-text", has_text=another.specimen.code).first
    expect(offered).to_be_visible()
    drawn = offered.evaluate(READS)
    assert not drawn["back"], f"drawn out of order: {drawn}"
    for _typed in another.specimen.code:
        page.keyboard.press("Backspace")
    today = laboratory_today()
    field(dialog, "اليوم الأخير").fill((today - timedelta(days=1)).isoformat())
    field(dialog, "السبب").fill("Check the tube (rack 2).")
    assert dialog.evaluate("(e) => e.scrollWidth <= e.clientWidth + 1")
    create.click()
    late = dialog.locator(".vr-field-errors", has_text="يجب أن يكون اليوم الأخير")
    expect(late).to_be_visible()
    expect(dialog).to_contain_text(named)
    field(dialog, "اليوم الأخير").fill(today.isoformat())
    create.click()
    expect(dialog).to_be_hidden()
    expect(main.locator(".vr-messages")).to_contain_text("أُنشئ الإيقاف.")
    expect(main.locator("dl.vr-facts")).to_contain_text("NC-2026-0043 (3)")
    assert page.console_errors == []


def records_in_order(page: Page) -> None:
    """Each record on a right-to-left page is drawn as entered and stays in its row or fact, and the
    page does not scroll sideways."""
    main = page.locator("#main")
    # The foot repeats the page's title, which can be Arabic and then reads right to left.
    records = ".vr-id:not(.vr-record-foot *), .vr-id-text, bdi, .vr-page-meta time"
    for record in main.locator(records).all():
        if record.is_visible():
            drawn = record.evaluate(READS)
            assert not drawn["back"], f"drawn out of order: {drawn}"
    for day in main.locator(".vr-page-meta time").all():
        assert day.evaluate(YEAR_FIRST)
    for row in main.locator("tbody tr, dl.vr-facts > div").all():
        box = row.bounding_box()
        shown = ":is(.vr-id, .vr-id-text, bdi):not(.visually-hidden *)"
        for part in row.locator(shown).all():
            drawn = part.bounding_box()
            if drawn:
                name = part.inner_text()
                assert drawn["x"] >= box["x"] - 1, name
                assert drawn["x"] + drawn["width"] <= box["x"] + box["width"] + 1, name
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")


def test_a_hold_in_arabic(page: Page, demo, view):
    """The register opens a hold in Arabic: its dates, facts and orders read in Arabic, and each
    number, test, specimen and reference keeps its order and stays on its card. The form that lifts
    it shows the hold in Arabic with each date whole; the page then confirms it, its history names
    both decisions, and the breadcrumb goes back to the register. A run's hold names its orders."""
    from accessions.days import laboratory_today
    from accessions.order_models import OrderedTest
    from accounts.models import User
    from holds.tests.examples import place
    from runs.models import Run

    supervisor = User.objects.get(username=STAFF)
    order = OrderedTest.objects.filter(status="ordered").order_by("pk").first()
    others = order.accession.orders.exclude(status="cancelled").exclude(pk=order.pk)
    chosen = [order, *others[:2]]
    run = Run.objects.filter(positions__order__isnull=False).order_by("pk").first()
    hold = place(supervisor, *chosen, reference="NC-2026-0042 (2)")
    on_run = place(supervisor, run_id=run.pk)
    sign_in(page, STAFF, demo.password)
    open_language(page, re.compile(r"^(Demo |Account)"), "Language")
    page.get_by_role("radio", name="العربية").check()
    page.get_by_role("button", name="Save", exact=True).click()
    expect(page).to_have_url(re.compile(r"/$"))
    main = page.locator("#main")

    page.goto("/holds/")
    main.get_by_role("link", name=f"إيقاف {hold.pk}", exact=True).click()
    expect(page).to_have_url(re.compile(rf"/holds/{hold.pk}/"))
    expect(main).to_have_attribute("lang", "ar")
    expect(main.get_by_role("heading", level=1, name=f"إيقاف {hold.pk}")).to_be_visible()
    meta = main.locator(".vr-page-meta")
    expect(meta).to_contain_text("سارٍ")
    expect(meta).to_contain_text(order.accession.number)
    expect(meta.locator("time")).to_have_text([laboratory_today().isoformat()] * 2)
    expect(main.get_by_text("المراجعة والإصدار معلّقان لهذه النتائج.")).to_be_visible()
    expect(main.locator("dl.vr-facts bdi", has_text=hold.reference)).to_be_visible()
    covered = main.get_by_role("region", name="أوامر الفحص المحددة")
    expect(covered.locator("tbody tr")).to_have_count(len(chosen))
    row = covered.locator("tbody tr", has_text=order.test_code).filter(has_text=order.specimen.code)
    expect(row).to_have_count(1)
    expect(row).to_contain_text("مطلوب")
    named = f"{order.test_code} · {order.test_name}"
    assert row.locator("a.vr-row-link").inner_text() == named  # with its spaces, on a card too
    records_in_order(page)

    main.get_by_role("link", name="رفع الإيقاف", exact=True).click()
    dialog = page.locator("#vr-form-dialog")
    expect(dialog).to_be_visible()
    expect(dialog.locator("[data-vr-form-page]")).to_have_attribute("lang", "ar")
    lifted = dialog.locator(".alert", has_text=f"إيقاف {hold.pk}")
    expect(lifted).to_contain_text("رفع هذا الإيقاف ينهيه فورًا.")
    expect(lifted.locator("time")).to_have_text([laboratory_today().isoformat()] * 2)
    for width in (320, page.viewport_size["width"]):
        page.set_viewport_size({**page.viewport_size, "width": width})
        for day in lifted.locator("time").all():
            assert day.evaluate("(e) => e.getClientRects().length") == 1  # whole, on one line
            assert day.evaluate(YEAR_FIRST)
        for record in lifted.locator(".vr-id-text, bdi").all():
            drawn = record.evaluate(READS)
            assert not drawn["back"], f"drawn out of order: {drawn}"
    field(dialog, "السبب").fill("The number matches (tube 2).")
    dialog.get_by_role("button", name="رفع الإيقاف", exact=True).click()
    expect(dialog).to_be_hidden()
    expect(main.locator(".vr-messages")).to_contain_text("رُفع الإيقاف.")
    expect(meta).to_contain_text("مرفوع")
    expect(main.get_by_role("button", name="رفع الإيقاف", exact=True)).to_be_disabled()
    expect(main.get_by_text("انتهى هذا الإيقاف.")).to_be_visible()
    history = page.get_by_role("region", name="السجل", exact=True)
    expect(history.locator("li.vr-history-item")).to_have_count(2)
    ended = history.locator("li.vr-history-item", has_text="رُفع الإيقاف")
    expect(ended.locator(".vr-timeline-actor")).to_contain_text("بواسطة")
    expect(ended.locator(".vr-history-reason bdi")).to_have_text("The number matches (tube 2).")
    records_in_order(page)

    main.get_by_role("link", name="سجل الإيقافات", exact=True).first.click()
    expect(page).to_have_url(re.compile(r"/holds/$"))
    main.get_by_role("link", name=f"إيقاف {on_run.pk}", exact=True).click()
    expect(meta).to_contain_text(f"دفعة التشغيل {run.number}")
    now = main.get_by_role("region", name="أوامر الفحص الموجودة الآن في دفعة التشغيل")
    expect(now.locator("tbody tr").first).to_be_visible()
    records_in_order(page)
    main.get_by_role("link", name="تقارير دفعة التشغيل هذه", exact=True).click()
    expect(page).to_have_url(re.compile(rf"/holds/affected/\?run={run.pk}$"))
    assert page.console_errors == []


def test_affected_reports_in_arabic(page: Page, demo, view):
    """The Holds tab opens the list in Arabic. A version's number, submitter and site keep their
    order and stay on its card, a day is chosen in the phone's sheet or beside the search on a
    desktop, and the recipients it opens read in Arabic with the number, the names and the
    destinations as recorded. The version itself says that it is in English."""
    from accessions.days import laboratory_date
    from accessions.models import Accession
    from accounts.models import User
    from reports import recipients
    from reports.tests.delivery_examples import grant, publish

    accession = Accession.objects.get(client_reference="CAH-8821")
    sender = User.objects.get(username="demo_client_services")
    farm = User.objects.get(username="demo_client_farm").client
    barn = farm.sites.filter(is_active=True).order_by("pk").first()
    lane, fax = "18 Example Lane\nSample, IL 62704", "+1 555 0100 (ext. 7)"
    grant(sender, accession, farm, "mail", destination=lane, site_id=barn.pk)
    grant(sender, accession, farm, "fax", destination=fax)
    version = publish(User.objects.get(username="demo_pathologist"), accession)
    mailed = version.deliveries.get(recipient__method="mail")
    recipients.record_dispatch(
        actor=sender, delivery_id=mailed.pk, shown=recipients.dispatch_token(sender, mailed)
    )
    sign_in(page, STAFF, demo.password)
    open_language(page, re.compile(r"^(Demo |Account)"), "Language")
    page.get_by_role("radio", name="العربية").check()
    page.get_by_role("button", name="Save", exact=True).click()
    expect(page).to_have_url(re.compile(r"/$"))
    page.goto("/holds/")
    main = page.locator("#main")
    main.get_by_role("link", name="التقارير المتأثرة").click()
    expect(page).to_have_url(re.compile(r"/holds/affected/$"))
    expect(main).to_have_attribute("lang", "ar")
    expect(main.get_by_role("heading", level=1, name="التقارير المتأثرة")).to_be_visible()

    def inspect(box, parts):
        """Each part inside `box` is drawn in order and within its edges."""
        edge = box.bounding_box()
        for part in box.locator(parts).all():
            drawn = part.bounding_box()
            if not drawn or drawn["width"] <= 1:  # read out only
                continue
            order = part.evaluate(READS)
            assert not order["back"], f"drawn out of order: {order}"
            assert drawn["x"] >= edge["x"] - 1
            assert drawn["x"] + drawn["width"] <= edge["x"] + edge["width"] + 1
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")

    scope = main
    if view.phone:
        main.get_by_role("button", name=re.compile("^التصفية والترتيب")).click()
        scope = page.get_by_role("dialog", name="التصفية والترتيب")
        expect(scope).to_be_visible()
    day = laboratory_date(version.released_at).isoformat()
    scope.get_by_label("تاريخ الإصدار من", exact=True).first.fill(day)
    scope.get_by_role("button", name="تطبيق", exact=True).click()
    expect(page).to_have_url(re.compile(rf"released_from={day}"))
    active = main.locator(".vr-filter-summary" if view.phone else ".vr-chips")
    expect(active).to_contain_text("تاريخ الإصدار من")
    row = main.locator("tbody tr").filter(has=page.get_by_role("link", name=version.code))
    expect(row).to_have_count(1)
    expect(row).to_contain_text("أولي")
    inspect(row, ".vr-id, bdi, time")
    name, site = row.locator("bdi").all()
    if view.phone:  # the site is under the submitter's name, not squeezed beside it
        assert site.bounding_box()["y"] > name.bounding_box()["y"]

    row.get_by_role("link", name=re.compile("^المستلمون")).click()
    expect(page).to_have_url(re.compile(rf"/holds/affected/{version.pk}/$"))
    expect(main).to_have_attribute("lang", "ar")
    heading = main.get_by_role("heading", level=1)
    expect(heading).to_contain_text("مستلمو التقرير")
    # The number's first group is drawn left of its last, although the words run right to left.
    assert heading.evaluate(
        """(element, code) => {
          const node = document.createTreeWalker(element, NodeFilter.SHOW_TEXT);
          while (node.nextNode()) {
            const at = node.currentNode.data.indexOf(code);
            if (at < 0) continue;
            const left = (from) => {
              const range = document.createRange();
              range.setStart(node.currentNode, from);
              range.setEnd(node.currentNode, from + 1);
              return range.getBoundingClientRect().left;
            };
            return left(at) < left(at + code.length - 1);
          }
          return false;
        }""",
        version.code,
    )
    copies = main.locator("table tbody tr")
    expect(copies).to_have_count(2)
    expect(copies.first).to_contain_text("البريد")
    expect(copies.first).to_contain_text("أُرسل بواسطة")
    expect(copies.last).to_contain_text("غير مسجَّل")
    expect(copies.last.locator("td .vr-id-text")).to_have_text(fax)
    for copy in copies.all():
        inspect(copy, "bdi, time, .vr-id-text")
    main.locator("dl a.vr-id").click()
    expect(page).to_have_url(re.compile(rf"/reports/versions/{version.pk}/$"))
    expect(main).to_have_attribute("lang", "en")
    assert page.console_errors == []


def test_runs_in_arabic(page: Page, demo, view):
    """The dashboard's count opens the runs someone else operates in Arabic. A run's number, test
    and instrument keep their order and stay on its card, a decision is chosen in the phone's sheet
    or beside the search on a desktop. The run that the list opens is in Arabic; the form that sets
    one up says it is in English."""
    from runs.models import Run
    from runs.seed import CHEMISTRY_INSTRUMENT, INSTRUMENT

    waiting = Run.objects.select_related("test").get(instrument=CHEMISTRY_INSTRUMENT)
    plate = Run.objects.select_related("test").get(instrument=INSTRUMENT)
    sign_in(page, "demo_technologist", demo.password)
    open_language(page, re.compile(r"^(Demo |Account)"), "Language")
    page.get_by_role("radio", name="العربية").check()
    page.get_by_role("button", name="Save", exact=True).click()
    expect(page).to_have_url(re.compile(r"/$"))
    page.locator('[data-figure="runs.awaiting_acceptance"] a.vr-queue-link').click()
    expect(page).to_have_url(re.compile(r"/runs/\?decision=awaiting$"))
    main = page.locator("#main")
    expect(main).to_have_attribute("lang", "ar")
    expect(main.get_by_role("heading", level=1, name="دفعات التشغيل")).to_be_visible()
    active = main.locator(".vr-filter-summary" if view.phone else ".vr-chips")
    expect(active).to_contain_text(re.compile(r"القرار:\s+بانتظار قبولك"))
    rows = main.locator("tbody tr")
    expect(rows).to_have_count(1)

    def inspect(run, stands):
        row = rows.filter(has=page.get_by_role("link", name=run.number, exact=True))
        expect(row).to_have_count(1)
        expect(row).to_contain_text(stands)
        name, instrument = row.locator("bdi").all()[:2]
        expect(name).to_have_text(run.test.name)
        expect(instrument).to_have_text(run.instrument)
        box = row.bounding_box()
        for part in row.locator(".vr-id, bdi, time, .vr-status").all():
            drawn = part.bounding_box()
            if not drawn:  # a column the screen leaves out
                continue
            if "vr-status" not in (part.get_attribute("class") or "").split():  # Arabic words
                order = part.evaluate(READS)
                assert not order["back"], f"drawn out of order: {order}"
            assert drawn["x"] >= box["x"] - 1
            assert drawn["x"] + drawn["width"] <= box["x"] + box["width"] + 1
        # The test's code follows its name's last line, not in a column beside a name that wraps.
        ends = [
            drawn["y"] + drawn["height"]
            for drawn in (name.bounding_box(), row.locator("td .vr-id").first.bounding_box())
        ]
        assert ends[1] >= ends[0] - 4
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")

    inspect(waiting, "بانتظار القبول")
    if not view.phone:
        expect(main.get_by_role("columnheader", name="يوم الإعداد")).to_be_visible()
    expect(main.locator(".vr-pagination p.vr-count")).to_contain_text("دفعات تشغيل")

    scope = main
    if view.phone:
        main.get_by_role("button", name=re.compile("^التصفية والترتيب")).click()
        scope = page.get_by_role("dialog", name="التصفية والترتيب")
        expect(scope).to_be_visible()
    pick(scope.get_by_label("القرار", exact=True).first, label="دون قرار")
    scope.get_by_role("button", name="تطبيق", exact=True).click()
    expect(page).to_have_url(re.compile(r"decision=undecided"))
    expect(rows).to_have_count(2)
    inspect(plate, "لم يُسجَّل شيء")

    page.goto("/runs/?q=nothing-like-this")
    expect(main.get_by_text("لا توجد دفعات تشغيل تطابق عوامل التصفية هذه")).to_be_visible()
    new = main.get_by_role("link", name="دفعة تشغيل جديدة", exact=True)
    new.click()
    dialog = page.locator("#vr-form-dialog")
    expect(dialog).to_be_visible()
    expect(dialog.get_by_role("button", name="إعداد دفعة التشغيل", exact=True)).to_be_visible()
    expect(dialog.locator("[data-vr-form-page]")).to_have_attribute("lang", "ar")
    expect(dialog.locator(":focus")).to_have_count(1)  # a key pressed sooner is lost
    page.keyboard.press("Escape")
    expect(new).to_be_focused()
    page.goto("/runs/?decision=awaiting")
    rows.first.locator("a.vr-row-link").click()
    expect(page).to_have_url(re.compile(rf"/runs/{waiting.pk}/"))
    expect(main).to_have_attribute("lang", "ar")
    expect(main.locator(".vr-page-meta")).to_contain_text("بانتظار القبول")
    assert page.console_errors == []


def test_a_run_in_arabic(page: Page, demo, view):
    """A run's page in Arabic: the plate keeps A1 at its top left as on the bench, records keep
    their order and stay on their card, and the run confirms in Arabic a control its form adds. In
    Spanish, on the narrowest phone, nothing runs off a card."""
    from runs.models import Run
    from runs.seed import CHEMISTRY_INSTRUMENT, INSTRUMENT

    judged = Run.objects.get(instrument=CHEMISTRY_INSTRUMENT)
    plate = Run.objects.get(instrument=INSTRUMENT)
    sign_in(page, "demo_technologist", demo.password)
    open_language(page, re.compile(r"^(Demo |Account)"), "Language")
    page.get_by_role("radio", name="العربية").check()
    page.get_by_role("button", name="Save", exact=True).click()
    expect(page).to_have_url(re.compile(r"/$"))
    main = page.locator("#main")

    def inspect():
        """Each record in the facts and the tables reads in order inside its card or row."""
        expect(main).to_have_attribute("lang", "ar")
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
        wrong = main.evaluate(
            """(main, reads) => {
              const back = eval(reads), wrong = [];
              const parts = ".vr-facts dd bdi, .vr-facts dd .vr-id-text, tbody .vr-id,"
                + "tbody .vr-id-text, tbody bdi, tbody time";
              for (const part of main.querySelectorAll(parts)) {
                const drawn = part.getBoundingClientRect();
                if (!drawn.width || part.closest(".visually-hidden")) continue;
                const row = part.closest("tr");
                if (back(part).back) wrong.push(["out of order", part.textContent]);
                if (!row || !window.matchMedia("(max-width: 575.98px)").matches) continue;
                if (part.closest('[dir="ltr"]')) continue;  // the plate scrolls in its own box
                const box = row.getBoundingClientRect();
                if (drawn.left < box.left - 1 || drawn.right > box.right + 1)
                  wrong.push(["off its card", part.textContent]);
              }
              return wrong;
            }""",
            READS,
        )
        assert wrong == []

    page.goto(f"/runs/{judged.pk}/")
    expect(main.get_by_role("table", name="قيم الضبط", exact=True)).to_be_visible()
    inspect()

    page.goto(f"/runs/{plate.pk}/")
    wells = main.get_by_role("table", name=re.compile("^حفر الطبق"))
    expect(wells).to_be_visible()
    first, below, beside = (
        wells.locator("tbody tr").nth(row).locator("td").nth(column).bounding_box()
        for row, column in ((0, 0), (1, 0), (0, 1))
    )
    assert beside["x"] > first["x"] and below["y"] > first["y"]
    codes = wells.locator(".vr-id")
    expect(codes).not_to_have_count(0)
    for code in codes.all():  # the plate scrolls; a code never breaks inside itself
        assert code.evaluate("(e) => e.getClientRects().length") == 1
    if view.phone:  # its first column is in sight, and the letters stay at its left
        assert 0 <= first["x"] < page.viewport_size["width"]
        shadow = wells.evaluate(
            """async (table) => {
              const wrap = table.closest(".vr-table-wrap");
              wrap.scrollLeft = 60;
              await new Promise((done) => setTimeout(done, 200));
              const edge = getComputedStyle(table.querySelector("tbody th")).boxShadow;
              wrap.scrollLeft = 0;
              return edge;
            }"""
        )
        assert re.search(r"(^|\) )-12px 0px", shadow), shadow
    inspect()

    add = main.get_by_role("link", name="إضافة عينة ضبط", exact=True)
    add.click()
    dialog = page.locator("#vr-form-dialog")
    expect(dialog).to_be_visible()
    expect(dialog.locator("[data-vr-form-page]")).to_have_attribute("lang", "ar")
    field(dialog, "عينة الضبط").fill("Calibrator (2)")
    dialog.get_by_role("button", name="إضافة عينة ضبط", exact=True).click()
    expect(dialog).to_be_hidden()
    expect(main.locator(".vr-messages")).to_contain_text("أُضيفت")
    expect(wells).to_contain_text("Calibrator (2)")
    inspect()

    if view.phone:
        page.goto("/account/language/")
        page.get_by_role("radio", name="Español").check()
        page.locator("#main form [type=submit]").first.click()
        expect(page.locator("html")).to_have_attribute("lang", "es")
        page.set_viewport_size({"width": 320, "height": 844})
        for run in (judged, plate):
            page.goto(f"/runs/{run.pk}/")
            expect(main).to_have_attribute("lang", "es")
            off = main.evaluate(
                """(main) => [...main.querySelectorAll('.vr-table-wrap:not([dir="ltr"])')]
                  .filter((wrap) => wrap.scrollWidth > wrap.clientWidth + 1)
                  .map((wrap) => wrap.querySelector("table").getAttribute("aria-label"))"""
            )
            assert off == []
            assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
    assert page.console_errors == []


def more_open_orders(test) -> None:
    """Order `test` on the accepted specimens without it: a list this long gets a filter."""
    from django.core.exceptions import ValidationError

    from accessions.orders import order_tests
    from accessions.specimen_models import TESTABLE, Specimen
    from accounts.models import User

    admin = User.objects.get(username="demo_admin")
    without = Specimen.objects.exclude(orders__test=test)
    for number, specimen in enumerate(without.filter(decision__in=TESTABLE)):
        try:
            order_tests(
                actor=admin,
                specimen_id=specimen.pk,
                expected_revision=specimen.revision,
                tests=[test.pk],
                revisions_shown={test.pk: test.current_revision.number},
                priority="routine" if number % 4 else "stat",
                outside_reason="Synthetic demonstration order.",
            )
        except ValidationError:  # a cancelled accession takes no order
            continue


def test_the_forms_of_a_run_in_arabic(page: Page, demo, view):
    """The forms that change a run, in Arabic: records keep their order in options, headings and
    ranges, an order reads as one line of text, the filter of a long list says what it shows, and a
    refusal keeps what was typed. In Spanish, on the narrowest phone, nothing runs off a form."""
    from runs.models import Run
    from runs.seed import CHEMISTRY_INSTRUMENT, INSTRUMENT
    from runs.services import eligible_orders

    judged = Run.objects.get(instrument=CHEMISTRY_INSTRUMENT)
    plate = Run.objects.get(instrument=INSTRUMENT)
    more_open_orders(plate.test)
    waiting = len(eligible_orders(plate.test_id))
    assert waiting > 10
    sign_in(page, "demo_admin", demo.password)
    open_language(page, re.compile(r"^(Demo |Account)"), "Language")
    page.get_by_role("radio", name="العربية").check()
    page.get_by_role("button", name="Save", exact=True).click()
    expect(page).to_have_url(re.compile(r"/$"))
    dialog = page.locator("#vr-form-dialog")
    refused = dialog.locator(".vr-field-errors")

    def opened(address):
        page.goto(address)
        expect(dialog.locator('#vr-form-content[aria-busy="false"] form.vr-form')).to_be_visible()

    def inspect():
        """Every record reads in order, and the form does not scroll sideways."""
        expect(dialog.locator("[data-vr-form-page]")).to_have_attribute("lang", "ar")
        wrong = dialog.evaluate(
            """(dialog, reads) => {
              const back = eval(reads);
              return [...dialog.querySelectorAll("bdi, .vr-id, .vr-id-text")]
                .filter((part) => part.getClientRects().length && !part.closest(".vr-status"))
                .filter((part) => back(part).back).map((part) => part.textContent);
            }""",
            READS,
        )
        assert wrong == []
        assert dialog.evaluate("(e) => e.scrollWidth <= e.clientWidth + 1")

    def send(name):
        dialog.get_by_role("button", name=name, exact=True).click()

    opened("/runs/new/")
    inspect()
    layouts = dialog.locator('select[name="layout"] option').all_text_contents()
    assert any("\u20668 × 12\u2069" in text for text in layouts), layouts

    opened(f"/runs/{plate.pk}/orders/")
    inspect()
    orders = dialog.locator(".vr-choices .form-check")
    expect(orders).to_have_count(waiting)
    # On a phone the label is a flex box: its words and records stay one piece of text.
    assert orders.locator("label").evaluate_all(
        "(all) => all.every((e) => e.children.length === 1)"
    )
    dialog.get_by_role("searchbox", name="تصفية الخيارات", exact=True).fill("stat")
    urgent = orders.filter(has_text="STAT")
    expect(orders.locator("visible=true").locator("label")).to_have_count(urgent.count())
    expect(dialog.locator(".vr-choice-filter [role=status]")).to_have_text(
        f"المعروض {urgent.count()} من {waiting}؛ تبقى التحديدات محفوظة."
    )
    orders.first.get_by_role("checkbox").check()
    send("إضافة أوامر فحص")
    expect(dialog).to_be_hidden()
    expect(page.locator("#main .vr-messages")).to_contain_text("أُضيفت أوامر الفحص")

    opened(f"/runs/{plate.pk}/controls/")
    field(dialog, "عينة الضبط").fill("Calibrator (2)")
    field(dialog, "الحفرة").fill("Z1")
    send("إضافة عينة ضبط")
    expect(refused).to_contain_text("أدخل حفرة في هذا الطبق، مثل A1.")
    expect(field(dialog, "عينة الضبط")).to_have_value("Calibrator (2)")
    inspect()

    order = plate.positions.filter(order__isnull=False, removed_at=None).first()
    opened(f"/runs/{plate.pk}/positions/{order.pk}/remove/")
    expect(dialog.locator("#vr-form-title .vr-id-text").last).to_have_text(
        order.order.specimen.code
    )
    inspect()
    field(dialog, "السبب").fill("Tube broke (rack 2).")
    send("إزالة من دفعة التشغيل")
    expect(dialog).to_be_hidden()

    opened(f"/runs/{judged.pk}/control-values/")
    inspect()
    values = dialog.get_by_role("textbox", name=re.compile("Glucose"))
    values.first.fill("4,2")
    send("حفظ قيم الضبط")
    expect(refused).to_contain_text("4.2")
    expect(values.first).to_have_value("4,2")
    inspect()

    opened(f"/runs/{judged.pk}/decision/")
    dialog.get_by_label("رفض دفعة التشغيل: تُزال أوامر الفحص منها لتُجرى من جديد").check()
    send("تسجيل القرار")
    expect(field(dialog, "السبب")).to_have_attribute("aria-invalid", "true")
    inspect()

    if view.phone:
        page.goto("/account/language/")
        page.get_by_role("radio", name="Español").check()
        page.locator("#main form [type=submit]").first.click()
        expect(page.locator("html")).to_have_attribute("lang", "es")
        page.set_viewport_size({"width": 320, "height": 844})
        remaining = plate.positions.filter(removed_at=None).first()
        for address in (
            "/runs/new/",
            *(f"/runs/{plate.pk}/{end}/" for end in ("orders", "controls")),
            f"/runs/{plate.pk}/positions/{remaining.pk}/remove/",
            *(f"/runs/{judged.pk}/{end}/" for end in ("control-values", "decision")),
        ):
            opened(address)
            off = dialog.evaluate(
                """(dialog) => {
                  const box = dialog.getBoundingClientRect();
                  return [...dialog.querySelectorAll("[data-vr-form-page] *")]
                    .filter((part) => part.checkVisibility())
                    .filter((part) => !part.closest(".visually-hidden, thead, select"))
                    .filter((part) => part.getBoundingClientRect().right > box.right + 1)
                    .map((part) => part.outerHTML.slice(0, 80));
                }"""
            )
            assert off == [], address
    assert page.console_errors == []


def test_results_by_line_in_arabic(page: Page, demo, view):
    """Entering a run's results by line in Arabic: every record, reason and saved value keeps its
    order, with its sign before the number; a refusal keeps what was typed and says so in Arabic.
    In Spanish, on the narrowest phone, nothing runs off the form."""
    from accessions.days import laboratory_today
    from accessions.order_models import OrderedTest
    from accounts.models import User
    from catalog.models import Test as CatalogTest
    from catalog.revisions import revision_components
    from core.models import UserPreference
    from results.models import Result
    from results.tests.conftest import enter
    from runs.acceptance import decide_run
    from runs.models import Decision, Layout, Run
    from runs.services import create_run

    test = CatalogTest.objects.get(code="UA")
    more_open_orders(test)
    person = User.objects.get(username="demo_technologist")

    def new_run():
        run = create_run(
            actor=person,
            test_id=test.pk,
            set_up_on=laboratory_today(),
            instrument="Dipstick reader 2 (B)",
            operator_id=person.pk,
            layout=Layout.PLATE_24,
        )
        placed = run.positions.filter(order__isnull=False).order_by("number")
        return run, [OrderedTest.objects.get(pk=position.order_id) for position in placed]

    # The first order was read on a run that was then rejected; two others have what is saved.
    left, orders = new_run()
    enter(person, orders[0], {"USG": "> 1.050"})
    decide_run(
        actor=User.objects.get(username="demo_supervisor"),
        run_id=left.pk,
        expected_revision=Run.objects.get(pk=left.pk).revision,
        decision=Decision.REJECTED,
        reason="Control failed (level 2).",
    )
    run, orders = new_run()
    enter(person, orders[1], {"USG": "1.015"})
    enter(person, orders[2], {"USG": ("not done", "Sample too small (0.2 mL).")})
    revision = orders[0].test_revision
    line = next(c for c in revision_components(revision) if c.code == "USG")
    address = f"/runs/{run.pk}/column/{revision.pk}/{line.component_id}/"

    def speak(code):
        UserPreference.objects.update_or_create(
            user=person, key="language", defaults={"value": code}
        )

    speak("ar")
    sign_in(page, "demo_technologist", demo.password)
    dialog = page.locator("#vr-form-dialog")
    cells = dialog.locator("[name^=result-]")

    def opened():
        page.goto(address)
        expect(dialog.locator('#vr-form-content[aria-busy="false"] form.vr-form')).to_be_visible()

    def inspect():
        """Every record reads in order, and the form does not scroll sideways."""
        expect(dialog.locator("[data-vr-form-page]")).to_have_attribute("lang", "ar")
        wrong = dialog.evaluate(
            """(dialog, reads) => {
              const back = eval(reads);
              return [...dialog.querySelectorAll("bdi, .vr-id, .vr-id-text")]
                .filter((part) => part.getClientRects().length)
                .filter((part) => back(part).back).map((part) => part.textContent);
            }""",
            READS,
        )
        assert wrong == []
        assert dialog.evaluate("(e) => e.scrollWidth <= e.clientWidth + 1")

    opened()
    expect(dialog.locator("#vr-form-title")).to_have_text("إدخال النتائج حسب السطر")
    records = dialog.locator("tbody bdi").all_text_contents()
    assert {"> 1.050", "1.015", "Sample too small (0.2 mL)."} <= set(records), records
    inspect()

    cells.nth(0).fill("<")
    cells.nth(1).fill("1,5")
    dialog.get_by_role("button", name="حفظ النتائج", exact=True).click()
    refused = dialog.locator("tbody .vr-field-errors, tbody .invalid-feedback")
    expect(refused).to_have_count(2)
    expect(refused.nth(0)).to_contain_text("اكتب الرقم بعد \u2066<\u2069.")
    expect(refused.nth(1)).to_contain_text("1.5")
    expect(cells.nth(0)).to_have_value("<")
    expect(cells.nth(1)).to_have_value("1,5")
    # The sign a person types is drawn as it is typed, not mirrored with the page.
    assert cells.nth(0).evaluate("(e) => getComputedStyle(e).unicodeBidi") == "plaintext"
    inspect()

    before = Result.objects.count()
    cells.nth(0).fill("> 1.045")
    cells.nth(1).fill("1.020")
    dialog.get_by_role("button", name="حفظ النتائج", exact=True).click()
    expect(dialog).to_be_hidden()
    expect(page.locator("#main .vr-messages")).to_contain_text("حُفظت")
    assert Result.objects.count() == before + 1  # one was entered again, one is new

    if view.phone:
        speak("es")
        page.set_viewport_size({"width": 320, "height": 844})
        opened()
        expect(dialog.locator("#vr-form-title")).to_have_text("Introducir resultados por línea")
        off = dialog.evaluate(
            """(dialog) => {
              const box = dialog.getBoundingClientRect();
              return [...dialog.querySelectorAll("[data-vr-form-page] *")]
                .filter((part) => part.checkVisibility())
                .filter((part) => !part.closest(".visually-hidden, thead, select"))
                .filter((part) => part.getBoundingClientRect().right > box.right + 1)
                .map((part) => part.outerHTML.slice(0, 80));
            }"""
        )
        assert off == []
    assert page.console_errors == []


def test_control_materials_in_arabic(page: Page, demo, view):
    """Runs opens the control materials in Arabic. Names, codes, values and units keep their order
    and stay on the card, each range on a line of its own; a status is chosen in the phone's sheet
    or beside the search on a desktop. The form that changes a material asks in Arabic for the
    reason, refuses a highest value below the lowest and keeps the rest, and the list confirms the
    change. A new material's test is chosen first, then its name and ranges."""
    from runs.models import ControlMaterial
    from runs.seed import MATERIAL

    material = ControlMaterial.objects.select_related("test").get(name=MATERIAL)
    limits = list(material.ranges.select_related("component__unit"))
    sign_in(page, "demo_supervisor", demo.password)
    open_language(page, re.compile(r"^(Demo |Account)"), "Language")
    page.get_by_role("radio", name="العربية").check()
    page.get_by_role("button", name="Save", exact=True).click()
    expect(page).to_have_url(re.compile(r"/$"))
    page.goto("/runs/")
    main = page.locator("#main")
    main.get_by_role("link", name="مواد الضبط", exact=True).click()
    expect(page).to_have_url(re.compile(r"/runs/control-materials/$"))
    expect(main).to_have_attribute("lang", "ar")
    expect(main.get_by_role("heading", level=1, name="مواد الضبط")).to_be_visible()
    rows = main.locator("tbody tr")
    expect(rows).to_have_count(1)
    row = rows.first
    expect(row).to_contain_text("نشطة")
    lines = row.locator("td > div > div")
    expect(lines).to_have_count(len(limits))
    for line, limit in zip(lines.all(), limits, strict=True):
        expect(line).to_have_text(f"{limit.component.name}: من {limit.lowest} إلى {limit.highest}")
    box = row.bounding_box()
    for part in row.locator(".vr-id, .vr-id-text, bdi").all():
        order, drawn = part.evaluate(READS), part.bounding_box()
        assert not order["back"], f"drawn out of order: {order}"
        assert drawn["x"] >= box["x"] - 1
        assert drawn["x"] + drawn["width"] <= box["x"] + box["width"] + 1
    drawn = [line.bounding_box() for line in lines.all()]
    for above, below in zip(drawn, drawn[1:], strict=False):
        assert below["y"] >= above["y"] + above["height"] - 1
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")

    scope = main
    if view.phone:
        main.get_by_role("button", name=re.compile("^التصفية والترتيب")).click()
        scope = page.get_by_role("dialog", name="التصفية والترتيب")
        expect(scope).to_be_visible()
    pick(scope.get_by_label("الحالة", exact=True).first, label="غير نشطة")
    scope.get_by_role("button", name="تطبيق", exact=True).click()
    expect(page).to_have_url(re.compile(r"active=no"))
    expect(main.get_by_text("لا توجد مواد ضبط تطابق عوامل التصفية هذه")).to_be_visible()

    page.goto("/runs/control-materials/")
    rows.first.get_by_role("link", name=MATERIAL, exact=True).click()
    dialog = page.locator("#vr-form-dialog")
    expect(dialog).to_be_visible()
    expect(dialog.locator("[data-vr-form-page]")).to_have_attribute("lang", "ar")
    title = dialog.locator("#vr-form-title")
    expect(title).to_have_text(f"تعديل {MATERIAL}")
    line = limits[0].component
    named = f"{line.name} ({line.unit.symbol})"
    lowest, highest = field(dialog, f"أدنى قيمة لـ {named}"), field(dialog, f"أعلى قيمة لـ {named}")
    for part in dialog.locator(":is(.vr-id, .vr-id-text, bdi):visible").all():
        assert not part.evaluate(READS)["back"], part.inner_text()
    lowest.fill("-3")
    highest.fill("-4")
    save = dialog.get_by_role("button", name="حفظ التغييرات", exact=True)
    save.click()
    refused = page.locator("#vr-form-dialog .vr-field-errors, #main .vr-field-errors")
    expect(refused).to_have_text(re.compile("هذا الحقل مطلوب"))
    field(dialog, "السبب").fill("Insert of the new lot.")
    save.click()
    expect(refused).to_have_text(re.compile("لا يمكن أن تكون أعلى قيمة أقل من أدنى قيمة"))
    expect(field(dialog, "السبب")).to_have_value("Insert of the new lot.")
    assert dialog.evaluate("(e) => e.scrollWidth <= e.clientWidth + 1")
    highest.fill("131.5")
    save.click()
    expect(dialog).to_be_hidden()
    expect(main.locator(".vr-messages")).to_contain_text(f"عُدّلت مادة الضبط {MATERIAL}.")
    expect(lines.first).to_contain_text("من -3 إلى 131.5")
    for value in lines.first.locator(".vr-id-text").all():  # a minus sign stays before its number
        assert not value.evaluate(READS)["back"]

    main.get_by_role("link", name="مادة ضبط جديدة", exact=True).click()
    expect(main).to_have_attribute("lang", "ar")
    pick(field(main, "الفحص"), str(material.test_id))
    main.get_by_role("button", name="متابعة", exact=True).click()
    expect(main.get_by_role("group", name="النطاقات")).to_be_visible()
    field(main, "الاسم").fill(MATERIAL.upper())
    highest = field(main, f"أعلى قيمة لـ {named}")
    highest.fill("61.5")
    add = main.get_by_role("button", name="إضافة المادة", exact=True)
    add.click()
    expect(refused).to_have_text(re.compile("توجد مادة ضبط أخرى لهذا الفحص بهذا الاسم"))
    expect(highest).to_have_value("61.5")
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
    field(main, "الاسم").fill("Level 2 (C)")
    add.click()
    expect(main.locator(".vr-messages")).to_contain_text("أُضيفت مادة الضبط Level 2 (C).")
    expect(rows).to_have_count(2)
    assert page.console_errors == []


@pytest.mark.parametrize("name", ["English", "Français"], ids=["en", "fr"])
def test_a_long_column_name_wraps_on_its_card_on_a_phone(page: Page, demo, name):
    """The name of a count's column wraps between words beside the count, from the card's start, in
    English and in French, a longer one, instead of pushing the count off the card."""
    from reports.tests.delivery_examples import pending_delivery

    pending_delivery()
    page.set_viewport_size({"width": 390, "height": 844})
    sign_in(page, "demo_client_services", demo.password)
    page.goto("/account/language/")
    page.get_by_role("radio", name=name).check()
    page.get_by_role("button", name="Save", exact=True).click()
    expect(page).to_have_url(re.compile(r"/$"))
    page.goto("/reports/deliveries/")
    counts = page.locator("#main tbody td.text-end")
    expect(counts).to_have_count(2)
    for width in (390, 320):
        page.set_viewport_size({"width": width, "height": 844})
        wrap = page.locator("#main .vr-table-wrap")
        assert wrap.evaluate("w => w.scrollWidth <= w.clientWidth"), width
        for count in counts.all():
            drawn = count.evaluate(
                """cell => {
                    const label = getComputedStyle(cell, "::before");
                    const value = document.createRange();
                    value.selectNodeContents(cell);
                    const box = value.getBoundingClientRect();
                    const card = cell.closest("tr").getBoundingClientRect();
                    // The longest word of the name, in the name's own font.
                    const probe = document.createElement("span");
                    const look = ["fontFamily", "fontSize", "fontWeight", "letterSpacing"];
                    for (const key of [...look, "textTransform"]) probe.style[key] = label[key];
                    probe.style.position = "absolute";
                    const words = cell.dataset.vrLabel.split(" ").map((word) => {
                        probe.textContent = word;
                        document.body.append(probe);
                        return probe.getBoundingClientRect().width;
                    });
                    probe.remove();
                    return {
                        inside: box.width > 0 && box.left > card.left && box.right < card.right,
                        align: label.textAlign,
                        room: parseFloat(label.width) + 1 - Math.max(...words),
                    };
                }"""
            )
            assert drawn["inside"] and drawn["align"] == "start", (width, drawn)
            assert drawn["room"] >= 0, (width, drawn)


def test_client_organizations_in_arabic(page: Page, demo, view):
    """A dashboard count opens the organizations without an active contact in Arabic, filtered. A
    type chosen in the phone's sheet or beside the search on a desktop narrows the list, a phone
    number keeps its order, and an organization opened from it is in Arabic too."""
    from clients.models import Client

    Client.objects.filter(account_number="EXMAC").update(phone="(555) 010-0111")
    sign_in(page, "demo_client_services", demo.password)
    open_language(page, re.compile(r"^(Demo |Account)"), "Language")
    page.get_by_role("radio", name="العربية").check()
    page.get_by_role("button", name="Save", exact=True).click()
    expect(page).to_have_url(re.compile(r"/$"))
    page.locator('[data-figure="clients.no_contact"] a.vr-queue-link').click()
    expect(page).to_have_url(re.compile(r"/clients/\?active=yes&contacts=none$"))
    main = page.locator("#main")
    expect(main).to_have_attribute("lang", "ar")
    expect(main.get_by_role("heading", level=1, name="المؤسسات العميلة")).to_be_visible()
    active = main.locator(".vr-filter-summary" if view.phone else ".vr-chips")
    expect(active).to_contain_text(re.compile(r"جهات الاتصال:\s+بلا جهة اتصال نشطة"))
    rows = main.locator("tbody tr")
    expect(rows).to_have_count(1)
    expect(rows.first.locator(".vr-status")).to_have_text("نشطة")

    page.goto("/clients/")
    expect(main.get_by_role("link", name="مؤسسة جديدة")).to_be_visible()
    scope = main
    if view.phone:
        main.get_by_role("button", name=re.compile("^التصفية والترتيب")).click()
        scope = page.get_by_role("dialog", name="التصفية والترتيب")
        expect(scope).to_be_visible()
    else:
        expect(main.get_by_role("columnheader", name="رمز الحساب")).to_be_visible()
        expect(main.get_by_role("columnheader", name="الولاية")).to_be_visible()
    scope.get_by_role("button", name="مزيد من عوامل التصفية").click()
    kind = "عيادة مختلطة أو للحيوانات الكبيرة"
    pick(scope.get_by_label("نوع المؤسسة", exact=True).first, label=kind)
    scope.get_by_role("button", name="تطبيق", exact=True).click()
    expect(page).to_have_url(re.compile(r"organization_type=mixed_practice"))
    expect(rows).to_have_count(2)
    expect(active).to_contain_text(kind)
    expect(main.locator(".vr-pagination p.vr-count")).to_contain_text("مؤسسات")
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")

    row = rows.filter(has_text="EXMAC")
    drawn = row.locator(".vr-id-text").evaluate(READS)
    assert drawn["text"] == "(555) 010-0111", drawn
    assert not drawn["back"], f"drawn out of order: {drawn}"
    if not view.phone:
        expect(row.get_by_text(kind)).to_be_visible()
        expect(row).to_contain_text("تابعة لـ Example Valley Veterinary Group")
    box = row.bounding_box()
    for part in row.locator(".vr-id-text, bdi, .vr-status").all():
        drawn = part.bounding_box()
        if drawn and view.phone:
            assert drawn["x"] >= box["x"] - 1
            assert drawn["x"] + drawn["width"] <= box["x"] + box["width"] + 1

    page.goto("/clients/?q=nothing-like-this")
    expect(main.get_by_text("لا توجد مؤسسات تطابق عوامل التصفية هذه")).to_be_visible()
    page.goto("/clients/")
    main.locator("a.vr-row-link").first.click()
    expect(page).to_have_url(re.compile(r"/clients/\d+/"))
    expect(main).to_have_attribute("lang", "ar")
    assert page.console_errors == []


def test_an_organization_in_arabic(page: Page, demo, view):
    """An organization's page reads in Arabic, with each number, name and address as entered and on
    its card; on a phone a microchip goes to the next line whole. The form a contact opens in is
    in Arabic too, and the page then confirms the change. Its history names what was done in
    Arabic with the reason as typed, and so does its timeline."""
    from accounts.models import User
    from animals.models import AnimalIdentifier
    from clients.models import Client
    from clients.services import update_client

    chip = AnimalIdentifier.objects.get(value="985 112 004 271 336")
    hospital = Client.objects.get(account_number="EXCAH")
    update_client(
        actor=User.objects.get(username="demo_client_services"),
        client_id=hospital.pk,
        expected_revision=hospital.revision,
        reason="New number (front desk).",
        phone="(555) 010-0100",
    )
    sign_in(page, "demo_client_services", demo.password)
    open_language(page, re.compile(r"^(Demo |Account)"), "Language")
    page.get_by_role("radio", name="العربية").check()
    page.get_by_role("button", name="Save", exact=True).click()
    expect(page).to_have_url(re.compile(r"/$"))
    main = page.locator("#main")

    page.goto(f"/clients/{hospital.pk}/")
    expect(main).to_have_attribute("lang", "ar")
    expect(main.get_by_role("heading", level=1, name=hospital.name)).to_be_visible()
    meta = main.locator(".vr-page-meta")
    expect(meta).to_contain_text("نشطة")
    expect(meta).to_contain_text("EXCAH")
    expect(main.locator("dl.vr-facts")).to_contain_text("(555) 010-0100")
    animals = main.get_by_role("region", name=re.compile("^الحيوانات"))
    number = animals.locator("tbody .vr-id", has_text=chip.value)
    expect(number).to_be_visible()
    assert number.evaluate("(e) => e.getClientRects().length") == 1
    line = number.evaluate("(e) => parseFloat(getComputedStyle(e).lineHeight)")
    assert number.bounding_box()["height"] < line * 1.5, "the microchip broke between its groups"
    row = animals.locator("tbody tr", has_text=chip.value)
    expect(row).to_contain_text("أنثى معقّمة")
    expect(row).to_contain_text("شريحة إلكترونية")
    records_in_order(page)

    contacts = main.get_by_role("region", name=re.compile("^جهات الاتصال"))
    contacts.locator("a.vr-row-link").first.click()
    dialog = page.locator("#vr-form-dialog")
    expect(dialog).to_be_visible()
    expect(dialog.locator("[data-vr-form-page]")).to_have_attribute("lang", "ar")
    dialog.get_by_label("الهاتف").fill("(555) 010-0106")
    dialog.get_by_label("سبب التغيير").fill("New number.")
    dialog.get_by_role("button", name="حفظ التغييرات", exact=True).click()
    expect(dialog).to_be_hidden()
    expect(main.locator(".vr-messages")).to_contain_text("حُفظت جهة الاتصال.")
    expect(contacts).to_contain_text("(555) 010-0106")
    records_in_order(page)

    history = page.get_by_role("region", name="السجل", exact=True)
    expect(history.locator("li.vr-history-item")).to_have_count(2)
    changed = history.locator("li.vr-history-item").first
    expect(changed.locator(".vr-timeline-actor")).to_contain_text("بواسطة")
    expect(changed.locator(".vr-history-reason bdi")).to_have_text("New number (front desk).")

    main.get_by_role("link", name="الجدول الزمني", exact=True).click()
    expect(page).to_have_url(re.compile(rf"/clients/{hospital.pk}/timeline/"))
    expect(main).to_have_attribute("lang", "ar")
    entries = main.locator("li.vr-history-item")
    expect(entries.first.locator(".vr-timeline-title")).to_have_text("حُدّثت بيانات جهة اتصال العميل")
    expect(entries.first.locator(".vr-history-reason bdi")).to_have_text("New number.")
    records_in_order(page)
    assert page.console_errors == []


def test_the_timeline_of_an_organization_in_arabic(page: Page, demo, view):
    """The timeline is filtered in Arabic by the kind of change and by a site whose name ends in a
    bracket, on a phone in the filter sheet; the entries, the count and the chosen filters are in
    Arabic and each name and reason as typed. Filters that match nothing, and an old link to a site
    of another organization, say so and offer the whole timeline again. On a narrow phone the page
    fits in every language."""
    from django.conf import settings
    from helpers import field, pick

    from accounts.models import User
    from clients.models import Client, ClientSite
    from clients.services import create_site, update_site

    staff = User.objects.get(username="demo_client_services")
    hospital = Client.objects.get(account_number="EXCAH")
    elsewhere = ClientSite.objects.exclude(client=hospital).first()
    barn = create_site(actor=staff, client_id=hospital.pk, name="Barn (2)", code="B-2")
    update_site(
        actor=staff,
        site_id=barn.pk,
        expected_revision=barn.revision,
        reason="Moved (unit 2).",
        phone="(555) 010-0177",
    )
    sign_in(page, "demo_client_services", demo.password)
    page.goto("/account/language/")
    page.get_by_role("radio", name="العربية").check()
    page.get_by_role("button", name="Save", exact=True).click()
    expect(page).to_have_url(re.compile(r"/$"))
    main = page.locator("#main")
    whole = f"/clients/{hospital.pk}/timeline/"

    page.goto(whole)
    expect(main).to_have_attribute("lang", "ar")
    title = main.get_by_role("heading", level=1)
    expect(title).to_have_text(f"الجدول الزمني لمؤسسة {hospital.name}")
    entries = main.get_by_role("region", name="الجدول الزمني، الأحدث أولًا").get_by_role("listitem")
    every = entries.count()
    assert every > 2
    records_in_order(page)

    scope, sheet = main, page.get_by_role("dialog", name="التصفية والترتيب")
    if view.phone:
        main.get_by_role("button", name="التصفية والترتيب").click()
        expect(sheet).to_be_focused()
        scope = sheet
    pick(field(scope, "النوع"), label="المواقع")
    pick(field(scope, "الموقع"), label=str(barn))
    scope.get_by_role("button", name="تطبيق", exact=True).click()
    expect(page).to_have_url(re.compile(rf"kind=sites&site={barn.pk}"))
    expect(entries.locator(".vr-timeline-title")).to_have_text(
        ["حُدّثت بيانات الموقع", "أُنشئ الموقع"]
    )
    changed = entries.first
    expect(changed.locator(".vr-timeline-actor")).to_contain_text("بواسطة")
    expect(changed.locator(".vr-history-reason bdi")).to_have_text("Moved (unit 2).")
    expect(main.locator(".vr-pagination p.vr-count")).to_contain_text("إدخالات")
    chosen = main.locator(".vr-filter-summary" if view.phone else ".vr-chips")
    expect(chosen).to_contain_text("المواقع")
    expect(chosen).to_contain_text(str(barn))
    if not view.phone:  # the summary on a phone is one line of text
        chip = chosen.locator(".vr-id-text", has_text=str(barn))
        assert not chip.evaluate(READS)["back"], "the site's name was drawn out of order"

    page.goto(f"{whole}?kind=portal&site={barn.pk}")
    expect(main.get_by_text("لا شيء يطابق عوامل التصفية هذه")).to_be_visible()
    page.goto(f"{whole}?site={elsewhere.pk}")
    expect(main.get_by_text("لا يمكن تطبيق عوامل التصفية هذه")).to_be_visible()
    expect(entries).to_have_count(0)
    expect(main.locator(".vr-pagination")).to_have_count(0)
    if view.phone:  # the sheet is open on the filter to correct
        sheet.get_by_role("link", name="مسح الكل", exact=True).click()
    else:
        main.get_by_role("link", name="مسح عوامل التصفية", exact=True).click()
    expect(page).to_have_url(re.compile(rf"{whole}$"))
    expect(entries).to_have_count(every)

    page.set_viewport_size({"width": 320, "height": 800})
    for code, _name in settings.LANGUAGES:
        page.goto("/account/language/")
        page.locator(f'#main input[type=radio][value="{code}"]').check()
        page.locator("#main form button[type=submit]").first.click()
        expect(page).to_have_url(re.compile(r"/$"))
        page.goto(whole)
        assert root(page, "lang").lower() == code
        expect(main.locator("li.vr-history-item")).to_have_count(every)
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth"), code
    assert page.console_errors == []


def test_the_form_of_an_organization_in_arabic(page: Page, demo, view):
    """The form that adds an organization opens from the list in Arabic: a save without a name or
    with a code already used says so in Arabic and keeps the rest, a type and a parent are chosen in
    its pickers, and the page confirms what was added. The form that changes it names it in order;
    a save without a change is refused, and a reason typed in English is kept as typed. On a narrow
    phone it fits in Spanish too."""
    from clients.models import Client

    parent = Client.objects.get(account_number="EXCAH")
    sign_in(page, "demo_client_services", demo.password)
    open_language(page, re.compile(r"^(Demo |Account)"), "Language")
    page.get_by_role("radio", name="العربية").check()
    page.get_by_role("button", name="Save", exact=True).click()
    expect(page).to_have_url(re.compile(r"/$"))
    page.goto("/clients/")
    main, dialog = page.locator("#main"), page.locator("#vr-form-dialog")
    title = dialog.locator("#vr-form-title")
    name, code = "Example Hill Clinic (2)", "رمز الحساب"

    def inspect():
        """The form is in Arabic, fits its dialog and keeps each record in order."""
        expect(dialog.locator("[data-vr-form-page]")).to_have_attribute("lang", "ar")
        assert dialog.evaluate("(e) => e.scrollWidth <= e.clientWidth + 1")
        for record in dialog.locator(".vr-id-text").all():
            if record.is_visible():
                drawn = record.evaluate(READS)
                assert not drawn["back"], f"drawn out of order: {drawn}"

    main.get_by_role("link", name="مؤسسة جديدة", exact=True).click()
    expect(title).to_have_text("مؤسسة عميلة جديدة")
    inspect()
    create = dialog.get_by_role("button", name="إنشاء المؤسسة", exact=True)
    field(dialog, code).fill("EXCAH")
    field(dialog, "الهاتف الرئيسي").fill("(555) 010-0117")
    pick(field(dialog, "نوع المؤسسة"), label="عيادة خيول")
    pick(field(dialog, "المؤسسة الأم"), label=parent.name)
    create.click()
    expect(dialog.locator(".vr-field-errors", has_text="هذا الحقل مطلوب")).to_have_count(1)
    field(dialog, "اسم المؤسسة").fill(name)
    create.click()
    taken = dialog.locator(".alert", has_text="تستخدم مؤسسة عميلة أخرى رمز الحساب هذا بالفعل.")
    expect(taken).to_be_visible()
    expect(field(dialog, "الهاتف الرئيسي")).to_have_value("(555) 010-0117")
    inspect()
    field(dialog, code).fill("EXHILL")
    create.click()
    expect(dialog).to_be_hidden()
    expect(main.locator(".vr-messages")).to_contain_text(f"أُضيفت المؤسسة {name}.")
    made = Client.objects.get(account_number="EXHILL")
    assert (made.name, made.organization_type, made.parent) == (name, "equine_practice", parent)

    main.get_by_role("link", name="تعديل بيانات المؤسسة", exact=True).click()
    expect(title).to_have_text(f"تعديل بيانات {name}")
    expect(title.locator(".vr-id-text")).to_have_text(name)
    inspect()
    save = dialog.get_by_role("button", name="حفظ التغييرات", exact=True)
    field(dialog, "سبب التغيير").fill("New number (front desk).")
    save.click()
    expect(dialog.locator(".alert", has_text="غيّر معلومة واحدة على الأقل")).to_be_visible()
    field(dialog, "الهاتف الرئيسي").fill("(555) 010-0118")
    save.click()
    expect(dialog).to_be_hidden()
    expect(main.locator(".vr-messages")).to_contain_text("سُجّلت التغييرات مع سببها.")
    history = page.get_by_role("region", name="السجل", exact=True)
    reason = history.locator(".vr-history-reason bdi").first
    expect(reason).to_have_text("New number (front desk).")

    if view.phone:
        page.goto("/account/language/")
        page.get_by_role("radio", name="Español").check()
        page.locator("#main form [type=submit]").first.click()
        expect(page.locator("html")).to_have_attribute("lang", "es")
        page.set_viewport_size({"width": 320, "height": 844})
        page.goto(f"/clients/{made.pk}/edit/")
        expect(title).to_have_text(f"Editar {name}")
        assert dialog.evaluate("(e) => e.scrollWidth <= e.clientWidth + 1")
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
    assert page.console_errors == []


def test_the_forms_of_a_site_and_a_contact_in_arabic(page: Page, demo, view):
    """The organization's page opens the form of a site in Arabic: a premises number that fails its
    check and a code already used are refused in Arabic with what was typed kept, then the site is
    saved. The form of a contact chooses that site and a listed role, which the page then shows in
    Arabic though it is stored as listed; a role described in English stays as typed. The forms that
    change them name them in order, and a refused change keeps its reason. On a narrow phone both
    fit in Spanish too."""
    from clients.models import Client, ClientContact, ClientSite
    from clients.premises import demonstration_number

    hospital = Client.objects.get(account_number="EXCAH")
    taken = hospital.sites.exclude(code="").order_by("pk").first().code
    sign_in(page, "demo_client_services", demo.password)
    open_language(page, re.compile(r"^(Demo |Account)"), "Language")
    page.get_by_role("radio", name="العربية").check()
    page.get_by_role("button", name="Save", exact=True).click()
    expect(page).to_have_url(re.compile(r"/$"))
    page.goto(f"/clients/{hospital.pk}/")
    main, dialog = page.locator("#main"), page.locator("#vr-form-dialog")
    title = dialog.locator("#vr-form-title")
    save = dialog.get_by_role("button", name="حفظ التغييرات", exact=True)
    pin, wrong = demonstration_number("ZZ1268"), "ZZ12680"
    assert pin != wrong

    def inspect():
        """The form is in Arabic, fits its dialog and keeps each record in order."""
        expect(dialog.locator("[data-vr-form-page]")).to_have_attribute("lang", "ar")
        assert dialog.evaluate("(e) => e.scrollWidth <= e.clientWidth + 1")
        for record in dialog.locator(".vr-id-text").all():
            if record.is_visible():
                drawn = record.evaluate(READS)
                assert not drawn["back"], f"drawn out of order: {drawn}"

    main.get_by_role("link", name="إضافة موقع", exact=True).click()
    expect(title).to_have_text("إضافة موقع")
    inspect()
    add = dialog.get_by_role("button", name="إضافة موقع", exact=True)
    field(dialog, "اسم الموقع").fill("Barn 2 (east)")
    field(dialog, "رمز الموقع").fill(taken.lower())
    pick(field(dialog, "النوع"), label="مزرعة أو مرعى أو منشأة")
    number = field(dialog, "رقم تعريف المنشأة (PIN)")
    number.fill(wrong)
    add.click()
    refusal = dialog.locator(".vr-field-errors", has_text="الخانة الأخيرة ليست خانة التحقّق")
    expect(refusal).to_be_visible()
    expect(number).to_have_value(wrong)
    inspect()
    number.fill(pin.lower())
    add.click()
    expect(dialog.locator(".alert", has_text="يستخدم موقع آخر لهذه المؤسسة")).to_be_visible()
    field(dialog, "رمز الموقع").fill("BARN-2")
    add.click()
    expect(dialog).to_be_hidden()
    expect(main.locator(".vr-messages")).to_contain_text("حُفظ الموقع.")
    site = ClientSite.objects.get(client=hospital, code="BARN-2")
    assert (site.kind, site.premises_number) == ("premises", pin)

    main.get_by_role("link", name="إضافة جهة اتصال", exact=True).click()
    expect(title).to_have_text("إضافة جهة اتصال")
    inspect()
    add = dialog.get_by_role("button", name="إضافة جهة اتصال", exact=True)
    field(dialog, "الاسم").fill("Lee Example")
    pick(field(dialog, "الدور"), label="جهة الاتصال الرئيسية")
    dialog.get_by_label("Barn 2 (east) (BARN-2)").check()
    dialog.get_by_label("النتائج والتقارير", exact=True).check()
    add.click()
    expect(
        dialog.locator(".alert", has_text="أدخل عنوان بريد إلكتروني أو رقم هاتف")
    ).to_be_visible()
    field(dialog, "الهاتف").fill("(555) 010-0117")
    add.click()
    expect(dialog).to_be_hidden()
    expect(main.locator(".vr-messages")).to_contain_text("حُفظت جهة الاتصال.")
    contact = ClientContact.objects.get(client=hospital, name="Lee Example")
    assert (contact.role, contact.responsibilities) == ("Primary contact", ["results"])
    assert list(contact.sites.all()) == [site]
    row = (
        main.locator("#contacts-heading")
        .locator("xpath=ancestor::section[1]")
        .locator("tbody tr", has_text="Lee Example")
    )
    expect(row).to_contain_text("جهة الاتصال الرئيسية")

    row.get_by_role("link", name="Lee Example", exact=True).click()
    expect(title).to_have_text("تعديل بيانات Lee Example")
    pick(field(dialog, "الدور"), label="أخرى…")
    field(dialog, "سبب التغيير").fill("New duties (front desk).")
    save.click()
    described = dialog.locator(".vr-field-errors", has_text="اكتب وصف القيمة بعد اختيار «أخرى».")
    expect(described).to_be_visible()
    expect(field(dialog, "سبب التغيير")).to_have_value("New duties (front desk).")
    dialog.get_by_label("قيمة أخرى", exact=True).fill("Kennel lead (days)")
    inspect()
    save.click()
    expect(dialog).to_be_hidden()
    expect(row).to_contain_text("Kennel lead (days)")

    page.goto(f"/clients/{hospital.pk}/sites/{site.pk}/")
    expect(title).to_have_text("تعديل بيانات Barn 2 (east)")
    expect(title.locator(".vr-id-text")).to_have_text("Barn 2 (east)")
    inspect()
    field(dialog, "سبب التغيير").fill("Checked the register (gate 2).")
    save.click()
    expect(dialog.locator(".alert", has_text="غيّر معلومة واحدة على الأقل")).to_be_visible()
    expect(field(dialog, "سبب التغيير")).to_have_value("Checked the register (gate 2).")

    if view.phone:
        page.goto("/account/language/")
        page.get_by_role("radio", name="Español").check()
        page.locator("#main form [type=submit]").first.click()
        expect(page.locator("html")).to_have_attribute("lang", "es")
        page.set_viewport_size({"width": 320, "height": 844})
        for part, name in (
            (f"sites/{site.pk}", site.name),
            (f"contacts/{contact.pk}", "Lee Example"),
        ):
            page.goto(f"/clients/{hospital.pk}/{part}/")
            expect(title).to_have_text(f"Editar {name}")
            assert dialog.evaluate("(e) => e.scrollWidth <= e.clientWidth + 1")
            assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
    assert page.console_errors == []


def test_the_form_of_portal_access_in_arabic(page: Page, demo, view):
    """The organization's page opens the form of a portal account's access in Arabic, naming the
    account in order: no site chosen and a last day already past are refused in Arabic with what
    was typed kept, then the access is saved, the page shows it and the form opens on it again. On
    a narrow phone the form fits in Spanish too."""
    from datetime import timedelta

    from accounts.grant_ends import end_of, today
    from accounts.models import User

    account = User.objects.get(username="demo_client_farm")
    name, farm = account.get_full_name(), account.client
    site = farm.sites.filter(is_active=True).order_by("name", "pk").first()
    yesterday, later = (f"{today() + timedelta(days=days):%Y-%m-%d}" for days in (-1, 30))
    sign_in(page, "demo_client_services", demo.password)
    expect(page).to_have_url(re.compile(r"/$"))
    page.goto("/account/language/")
    page.get_by_role("radio", name="العربية").check()
    page.get_by_role("button", name="Save", exact=True).click()
    expect(page).to_have_url(re.compile(r"/$"))
    page.goto(f"/clients/{farm.pk}/")
    main, dialog = page.locator("#main"), page.locator("#vr-form-dialog")
    title = dialog.locator("#vr-form-title")
    row = (
        main.locator("#portal-heading")
        .locator("xpath=ancestor::section[1]")
        .locator("tbody tr", has_text=name)
    )
    opener = row.get_by_role("link", name=re.compile("^تحديد الوصول"))

    def inspect():
        """The form is in Arabic, fits its dialog and keeps each record in order."""
        expect(dialog.locator("[data-vr-form-page]")).to_have_attribute("lang", "ar")
        assert dialog.evaluate("(e) => e.scrollWidth <= e.clientWidth + 1")
        for record in dialog.locator(".vr-id-text").all():
            if record.is_visible():
                drawn = record.evaluate(READS)
                assert not drawn["back"], f"drawn out of order: {drawn}"

    opener.click()
    expect(title).to_have_text(f"وصول {name} إلى البوابة")
    expect(title.locator(".vr-id-text")).to_have_text(name)
    inspect()
    save = dialog.get_by_role("button", name="حفظ الوصول", exact=True)
    last_day = field(dialog, "اليوم الأخير لهذا الوصول (اختياري)")
    reason = field(dialog, "سبب التغيير")
    dialog.get_by_role("radio", name="المواقع المدرجة فقط").check()
    sites = dialog.get_by_role("group", name="المواقع المدرجة").get_by_role("checkbox")
    for box in sites.all():
        box.uncheck()
    last_day.fill(yesterday)
    reason.fill("Contract ends (gate 2).")
    save.click()
    refused = dialog.locator(".vr-field-errors")
    expect(refused.filter(has_text="اختر موقعًا واحدًا على الأقل، أو المؤسسة كلها.")).to_be_visible()
    expect(reason).to_have_value("Contract ends (gate 2).")
    expect(last_day).to_have_value(yesterday)
    inspect()
    dialog.get_by_label(f"{site.name} ({site.code})" if site.code else site.name).check()
    save.click()
    expect(refused.filter(has_text="اختر اليوم أو يومًا لاحقًا.")).to_be_visible()
    expect(last_day).to_have_attribute("aria-invalid", "true")
    last_day.fill(later)
    save.click()
    expect(dialog).to_be_hidden()
    expect(main.locator(".vr-messages")).to_contain_text("حُفظ الوصول إلى البوابة.")
    expect(row).to_contain_text(f"اليوم الأخير {later}")
    access = account.portal_access
    access.refresh_from_db()
    assert list(access.sites.all()) == [site] and not access.whole_organization
    assert access.ends_at == end_of(today() + timedelta(days=30))

    opener.click()
    expect(title).to_have_text(f"وصول {name} إلى البوابة")
    expect(last_day).to_have_value(later)
    expect(dialog.get_by_role("radio", name="المواقع المدرجة فقط")).to_be_checked()
    expect(reason).to_have_value("")
    inspect()

    if view.phone:
        page.goto("/account/language/")
        page.get_by_role("radio", name="Español").check()
        page.locator("#main form [type=submit]").first.click()
        expect(page.locator("html")).to_have_attribute("lang", "es")
        page.set_viewport_size({"width": 320, "height": 844})
        page.goto(f"/clients/{farm.pk}/portal-accounts/{account.pk}/access/")
        expect(title).to_have_text(f"Acceso de {name} al portal")
        assert dialog.evaluate("(e) => e.scrollWidth <= e.clientWidth + 1")
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
    assert page.console_errors == []


def test_the_form_of_a_group_in_arabic(page: Page, demo, view):
    """The organization's page opens the form of a group in Arabic, and so are the words beside a
    premises: a name already taken there is refused with what was typed kept and the group that has
    it linked, then saved once confirmed. The group's own page confirms it in Arabic and names the
    other group; the form that changes it names it in order, and a refused change keeps its
    reason. On a narrow phone the forms and the page fit in Spanish too."""
    from accounts.models import User
    from animals.groups import update_group
    from animals.models import AnimalGroup, Species
    from clients.models import Client

    farm = Client.objects.get(account_number="EXDAIRY")
    herd = AnimalGroup.objects.get(client=farm)
    premises = f"{farm.name} (EXDAIRY) · {herd.premises.premises_numbered} (قيم تجريبية) (NORTH)"
    typed = "WILLOW  herd"
    sign_in(page, "demo_client_services", demo.password)
    expect(page).to_have_url(re.compile(r"/$"))
    page.goto("/account/language/")
    page.get_by_role("radio", name="العربية").check()
    page.get_by_role("button", name="Save", exact=True).click()
    expect(page).to_have_url(re.compile(r"/$"))
    page.goto(f"/clients/{farm.pk}/")
    main, dialog = page.locator("#main"), page.locator("#vr-form-dialog")
    title = dialog.locator("#vr-form-title")

    def inspect():
        """The form is in Arabic, fits its dialog and keeps each record in order."""
        expect(dialog.locator("[data-vr-form-page]")).to_have_attribute("lang", "ar")
        assert dialog.evaluate("(e) => e.scrollWidth <= e.clientWidth + 1")
        for record in dialog.locator(".vr-id-text").all():
            if record.is_visible():
                drawn = record.evaluate(READS)
                assert not drawn["back"], f"drawn out of order: {drawn}"

    def read_in_order():
        """The page fits the screen and keeps each record in order."""
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
        for record in main.locator(".vr-id-text, .vr-id, .vr-history-changes td").all():
            if re.search("[\u0600-\u06ff]", record.inner_text()):
                continue  # words of the page, which do read right to left
            drawn = record.evaluate(READS)
            assert not drawn["back"], f"drawn out of order: {drawn}"

    main.get_by_role("link", name="إضافة مجموعة", exact=True).click()
    expect(title).to_have_text("مجموعة جديدة")
    inspect()
    create = dialog.get_by_role("button", name="إنشاء المجموعة", exact=True)
    pick(field(dialog, "المنشأة"), label=premises)
    field(dialog, "اسم المجموعة").fill(typed)
    pick(field(dialog, "نوع المجموعة"), label="قطيع")
    pick(field(dialog, "النوع الحيواني"), label="Cattle")
    field(dialog, "فئة الإنتاج").fill("Dairy (dry)")
    create.click()
    notice = dialog.locator(".alert", has_text="لدى هذه المؤسسة بالفعل مجموعة نشطة بهذا الاسم")
    expect(notice).to_be_visible()
    expect(
        notice.get_by_role("link", name=f"{herd.number} {herd.name}", exact=True)
    ).to_be_visible()
    expect(field(dialog, "اسم المجموعة")).to_have_value(typed)
    expect(field(dialog, "فئة الإنتاج")).to_have_value("Dairy (dry)")
    inspect()
    dialog.get_by_label("هذه مجموعة مختلفة: احفظ على أي حال").check()
    create.click()
    expect(page.get_by_role("heading", level=1, name=typed)).to_be_visible()
    group = AnimalGroup.objects.exclude(pk=herd.pk).get(client=farm)
    assert (group.name, group.kind, group.premises) == (typed, "herd", herd.premises)
    expect(page).to_have_url(re.compile(rf"/animals/groups/{group.pk}/$"))
    expect(main).to_have_attribute("lang", "ar")
    expect(main.locator(".vr-messages")).to_contain_text(f"أُنشئت المجموعة بالرقم {group.number}.")
    history = main.locator(".vr-history-item")
    expect(history).to_contain_text("أُنشئت المجموعة")
    expect(history).to_contain_text(f"تم تأكيد أنها مجموعة مختلفة عن {herd.number}، ")
    read_in_order()

    main.get_by_role("link", name="تعديل بيانات المجموعة", exact=True).click()
    expect(title.locator(".vr-id-text")).to_have_text(typed)
    inspect()
    save = dialog.get_by_role("button", name="حفظ التغييرات", exact=True)
    reason = field(dialog, "سبب التغيير")
    reason.fill("Checked at the gate (2).")
    save.click()
    expect(dialog.locator(".alert", has_text="غيّر معلومة واحدة على الأقل")).to_be_visible()
    expect(reason).to_have_value("Checked at the gate (2).")
    dialog.get_by_label("نشطة", exact=True).uncheck()
    save.click()
    expect(dialog).to_be_hidden()
    group.refresh_from_db()
    assert not group.is_active and group.revision == 2
    expect(main.locator(".vr-messages")).to_contain_text("سُجّلت التغييرات مع سببها.")
    expect(main.locator(".alert", has_text="تبقى هذه المجموعة في سجلات الاستقبال")).to_be_visible()
    expect(history).to_have_count(2)
    expect(history.first.locator("tbody th")).to_have_text("نشطة")
    expect(history.first.locator("tbody td")).to_have_text(["نعم", "لا"])
    expect(history.first).to_contain_text("Checked at the gate (2).")
    read_in_order()

    if view.phone:
        page.goto("/account/language/")
        page.get_by_role("radio", name="Español").check()
        page.locator("#main form [type=submit]").first.click()
        expect(page.locator("html")).to_have_attribute("lang", "es")
        page.set_viewport_size({"width": 320, "height": 844})
        for path, name in (("new/", "Nuevo grupo"), (f"{group.pk}/edit/", "Editar WILLOW  herd")):
            page.goto(f"/animals/groups/{path}")
            expect(title).to_have_text(name)
            assert dialog.evaluate("(e) => e.scrollWidth <= e.clientWidth + 1")
            assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
        # A change of species is marked in the history: the mark wraps inside its card.
        update_group(
            actor=User.objects.get(username="demo_client_services"),
            group_id=group.pk,
            expected_revision=2,
            reason="Sheep, not cattle.",
            name=group.name,
            kind=group.kind,
            premises_id=group.premises_id,
            species_id=Species.objects.get(common_name="Sheep").pk,
            production_class=group.production_class,
            is_active=False,
        )
        page.goto(f"/animals/groups/{group.pk}/")
        expect(main.locator("#group-heading")).to_have_text("Grupo")
        mark = page.get_by_text("Cambia la base del intervalo de referencia", exact=True)
        expect(mark).to_be_visible()
        card = main.locator(".vr-history-item").filter(has=mark)
        inside, around = mark.bounding_box(), card.bounding_box()
        assert inside["x"] + inside["width"] <= around["x"] + around["width"]
        read_in_order()
    assert page.console_errors == []


def test_the_forms_of_an_animal_and_its_identifiers_in_arabic(page: Page, demo, view):
    """The form of an animal in Arabic reads the age back in the language's own plurals, counts an
    identifier's digits, shows who already holds it as it is typed, and asks before it saves
    another animal with it. The animal's own page confirms each save in Arabic and keeps every
    record in order, with its history; from there its forms name the animal and the identifier in
    order, and a refused change keeps its reason. On a narrow phone the forms and the page fit in
    Spanish too."""
    from datetime import timedelta

    from django.utils import timezone

    from animals.models import Animal
    from clients.models import Client

    hospital = Client.objects.get(account_number="EXCAH")
    biscuit = Animal.objects.get(name="Biscuit")
    chip, today = "985 112 004 271 336", timezone.localdate()
    sign_in(page, "demo_client_services", demo.password)
    expect(page).to_have_url(re.compile(r"/$"))
    page.goto("/account/language/")
    page.get_by_role("radio", name="العربية").check()
    page.get_by_role("button", name="Save", exact=True).click()
    expect(page).to_have_url(re.compile(r"/$"))
    page.goto(f"/clients/{hospital.pk}/")
    main, dialog = page.locator("#main"), page.locator("#vr-form-dialog")
    title = dialog.locator("#vr-form-title")

    def inspect():
        """The form is in Arabic, fits its dialog and keeps each record in order."""
        expect(dialog.locator("[data-vr-form-page]")).to_have_attribute("lang", "ar")
        assert dialog.evaluate("(e) => e.scrollWidth <= e.clientWidth + 1")
        for record in dialog.locator(".vr-id-text, .vr-id").all():
            if record.is_visible():
                drawn = record.evaluate(READS)
                assert not drawn["back"], f"drawn out of order: {drawn}"

    def read_in_order():
        """The page fits the screen and keeps each record in order."""
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
        for record in main.locator(".vr-id-text, .vr-id, .vr-history-changes td").all():
            if re.search("[\u0600-\u06ff]", record.inner_text()):
                continue  # words of the page, which do read right to left
            drawn = record.evaluate(READS)
            assert not drawn["back"], f"drawn out of order: {drawn}"

    main.get_by_role("link", name="إضافة حيوان", exact=True).click()
    expect(title).to_have_text("حيوان جديد")
    inspect()
    # The age, read back as the way it is known and its value change. Two and three months have
    # their own plural forms.
    readback = dialog.locator("[data-age-readback]")
    born, name = field(dialog, "تاريخ الميلاد"), field(dialog, "اسم الحيوان")
    for days, text in ((64, "شهران"), (100, "3 أشهر"), (-3, None)):
        born.fill((today - timedelta(days=days)).isoformat())
        name.click()  # leave the date field: it commits on change
        said = "لم يحِن هذا اليوم بعد." if text is None else f"العمر اليوم: {text}."
        expect(readback).to_have_text(said)
    dialog.get_by_label("العمر التقديري فقط", exact=True).check()
    expect(born).to_be_hidden()
    field(dialog, "العمر التقديري").fill("7")
    pick(field(dialog, "وحدة العمر"), label="سنوات")
    expect(readback).to_have_text(f"7 سنوات تقريبًا، حسب ما ذُكر في {today.isoformat()}.")
    inspect()
    # The schemes usual for the species come first, and the digits are counted as typed.
    pick(field(dialog, "النوع الحيواني"), label="Dog")
    scheme, box = field(dialog, "نظام التعريف"), field(dialog, "المعرّف")
    groups = native_select(scheme).locator("optgroup")
    expect(groups.first).to_have_attribute("label", "المعتاد للنوع Dog")
    expect(groups.nth(1)).to_have_attribute("label", "أنظمة أخرى")
    pick(scheme, label="شريحة إلكترونية")
    typed = dialog.locator("[data-identifier-typed]")
    box.fill("985 112")
    expect(typed).to_have_text("عدد الأرقام: 6، والمطلوب 9 إلى 15.")
    box.fill(chip.replace(" ", ""))
    expect(typed).to_have_text(f"عدد الأرقام: 15، وتُقرأ {chip}.")
    held = dialog.locator("[data-identifier-holders]")
    expect(held).to_contain_text("مستخدم بالفعل في هذه المؤسسة.")
    use = f"استخدام {biscuit.number} Biscuit"
    expect(held.get_by_role("link", name=use, exact=True)).to_be_visible()
    inspect()
    name.fill("Juno (2)")
    record = dialog.get_by_role("button", name="تسجيل الحيوان", exact=True)
    record.click()
    notice = dialog.locator(".alert", has_text="معرّف مسجّل بالفعل لدى")
    expect(notice).to_be_visible()
    expect(notice.get_by_role("link", name=use, exact=True)).to_be_visible()
    expect(name).to_have_value("Juno (2)")
    inspect()
    assert not Animal.objects.filter(name="Juno (2)").exists()
    dialog.get_by_label("هذا حيوان مختلف: احفظ على أي حال").check()
    record.click()
    expect(page.get_by_role("heading", level=1, name="Juno (2)")).to_be_visible()
    juno = Animal.objects.get(name="Juno (2)")
    assert (str(juno.estimated_age_value), juno.estimated_age_unit) == ("7.00", "years")
    expect(page).to_have_url(re.compile(rf"/animals/{juno.pk}/$"))
    expect(main).to_have_attribute("lang", "ar")
    said, history = main.locator(".vr-messages"), main.locator(".vr-history-item")
    expect(said).to_contain_text(f"سُجّل الحيوان Juno (2) بالرقم {juno.number}.")
    expect(main.locator(".vr-facts")).to_contain_text(f"7 سنوات في {today.isoformat()}")
    expect(history).to_have_count(2)
    expect(history.first).to_contain_text(f"تم تأكيد أنه حيوان مختلف عن {biscuit.number}، ")
    read_in_order()

    main.get_by_role("link", name="تعديل بيانات الحيوان", exact=True).click()
    expect(title.locator(".vr-id-text")).to_have_text("Juno (2)")
    expect(readback).to_contain_text("7.00 سنوات تقريبًا")
    inspect()
    save = dialog.get_by_role("button", name="حفظ التغييرات", exact=True)
    reason = field(dialog, "سبب التغيير")
    reason.fill("Checked at the desk (2).")
    save.click()
    expect(dialog.locator(".alert", has_text="غيّر معلومة واحدة على الأقل")).to_be_visible()
    expect(reason).to_have_value("Checked at the desk (2).")
    pick(field(dialog, "الجنس"), label="أنثى")
    save.click()
    expect(dialog).to_be_hidden()
    juno.refresh_from_db()
    assert (juno.sex, juno.revision) == ("female", 2)
    expect(said).to_contain_text("سُجّلت التغييرات مع سببها.")
    expect(history).to_have_count(3)
    expect(history.first.locator("tbody th")).to_have_text("الجنس")
    expect(history.first).to_contain_text("يغيّر أساس المجال المرجعي")
    expect(history.first).to_contain_text("Checked at the desk (2).")
    read_in_order()

    main.get_by_role("link", name="إضافة معرّف", exact=True).click()
    expect(title).to_have_text("إضافة معرّف")
    inspect()
    pick(field(dialog, "نظام التعريف"), label="وشم")
    field(dialog, "المعرّف").fill("AB 12")
    dialog.get_by_role("button", name="إضافة معرّف", exact=True).click()
    expect(dialog).to_be_hidden()
    tattoo = juno.identifiers.get(scheme="tattoo")
    expect(said).to_contain_text("أُضيف المعرّف.")
    main.get_by_role("link", name="AB 12").click()
    expect(title.locator(".vr-id-text")).to_have_text("AB 12")
    inspect()
    dialog.get_by_label("نشط", exact=True).uncheck()
    field(dialog, "سبب التغيير").fill("Read again (2).")
    save.click()
    expect(dialog).to_be_hidden()
    tattoo.refresh_from_db()
    assert not tattoo.is_active
    expect(history).to_have_count(5)
    expect(history.first).to_contain_text("أُلغي تنشيط المعرّف: وشم AB 12")
    read_in_order()

    if view.phone:
        page.goto("/account/language/")
        page.get_by_role("radio", name="Español").check()
        page.locator("#main form [type=submit]").first.click()
        expect(page.locator("html")).to_have_attribute("lang", "es")
        page.set_viewport_size({"width": 320, "height": 844})
        for path, wanted in (
            ("new/", "Nuevo animal"),
            (f"{juno.pk}/edit/", "Editar Juno (2)"),
            (f"{juno.pk}/identifiers/new/", "Añadir identificador"),
            (f"{juno.pk}/identifiers/{tattoo.pk}/", "Editar Tatuaje AB 12"),
        ):
            page.goto(f"/animals/{path}")
            expect(title).to_have_text(wanted)
            assert dialog.evaluate("(e) => e.scrollWidth <= e.clientWidth + 1"), path
            assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
        # The page itself, with the mark on the change of sex inside its History entry.
        page.goto(f"/animals/{juno.pk}/")
        expect(main.locator("#animal-heading")).to_have_text("Animal")
        mark = page.get_by_text("Cambia la base del intervalo de referencia", exact=True)
        expect(mark).to_be_visible()
        card = main.locator(".vr-history-item").filter(has=mark)
        inside, around = mark.bounding_box(), card.bounding_box()
        assert inside["x"] + inside["width"] <= around["x"] + around["width"]
        read_in_order()
    assert page.console_errors == []


def test_an_external_identifier_and_its_forms_in_arabic(page: Page, demo, view):
    """The page of a number another system gives an accession, in Arabic with every record in order.
    A refused correction keeps the reason, and a saved one is confirmed on the accession's page,
    in English like that page. On an animal, a number another animal carries is refused naming it,
    then one is added and ended. On a narrow phone the page and the forms fit in Spanish too."""
    from animals.models import Animal
    from external_ids.models import ExternalIdentifier

    visit = ExternalIdentifier.objects.get(value="V-20931")
    accession = visit.accession
    biscuit = Animal.objects.get(name="Biscuit")
    held = ExternalIdentifier.objects.get(value="P-5102")
    page_of = f"/external-identifiers/{visit.pk}/"
    sign_in(page, "demo_client_services", demo.password)
    expect(page).to_have_url(re.compile(r"/$"))
    page.goto("/account/language/")
    page.get_by_role("radio", name="العربية").check()
    page.get_by_role("button", name="Save", exact=True).click()
    expect(page).to_have_url(re.compile(r"/$"))
    main, dialog = page.locator("#main"), page.locator("#vr-form-dialog")
    title, history = dialog.locator("#vr-form-title"), main.locator(".vr-history-item")

    def in_order(part):
        """`part` fits, and each record in it is drawn as it is written."""
        assert part.evaluate("(e) => e.scrollWidth <= e.clientWidth + 1")
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
        for record in part.locator(".vr-id-text, .vr-id, bdi, .vr-history-changes td").all():
            if record.is_visible() and not re.search("[\u0600-\u06ff]", record.inner_text()):
                drawn = record.evaluate(READS)
                assert not drawn["back"], f"drawn out of order: {drawn}"

    def form(name):
        """Open the form of the link `name`: in Arabic, headed by it."""
        main.get_by_role("link", name=name, exact=True).click()
        expect(title).to_contain_text(name)
        expect(dialog.locator("[data-vr-form-page]")).to_have_attribute("lang", "ar")
        in_order(dialog)
        return dialog.get_by_role("button", name=name, exact=True)

    page.goto(page_of)
    expect(main).to_have_attribute("lang", "ar")
    heading = page.get_by_role("heading", level=1)
    expect(heading).to_have_text(f"Visit number على سجل الاستقبال {accession.number}")
    expect(main.locator(".vr-facts")).to_contain_text("بواسطة Demo Client services")
    expect(history).to_have_count(2)
    expect(history.first).to_contain_text("صُحّح المعرّف")
    in_order(main)

    save = form("تصحيح المعرّف الخارجي")
    value, reason = field(dialog, "المعرّف"), field(dialog, "سبب التصحيح")
    reason.fill("Read again (2).")
    save.click()
    expect(dialog.locator(".alert", has_text="غيّر معلومة واحدة على الأقل")).to_be_visible()
    expect(reason).to_have_value("Read again (2).")
    value.fill("V 20 {9} (31)")
    save.click()
    expect(dialog).to_be_hidden()
    expect(page).to_have_url(re.compile(rf"/accessions/{accession.pk}/$"))
    confirmed = "Identifier corrected; the history keeps the earlier one."
    expect(main.locator(".vr-messages")).to_contain_text(confirmed)
    page.goto(page_of)
    expect(history).to_have_count(3)
    expect(history.first).to_contain_text("V 20 {9} (31)")
    expect(history.first).to_contain_text("Read again (2).")
    in_order(main)

    # An animal: its page is in Arabic too, and so is what it confirms.
    page.goto(f"/animals/{biscuit.pk}/")
    save = form("إضافة معرّف خارجي")
    expect(title).to_have_text(f"إضافة معرّف خارجي إلى الحيوان {biscuit.number}")
    system, value = field(dialog, "النظام"), field(dialog, "المعرّف")
    pick(system, label=str(held.system))
    value.fill("p - 5102")
    save.click()
    expect(value).to_have_attribute("aria-invalid", "true")
    refused = dialog.get_by_role("listitem").filter(has_text="هذا المعرّف من هذا")
    expect(refused).to_contain_text(held.animal.number)
    expect(value).to_have_value("p - 5102")
    in_order(dialog)
    value.fill("P (7) 1")
    save.click()
    expect(dialog).to_be_hidden()
    added = ExternalIdentifier.objects.get(value="P (7) 1")
    expect(main.locator(".vr-messages")).to_contain_text(f"إلى الحيوان {biscuit.number}.")
    page.goto(f"/external-identifiers/{added.pk}/")
    save = form("إنهاء المعرّف الخارجي")
    save.click()
    expect(field(dialog, "سبب الإنهاء")).to_have_attribute("aria-invalid", "true")
    field(dialog, "سبب الإنهاء").fill("Wrong animal (3).")
    save.click()
    expect(dialog).to_be_hidden()
    expect(page).to_have_url(re.compile(rf"/animals/{biscuit.pk}/$"))
    added.refresh_from_db()
    assert added.is_ended
    page.goto(f"/external-identifiers/{added.pk}/")
    expect(main.locator(".alert")).to_contain_text("أُنهي هذا المعرّف. يبقى على السجل كما كان")
    expect(main.get_by_role("link", name="تصحيح المعرّف الخارجي", exact=True)).to_have_count(0)
    expect(history.first).to_contain_text("Wrong animal (3).")
    in_order(main)

    if view.phone:
        page.goto("/account/language/")
        page.get_by_role("radio", name="Español").check()
        page.locator("#main form [type=submit]").first.click()
        expect(page.locator("html")).to_have_attribute("lang", "es")
        page.set_viewport_size({"width": 320, "height": 844})
        for path, wanted in (
            (f"add/animal/{biscuit.pk}/", f"Añadir identificador externo: Animal {biscuit.number}"),
            (f"{visit.pk}/correct/", "Corregir identificador externo"),
            (f"{visit.pk}/end/", "Finalizar identificador externo"),
        ):
            page.goto(f"/external-identifiers/{path}")
            expect(title).to_have_text(wanted)
            in_order(dialog)
        page.goto(page_of)
        expect(heading).to_have_text(f"Visit number · Ingreso {accession.number}")
        in_order(main)
    assert page.console_errors == []


def test_the_species_pages_and_their_forms_in_arabic(page: Page, demo, view):
    """The Species list, a species' page and its forms, in Arabic with every record in order. A
    refused form keeps what was typed, a saved one is confirmed in Arabic, and the history names
    each change. On a narrow phone the pages and the forms fit in Spanish too."""
    from animals.models import Breed, Species

    dog = Species.objects.get(code="DOG")
    sign_in(page, "demo_supervisor", demo.password)
    expect(page).to_have_url(re.compile(r"/$"))
    page.goto("/account/language/")
    page.get_by_role("radio", name="العربية").check()
    page.get_by_role("button", name="Save", exact=True).click()
    expect(page).to_have_url(re.compile(r"/$"))
    main, dialog = page.locator("#main"), page.locator("#vr-form-dialog")
    title, history = dialog.locator("#vr-form-title"), main.locator(".vr-history-item")
    heading = page.get_by_role("heading", level=1)

    def in_language(code, text, context=None):
        with translation.override(code):
            found = translation.pgettext(context, text) if context else translation.gettext(text)
        assert found != text, text
        return found

    def ar(text, context=None):
        return in_language("ar", text, context)

    def in_order(part):
        """`part` fits, and each record in it is drawn as it is written."""
        assert part.evaluate("(e) => e.scrollWidth <= e.clientWidth + 1")
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
        for record in part.locator(".vr-id-text, .vr-id, bdi, .vr-history-changes td").all():
            if record.is_visible() and not re.search("[\u0600-\u06ff]", record.inner_text()):
                drawn = record.evaluate(READS)
                assert not drawn["back"], f"drawn out of order: {drawn}"

    def form(link, name):
        """Open the form behind `link`: in Arabic, headed by `name`."""
        link.click()
        expect(title).to_have_text(name)
        expect(dialog.locator("[data-vr-form-page]")).to_have_attribute("lang", "ar")
        in_order(dialog)
        return dialog.locator("[type=submit]")

    page.goto("/species/")
    expect(main).to_have_attribute("lang", "ar")
    row = main.locator("tbody tr").filter(has=page.get_by_role("link", name="Dog", exact=True))
    expect(row).to_contain_text(ar("Canine", "taxonomic group"))
    expect(row).to_contain_text(ar("Active", "species status"))
    in_order(main)

    save = form(main.get_by_role("link", name=ar("New species"), exact=True), ar("New species"))
    name, code = field(dialog, ar("Common name")), field(dialog, ar("Code", "animal species"))
    name.fill("Yak <2> (3)")
    code.fill("dog")
    pick(field(dialog, ar("Taxonomic group")), label=ar("Bovine", "taxonomic group"))
    save.click()
    expect(code).to_have_attribute("aria-invalid", "true")
    expect(dialog).to_contain_text(ar("Another species already uses this code."))
    expect(name).to_have_value("Yak <2> (3)")
    in_order(dialog)
    code.fill("yak")
    save.click()
    expect(dialog).to_be_hidden()
    yak = Species.objects.get(code="YAK")
    expect(main.locator(".vr-messages")).to_contain_text("Yak <2> (3)")

    page.goto(f"/species/{yak.pk}/")
    expect(heading).to_have_text("Yak <2> (3)")
    in_order(main)
    save = form(main.get_by_role("link", name=ar("Add breed"), exact=True), ar("Add breed"))
    field(dialog, ar("Breed name")).fill("Highland (small)")
    save.click()
    expect(dialog).to_be_hidden()
    expect(main.locator(".vr-messages")).to_contain_text(ar("Breed saved."))
    breed = Breed.objects.get(species=yak)

    edit = main.get_by_role("link", name=ar("Edit species"), exact=True)
    save = form(edit, ar("Edit {species}").format(species="Yak <2> (3)"))
    reason = field(dialog, ar("Reason for change"))
    reason.fill("Agreed (note 2).")
    save.click()
    refused = ar("Change at least one detail before saving.")
    expect(dialog.locator(".alert", has_text=refused)).to_be_visible()
    expect(reason).to_have_value("Agreed (note 2).")
    field(dialog, ar("Scientific name")).fill("Bos grunniens (L.)")
    save.click()
    expect(dialog).to_be_hidden()
    expect(history).to_have_count(3)
    expect(history.first).to_contain_text(ar("Species changed"))
    expect(history.first).to_contain_text("Agreed (note 2).")
    expect(history.nth(1)).to_contain_text("Highland (small)")
    expect(history.last).to_contain_text(ar("Species created"))
    in_order(main)

    page.goto(f"/species/{dog.pk}/")
    expect(main.locator("section[aria-labelledby=species-tests-heading]")).to_contain_text("Dog")
    in_order(main)

    if view.phone:
        page.goto("/account/language/")
        page.get_by_role("radio", name="Español").check()
        page.locator("#main form [type=submit]").first.click()
        expect(page.locator("html")).to_have_attribute("lang", "es")
        page.set_viewport_size({"width": 320, "height": 844})
        for path, wanted in (
            ("new/", in_language("es", "New species")),
            (f"{yak.pk}/edit/", in_language("es", "Edit {species}").format(species=yak)),
            (f"{yak.pk}/breeds/new/", in_language("es", "Add breed")),
            (
                f"{yak.pk}/breeds/{breed.pk}/",
                in_language("es", "Edit {breed}").format(breed=breed.name),
            ),
        ):
            page.goto(f"/species/{path}")
            expect(title).to_have_text(wanted)
            in_order(dialog)
        for path in ("", f"{yak.pk}/", f"{dog.pk}/"):
            page.goto(f"/species/{path}")
            expect(main).to_have_attribute("lang", "es")
            in_order(main)
    assert page.console_errors == []


def test_find_by_identifier_and_the_systems_pages_in_arabic(page: Page, demo, view):
    """Find by identifier and the External systems list, a system's page and its forms, in Arabic
    with every record in order. A refused form keeps what was typed, a saved one is confirmed in
    Arabic, and the history names each change. On a narrow phone they fit in Spanish too."""
    from accessions.models import Accession
    from external_ids.models import ExternalIdentifier, ExternalSystem

    sign_in(page, "demo_supervisor", demo.password)
    expect(page).to_have_url(re.compile(r"/$"))
    page.goto("/account/language/")
    page.get_by_role("radio", name="العربية").check()
    page.get_by_role("button", name="Save", exact=True).click()
    expect(page).to_have_url(re.compile(r"/$"))
    main, dialog = page.locator("#main"), page.locator("#vr-form-dialog")
    title, history = dialog.locator("#vr-form-title"), main.locator(".vr-history-item")
    heading, rows = page.get_by_role("heading", level=1), main.locator("tbody tr")

    def in_language(code, text, context=None):
        with translation.override(code):
            found = translation.pgettext(context, text) if context else translation.gettext(text)
        assert found != text, text
        return found

    def ar(text, context=None):
        return in_language("ar", text, context)

    def in_order(part):
        """`part` fits, and each record in it is drawn as it is written."""
        assert part.evaluate("(e) => e.scrollWidth <= e.clientWidth + 1")
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
        for record in part.locator(".vr-id-text, .vr-id, bdi, .vr-history-changes td").all():
            if record.is_visible() and not re.search("[\u0600-\u06ff]", record.inner_text()):
                drawn = record.evaluate(READS)
                assert not drawn["back"], f"drawn out of order: {drawn}"

    def form(link, name):
        """Open the form behind `link`: in Arabic, headed by `name`."""
        link.click()
        expect(title).to_have_text(name)
        expect(dialog.locator("[data-vr-form-page]")).to_have_attribute("lang", "ar")
        in_order(dialog)
        return dialog.locator("[type=submit]")

    page.goto("/external-identifiers/systems/")
    expect(main).to_have_attribute("lang", "ar")
    paper = rows.filter(has_text="Paper requisition number")
    expect(paper).to_contain_text(ar("Retired", "external system"))
    in_order(main)

    save = form(main.get_by_role("link", name=ar("New system"), exact=True), ar("New system"))
    name = field(dialog, ar("Name", "external system"))
    code = field(dialog, ar("Code", "external system"))
    scheme = field(dialog, ar("Scheme", "external identifier"))
    name.fill("Example Clinic <2> (3)")
    code.fill("cah-visit")
    scheme.fill("Visit no. (4)")
    save.click()
    expect(code).to_have_attribute("aria-invalid", "true")
    expect(dialog).to_contain_text(ar("Another system already uses this code."))
    expect(name).to_have_value("Example Clinic <2> (3)")
    in_order(dialog)
    code.fill("ex-2")
    save.click()
    expect(dialog).to_be_hidden()
    system = ExternalSystem.objects.get(code="EX-2")
    expect(page).to_have_url(re.compile(rf"/external-identifiers/systems/{system.pk}/$"))
    expect(main.locator(".vr-messages")).to_contain_text("Example Clinic <2> (3)")
    expect(heading).to_have_text(str(system))
    in_order(main)

    edit = main.get_by_role("link", name=ar("Edit system"), exact=True)
    save = form(edit, ar("Edit {system}").format(system=system))
    reason = field(dialog, ar("Reason for change"))
    reason.fill("Agreed (note 2).")
    save.click()
    refused = ar("Change at least one detail before saving.")
    expect(dialog.locator(".alert", has_text=refused)).to_be_visible()
    expect(reason).to_have_value("Agreed (note 2).")
    field(dialog, ar("Scheme", "external identifier")).fill("Visit number (5)")
    save.click()
    expect(dialog).to_be_hidden()
    expect(history).to_have_count(2)
    expect(history.first).to_contain_text(ar("System changed"))
    expect(history.first).to_contain_text("Agreed (note 2).")
    expect(history.last).to_contain_text(ar("System added"))
    in_order(main)

    # Find by identifier: a kind of record, the record's number and a status, each in Arabic.
    survey = Accession.objects.get(client_reference="SURV-26-031", status="received")
    number = ExternalIdentifier.objects.get(accession=survey, value="RL-778120")
    page.goto("/external-identifiers/")
    expect(main).to_have_attribute("lang", "ar")
    expect(main).to_contain_text(ar("Type an identifier to search"))
    page.goto(f"/external-identifiers/?q=rl-778+120&system={number.system_id}")
    expect(rows).to_have_count(2)
    ended = rows.filter(has_text=survey.number).filter(has_text=ar("Accession"))
    expect(ended).to_contain_text(ar("Ended", "external identifier"))
    expect(rows.filter(has_text=ar("Specimen"))).to_have_count(1)
    in_order(main)
    page.goto("/external-identifiers/?q=nothing-carries-this")
    expect(main).to_contain_text(ar("No identifiers match"))

    if view.phone:
        page.goto("/account/language/")
        page.get_by_role("radio", name="Español").check()
        page.locator("#main form [type=submit]").first.click()
        expect(page.locator("html")).to_have_attribute("lang", "es")
        page.set_viewport_size({"width": 320, "height": 844})
        system.refresh_from_db()
        for path, wanted in (
            ("new/", in_language("es", "New system")),
            (f"{system.pk}/edit/", in_language("es", "Edit {system}").format(system=system)),
        ):
            page.goto(f"/external-identifiers/systems/{path}")
            expect(title).to_have_text(wanted)
            in_order(dialog)
        for path in ("systems/", f"systems/{system.pk}/", "", "?q=rl-778120"):
            page.goto(f"/external-identifiers/{path}")
            expect(main).to_have_attribute("lang", "es")
            in_order(main)
        for shown in main.locator("tbody td a").all():
            assert shown.evaluate(
                "(e) => e.getBoundingClientRect().right <= "
                "e.closest('tr').getBoundingClientRect().right + 1"
            )
    assert page.console_errors == []


@pytest.mark.parametrize("code", ["ar", "fr", "hi", "pt"])
def test_an_age_reads_back_as_the_server_words_it(page: Page, demo, code):
    """The browser picks the plural form of an age that the server would: Arabic has six, and none
    is singular in French and plural in Portugal's Portuguese."""
    from datetime import timedelta

    from django.utils import timezone, translation
    from helpers import make_user

    from animals.vocabulary import Age
    from animals.wording import worded_age
    from core.models import UserPreference

    person = make_user("e2e_ages", demo.password, "client_services")
    UserPreference.objects.create(user=person, key="language", value=code)
    sign_in(page, "e2e_ages", demo.password)
    page.goto("/animals/new/")
    dialog = page.locator("#vr-form-dialog")
    born, name = dialog.locator("[name=birth_date]"), dialog.locator("[name=name]")
    typed = born.locator("xpath=ancestor::*[contains(@class, 'vr-field')][1]//input[@type='text']")
    for days in (0, 1, 2, 5, 13, 21, 64, 120, 340, 800, 4100):
        typed.fill((timezone.localdate() - timedelta(days=days)).isoformat())
        name.click()  # leave the date field: it commits on change
        with translation.override(code):
            wanted = translation.gettext("{age} old today.").format(
                age=worded_age(Age(days, estimated=False))
            )
        expect(dialog.locator("[data-age-readback]")).to_have_text(wanted)
    assert page.console_errors == []


def test_an_identifier_stays_on_its_card_on_the_narrowest_phone(page: Page, demo):
    """In Spanish the column's name leaves a 320 px card less room than a microchip needs: the
    number then breaks between its groups and the list does not scroll sideways."""
    from clients.models import Client

    hospital = Client.objects.get(account_number="EXCAH")
    sign_in(page, STAFF, demo.password)
    open_language(page, re.compile(r"^(Demo |Account)"), "Language")
    page.get_by_role("radio", name="Español").check()
    page.get_by_role("button", name="Save", exact=True).click()
    expect(page).to_have_url(re.compile(r"/$"))
    page.set_viewport_size({"width": 320, "height": 844})
    page.goto(f"/clients/{hospital.pk}/")
    number = page.locator("#main tbody .vr-id", has_text="985 112 004 271 336")
    expect(number).to_be_visible()
    drawn = number.evaluate(
        """(e) => {
          const card = e.closest("tr").getBoundingClientRect();
          const wrap = e.closest(".vr-table-wrap");
          const box = e.getBoundingClientRect();
          return { room: card.right - box.right, scroll: wrap.scrollWidth - wrap.clientWidth };
        }"""
    )
    assert drawn["room"] >= 0 and drawn["scroll"] <= 0, drawn


def test_the_rows_per_page_fit_the_narrowest_phone(page: Page, demo):
    """In Indonesian the words of Rows per page are wider than a 320 px card: its button moves
    under them, whole."""
    from animals.models import Animal

    biscuit = Animal.objects.get(name="Biscuit")
    sign_in(page, STAFF, demo.password)
    open_language(page, re.compile(r"^(Demo |Account)"), "Language")
    page.get_by_role("radio", name="Bahasa Indonesia").check()
    page.get_by_role("button", name="Save", exact=True).click()
    expect(page).to_have_url(re.compile(r"/$"))
    page.set_viewport_size({"width": 320, "height": 844})
    page.goto(f"/animals/{biscuit.pk}/")
    button = page.locator(".vr-pagination form button[type=submit]")
    expect(button).to_have_text("Tampilkan")
    inside = button.bounding_box()
    around = page.locator("#main .vr-table-card").filter(has=button).bounding_box()
    assert inside["x"] + inside["width"] <= around["x"] + around["width"]


def test_submission_requests_in_arabic(page: Page, demo, view):
    """A dashboard count opens the requests waiting for receipt in Arabic, filtered. The status
    filter narrows the list from the phone's sheet or beside the search, a site keeps its order
    with its code, and a request opened from the list is in Arabic, with its way to receipt."""
    sign_in(page, "demo_client_services", demo.password)
    open_language(page, re.compile(r"^(Demo |Account)"), "Language")
    page.get_by_role("radio", name="العربية").check()
    page.get_by_role("button", name="Save", exact=True).click()
    expect(page).to_have_url(re.compile(r"/$"))
    page.locator('[data-figure="submissions.waiting"] a.vr-queue-link').click()
    expect(page).to_have_url(re.compile(r"/submissions/\?status=waiting$"))
    main = page.locator("#main")
    expect(main).to_have_attribute("lang", "ar")
    expect(main.get_by_role("heading", level=1, name="طلبات تقديم العينات")).to_be_visible()
    active = main.locator(".vr-filter-summary" if view.phone else ".vr-chips")
    expect(active).to_contain_text(re.compile(r"الحالة:\s+بانتظار الاستلام"))
    rows = main.locator("tbody tr")
    expect(rows).to_have_count(1)
    row = rows.first
    expect(row.locator(".vr-status")).to_have_text("بانتظار الاستلام")
    expect(main.locator(".vr-pagination p.vr-count")).to_contain_text("طلبات")
    if not view.phone:
        expect(main.get_by_role("columnheader", name="المؤسسة")).to_be_visible()
        expect(main.get_by_role("columnheader", name="المرسِل")).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")

    site = row.locator("bdi", has_text="(MAIN)")
    drawn = site.evaluate(READS)
    assert drawn["text"].endswith(" (MAIN)"), drawn
    assert not drawn["back"], f"drawn out of order: {drawn}"
    box = row.bounding_box()
    for part in row.locator(".vr-id, .vr-id-text, bdi, .vr-status").all():
        drawn = part.bounding_box()
        if drawn and view.phone:
            assert drawn["x"] >= box["x"] - 1
            assert drawn["x"] + drawn["width"] <= box["x"] + box["width"] + 1

    scope = main
    if view.phone:
        main.get_by_role("button", name=re.compile("^التصفية والترتيب")).click()
        scope = page.get_by_role("dialog", name="التصفية والترتيب")
        expect(scope).to_be_visible()
    pick(scope.get_by_label("الحالة", exact=True).first, label="مستلَم")
    scope.get_by_role("button", name="تطبيق", exact=True).click()
    expect(page).to_have_url(re.compile(r"status=received"))
    expect(main.get_by_text("لا توجد طلبات تطابق عوامل التصفية هذه")).to_be_visible()
    expect(rows).to_have_count(0)

    page.goto("/submissions/")
    main.locator("a.vr-row-link").first.click()
    expect(page).to_have_url(re.compile(r"/submissions/\d+/"))
    expect(main).to_have_attribute("lang", "ar")
    expect(main.get_by_role("heading", level=2, name="كما أُرسل")).to_be_visible()
    # Receive request opens in the dialog, which says that the form is in English.
    page.get_by_role("link", name="استلام الطلب", exact=True).first.click()
    dialog = page.locator("#vr-form-dialog")
    expect(dialog.get_by_role("button", name="Receive request")).to_be_visible()
    expect(dialog.locator(".modal-body [lang='en']").first).to_be_attached()
    assert page.console_errors == []


def received_request():
    """An invented request from the demonstration's client, received with a second animal, another
    count and an animal matched to a record that does not carry its microchip."""
    from dataclasses import replace
    from uuid import uuid4

    from accessions.days import laboratory_today
    from accounts.models import User
    from animals.models import Animal
    from submissions.choices import Choices
    from submissions.declarations import AnimalLine, Declaration, SpecimenLine
    from submissions.services import receive_request, submit_request

    def coded(options, code):
        return next(key for key, row in options.items() if row["code"] == code)

    sender = User.objects.get(username="demo_client")
    staff = User.objects.get(username="demo_client_services")
    offered = Choices(sender)
    dog, serum = coded(offered.species, "DOG"), coded(offered.types, "SERUM")
    test = coded(offered.offer(dog, serum), "CHEM")
    specimen = SpecimenLine("s1", serum, 1, (test,))
    hazel = AnimalLine("a1", "Hazel", dog, (specimen,), "microchip", "985 112 000 777 001")
    data = Declaration("2026 114 77", coded(offered.sites, "MAIN"), laboratory_today(), (hazel,))
    record = submit_request(actor=sender, client_id=sender.client_id, token=uuid4(), data=data)
    known = Animal.objects.create(
        client_id=sender.client_id,
        number="AN-900001",
        species_id=offered.species[dog]["id"],
        name="Juniper",
    )
    match = next(iter(Choices(staff, record).matches(dog, known.number)))
    arrived = replace(specimen, containers=3, coolant="none")
    second = replace(arrived, key="s2", containers=1)
    receive_request(
        actor=staff,
        submission_id=record.pk,
        route="courier",
        purpose="other",
        reason="Second animal in the box; count confirmed.",
        data=replace(
            data,
            animals=(
                replace(hazel, match=match, specimens=(arrived,)),
                AnimalLine("a2", "Aster", dog, (second,), "microchip", "985 112 000 777 002"),
            ),
        ),
    )
    return record


def test_a_received_request_in_arabic(page: Page, demo, view):
    """What arrived and how it differed read in Arabic, with each identifier and the reason in the
    order they were entered; the History order is chosen in Arabic and keeps the words. On a phone
    a specimen's number stands clear of its type."""
    from django.utils import translation
    from helpers import make_user
    from test_phone_layout import check

    from core.models import UserPreference

    def ar(text, context=None):
        with translation.override("ar"):
            found = translation.pgettext(context, text) if context else translation.gettext(text)
        assert found != text, text
        return found

    record = received_request()
    person = make_user("e2e_received_arabic", demo.password, "client_services")
    UserPreference.objects.create(user=person, key="language", value="ar")
    sign_in(page, person.username, demo.password)
    page.goto(f"/submissions/{record.pk}/")
    main = page.locator("#main")
    expect(main).to_have_attribute("lang", "ar")
    expect(main.get_by_role("heading", level=2, name=ar("At receipt"))).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")

    chip = "985 112 000 777 001"
    for shown in main.locator("tbody .vr-id", has_text=chip).all():
        drawn = shown.evaluate(READS)
        assert drawn["text"] == chip and not drawn["back"], drawn
    link = main.locator("tbody td a.vr-id").first
    name = link.bounding_box()
    kind = link.locator("xpath=following-sibling::span").bounding_box()
    assert kind["x"] + kind["width"] <= name["x"] + 1, (name, kind)  # beside it, to its left

    history = page.get_by_role("region", name=ar("History"), exact=True)
    entries = history.locator("li.vr-history-item")
    expect(entries).to_have_count(2)
    expect(entries.first).to_contain_text(ar("Accession opened"))
    changed = history.locator(".vr-history-changes tbody tr")
    matched = changed.filter(
        has_text=ar("Animal %(number)s, identifier on matched record") % {"number": 1}
    )
    drawn = matched.locator("del").evaluate(READS)
    assert drawn["text"] == chip and not drawn["back"], drawn
    expect(matched.locator("td").last).to_have_text(ar("No match"))
    # The animal that was added: its microchip follows the scheme's Arabic name in one line.
    added = changed.filter(has_text="Aster").locator("td").last
    drawn = added.locator(".vr-id-text").evaluate(READS)
    assert drawn["text"] == "985 112 000 777 002" and not drawn["back"], drawn
    expect(added).to_contain_text(ar("Microchip", "identifier scheme"))
    reason = history.locator(".vr-history-reason bdi").evaluate(READS)
    assert reason["text"] == "Second animal in the box; count confirmed."
    assert not reason["back"], f"drawn out of order: {reason}"

    order = history.get_by_label(ar("Order", "history"), exact=True)
    with page.expect_response(re.compile(r"/preferences/history-order/$")) as saved:
        pick(order, label=ar("Oldest first"))
    assert saved.value.status == 204
    expect(entries.first).to_contain_text(ar("Request submitted"))
    if view.phone:
        problems = []
        check(page, page.url, problems)
        assert not problems, "\n".join(problems)
    assert page.console_errors == []


def recorded_choice_list():
    """A choice list with eight history entries, whose page is in English: added, a value added and
    six renames."""
    from accounts.models import User
    from catalog.choice_lists import add_choice_value, create_choice_list, update_choice_list

    actor = User.objects.get(username="demo_supervisor")
    choices = create_choice_list(actor=actor, code="FIXTURE", name="Fixture Name 0")
    label = "Fixture Value with a name long enough to wrap on a phone"
    add_choice_value(actor=actor, choice_list_id=choices.pk, code="LONG", label=label)
    for number in range(6):
        choices.refresh_from_db()
        update_choice_list(
            actor=actor,
            choice_list_id=choices.pk,
            expected_revision=choices.revision,
            reason="Synthetic correction",
            name=f"Fixture Name {number + 1}",
        )
    return choices


def test_a_history_filter_speaks_arabic_on_an_english_page(page: Page, demo, view):
    """The filters, Show all and what a screen reader hears are in Arabic and say so; the entries
    are the page's, in English."""
    from django.utils import translation
    from helpers import make_user

    from core.models import UserPreference

    choices = recorded_choice_list()
    person = make_user("e2e_history_arabic", demo.password, "client_services")
    UserPreference.objects.create(user=person, key="language", value="ar")
    sign_in(page, person.username, demo.password)
    page.goto(f"/choice-lists/{choices.pk}/")
    expect(page.locator("#main")).to_have_attribute("lang", "en")
    history = page.get_by_role("region", name="History", exact=True)
    expect(history.locator("[data-vr-history-tools]")).to_have_attribute("lang", "ar")
    status = history.get_by_role("status")
    with translation.override("ar"):
        every = translation.pgettext("history", "All")
        corrections = translation.gettext("Corrections")
        latest = translation.gettext("{filter}: the latest {shown} of {count} entries")
        total = translation.gettext("{filter}: {count} entries")
        more = translation.gettext("Show all {count} entries")
    # Show all before any filter: the status names All in Arabic too.
    history.get_by_role("button", name=more.replace("{count}", "8"), exact=True).click()
    expect(status).to_have_text(total.replace("{filter}", every).replace("{count}", "8"))
    wrapped = history.locator(".vr-timeline-title", has_text="Fixture Value")
    expect(wrapped).to_be_visible()
    assert wrapped.evaluate(DRAWN)["gap"] < 40, "a History title left the start of its line"
    page.reload()
    history.get_by_role("button", name=re.compile(rf"^{corrections} 6$")).click()
    wanted = latest.replace("{filter}", corrections)
    expect(status).to_have_text(wanted.replace("{shown}", "5").replace("{count}", "6"))
    expect(history.get_by_role("button", name=more.replace("{count}", "6"))).to_be_visible()
    entry = history.locator("li.vr-history-item").first
    expect(entry).to_contain_text("Fixture Name 6")
    expect(entry).to_contain_text("Reason")
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
    assert page.console_errors == []


@pytest.mark.parametrize("name", ["English", "Bahasa Indonesia"])
def test_a_note_under_a_review_row_stays_on_its_card_on_a_phone(page: Page, demo, name):
    """The note on an order the reader entered or changed takes its own lines under the accession
    number, in English and in Indonesian, a longer one, instead of widening every card."""
    from accessions.order_models import OrderedTest
    from accounts.models import User
    from results.tests.conftest import enter

    reader = User.objects.get(username="demo_supervisor")
    order = next(
        row for row in OrderedTest.objects.filter(status="complete") if row.test_code == "HW-AG"
    )
    enter(reader, order, {"HW-AG": ("not done", "Synthetic")}, reason="Synthetic change.")
    page.set_viewport_size({"width": 390, "height": 844})
    sign_in(page, reader.username, demo.password)
    page.goto("/account/language/")
    page.get_by_role("radio", name=name).check()
    page.get_by_role("button", name="Save", exact=True).click()
    expect(page).to_have_url(re.compile(r"/$"))
    page.goto("/results/review/?reviewer=any")
    row = page.locator("#main tbody tr").filter(has_text="HW-AG")
    link, note = row.locator("a.vr-row-link"), row.locator(".vr-row-note")
    expect(note).to_be_visible()
    wrap = page.locator("#main .vr-table-wrap")
    assert wrap.evaluate("w => w.scrollWidth <= w.clientWidth")
    card, link, note = row.bounding_box(), link.bounding_box(), note.bounding_box()
    assert note["y"] >= link["y"] + link["height"] - 1
    assert note["x"] >= card["x"] and note["x"] + note["width"] <= card["x"] + card["width"]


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


def choose_language(page: Page, name: str) -> None:
    open_language(page, re.compile(r"^(Demo |Account)"), "Language")
    page.get_by_role("radio", name=name).check()
    page.get_by_role("button", name="Save", exact=True).click()
    expect(page).to_have_url(re.compile(r"/portal/$"))


def test_the_portal_reports_in_arabic(page: Page, demo, view):
    """Reports and a submission's page are in Arabic, their list parts with them: the filters on a
    phone's sheet, the Columns dialog on a desktop, the row count. The page mirrors without
    overflowing and the records stay as entered."""
    sign_in(page, "demo_client", demo.password)
    choose_language(page, "العربية")
    page.get_by_role("navigation", name="البوابة").get_by_role("link", name="التقارير").click()
    # Reports opens by animal, in Arabic with its list noun; then the accession table's tab.
    expect(page).to_have_url(re.compile(r"/portal/animals/$"))
    expect(page.locator("#main")).to_have_attribute("lang", "ar")
    expect(page.locator("#main .vr-pagination p.vr-count")).to_contain_text("حيوانات")
    tabs = page.get_by_role("navigation", name="طرق عرض التقارير")
    expect(tabs.get_by_role("link", name="حسب الحيوان")).to_have_attribute("aria-current", "page")
    tabs.get_by_role("link", name="حسب الإرسالية").click()
    expect(page).to_have_url(re.compile(r"/portal/accessions/$"))
    main = page.locator("#main")
    expect(main).to_have_attribute("lang", "ar")
    expect(page.get_by_role("heading", level=1, name="التقارير", exact=True)).to_be_visible()
    expect(main.locator(".vr-pagination p.vr-count")).to_contain_text("سجلات استقبال")
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
    if view.phone:
        page.get_by_role("button", name=re.compile("^التصفية والترتيب")).click()
        sheet = page.get_by_role("dialog", name="التصفية والترتيب")
        expect(sheet).to_be_visible()
        expect(sheet.get_by_role("combobox", name="الحالة")).to_be_visible()
        expect(sheet.get_by_role("heading", name="الترتيب حسب")).to_be_visible()
        sheet.get_by_role("button", name="إغلاق التصفية والترتيب").click()
        expect(sheet).to_be_hidden()
    else:
        expect(main.get_by_role("columnheader", name="الحيوانات والمجموعات")).to_be_visible()
        main.get_by_role("button", name="الأعمدة", exact=True).click()
        dialog = page.get_by_role("dialog", name="الأعمدة")
        expect(dialog).to_be_visible()
        expect(dialog.get_by_text("معروض دائمًا")).to_be_visible()  # the number column
        dialog.get_by_role("button", name="تم", exact=True).click()
        expect(dialog).to_be_hidden()

    number = main.locator("tbody tr th a.vr-row-link").first
    accession = number.inner_text().strip()
    number.click()
    expect(page.get_by_role("heading", level=1, name=accession)).to_be_visible()
    expect(page.locator("#main")).to_have_attribute("lang", "ar")
    expect(page.get_by_role("region", name="الإرسالية")).to_be_visible()
    expect(page.get_by_role("navigation", name="مسار التنقل")).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")


def test_the_portal_invoices_in_spanish(page: Page, demo, view):
    from portal_invoice_examples import READER, portal_invoice_examples

    example = portal_invoice_examples(demo.password)
    sign_in(page, READER, demo.password)
    choose_language(page, "Español")
    page.goto("/portal/invoices/?kind=credit")
    main = page.locator("#main")
    expect(main).to_have_attribute("lang", "es")
    expect(page.get_by_role("heading", level=1, name="Facturas", exact=True)).to_be_visible()
    rows = main.locator("table.vr-table tbody tr")
    expect(rows).to_have_count(1)
    expect(rows.first).to_contain_text(example.note.code)
    expect(rows.first).to_contain_text(f"Nota de crédito sobre {example.invoice.code}")
    expect(rows.first).to_contain_text("Nueva")
    if not view.phone:  # the phone sums the chips up on its Filter and sort button
        expect(main.get_by_role("list", name="Filtros activos")).to_contain_text(
            "Tipo: Nota de crédito"
        )
    expect(main.locator(".vr-pagination p.vr-count")).to_contain_text("documentos")
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")


def test_a_portal_request_in_french(page: Page, demo, view):
    """Requests, New request in its dialog and the request's page are in French: the form's fields,
    the rows the server adds and removes, a correction and the saved message. The laboratory's
    catalog and what the person typed stay as entered, and the page fits without overflowing."""
    from django.utils import translation
    from helpers import field, pick

    from accessions.days import laboratory_today
    from submissions.models import Submission

    def fr(text, context=None):
        with translation.override("fr"):
            return translation.pgettext(context, text) if context else translation.gettext(text)

    sign_in(page, "demo_client", demo.password)
    choose_language(page, "Français")
    nav = page.get_by_role("navigation", name=fr("Portal"))
    nav.get_by_role("link", name=fr("Requests")).click()
    expect(page).to_have_url(re.compile(r"/portal/requests/$"))
    main = page.locator("#main")
    expect(main).to_have_attribute("lang", "fr")
    expect(page.get_by_role("heading", level=1, name=fr("Requests"), exact=True)).to_be_visible()
    waiting = fr("Waiting for receipt", "request status")
    expect(main.locator("tbody .vr-status", has_text=waiting).first).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")

    page.get_by_role("link", name=fr("New request"), exact=True).first.click()
    dialog = page.locator("#vr-form-dialog")
    expect(dialog).to_be_visible()
    expect(dialog.locator("[data-vr-form-page]")).to_have_attribute("lang", "fr")
    field(dialog, fr("Reference")).fill("DEMANDE-41")
    field(dialog, fr("Collection date")).fill(laboratory_today().isoformat())
    field(dialog, fr("Animal name")).fill("Noisette")
    pick(field(dialog, fr("Species")), label="Dog (DOG)")
    pick(field(dialog, fr("Specimen type")), label="Serum (SERUM)")
    dialog.get_by_role("button", name=fr("Add animal")).press("Enter")
    second = fr("Animal %(number)s") % {"number": 2}
    expect(dialog.get_by_role("group", name=second, exact=True)).to_be_visible()
    dialog.get_by_role("button", name=fr("Remove animal %(number)s") % {"number": 2}).click()
    expect(dialog.get_by_role("group", name=second, exact=True)).to_have_count(0)
    expect(field(dialog, fr("Animal name"))).to_have_value("Noisette")
    pick(field(dialog, fr("Tests and panels")), label="Chemistry profile (CHEM)")
    field(dialog, fr("Containers")).fill("0")
    dialog.get_by_role("button", name=fr("Submit request")).click()
    expect(field(dialog, fr("Containers"))).to_be_focused()
    at_least = fr("Ensure this value is greater than or equal to %(limit_value)s.")
    expect(dialog.locator(".vr-field-errors")).to_contain_text(at_least % {"limit_value": 1})
    field(dialog, fr("Containers")).fill("1")
    dialog.get_by_role("button", name=fr("Submit request")).click()
    expect(dialog).to_be_hidden()

    request = Submission.objects.get(reference="DEMANDE-41")
    expect(page.locator("h1")).to_have_text(request.number)
    expect(page.locator("#main")).to_have_attribute("lang", "fr")
    expect(
        page.get_by_text(fr("Request submitted. You can now print the requisition."))
    ).to_be_visible()
    expect(page.get_by_role("link", name=re.compile(fr("Print requisition")))).to_be_visible()
    expect(page.get_by_role("region", name=fr("As submitted"))).to_contain_text("Noisette")
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")


# Fields with a first and a last day, an unnamed blank choice, a multiple choice and free text with
# suggestions, as a form would hold them.
MORE_CONTROLS = """
(lang) => {
  const form = document.createElement("form");
  form.method = "post";
  form.id = "synthetic-controls";
  form.lang = lang;
  form.innerHTML = `
    <label for="syn_day">Day</label>
    <input type="date" id="syn_day" name="day" max="2026-11-30" data-vr-date="date">
    <label for="syn_from">From</label>
    <input type="date" id="syn_from" name="from" min="2026-11-20" data-vr-date="date">
    <label for="syn_one">Statut</label>
    <select id="syn_one" name="one">
      <option value="">---------</option><option value="a">A</option>
    </select>
    <label for="syn_many">Several</label>
    <select id="syn_many" name="many" multiple><option value="a">A</option></select>
    <label for="syn_text">Text</label>
    <input type="text" id="syn_text" name="text" data-vr-suggest list="syn_list">
    <datalist id="syn_list"><option value="Example"></option></datalist>`;
  document.querySelector("#main").prepend(form);
  window.vrControls.init(form);
}
"""


# How far apart the weekday names of an open calendar are, at the closest.
WEEKDAY_GAP = """
(calendar) => {
  const names = [...calendar.querySelectorAll("[data-vc-week-day]")].map((day) => {
    const range = document.createRange();
    range.selectNodeContents(day);
    return range.getBoundingClientRect();
  }).sort((a, b) => a.left - b.left);
  return Math.min(...names.slice(1).map((name, i) => name.left - names[i].right));
}
"""


def in_one_piece(line) -> bool:
    """A menu's own line keeps its sentence in one element: the line is a flex box, which would
    set the parts of a sentence apart."""
    return line.evaluate("node => node.childNodes.length === 1")


@pytest.mark.parametrize("code", ["fr", "ar", "ur"])
def test_date_fields_and_pickers_speak_the_persons_language(page: Page, demo, view, code):
    """The calendar by keyboard, what a date that cannot be read says, a picker's search and its
    clear button, on a translated portal page. Days and years keep their digits, and a date keeps
    its order in a right-to-left sentence."""
    from django.utils import translation

    from accessions.days import laboratory_today

    def says(text, context=None, /, **values):
        with translation.override(code):
            found = translation.pgettext(context, text) if context else translation.gettext(text)
        assert found != text, text
        return found % values if values else found

    sign_in(page, "demo_client", demo.password)
    choose_language(page, {"fr": "Français", "ar": "العربية", "ur": "اردو"}[code])
    page.goto("/portal/requests/new/")
    dialog = page.locator("#vr-form-dialog")
    expect(dialog.locator('#vr-form-content[aria-busy="false"] form')).to_be_visible()

    day = field(dialog, says("Collection date"))
    expect(day).to_have_accessible_description(
        says("Format %(format)s. Alt+Down opens the calendar.", format="YYYY-MM-DD")
    )
    day.fill("2026-02-30")
    day.press("Tab")
    refusal = says("Enter a date as %(format)s.", format="YYYY-MM-DD")
    expect(dialog.locator(".vr-date-error").first).to_have_text(refusal)
    expect(day).to_have_attribute("aria-invalid", "true")

    day.fill("2026-11-20")
    day.press("Alt+ArrowDown")
    calendar = dialog.get_by_role("dialog", name=says("Choose a date"), exact=True)
    november = {"fr": "20 novembre 2026", "ar": "20 نوفمبر 2026", "ur": "20 نومبر، 2026"}[code]
    expect(calendar.get_by_role("button", name=november, exact=True)).to_be_focused()
    for name in ("Next month", "Previous month"):
        expect(calendar.get_by_role("button", name=says(name, "calendar"))).to_be_visible()
    month = says("Select month, current selected month:", "calendar")
    expect(calendar.get_by_role("button", name=month)).to_be_visible()
    box = calendar.bounding_box()
    assert box["x"] >= 0 and box["x"] + box["width"] <= page.viewport_size["width"]
    assert calendar.evaluate(WEEKDAY_GAP) >= 4, "weekday names run into each other"
    calendar.get_by_role("button", name=says("Today", "calendar"), exact=True).click()
    expect(calendar).to_be_hidden()
    expect(day).to_have_value(laboratory_today().isoformat())
    expect(dialog.locator(".vr-date-error").first).to_be_empty()

    # The identifier scheme's list is long enough for a search box.
    scheme = field(dialog, says("Identifier scheme"))
    picker = native_select(scheme).locator("xpath=following-sibling::div[1]")
    scheme.click()
    search = picker.locator("input.dropdown-input")
    expect(search).to_be_visible()
    expect(search).to_have_attribute("aria-label", says("Filter options"))
    expect(search).to_have_attribute("placeholder", says("Type to filter"))
    search.fill("<b>12-34")
    expect(picker.locator(".no-results")).to_have_text(
        says("No matches for “%(text)s”.", text="<b>12-34")
    )
    assert in_one_piece(picker.locator(".no-results"))
    page.keyboard.press("Escape")
    clear = says("Clear: %(label)s", label=says("Identifier scheme"))
    expect(picker.locator(".vr-ts-clear")).to_have_attribute("aria-label", clear)

    # Controls no translated page has yet.
    page.goto("/portal/requests/")
    page.evaluate(MORE_CONTROLS, code)
    form = page.locator("#synthetic-controls")
    last = form.locator("#syn_day")
    last.fill("2026-12-01")
    last.press("Tab")
    error = form.locator(".vr-date-error").first
    expect(error).to_have_text(says("Enter %(date)s or earlier.", date="2026-11-30"))
    lefts = error.locator("bdi").evaluate(
        """node => [...node.textContent].map((_, i) => {
          const range = document.createRange();
          range.setStart(node.firstChild, i);
          range.setEnd(node.firstChild, i + 1);
          return range.getBoundingClientRect().left;
        })"""
    )
    assert lefts == sorted(lefts), "the date is drawn out of order"
    first = form.locator("#syn_from")
    first.fill("2026-11-19")
    first.press("Tab")
    expect(form.locator(".vr-date-error").last).to_have_text(
        says("Enter %(date)s or later.", date="2026-11-20")
    )
    choice = form.locator("#syn_one option").first
    expect(choice).to_have_text(says("Choose: %(label)s", label="Statut"))
    several = form.locator("#syn_many + .ts-wrapper input")
    expect(several).to_have_attribute("placeholder", says("Type to search"))
    free = form.locator("#syn_text + .ts-wrapper")
    free.locator("input").press_sequentially("Zz-1")
    use = free.locator(".create")
    expect(use).to_have_text(says("Use “%(text)s”", text="Zz-1"))
    assert in_one_piece(use)
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")


def test_controls_around_an_english_form_name_their_language(page: Page, demo):
    """On a staff page that is still English, the calendar and what a date field says are in the
    person's language and marked with it, while words that quote the field's English label stay in
    English."""
    from django.utils import translation
    from helpers import field

    def ar(text, context=None, /, **values):
        with translation.override("ar"):
            found = translation.pgettext(context, text) if context else translation.gettext(text)
        assert found != text, text
        return found % values if values else found

    sign_in(page, "demo_admin", demo.password)
    open_language(page, re.compile(r"^(Demo |Account)"), "Language")
    page.get_by_role("radio", name="العربية").check()
    page.get_by_role("button", name="Save", exact=True).click()
    expect(page).to_have_url(re.compile(r"/$"))
    page.goto("/lab/announcements/new/")
    dialog = page.locator("#vr-form-dialog")
    expect(dialog.locator('#vr-form-content[aria-busy="false"] form')).to_be_visible()
    starts = field(dialog, "Show from")
    hint = dialog.locator(".vr-date-hint").first
    expect(hint).to_have_attribute("lang", "ar")
    expect(hint.locator("bdi").last).to_have_text(re.compile(r"^E[SD]T \(UTC−0[45]:00\)$"))
    starts.fill("2026-02-30 10:00")
    starts.press("Alt+ArrowDown")
    calendar = dialog.get_by_role("dialog", name=ar("Choose a date and time"), exact=True)
    expect(calendar).to_have_attribute("lang", "ar")
    expect(calendar.get_by_label(ar("Time", "calendar"), exact=True)).to_be_visible()
    for name in ("Now", "Today", "Clear", "Done"):
        button = calendar.get_by_role("button", name=ar(name, "calendar"), exact=True)
        expect(button).to_be_visible()
    page.keyboard.press("Escape")
    expect(calendar).to_be_hidden()
    error = dialog.locator(".vr-date-error").first
    expect(error).to_have_text(
        ar("Enter a date and time as %(format)s.", format="YYYY-MM-DD HH:MM")
    )
    expect(error).to_have_attribute("lang", "ar")

    page.goto("/lab/profile/edit/")
    expect(dialog.locator('#vr-form-content[aria-busy="false"] form')).to_be_visible()
    state = dialog.locator("#id_state")
    expect(state.locator("option").first).to_have_text("Choose a state")
    wrapper = state.locator("xpath=following-sibling::div[1]")
    expect(wrapper.locator(".vr-ts-clear")).to_have_attribute("aria-label", "Clear state")
    expect(wrapper.locator("input.dropdown-input")).to_have_attribute("lang", "ar")
    expect(wrapper.locator("input.dropdown-input")).to_have_attribute(
        "placeholder", ar("Type to filter")
    )


# Drops files on an attachments picker: [name, type, size in bytes] each.
DROP_FILES = """(drop, files) => {
  const transfer = new DataTransfer();
  for (const [name, type, size] of files) {
    transfer.items.add(new File([new Uint8Array(size)], name, {type}));
  }
  drop.dispatchEvent(new DragEvent("drop", {dataTransfer: transfer, bubbles: true}));
}"""

# Where each character of the element's first text is drawn, from the left.
CHARACTER_LEFTS = """node => [...node.firstChild.data].map((_, i) => {
  const range = document.createRange();
  range.setStart(node.firstChild, i);
  range.setEnd(node.firstChild, i + 1);
  return range.getBoundingClientRect().left;
})"""


@pytest.mark.parametrize("code", ["fr", "ar", "ur"])
def test_file_pickers_speak_the_persons_language(page: Page, demo, view, code):
    """The laboratory's logo and a method's evidence, on staff forms that are still English: what
    each picker offers, what it says about the files chosen, and the notice to choose them again
    after a refused save. A file's name and size keep their order right to left."""
    from django.urls import reverse
    from django.utils import translation

    from catalog.models import Method

    def says(text, context=None, /, **values):
        with translation.override(code):
            found = translation.pgettext(context, text) if context else translation.gettext(text)
        assert found != text or text in ("%(size)s KB", "%(size)s MB"), text
        return found % values if values else found

    def fits():
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
        inside = "node => node.scrollWidth <= node.clientWidth + 1"
        assert dialog.locator(".vr-file-field").evaluate(inside)

    sign_in(page, "demo_admin", demo.password)
    open_language(page, re.compile(r"^(Demo |Account)"), "Language")
    name = {"fr": "Français", "ar": "العربية", "ur": "اردو"}[code]
    page.get_by_role("radio", name=name).check()
    page.get_by_role("button", name="Save", exact=True).click()
    expect(page).to_have_url(re.compile(r"/$"))
    page.goto(reverse("lab-logo-edit"))
    dialog = page.locator("#vr-form-dialog")
    expect(dialog.locator('#vr-form-content[aria-busy="false"] form')).to_be_visible()
    zone = dialog.locator("[data-vr-file]")
    expect(zone).to_have_attribute("lang", code)
    expect(zone.locator(".vr-drop-title")).to_have_text(says("Choose a file"))
    expect(zone.locator(".vr-drop-text")).to_have_text(says("or drop it here"))
    hint = says("%(types)s or %(last)s files", types="PNG", last="JPEG")
    expect(zone.locator(".vr-drop-hint")).to_have_text(hint)
    expect(zone.locator("input")).to_have_accessible_description(re.compile(re.escape(hint)))
    chosen = zone.locator("[data-vr-file-name]")
    expect(chosen).to_have_text(says("No file chosen"))
    zone.locator("input").set_input_files(
        {"name": "logo (2).png", "mimeType": "image/png", "buffer": b"0" * 3000}
    )
    expect(chosen).to_have_text(f"logo (2).png ({says('%(size)s KB', size=3)})")
    lefts = chosen.locator("bdi").first.evaluate(CHARACTER_LEFTS)
    assert lefts == sorted(lefts), "the file's name is drawn out of order"
    fits()

    method = Method.objects.order_by("pk").first().pk
    page.goto(reverse("catalog:evidence-create", args=[method]))
    expect(dialog.locator('#vr-form-content[aria-busy="false"] form')).to_be_visible()
    picker = dialog.locator("[data-vr-files-field]")
    expect(picker).to_have_attribute("lang", code)
    expect(picker.locator(".vr-drop-title")).to_have_text(says("Add photos or files"))
    expect(picker.locator(".vr-drop-hint")).to_contain_text(
        says("Files are not scanned for viruses.")
    )
    drop = picker.locator(".vr-files-drop")
    problem = picker.locator("[data-vr-files-problem]")
    big = 11 * 1024 * 1024
    drop.evaluate(DROP_FILES, [["run (1).exe", "", 5], ["empty.txt", "", 0], ["big.pdf", "", big]])
    ten = says("%(size)s MB", size="10.0")
    expect(problem).to_have_text(
        " ".join(
            [
                says("%(name)s: this type of file is not accepted.", name="run (1).exe"),
                says("%(name)s: the file is empty.", name="empty.txt"),
                says("%(name)s: larger than %(limit)s.", name="big.pdf", limit=ten),
                says(
                    "The files add up to %(total)s; the limit is %(limit)s.",
                    total=says("%(size)s MB", size="11.0"),
                    limit=ten,
                ),
            ]
        )
    )
    expect(problem).to_be_visible()
    for value in problem.locator("bdi").all():
        if re.search(
            "[A-Za-z]", value.inner_text()
        ):  # a unit in Arabic letters runs from the right
            lefts = value.evaluate(CHARACTER_LEFTS)
            assert lefts == sorted(lefts), f"{value.inner_text()} is drawn out of order"
    fits()
    for name in ("run (1).exe", "empty.txt", "big.pdf"):
        remove = picker.get_by_role(
            "button", name=says("Remove %(name)s", "file picker", name=name), exact=True
        )
        expect(remove).to_have_text(says("Remove", "file picker"))
        remove.click()
    expect(problem).to_be_hidden()

    drop.evaluate(DROP_FILES, [[f"n{n}.txt", "text/plain", 4 + n] for n in range(6)])
    with translation.override(code):
        many = translation.ngettext(
            "Attach at most %(count)s file at a time.",
            "Attach at most %(count)s files at a time.",
            5,
        ) % {"count": 5}
    expect(problem).to_have_text(many)
    for n in range(5):
        picker.get_by_role(
            "button", name=says("Remove %(name)s", "file picker", name=f"n{n}.txt"), exact=True
        ).click()
    expect(problem).to_be_hidden()

    # A refused save: the browser cleared the file, so the picker lists it to choose again.
    dialog.get_by_role("button", name="Add evidence", exact=True).click()
    retry = picker.locator("[data-vr-files-retry]")
    expect(retry).to_contain_text(says("Choose files again"))
    expect(retry).to_contain_text(
        says("The browser cleared these files. Choose each one again to attach it.")
    )
    expect(retry.locator("li")).to_have_text(["n5.txt"])
    leave = retry.get_by_role(
        "checkbox", name=says("Leave out any listed files I do not choose again")
    )
    expect(leave).not_to_be_checked()
    dialog.get_by_role("button", name="Add evidence", exact=True).click()
    expect(problem).to_have_text(
        says("Choose the listed files again or confirm you want to leave some out.")
    )
    expect(problem).to_be_focused()
    leave.check()
    expect(problem).to_be_hidden()
    fits()


def test_where_you_are_signed_in_and_sign_in_history_in_french(
    page: Page, browser, browser_context_args, demo, view
):
    """A staff account's own session pages in French: the other browser's row, its sign-out
    confirmation and message, then Sign-in history with the sign-out it recorded. The page reads
    without overflowing, and the times and addresses stay as recorded."""
    from django.utils import translation

    def fr(text, context=None):
        with translation.override("fr"):
            return translation.pgettext(context, text) if context else translation.gettext(text)

    with browser.new_context(**browser_context_args) as other:
        sign_in(other.new_page(), "demo_technologist", demo.password)
    sign_in(page, "demo_technologist", demo.password)
    open_language(page, re.compile(r"^(Demo |Account)"), "Language")
    page.get_by_role("radio", name="Français").check()
    page.get_by_role("button", name="Save", exact=True).click()
    expect(page).to_have_url(re.compile(r"/$"))

    page.get_by_role("button", name=re.compile(r"^(Demo |" + fr("Account") + ")")).click()
    page.get_by_role("link", name=fr("Where you are signed in")).click()
    expect(page).to_have_url(re.compile(r"/account/sessions/$"))
    main = page.locator("#main")
    expect(main).to_have_attribute("lang", "fr")
    expect(page.get_by_role("heading", level=1, name=fr("Where you are signed in"))).to_be_visible()
    expect(main.get_by_text(fr("This browser"), exact=True)).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")

    main.locator("tbody").get_by_role(
        "button", name=re.compile("^" + re.escape(fr("Sign out", "another session")) + " ")
    ).click()
    dialog = page.get_by_role("dialog", name=fr("Sign out this session?"))
    expect(dialog).to_be_visible()
    expect(dialog).to_have_attribute("lang", "fr")
    expect(dialog.get_by_role("button", name=fr("Cancel"), exact=True)).to_be_visible()
    dialog.locator("button[type=submit]").click()
    expect(
        page.get_by_text(
            fr(
                "That session was signed out. Its browser goes to the sign-in "
                "page at its next request."
            )
        )
    ).to_be_visible()

    main.get_by_role("link", name=fr("Sign-in history")).click()
    expect(page).to_have_url(re.compile(r"/account/sign-ins/$"))
    expect(page.get_by_role("heading", level=1, name=fr("Sign-in history"))).to_be_visible()
    expect(page.locator("#main")).to_have_attribute("lang", "fr")
    expect(
        page.locator("#main").get_by_text(fr("Signed out from another session"), exact=True)
    ).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")


def test_a_sign_in_code_asked_for_in_english_arrives_in_the_chosen_language(
    page: Page, demo, view, settings
):
    """Hindi is one of the languages django-allauth's own catalogues leave out: the email's text
    comes from the application's catalogues (accounts.adapter, templates/account/email/)."""
    from django.core import mail
    from django.utils import translation
    from helpers import make_user

    from core.models import UserPreference

    settings.EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
    settings.ACCOUNT_LOGIN_BY_CODE_ENABLED = True
    person = make_user("e2e_code_hindi", demo.password, "billing")
    UserPreference.objects.create(user=person, key="language", value="hi")
    mail.outbox = []

    page.goto("/accounts/login/")
    page.get_by_role("link", name="Email me a sign-in code").click()
    expect(page.locator("html")).to_have_attribute("lang", "en")
    page.get_by_role("textbox").fill(person.email)
    page.get_by_role("button", name="Send code").click()
    expect(page).to_have_url(re.compile(r"/accounts/login/code/confirm/$"))

    (sent,) = mail.outbox
    assert sent.to == [person.email] and sent.extra_headers["Content-Language"] == "hi"
    with translation.override("hi"):
        assert translation.gettext("Sign-In Code") in sent.subject
        line = "Your sign-in code is listed below. Please enter it in your open browser window."
        assert translation.gettext(line) in sent.body
    code = re.search(r"^([A-Z0-9]{4}-[A-Z0-9]{4})$", sent.body, re.MULTILINE).group(1)

    page.get_by_role("textbox").fill(code)
    page.get_by_role("button", name="Confirm", exact=True).click()
    expect(page.locator("html")).to_have_attribute("lang", "hi")
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")


def test_a_held_sign_in_is_in_the_persons_language(page: Page, demo, view, settings):
    """A person whose laboratory requires a second factor, then whose password was marked as
    compromised: both pages that hold the sign-in are in Arabic, right to left, up to the message
    after the new password is saved."""
    from allauth.mfa.totp.internal.auth import TOTP, generate_totp_secret
    from django.utils import translation
    from helpers import field, make_user

    from accounts.compromised import drawn_password, mark_compromised
    from accounts.models import User
    from accounts.tests.test_confirm_identity import code_for
    from core.models import SecondFactorRule, UserPreference

    def ar(text):
        with translation.override("ar"):
            found = translation.gettext(text)
        assert found != text, text
        return found

    def fits():
        return page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")

    person = make_user("e2e_held_arabic", demo.password, "technologist")
    UserPreference.objects.create(user=person, key="language", value="ar")
    SecondFactorRule.objects.create(pk=1, staff=True, roles=["technologist"], revision=1)

    sign_in(page, person.username, demo.password)
    expect(page).to_have_url(re.compile(r"/account/second-factor/$"))
    main = page.locator("#main")
    expect(main).to_have_attribute("lang", "ar")
    assert root(page, "dir") == "rtl"
    expect(
        main.get_by_role("heading", level=1, name=ar("Set up a second sign-in factor"))
    ).to_be_visible()
    why = main.get_by_role("region", name=ar("Why it is needed"))
    expect(why).to_contain_text(ar("every staff account"))
    expect(why.locator("bdi[lang=en]")).to_have_text("Technologist")
    expect(main.get_by_role("link", name=ar("Set up authenticator app"))).to_be_visible()
    expect(main.get_by_role("button", name=ar("Sign out"))).to_be_visible()
    assert fits()

    secret = generate_totp_secret()
    TOTP.activate(person, secret)
    mark_compromised(
        actor=User.objects.create_superuser("e2e_held_owner", "o@example.invalid", "x-pass-81!"),
        account_id=person.pk,
        reason="Synthetic test: typed into a page posing as the laboratory's",
        drawn=drawn_password(person),
    )
    page.context.clear_cookies()
    sign_in(page, person.username, demo.password)
    page.get_by_role("textbox").fill(code_for(secret))
    page.get_by_role("button", name=re.compile("^Sign in$", re.IGNORECASE)).click()
    expect(page).to_have_url(re.compile(r"/account/new-password/$"))
    expect(main).to_have_attribute("lang", "ar")
    expect(main.get_by_role("heading", level=1, name=ar("Choose a new password"))).to_be_visible()
    expect(main).to_contain_text(ar("Your password can’t be a commonly used password."))
    assert fits()
    first, second = ar("New password"), ar("New password confirmation")
    save = main.get_by_role("button", name=ar("Save the new password"))
    field(main, first).fill(demo.password)
    field(main, second).fill(demo.password)
    save.click()
    expect(main).to_contain_text(
        ar("This password was marked as compromised for this account. Choose a different one.")
    )
    assert fits()
    field(main, first).fill("copper lantern orchard seventeen")
    field(main, second).fill("copper lantern orchard seventeen")
    save.click()
    expect(page.get_by_text(ar("Your new password is saved."))).to_be_visible()
    assert page.console_errors == []


def test_two_factor_authentication_and_email_addresses_in_urdu(page: Page, demo, view):
    """django-allauth has no Urdu of its own: a person adds an authenticator app, confirming it is
    them on the way, reads their recovery codes and opens Email addresses, all in Urdu."""
    from django.utils import translation
    from helpers import field, make_user

    from accounts.tests.test_confirm_identity import code_for
    from core.models import UserPreference

    def ur(text):
        with translation.override("ur"):
            found = translation.gettext(text)
        assert found != text, text
        return found

    def fits():
        return page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")

    person = make_user("e2e_urdu", demo.password, "technologist")
    UserPreference.objects.create(user=person, key="language", value="ur")
    sign_in(page, person.username, demo.password)
    main = page.locator("#main")

    page.goto("/accounts/2fa/")
    expect(main).to_have_attribute("lang", "ur")
    assert root(page, "dir") == "rtl"
    expect(main.get_by_role("heading", level=1)).to_have_text(ur("Two-Factor Authentication"))
    expect(main).to_contain_text(ur("An authenticator app is not active."))
    assert fits()
    main.get_by_role("link", name=ur("Activate"), exact=True).click()

    # Confirm access: the page's decorative headline is English, and says so.
    expect(main.get_by_role("heading", level=1)).to_have_text(ur("Confirm Access"))
    expect(page.locator(".vr-scene-headline")).to_have_attribute("lang", "en")
    assert fits()
    main.locator("input[type=password]").fill(demo.password)
    main.get_by_role("button", name=ur("Confirm"), exact=True).click()

    expect(main.get_by_role("heading", level=1)).to_have_text(ur("Activate Authenticator App"))
    secret = main.get_by_label(ur("Authenticator secret")).input_value()
    assert fits()
    code = field(main, ur("Authenticator code"))
    code.fill("000")
    main.get_by_role("button", name=ur("Activate"), exact=True).click()
    expect(main).to_contain_text(ur("Incorrect code."))
    code.fill(code_for(secret))
    main.get_by_role("button", name=ur("Activate"), exact=True).click()

    expect(page.get_by_text(ur("Authenticator app activated."))).to_be_visible()
    expect(main.get_by_role("heading", level=1)).to_have_text(ur("Recovery Codes"))
    codes = main.get_by_label(ur("Unused codes")).input_value().split()
    assert len(codes) == 10
    expect(main.get_by_role("link", name=ur("Download codes"))).to_be_visible()
    assert fits()

    page.goto("/accounts/email/")
    expect(main.get_by_role("heading", level=1)).to_have_text(ur("Email Addresses"))
    expect(main.get_by_role("radio", name=person.email)).to_be_visible()
    expect(main.get_by_role("button", name=ur("Make Primary"))).to_be_visible()
    assert fits()
    assert page.console_errors == []


def test_a_password_reset_in_urdu_while_signed_in(page: Page, demo, view):
    """From Change password, a person asks for a reset link, finds a used one refused and chooses a
    new password from a good one, all in Urdu. The reset signs them out: the page after it, with
    its notice, is in English."""
    from allauth.account.forms import default_token_generator
    from allauth.account.utils import user_pk_to_url_str
    from django.utils import translation
    from helpers import field, make_user

    from core.models import UserPreference

    def ur(text):
        with translation.override("ur"):
            found = translation.gettext(text)
        assert found != text, text
        return found

    def fits():
        return page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")

    person = make_user("e2e_reset_urdu", demo.password, "technologist")
    UserPreference.objects.create(user=person, key="language", value="ur")
    sign_in(page, person.username, demo.password)
    main = page.locator("#main")
    heading = main.get_by_role("heading", level=1)

    page.goto("/accounts/password/change/")
    main.locator('a[href="/accounts/password/reset/"]').click()
    expect(heading).to_have_text(ur("Reset password"))
    assert root(page, "dir") == "rtl"
    already = ur("You are already logged in as %(user_display)s.")
    expect(main).to_contain_text(already % {"user_display": person.username})
    assert fits()
    field(main, ur("Email")).fill(person.email)
    main.get_by_role("button", name=ur("Reset my password"), exact=True).click()
    expect(heading).to_have_text(ur("Password Reset"))
    assert fits()

    page.goto("/accounts/password/reset/key/1-used-link/")
    expect(heading).to_have_text(ur("Bad Token"))
    expect(main.locator('p a[href="/accounts/password/reset/"]')).to_be_visible()
    assert fits()

    person.refresh_from_db()  # the link depends on the last sign-in
    key = default_token_generator.make_token(person)
    page.goto(f"/accounts/password/reset/key/{user_pk_to_url_str(person)}-{key}/")
    expect(heading).to_have_text(ur("Change Password"))
    assert fits()
    field(main, ur("New Password")).fill("copper lantern orchard seventeen")
    field(main, ur("New Password (again)")).fill("copper lantern orchard seventeen")
    main.get_by_role("button", name=ur("Change Password"), exact=True).click()

    expect(page.get_by_text("Password successfully changed.")).to_be_visible()
    assert root(page, "lang") == "en"
    expect(heading).to_have_text("Change Password")
    assert fits()
    assert page.console_errors == []


def portal_account_in(code: str, username: str, password: str):
    """A portal account of the demonstration's hospital that has chosen the language `code`."""
    from helpers import make_user

    from accounts.models import User
    from clients.models import PortalAccess
    from core.models import UserPreference

    organization = User.objects.get(username="demo_client").client
    person = make_user(username, password, client=organization)
    PortalAccess.objects.create(user=person, client=organization, whole_organization=True)
    UserPreference.objects.create(user=person, key="language", value=code)
    return person


def test_a_portal_session_ends_in_arabic_and_the_typing_comes_back(page: Page, demo, view):
    """The warning before an automatic sign-out is in the person's language, with what it says when
    Stay signed in gets no answer. The sign-in page after it is in English; signed in again, the
    notice on the typing given back is in the language of the page around it."""
    from datetime import timedelta

    from django.db.models.functions import Now
    from django.utils import translation
    from helpers import field, wait_until_true
    from test_session_limits import INACTIVITY, idle, open_session, signed_in_at, warning

    def ar(text):
        with translation.override("ar"):
            found = translation.gettext(text)
        assert found != text, text
        return found

    def fits():
        # Waited for: the page draws the form first, then moves it into its dialog.
        wait_until_true(page, "document.documentElement.scrollWidth <= window.innerWidth + 1")

    person = portal_account_in("ar", "e2e_session_arabic", demo.password)
    signed_in_at(page, demo, person.username, "/portal/requests/new/")
    form = page.locator("form:has(input[data-vr-kept])")
    expect(field(form, ar("Animal name"))).to_be_visible()
    field(form, ar("Animal name")).fill("Synthetic Zaatar")

    idle(page, person.username, timedelta(seconds=90))
    dialog = warning(page, ar("Still there?"))
    expect(dialog).to_be_visible()
    stay = dialog.get_by_role("button", name=ar("Stay signed in"), exact=True)
    expect(stay).to_be_focused()
    expect(dialog.get_by_role("button", name=ar("Sign out"), exact=True)).to_be_visible()
    expect(dialog.locator("[data-vr-session-kept]")).to_be_visible()
    countdown = dialog.locator("[data-vr-session-countdown]").filter(visible=True)
    expect(countdown).to_have_text(re.compile(r"^[01]:\d\d$"))
    fits()
    page.route("**/session/continue/", lambda route: route.abort())
    stay.click()
    failed = ar("The request could not be completed. Check the connection and try again.")
    expect(dialog.get_by_role("alert")).to_contain_text(failed)

    ended = Now() - INACTIVITY - timedelta(seconds=1)
    assert open_session(person.username).update(last_active_at=ended) == 1
    page.clock.fast_forward(91_000)
    expect(page).to_have_url(re.compile(r"/accounts/login/\?next="), timeout=15_000)
    assert root(page, "lang") == "en"

    sign_in(page, person.username, demo.password, visit=False)
    expect(page).to_have_url(re.compile(r"/portal/requests/new/$"))
    notice = page.locator("[data-vr-kept-notice]")
    expect(notice).to_contain_text(ar("Put back"))
    expect(notice).to_contain_text(ar("Check it before you send it."))
    expect(field(page.locator("form:has(input[data-vr-kept])"), ar("Animal name"))).to_have_value(
        "Synthetic Zaatar"
    )
    fits()
    notice.get_by_role("link", name=ar("Discard"), exact=True).click()
    expect(notice).to_be_hidden()


def test_the_error_pages_in_arabic(page: Page, demo, view):
    """A missing page and one the account may not open say so in the person's language."""
    from django.utils import translation

    def ar(text):
        with translation.override("ar"):
            found = translation.gettext(text)
        assert found != text, text
        return found

    person = portal_account_in("ar", "e2e_errors_arabic", demo.password)
    sign_in(page, person.username, demo.password)
    main = page.locator("#main")
    for address, status, title in (
        ("/no-such-page/", 404, "Page not found"),
        ("/clients/", 403, "You do not have access to this page"),
    ):
        assert page.goto(address).status == status
        assert root(page, "lang") == "ar" and root(page, "dir") == "rtl"
        expect(main).to_have_attribute("lang", "ar")
        expect(main.get_by_role("heading", level=1, name=ar(title), exact=True)).to_be_visible()
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
    main.get_by_role("link", name=ar("Go to your home page"), exact=True).click()
    expect(page).to_have_url(re.compile(r"/portal/$"))


def test_what_the_browser_says_about_a_request_in_arabic(page: Page, demo, view):
    """A display setting that could not be saved, a request that failed and a form being sent say so
    in the person's language, also on a record page that is still in English."""
    from django.utils import translation
    from helpers import make_user, pick

    from core.models import UserPreference

    def ar(text):
        with translation.override("ar"):
            found = translation.gettext(text)
        assert found != text, text
        return found

    def says(text):
        """The one notice, in the page's messages, with `text`; dismissed again by its button."""
        notice = page.locator("#main [data-vr-request-error]")
        expect(notice).to_have_count(1)
        expect(notice.locator("[data-vr-notice-text]")).to_have_text(text)
        expect(notice.locator("[data-vr-notice-text]")).to_have_attribute("lang", "ar")
        expect(notice).to_be_focused()
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
        notice.get_by_role("button", name=ar("Dismiss"), exact=True).click()
        expect(notice).to_have_count(0)

    def answering(answer):
        """A route handler giving `answer`, or no answer at all."""
        return lambda route: route.fulfill(**answer) if answer else route.abort()

    person = make_user("e2e_requests_arabic", demo.password, "client_services")
    UserPreference.objects.create(user=person, key="language", value="ar")
    choices = recorded_choice_list()
    sign_in(page, person.username, demo.password)

    # The order of a History panel, on a page whose content is English.
    page.goto(f"/choice-lists/{choices.pk}/")
    expect(page.locator("#main")).to_have_attribute("lang", "en")
    page.route("**/preferences/history-order/", lambda route: route.abort())
    pick(page.locator("[data-vr-history-order] select"), "oldest")
    says(
        ar(
            "The order of the history could not be saved and applies to this page only. Reload the "
            "page and try again."
        )
    )

    # The menu's width, on the translated Dashboard: each way it can stay unsaved. Not on a phone,
    # which has no such setting.
    page.goto("/")
    if not view.phone:
        toggle = page.locator("[data-vr-nav-toggle]")
        for answer, text in (
            (
                {"status": 400, "body": "Too many saved preferences."},
                "Your display setting applies to this page only: your account already keeps as "
                "many saved list settings and layouts as it can.",
            ),
            (
                {"status": 403, "body": "Refused"},
                "Your display setting could not be saved and applies to this page only. Reload the "
                "page and try again.",
            ),
            (
                {"status": 503, "body": "Unavailable"},
                "Your display setting may not have been saved: the server did not confirm it. "
                "Reload the page to see what is saved.",
            ),
            (
                None,
                "Your display setting may not have been saved: the server did not confirm it. "
                "Reload the page to see what is saved.",
            ),
        ):
            page.route("**/preferences/", answering(answer))
            toggle.click()
            says(ar(text))
            page.unroute("**/preferences/")

    # A part of the page asked for with HTMX.
    # Not awaited: the promise of a request that fails never settles.
    ask = "() => { window.htmx.ajax('GET', '/example-part/', {target: '#main', swap: 'none'}); }"
    failed = (
        "The server could not complete the request (%(status)s). Your input was kept; try again."
    )
    for answer, text in (
        (
            {"status": 403, "body": "Refused"},
            ar("You do not have permission for that action. Nothing was changed."),
        ),
        ({"status": 503, "body": "Unavailable"}, ar(failed) % {"status": 503}),
        (None, ar("The server could not be reached. Check the connection and try again.")),
    ):
        page.route("**/example-part/", answering(answer))
        page.evaluate(ask)
        says(text)
        page.unroute("**/example-part/")

    # A form on its way: the word a screen reader hears while the button waits. The form is stopped
    # after the application has seen it, so the page stays.
    page.evaluate("() => window.addEventListener('submit', (event) => event.preventDefault())")
    page.locator(".vr-topbar [data-bs-toggle=dropdown]").last.click()
    page.locator("form[action$='/accounts/logout/'] button").filter(visible=True).click()
    status = page.locator(".vr-busy-mark[role=status]")
    expect(status).to_have_text(ar("Working. Please wait."))
    expect(status).to_have_attribute("lang", "ar")


# The parts of a text (985, 112, ...) line by line, each from left to right as drawn, and the space
# between the text and the right edge of its cell, or of its own box when it is in no cell.
DRAWN = """(element) => {
  const walker = document.createTreeWalker(element, NodeFilter.SHOW_TEXT);
  const parts = [];
  while (walker.nextNode()) {
    const node = walker.currentNode;
    if (node.parentElement.closest(".visually-hidden")) continue;
    for (const match of node.data.matchAll(/[0-9A-Za-z]+/g)) {
      const range = document.createRange();
      range.setStart(node, match.index);
      range.setEnd(node, match.index + match[0].length);
      const box = range.getBoundingClientRect();
      parts.push([match[0], box.left, box.right, box.top]);
    }
  }
  const cell = element.closest("th, td, h1") || element;
  parts.sort((a, b) => (Math.abs(a[3] - b[3]) > 3 ? a[3] - b[3] : a[1] - b[1]));
  return {
    text: parts.map((part) => part[0]).join(" "),
    gap: cell.getBoundingClientRect().right - Math.max(...parts.map((part) => part[2])),
  };
}"""


def test_identifiers_keep_their_order_in_arabic(page: Page, demo, view):
    """Right to left, a microchip and a report number are drawn as entered, never with their groups
    reversed: in the animal's list and page, its identifier's field and History, and a report's
    title, breadcrumb and foot. They stay at the right of their cell, where the line starts."""
    from helpers import field, make_user

    from animals.models import AnimalIdentifier
    from core.models import UserPreference
    from reports.models import ReportVersion

    chip = AnimalIdentifier.objects.get(value="985 112 004 271 336")
    person = make_user("e2e_arabic", demo.password, "client_services")
    UserPreference.objects.create(user=person, key="language", value="ar")
    sign_in(page, "e2e_arabic", demo.password)
    expect(page.locator("html")).to_have_attribute("dir", "rtl")

    def drawn(locator):
        expect(locator).to_be_visible()
        return locator.evaluate(DRAWN)

    page.goto(f"/animals/?q={chip.value}")
    assert drawn(page.locator("#main tbody .vr-id", has_text=chip.value))["text"] == chip.value
    page.goto(f"/animals/{chip.animal_id}/")
    shown = drawn(page.locator("tbody th.vr-id", has_text=chip.value))
    assert shown["text"] == chip.value
    assert 0 <= shown["gap"] < 40, "the identifier left the start of its line"

    added = page.locator(".vr-timeline-title", has_text=chip.value).first
    assert drawn(added.locator(".vr-id-text"))["text"] == chip.value

    page.locator("tbody th.vr-id a", has_text=chip.value).click()
    dialog = page.locator("#vr-form-dialog")
    expect(dialog).to_be_visible()
    typed = field(dialog, "سبب التغيير")
    # What a field draws cannot be measured, so its style is checked.
    assert typed.evaluate("(e) => getComputedStyle(e).unicodeBidi") == "plaintext"
    assert drawn(dialog.locator(".vr-id", has_text=chip.value))["text"] == chip.value

    version = ReportVersion.objects.order_by("pk").first()
    parts = version.code.replace("-", " ")
    page.goto(f"/reports/versions/{version.pk}/")
    assert drawn(page.locator(".vr-record-foot .vr-id"))["text"] == parts
    assert drawn(page.locator(".breadcrumb-item.active"))["text"] == parts
    # Within English words the number stays where the phrase has it, after them.
    replaced = page.locator("tbody td div", has_text="Replaced by")
    after = ReportVersion.objects.filter(accession=version.accession).order_by("pk").last()
    after = after.code.replace("-", " ")
    assert drawn(replaced)["text"] == f"Replaced by {after}"
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")


def test_a_number_field_keeps_its_side_in_arabic(page: Page, demo):
    """Right to left, a number field ends at the left, beside its unit, and keeps a sign before the
    number."""
    from helpers import make_user

    from catalog.models import Test as CatalogTest
    from core.models import UserPreference

    person = make_user("e2e_arabic", demo.password, "supervisor")
    UserPreference.objects.create(user=person, key="language", value="ar")
    sign_in(page, "e2e_arabic", demo.password)
    page.goto(f"/tests/{CatalogTest.objects.first().pk}/edit/")
    number = page.locator("input.vr-number:visible").first
    style = "(e) => [getComputedStyle(e).unicodeBidi, getComputedStyle(e).textAlign]"
    assert number.evaluate(style) == ["plaintext", "left"]


# Each character of a text and where it is drawn: the ones left of the character before them on the
# same line, and the space from the text to the right and left edges of its cell or its own box.
READS = """(element) => {
  const walker = document.createTreeWalker(element, NodeFilter.SHOW_TEXT);
  const range = document.createRange();
  let last = null, back = "", left = Infinity, right = 0, text = "";
  while (walker.nextNode()) {
    const node = walker.currentNode;
    if (node.parentElement.closest(".visually-hidden")) continue;
    for (let i = 0; i < node.data.length; i++) {
      if (/\\s/.test(node.data[i])) { text += " "; continue; }
      range.setStart(node, i);
      range.setEnd(node, i + 1);
      const box = range.getClientRects()[0];
      if (!box || !box.width) continue;
      const middle = (box.top + box.bottom) / 2;
      const beside = last && middle > last.top && middle < last.bottom;
      if (beside && box.left < last.left) back += node.data[i];
      last = box;
      text += node.data[i];
      left = Math.min(left, box.left);
      right = Math.max(right, box.right);
    }
  }
  const cell = (element.closest("td, dd") || element).getBoundingClientRect();
  text = text.replace(/\\s+/g, " ").trim();
  return { text, back, start: cell.right - right, end: left - cell.left };
}"""


@pytest.mark.parametrize("code", ["ar", "ur"])
def test_values_and_intervals_read_in_order_right_to_left(page: Page, demo, view, code):
    """English content that starts with a number or a sign is drawn as on an English page: a
    result below a limit, an interval, a credit, an age and an address. It stays at the right,
    where the page's lines start, and an amount at the left end of its cell."""
    from helpers import make_user

    from accessions.models import Accession
    from billing.models import Invoice
    from core.models import UserPreference
    from results.models import ResultRevision

    person = make_user("e2e_right_to_left", demo.password, "admin")
    UserPreference.objects.create(user=person, key="language", value=code)
    sign_in(page, "e2e_right_to_left", demo.password)
    expect(page.locator("html")).to_have_attribute("dir", "rtl")

    def reads(locator, starts):
        expect(locator).to_be_visible()
        drawn = locator.evaluate(READS)
        assert drawn["text"].startswith(starts), drawn
        assert not drawn["back"], f"drawn out of order: {drawn}"
        return drawn

    below = ResultRevision.objects.filter(value_text__startswith="<").first()
    page.goto(f"/accessions/orders/{below.result.order_id}/")
    reads(page.locator("#main div", has_text=re.compile(rf"^\s*{below.value_text}")).last, "<")

    judged = ResultRevision.objects.filter(
        interval_low__isnull=False, interval_high__isnull=False
    ).first()
    page.goto(f"/accessions/orders/{judged.result.order_id}/")
    value = page.locator("#main div", has_text=re.compile(rf"^\s*{judged.value_text} ")).last
    reads(value, judged.value_text)
    reads(page.locator("#main div.small", has_text=re.compile("^Interval ")).first, "Interval ")

    # A phrase in a flex box, as a button is and as a cell is on a phone, stays in one piece.
    # Early in January the demonstration has a first accession of each of two years.
    first = Accession.objects.filter(number__endswith="-000001").order_by("number").first()
    page.goto(f"/accessions/{first.pk}/")
    ordering = page.locator("#main a.btn", has_text="Order tests on").first
    reads(ordering, f"Order tests on {first.number}")
    made = page.locator("#main td > span", has_text=re.compile(r"^\s*Made "))
    reads(made.first, "Made 2")

    page.goto("/intervals/")
    limits = page.locator("#main tbody td div", has_text=re.compile(r"^\s*[\d.]+ to [\d.]+ ")).first
    assert reads(limits, "")["start"] < 40, "an interval left the start of its line"

    page.goto("/animals/")
    reads(page.locator(".vr-signalment li", has_text=re.compile(r"^\s*\d+ years")).first, "")
    page.goto("/lab/profile/")
    reads(page.locator("#main dd", has_text="Example Way").first, "200 Example Way")

    credit = next(
        invoice
        for invoice in Invoice.objects.order_by("pk")
        if any(line.amount < 0 for line in invoice.lines.all())
    )
    page.goto(f"/billing/invoices/{credit.pk}/")
    amount = page.locator("#main tbody td", has_text=re.compile(r"^\s*-[\d.]+")).last
    drawn = reads(amount, "-")
    if not view.phone:
        assert drawn["end"] < drawn["start"], "an amount left the end of its cell"
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")


def test_buttons_in_a_row_mirror_in_arabic(page: Page, demo):
    """Two buttons beside each other follow the page, the first at the right, although their words
    are English."""
    from helpers import make_user

    from core.models import UserPreference
    from submissions.models import Submission

    person = make_user("e2e_arabic", demo.password, "client_services")
    UserPreference.objects.create(user=person, key="language", value="ar")
    sign_in(page, "e2e_arabic", demo.password)
    page.goto(f"/submissions/{Submission.objects.order_by('pk').first().pk}/receive/")
    first = page.get_by_role("button", name="Add specimen for animal 1").bounding_box()
    second = page.get_by_role("button", name="Add animal", exact=True).bounding_box()
    assert first["x"] > second["x"]


def test_a_microchip_after_an_arabic_word_keeps_its_order(page: Page, demo, view):
    """A portal request in Arabic names the scheme in Arabic and then the microchip as typed. The
    reference keeps its order too."""
    from django.utils import translation
    from helpers import field, pick

    from accessions.days import laboratory_today

    def ar(text, context=None):
        with translation.override("ar"):
            return translation.pgettext(context, text) if context else translation.gettext(text)

    chip, reference = "985 112 000 777 001", "2026 114 77"
    portal_account_in("ar", "e2e_portal_arabic", demo.password)
    sign_in(page, "e2e_portal_arabic", demo.password)
    page.goto("/portal/requests/")
    page.get_by_role("link", name=ar("New request"), exact=True).first.click()
    form = page.locator("#vr-form-dialog")
    expect(form).to_be_visible()
    field(form, ar("Reference")).fill(reference)
    field(form, ar("Collection date")).fill(laboratory_today().isoformat())
    field(form, ar("Animal name")).fill("Hazel")
    pick(field(form, ar("Identifier scheme")), label=ar("Microchip", "identifier scheme"))
    typed = field(form, ar("Identifier"))
    typed.fill(chip)
    assert typed.evaluate("(e) => getComputedStyle(e).unicodeBidi") == "plaintext"
    pick(field(form, ar("Species")), label="Dog (DOG)")
    pick(field(form, ar("Specimen type")), label="Serum (SERUM)")
    form.locator("button[value^='offer:']").click()
    pick(field(form, ar("Tests and panels")), label="Chemistry profile (CHEM)")
    form.get_by_role("button", name=ar("Submit request")).click()
    expect(page).to_have_url(re.compile(r"/portal/requests/\d+/$"))
    shown = page.locator("#main tbody .vr-id", has_text=chip)
    expect(shown).to_be_visible()
    assert shown.evaluate(DRAWN)["text"] == chip
    assert page.locator("#main dd", has_text=reference).evaluate(DRAWN)["text"] == reference
