"""What the tests of a staff list in the person's language share (core.language): signing in with a
language chosen, the demonstration's records, and reading a page's words."""

import html
import re

import pytest
from django.conf import settings
from django.core.management import call_command
from django.utils import translation

from core.language import LANGUAGE_KEY
from core.models import UserPreference

CHOSEN = [code for code, _name in settings.LANGUAGES if code != "en"]


def shown(text):
    """A page's words as a reader gets them: without markup, one space between them."""
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", text)))


def main_part(page):
    body = page.content.decode()
    tag = re.search(r'<main [^>]*id="main"[^>]*>', body)
    return tag.group(0), body[tag.start() : body.index("</main>")]


def in_words(code, text, context=None):
    with translation.override(code):
        if context:
            return translation.pgettext(context, text)
        return translation.gettext(text)


def texts(body):
    """The page's texts and the words its attributes read out."""
    body = re.sub(r"<(script|style|svg)\b.*?</\1>", "", body, flags=re.S)
    found = re.findall(r">([^<>]+)<", body)
    found += re.findall(
        r'(?:aria-label|placeholder|title|data-vr-[a-z-]*label[a-z-]*)="([^"]+)"', body
    )
    return {shown(text).strip() for text in found} - {""}


def left_in_english(english, own, records):
    """The texts of the `english` page that the translated page `own` still shows and that are not
    `records`, numbers, times or the foot's product and licence."""
    records = {*records, "OpenBGA Veterinary LIMS", "AGPL-3.0-only"}
    return {
        text
        for text in texts(english) & texts(own)
        if text not in records and not re.fullmatch(r"[\d.,:%/ –-]+(?: [A-Z]{3,4})?|·|—", text)
    }


@pytest.fixture
def read_in(client):
    """Sign `user` in with the language `code` chosen."""

    def sign_in(code, user):
        UserPreference.objects.filter(user=user, key=LANGUAGE_KEY).delete()
        if code != "en":
            UserPreference.objects.create(user=user, key=LANGUAGE_KEY, value=code)
        client.force_login(user)
        return client

    return sign_in


@pytest.fixture
def seeded(db, monkeypatch):
    monkeypatch.setenv("DEMO_PASSWORD", "synthetic-test-password-only")
    monkeypatch.delenv("DEMO_ADMIN_PASSWORD", raising=False)
    call_command("seed_demo", verbosity=0)
