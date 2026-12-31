"""What the shared form controls say (static/js/controls.js: dates, choice pickers, search boxes;
static/js/app.js: the filter of a long list of checkboxes) is
in the person's language (core.language), on translated pages and around English ones alike."""

import re
from html import unescape

import pytest
from django.conf import settings
from django.urls import reverse
from django.utils import translation

from core.models import UserPreference

CHOSEN = [code for code, _name in settings.LANGUAGES if code != "en"]

# Each word or sentence by its name on <template id="vr-control-words">.
WORDS = {
    "any": "Any: %(label)s",
    "choose": "Choose: %(label)s",
    "clear-label": "Clear: %(label)s",
    "clear-selection": "Clear selection",
    "clear-text": "Clear text",
    "type-to-search": "Type to search",
    "type-to-filter": "Type to filter",
    "filter-options": "Filter options",
    "no-matches": "No matches for “%(text)s”.",
    "loading-more": "Loading more…",
    "use": "Use “%(text)s”",
    "date-format": "Format %(format)s. Alt+Down opens the calendar.",
    "datetime-format": "Format %(format)s, 24-hour. Alt+Down opens the calendar.",
    "laboratory-time": "Laboratory time",
    "laboratory-time-in": "Laboratory time, %(zone)s",
    "enter-date": "Enter a date as %(format)s.",
    "enter-datetime": "Enter a date and time as %(format)s.",
    "or-later": "Enter %(date)s or later.",
    "or-earlier": "Enter %(date)s or earlier.",
    "choose-date": "Choose a date",
    "choose-datetime": "Choose a date and time",
}
# The filter of a long list of checkboxes, by static/js/app.js.
CHOICES = {
    "filter-options": "Filter options",
    "choices-shown": "%(shown)s of %(total)s shown; selections are kept.",
}
CALENDAR = {
    "time": "Time",
    "now": "Now",
    "today": "Today",
    "yesterday": "Yesterday",
    "clear": "Clear",
    "done": "Done",
    "calendar": "Calendar",
    "calendar-navigation": "Calendar navigation",
    "next-month": "Next month",
    "previous-month": "Previous month",
    "next-years": "Next list of years",
    "previous-years": "Previous list of years",
    "select-month": "Select month, current selected month:",
    "select-year": "Select year, current selected year:",
    "months": "List of months",
    "years": "List of years",
    "weekdays": "Days of the week",
    "dates": "Dates in the current month",
}


def carried(page):
    """The words a page carries for the script, by name."""
    found = re.findall(
        r'<template id="vr-control-words"([^>]*)></template>', page.content.decode(), re.S
    )
    assert len(found) == 1
    return {
        name: unescape(text)
        for name, text in re.findall(r'data-vr-label-([a-z-]+)="([^"]*)"', found[0])
    }


def expected(code):
    with translation.override(code):
        texts = {name: translation.gettext(text) for name, text in (WORDS | CHOICES).items()}
        texts |= {name: translation.pgettext("calendar", text) for name, text in CALENDAR.items()}
    if code != "en":
        for name, text in (WORDS | CHOICES | CALENDAR).items():
            assert texts[name] != text, f"{code}: {text!r} is not translated"
    return {name: re.sub(r"%\((\w+)\)s", r"{\1}", text) for name, text in texts.items()}


@pytest.mark.django_db
@pytest.mark.parametrize("code", ["en", *CHOSEN])
def test_the_controls_words_are_in_the_persons_language(client, staff, code):
    user = staff("tech-controls", "technologist")
    if code != "en":
        UserPreference.objects.create(user=user, key="language", value=code)
    client.force_login(user)
    # A staff page whose own content is still English carries them too.
    page = client.get(reverse("catalog:section-list"))
    assert ('id="main" tabindex="-1" lang="en"' in page.content.decode()) == (code != "en")
    assert carried(page) == expected(code)


@pytest.mark.django_db
def test_the_portal_and_the_sign_in_page_carry_the_same_words(client, client_org, portal_user):
    assert carried(client.get(reverse("account_login"))) == expected("en")
    user = portal_user(client_org)
    UserPreference.objects.create(user=user, key="language", value="ur")
    client.force_login(user)
    assert carried(client.get(reverse("portal:home"))) == expected("ur")


def test_the_script_names_every_word_and_keeps_none_of_its_own():
    script = (settings.BASE_DIR / "static/js/controls.js").read_text()
    code = re.sub(r"^\s*//.*$|\s// .*$", "", script, flags=re.M)
    named = set()
    for first in re.findall(r"\b(?:words|sentence|quoting|shortcut)\(([^,()]*)", code):
        named |= set(re.findall(r'"([a-z-]+)"', first))
    assert named == set(WORDS) | set(CALENDAR)
    for text in (WORDS | CALENDAR).values():
        for part in re.split(r"%\(\w+\)s", text):
            part = part.strip(" .:,“”")
            if " " in part:
                assert part not in code, f"controls.js words {part!r} itself"


def test_the_filter_of_a_long_list_takes_its_words_from_the_page():
    script = (settings.BASE_DIR / "static/js/app.js").read_text()
    assert set(re.findall(r'words\(translated, "([a-z-]+)"', script)) == set(CHOICES)
