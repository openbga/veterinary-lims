"""What the tests of a page in the person's language share (core.language): signing in with a
language chosen, the demonstration's records, reading a page's words, and what a form shows and
refuses."""

import html
import re

import pytest
from django.conf import settings
from django.core.management import call_command
from django.utils import translation

from core.language import LANGUAGE_KEY
from core.models import UserPreference

CHOSEN = [code for code, _name in settings.LANGUAGES if code != "en"]
EVERY = ["en", *CHOSEN]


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


# --- Forms ---


def words(code, text, context=None, **values):
    """`text` in the language `code`, which must have words of its own for it, as shown."""
    own = in_words(code, text, context)
    assert (own == text) is (code == "en"), f"{code}: {text!r}"
    return plain(own % values if values else own)


def plain(text):
    """Without markup, or the marks that set a record apart where markup cannot."""
    return re.sub("[\u2066\u2069]", "", shown(text)).strip()


def body_in(page, code):
    """The <main> of `page`, which says it is in `code` and holds no part marked English."""
    assert page.status_code == 200
    tag, body = main_part(page)
    assert (f'lang="{code}"' in tag) if code != "en" else ("lang=" not in tag)
    assert 'lang="en"' not in body
    return body


def typed(client, url, **given):
    """What the form at `url` posts as drawn, with `given` typed in it."""
    from .specimens.test_verify_recovery import RecordForm  # not for every user of this plugin

    page = client.get(url)
    assert page.status_code == 200
    return RecordForm(page.content.decode()).values | given


def refusals(client, url, data, *apart):
    """What the form says when `data` is refused: of the whole form, and of each field. Right to
    left, each record in `apart` is set apart: the sentence around it runs the other way."""
    page = client.post(url, data)
    assert page.status_code == 200, page.headers.get("Location")
    with translation.override(page.headers["Content-Language"]):
        errors = page.context["form"].errors
        said = {name: [plain(str(text)) for text in found] for name, found in errors.items()}
    body = main_part(page)[1]
    if page.headers["Content-Language"] in ("ar", "ur"):
        assert all(f"\u2066{record}\u2069" in body for record in apart)
    body = plain(body)
    assert said and all(text in body for found in said.values() for text in found)
    return said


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
