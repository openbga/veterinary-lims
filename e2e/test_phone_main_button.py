"""The page's main button in the thumb bar of a phone (docs/ui-standards.md section 13): a label
that is longer in another language wraps beside Menu and Find and never covers them."""

import pytest
from django.conf import settings
from django.utils import translation
from helpers import make_user, sign_in
from playwright.sync_api import Page, expect

pytestmark = pytest.mark.django_db(transaction=True)

WIDTHS = (320, 360, 390)

# Where the button, the bar and the bar's own buttons are, and what a tap along Find reaches.
DRAWN = """() => {
  const button = document.querySelector(".vr-page-actions > .btn-primary");
  const bar = document.querySelector(".vr-thumbbar");
  const box = (e) => {
    const r = e.getBoundingClientRect();
    return { left: r.left, right: r.right, top: r.top, bottom: r.bottom };
  };
  const find = bar.querySelector("a");
  const at = box(find);
  const y = (at.top + at.bottom) / 2;
  return {
    button: box(button),
    bar: box(bar),
    others: [...bar.children].map(box),
    reached: [at.left + 2, (at.left + at.right) / 2, at.right - 2].every((x) =>
      find.contains(document.elementFromPoint(x, y))
    ),
    cut:
      button.scrollWidth > button.clientWidth + 1 || button.scrollHeight > button.clientHeight + 1,
    sideways: document.documentElement.scrollWidth > window.innerWidth,
  };
}"""


@pytest.mark.parametrize("code", [code for code, _name in settings.LANGUAGES])
def test_a_long_main_button_leaves_menu_and_find_free(page: Page, demo, code):
    """Every language, because the room kept for Menu and Find is the width of the longest pair."""
    from accessions.models import Specimen
    from core.models import UserPreference

    person = make_user("e2e_phone_bar", demo.password, "admin")
    UserPreference.objects.create(user=person, key="language", value=code)
    specimen = Specimen.objects.filter(
        parent=None, decision="accepted", accession__status="received"
    ).first()
    labels = {
        "/holds/": "New order hold",
        "/runs/": "New run",
        f"/accessions/specimens/{specimen.pk}/": "Add derived specimen",
    }
    page.set_viewport_size({"width": WIDTHS[0], "height": 780})
    sign_in(page, person.username, demo.password)
    problems = []
    for url, label in labels.items():
        page.goto(url)
        with translation.override(code):
            wanted = translation.gettext(label)
        expect(page.locator(".vr-page-actions > .btn-primary")).to_have_text(wanted)
        for width in WIDTHS:
            page.set_viewport_size({"width": width, "height": 780})
            drawn = page.evaluate(DRAWN)
            button, bar = drawn["button"], drawn["bar"]
            where = f"{url} at {width}px: {drawn}"
            for other in drawn["others"]:
                if button["left"] < other["right"] and other["left"] < button["right"]:
                    problems.append(f"covers a button of the bar, {where}")
            if not drawn["reached"]:
                problems.append(f"a tap on Find reaches something else, {where}")
            if button["top"] < bar["top"] or button["bottom"] > bar["bottom"]:
                problems.append(f"leaves the bar, {where}")
            if button["bottom"] - button["top"] < 44 or drawn["cut"] or drawn["sideways"]:
                problems.append(f"small, cut off or scrolling sideways, {where}")
    assert not problems, "\n".join(problems)
