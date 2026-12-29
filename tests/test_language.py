"""The language of the interface (core.language): each person's own choice, English until they
make one, and the catalogues in locale/ that translate the frame."""

import gettext as gnu_gettext
import json
import re
import shutil
from pathlib import Path

import pytest
from django.conf import settings
from django.core.management import call_command
from django.core.management.commands import makemessages
from django.urls import reverse
from django.utils import translation

from core.models import UserPreference

ROOT = Path(settings.BASE_DIR)
CHOSEN = [code for code, _name in settings.LANGUAGES if code != "en"]


def html_tag(page):
    return re.search(r"<html\b[^>]*>", page.content.decode()).group(0)


def translated(code, text, context=None):
    with translation.override(code):
        if context:
            return translation.pgettext(context, text)
        return translation.gettext(text)


def choose(client, code):
    return client.post(reverse("account-language"), {"language": code})


@pytest.mark.django_db
def test_english_until_a_person_chooses(client, staff):
    client.force_login(staff("tech-en", "technologist"))
    page = client.get(reverse("dashboard"))
    assert html_tag(page) == '<html lang="en" dir="ltr" data-bs-theme="light">'
    assert page["Content-Language"] == "en"
    body = page.content.decode()
    assert re.search(r"bootstrap\.min\.(\w+\.)?css", body) and "bootstrap.rtl" not in body
    assert ">Client organizations<" in body


@pytest.mark.django_db
def test_the_page_lists_every_language_in_its_own_name(client, staff):
    client.force_login(staff("tech-list", "technologist"))
    page = client.get(reverse("account-language"))
    assert page.status_code == 200
    body = page.content.decode()
    for code, name in settings.LANGUAGES:
        assert f'value="{code}"' in body and name in body
    assert re.search(r'value="en"[^>]*checked', body)
    # Reached from the user menu, which marks no navigation item.
    assert 'href="/account/language/"' in body and 'aria-current="page"' not in body


@pytest.mark.django_db
def test_a_chosen_language_translates_the_frame_and_mirrors_right_to_left(client, staff):
    user = staff("tech-ar", "technologist")
    client.force_login(user)
    saved = choose(client, "ar")
    assert saved.status_code == 302 and saved["Location"] == reverse("dashboard")
    assert UserPreference.objects.get(user=user, key="language").value == "ar"

    page = client.get(reverse("dashboard"))
    assert html_tag(page) == '<html lang="ar" dir="rtl" data-bs-theme="light">'
    assert page["Content-Language"] == "ar"
    assert "Content-Language" not in client.get(reverse("health"))
    body = page.content.decode()
    assert re.search(r"bootstrap\.rtl\.min\.(\w+\.)?css", body)
    for text in ("Client organizations", "Skip to main content", "Sign out", "Language"):
        assert translated("ar", text) != text, f"{text!r} has no Arabic translation"
        assert translated("ar", text) in body
    assert ">Client organizations<" not in body
    # The confirmation is written in the language just chosen.
    assert translated("ar", "Language saved.") in body
    # A language written left to right is not mirrored.
    choose(client, "hi")
    assert html_tag(client.get(reverse("dashboard"))).startswith('<html lang="hi" dir="ltr"')


@pytest.mark.django_db
def test_the_help_panel_frame_is_translated_and_its_page_help_says_it_is_english(client, staff):
    def panel(page):
        return re.search(r'<dialog[^>]*id="vr-documentation".*?</dialog>', page, re.S).group(0)

    client.force_login(staff("tech-help", "technologist"))
    english = panel(client.get(reverse("dashboard")).content.decode())
    assert 'aria-label="Page documentation"' in english
    assert 'aria-valuetext="440 pixels"' in english
    assert 'data-vr-label-pixels="{width} pixels"' in english
    assert '<div class="vr-documentation-content" data-vr-documentation-content></div>' in english

    choose(client, "ar")
    arabic = panel(client.get(reverse("dashboard")).content.decode())
    for text in ("Page documentation", "Documentation panel width", "Close documentation", "Help"):
        assert translated("ar", text) != text, f"{text!r} has no Arabic translation"
        assert translated("ar", text) in arabic
        assert f'"{text}"' not in arabic
    with translation.override("ar"):
        pixels = translation.gettext("%(width)s pixels")
    assert f'aria-valuetext="{pixels % {"width": 440}}"' in arabic
    assert f'data-vr-label-pixels="{pixels % {"width": "{width}"}}"' in arabic
    # English help reads left to right in a right-to-left interface, and only says it is English
    # in one that is not.
    assert 'data-vr-documentation-content lang="en" dir="ltr"></div>' in arabic
    choose(client, "hi")
    hindi = panel(client.get(reverse("dashboard")).content.decode())
    assert 'data-vr-documentation-content lang="en"></div>' in hindi


@pytest.mark.django_db
def test_the_choice_is_the_persons_own(client, staff):
    first, second = staff("tech-fr", "technologist"), staff("tech-other", "technologist")
    client.force_login(first)
    choose(client, "fr")
    client.force_login(second)
    assert html_tag(client.get(reverse("dashboard"))).startswith('<html lang="en"')
    client.logout()
    sign_in = client.get(reverse("account_login"))
    assert html_tag(sign_in).startswith('<html lang="en"')


@pytest.mark.django_db
def test_english_removes_the_choice_and_an_unknown_code_is_refused(client, staff):
    user = staff("tech-back", "technologist")
    client.force_login(user)
    choose(client, "es")
    assert choose(client, "en").status_code == 302
    assert not UserPreference.objects.filter(user=user, key="language").exists()
    refused = choose(client, "xx")
    assert refused.status_code == 200
    assert "Choose one of the listed languages." in refused.content.decode()
    assert not UserPreference.objects.filter(user=user, key="language").exists()


@pytest.mark.django_db
def test_a_stored_value_that_cannot_be_chosen_falls_back_to_english(client, staff):
    user = staff("tech-junk", "technologist")
    UserPreference.objects.create(user=user, key="language", value="tlh")
    client.force_login(user)
    assert html_tag(client.get(reverse("dashboard"))).startswith('<html lang="en"')


@pytest.mark.django_db
def test_scripts_cannot_set_the_language(client, staff):
    client.force_login(staff("tech-js", "technologist"))
    refused = client.post(
        reverse("preference"),
        json.dumps({"key": "language", "value": "ar"}),
        content_type="application/json",
    )
    assert refused.status_code == 400


@pytest.mark.django_db
def test_a_portal_account_chooses_its_own_and_returns_to_the_portal(
    client, client_org, portal_user
):
    account = portal_user(client_org)
    client.force_login(account)
    menu = client.get(reverse("portal:home")).content.decode()
    assert 'href="/account/language/"' in menu
    saved = choose(client, "pt")
    assert saved.status_code == 302 and saved["Location"] == reverse("portal:home")
    page = client.get(reverse("portal:home"))
    assert html_tag(page).startswith('<html lang="pt" dir="ltr"')
    assert translated("pt", "Reports") in page.content.decode()


@pytest.mark.django_db
def test_english_is_put_back_after_each_answer(client, staff):
    client.force_login(staff("tech-thread", "technologist"))
    choose(client, "ur")
    client.get(reverse("dashboard"))
    # The test client answers in this thread: nothing of the last request's language is left.
    assert translation.get_language() == settings.LANGUAGE_CODE


@pytest.mark.django_db
def test_signing_in_needs_an_account(client):
    page = client.get(reverse("account-language"))
    assert page.status_code == 302 and reverse("account_login") in page["Location"]


# The catalogues -------------------------------------------------------------------------------


def catalogue_dir(code):
    return ROOT / "locale" / translation.to_locale(code) / "LC_MESSAGES"


def read_po(path):
    """{msgid: msgstr} and {(msgid, n): msgstr} for plurals, as GNU msgfmt compiles them: a message
    with a context (pgettext) is keyed "<context>\\x04<msgid>"."""
    entries, entry, field = [], {}, None
    for line in path.read_text().splitlines() + [""]:
        if not line.strip():
            if entry:
                entries.append(entry)
            entry, field = {}, None
        elif line.startswith("#"):
            continue
        elif line.startswith('"'):
            entry[field] += json.loads(line)
        else:
            field, _, value = line.partition(" ")
            entry[field] = json.loads(value)
    catalogue = {}
    for entry in entries:
        if "msgctxt" in entry:
            entry["msgid"] = f"{entry['msgctxt']}\x04{entry['msgid']}"
        if "msgid_plural" in entry:
            for key, value in entry.items():
                if key.startswith("msgstr["):
                    catalogue[(entry["msgid"], int(key[7:-1]))] = value
        else:
            catalogue[entry["msgid"]] = entry["msgstr"]
    return catalogue


def test_every_language_has_a_catalogue_and_nothing_else_does():
    expected = {translation.to_locale(code) for code in CHOSEN}
    assert {path.name for path in (ROOT / "locale").iterdir() if path.is_dir()} == expected


@pytest.mark.parametrize("code", CHOSEN)
def test_each_catalogue_is_complete_and_compiled(code):
    folder = catalogue_dir(code)
    source = read_po(folder / "django.po")
    messages = {key: value for key, value in source.items() if key != ""}
    untranslated = [key for key, value in messages.items() if not value]
    assert not untranslated, f"{code}: translate {untranslated}"
    with (folder / "django.mo").open("rb") as compiled:
        catalog = gnu_gettext.GNUTranslations(compiled)._catalog
    compiled_messages = {key: value for key, value in catalog.items() if key != ""}
    assert compiled_messages == messages, f"{code}: compile again (msgfmt) after changing the .po"


# The folders CONTRIBUTING.md leaves out when it updates the catalogues.
NOT_EXTRACTED = [".venv/*", ".local/*", "staticfiles/*", "build/*", "node_modules/*", "e2e/*"]
NOT_EXTRACTED += ["*/tests/*", "tests/*", "tools/*", "website/*"]


@pytest.mark.skipif(shutil.which("xgettext") is None, reason="needs GNU gettext (CONTRIBUTING.md)")
def test_the_catalogues_hold_every_message_marked_in_the_source(tmp_path, monkeypatch):
    """A message marked but missing from locale/ would quietly fall back to Django's or allauth's
    own translation, which the checks above never see. The extraction updates a copy."""
    copy = tmp_path / "locale"
    shutil.copytree(ROOT / "locale", copy)
    find_files = makemessages.Command.find_files

    def into_the_copy(command, root):
        command.locale_paths = [str(copy)]
        command.default_locale_path = str(copy)
        files = find_files(command, root)
        for found in files:
            found.locale_dir = str(copy)
        return files

    monkeypatch.setattr(makemessages.Command, "find_files", into_the_copy)
    monkeypatch.chdir(ROOT)
    before = {path: path.read_bytes() for path in (ROOT / "locale").rglob("*.po")}
    try:
        call_command(
            "makemessages",
            all=True,
            no_location=True,
            no_wrap=True,
            ignore_patterns=NOT_EXTRACTED,
            verbosity=0,
        )
    finally:
        after = {path: path.read_bytes() for path in (ROOT / "locale").rglob("*.po")}
        for path, content in before.items():
            if after.get(path) != content:
                path.write_bytes(content)
        for path in after.keys() - before.keys():
            path.unlink()
    assert before == after, "the extraction must write only into the copy"
    for code in CHOSEN:
        extracted = copy / translation.to_locale(code) / "LC_MESSAGES" / "django.po"
        fresh = {key: value for key, value in read_po(extracted).items() if key != ""}
        kept = {key: value for key, value in read_po(catalogue_dir(code) / "django.po").items()}
        kept.pop("", None)
        assert "#, fuzzy" not in extracted.read_text(), f"{code}: translate the new messages"
        assert fresh == kept, f"{code}: update the catalogues (CONTRIBUTING.md, Translations)"


TAG = re.compile(r"</?[a-z][^>]*>")


@pytest.mark.parametrize("code", CHOSEN)
def test_translations_keep_placeholders_and_markup_and_fit_in_attributes(code):
    source = read_po(catalogue_dir(code) / "django.po")
    for key, value in source.items():
        if key == "":
            continue
        msgid = key[0] if isinstance(key, tuple) else key
        text = TAG.sub("", value)  # the markup is the msgid's own, checked below
        if "< or >" in msgid:
            # The signs of a reading, in a refusal. It is escaped where it is drawn, so a
            # translation may have the same signs as the message, and no others.
            signs = re.compile("[<>]")
            assert sorted(signs.findall(text)) == sorted(signs.findall(TAG.sub("", msgid))), (
                f"{code}: {msgid!r} changes its signs"
            )
            text = signs.sub("", text)
        # Literal translations are drawn unescaped, some inside attributes.
        assert not re.search(r'["<>]|&(?!\w+;)', text), f"{code}: {msgid!r} has markup characters"
        # Each placeholder of the text once; those inside the markup are checked with it.
        kept, own = (sorted(re.findall(r"%\(\w+\)s", TAG.sub("", part))) for part in (value, msgid))
        assert kept == sorted(set(own)) or (isinstance(key, tuple) and not kept), (
            f"{code}: {msgid!r} changes its placeholders"
        )
        assert sorted(TAG.findall(value)) == sorted(TAG.findall(msgid)), (
            f"{code}: {msgid!r} changes its markup"
        )


def test_the_catalogues_are_sent_to_the_image():
    rules = (ROOT / ".dockerignore").read_text().split()
    assert "!locale/*/LC_MESSAGES/django.mo" in rules


def top_level_words(value):
    """The space-separated words of a CSS value, keeping a function's arguments in its word."""
    words, depth, word = [], 0, ""
    for char in value.strip():
        depth += {"(": 1, ")": -1}.get(char, 0)
        if char.isspace() and depth == 0:
            words, word = words + [word] if word else words, ""
        else:
            word += char
    return words + [word] if word else words


def test_the_stylesheet_mirrors_right_to_left():
    """app.css places things by the start and end of the line, never by left or right, so the
    right-to-left build of the page mirrors it (docs/ui-standards.md section 9). Background
    positions have no logical keywords: each edge drawn with one is restated in the right-to-left
    block at the end of the file."""
    css = re.sub(r"/\*.*?\*/", "", (ROOT / "static/css/app.css").read_text(), flags=re.S)
    layout, _, rtl = css.partition('[dir="rtl"]')
    physical = re.compile(
        r"^\s*(?:(?:margin|padding|border)-(?:left|right)(?:-\w+)?"
        r"|border-(?:top|bottom)-(?:left|right)-radius|left|right"
        r"|(?:text-align|float|clear)\s*:\s*(?:left|right))\s*:?",
        re.M,
    )
    found = [line.strip() for line in physical.findall(layout)]
    # Right to left, start and end follow a text's own direction, so its rules name the side.
    found += [line.strip() for line in physical.findall(rtl) if "text-align" not in line]
    found += re.findall(r"to (?:left|right)\b", css)
    for prop, values in re.findall(r"^\s*(padding|margin|inset)\s*:\s*([^;]+);", css, re.M):
        parts = top_level_words(values.replace("!important", ""))
        if len(parts) == 4 and parts[1] != parts[3]:
            found.append(f"{prop}: {values}")
    assert not found, f"Use logical properties (inline-start, inline-end): {found}"
    edges = re.findall(r"background-position:\s*(left|right)\b", layout)
    assert edges and set(edges) == {"left"}
    assert rtl.count("background-position: right top") >= 1, "restate each edge right to left"
    # Arrows and disclosures follow the nearest dir: English help set left to right keeps its own.
    assert ".vr-icon:dir(rtl)" in css and "summary:dir(rtl)::before" in css
    # A date inside a translated sentence keeps its order after an Arabic word.
    assert re.search(r"(?:^|\n)time\s*\{\s*unicode-bidi: isolate;", css)
    # Identifiers and typed values keep their order; e2e/test_language.py checks what is drawn.
    assert re.search(r"\.vr-id, \.vr-id-text,[^{]*\{\s*unicode-bidi: plaintext;", rtl)
    # So does English content, whose intervals and signs come first in their text.
    assert re.search(r":dir\(rtl\):lang\(en\)[^{]*\{\s*unicode-bidi: plaintext;", css)
    # DataTables aligns by left and right: its headers, numbers and dates are restated.
    assert re.search(r"table\.dataTable :is\(thead, tfoot\)[^{]*\{\s*text-align: right", rtl)
    assert re.search(r"\.dt-type-numeric, \.dt-type-date\)\s*\{\s*text-align: left", rtl)


@pytest.mark.django_db
def test_a_shared_demonstration_account_keeps_the_choice_in_the_browser(client, staff):
    from django.test import Client

    shared = staff("demo-shared", "technologist")
    shared.credentials_locked = True
    shared.save(update_fields=["credentials_locked"])
    client.force_login(shared)
    assert choose(client, "ar").status_code == 302
    assert html_tag(client.get(reverse("dashboard"))).startswith('<html lang="ar" dir="rtl"')
    assert not UserPreference.objects.filter(user=shared, key="language").exists()
    other_visitor = Client()
    other_visitor.force_login(shared)
    assert html_tag(other_visitor.get(reverse("dashboard"))).startswith('<html lang="en"')
    choose(client, "en")
    assert html_tag(client.get(reverse("dashboard"))).startswith('<html lang="en"')


@pytest.mark.parametrize("code", CHOSEN)
def test_numbers_and_dates_keep_their_format_in_every_language(code):
    """Words change, values do not: a decimal keeps its point and a date its pattern, so a value
    reads, is typed and is read back by the page's scripts the same way in every language."""
    import datetime
    from decimal import Decimal

    from django.template import Context, Template

    template = Template('{{ value }} {{ ratio|floatformat:2 }} {{ day|date:"SHORT_DATE_FORMAT" }}')
    with translation.override(code):
        shown = template.render(
            Context({"value": Decimal("12.5"), "ratio": 3.25, "day": datetime.date(2026, 12, 19)})
        )
    assert shown == "12.5 3.25 12/19/2026"
    assert (ROOT / "config/formats" / translation.to_locale(code) / "formats.py").exists()


@pytest.mark.django_db
def test_a_portal_account_chooses_in_the_portals_own_frame(client, client_org, portal_user):
    client.force_login(portal_user(client_org, "portal-frame"))
    body = client.get(reverse("account-language")).content.decode()
    assert 'href="/account/language/"' in body
    assert "Find a client organization" not in body and 'id="vr-nav"' not in body
    assert f'href="{reverse("portal:home")}"' in body


@pytest.mark.django_db
def test_the_sign_out_notice_is_in_english_like_the_sign_in_page(client, staff):
    client.force_login(staff("tech-out", "technologist"))
    choose(client, "ar")
    page = client.post(reverse("account_logout"), follow=True)
    body = page.content.decode()
    assert html_tag(page).startswith('<html lang="en" dir="ltr"')
    assert "You have signed out." in body
    assert translated("ar", "You have signed out.") not in body


@pytest.mark.django_db
def test_english_parts_of_a_translated_page_say_they_are_english(client, staff):
    from django.template.loader import render_to_string

    client.force_login(staff("tech-parts", "technologist"))
    choose(client, "ar")
    body = client.get(reverse("dashboard")).content.decode()
    # The Columns dialog is the frame's: it is in the page's own language.
    columns = re.search(r'<div class="modal fade" id="vr-columns-dialog"[^>]*>', body).group(0)
    assert "lang=" not in columns
    assert f'data-vr-label-reset="{translated("ar", "Columns reset to the default layout.")}"' in (
        columns
    )
    with translation.override("ar"):
        note = render_to_string("includes/required_note.html", {"note": "Changes are audited."})
    assert re.search(r'<p class="vr-form-note" lang="ar">', note)
    assert '<span lang="en">Changes are audited.</span>' in note
    # allauth translates its own account pages: their <main> is in the person's language.
    password = client.get(reverse("account_change_password")).content.decode()
    assert re.search(r'<main [^>]*id="main"', password)
    assert not re.search(r'<main [^>]*lang="en"', password)


@pytest.mark.django_db
def test_a_fetched_form_says_it_is_english_and_the_frame_does_not(client, staff):
    """The content of a form is marked English, and the translated frame around it, the sign-out
    warning included, keeps its own language; in English nothing is marked."""
    user = staff("tech-fetch", "admin")
    client.force_login(user)
    english = client.get(reverse("dashboard")).content.decode()
    assert not re.search(r'id="vr-(form-dialog|columns-dialog|session-warning)" lang=', english)
    choose(client, "ar")
    body = client.get(reverse("dashboard")).content.decode()
    assert not re.search(r'id="vr-session-warning"[^>]* lang=', body)
    dialog = body[body.index('id="vr-form-dialog"') :]
    assert re.search(r"data-vr-documentation-toggle[^>]*lang=\"ar\"", dialog)
    fetched = client.get(reverse("announcement-create"), headers={"X-VR-Form": "1"})
    fragment = fetched.content.decode()
    assert re.search(r'<section lang="en" data-vr-form-page', fragment)
    # The dialog finds Cancel by this mark: its text is translated (static/js/form-dialog.js).
    cancel = r'<a class="btn btn-link" href="[^"]+" data-vr-form-cancel lang="ar">'
    assert re.search(cancel, fragment) and translated("ar", "Cancel") in fragment


DIALOG_WORDS = (
    "Loading form…",
    "Form",
    "Maximize",
    "Restore size",
    "Try again",
    "You do not have permission for this action. Your input was kept.",
    "The form could not be loaded or saved. Your input was kept; try again.",
    "The request could not be completed. Your input was kept; check the connection and try again.",
    "Close form",
    "Discard unsaved changes?",
    "Discard changes",
    "The changes you made in this form are not saved.",
    "Keep editing",
)


def form_dialog(body):
    """The form dialog and its question about unsaved changes, as a page draws them."""
    start = body.index('<div class="modal fade vr-form-dialog"')
    end = body.index("</div>", body.index("data-vr-form-keep autofocus", start))
    return body[start:end]


@pytest.mark.django_db
@pytest.mark.parametrize("code", CHOSEN)
def test_the_form_dialog_is_in_the_persons_language(client, staff, code):
    """Its own words are the frame's, on a page that is itself still in English."""
    client.force_login(staff("tech-dialog", "technologist"))
    english = form_dialog(client.get(reverse("dashboard")).content.decode())
    choose(client, code)
    dialog = form_dialog(client.get(reverse("dashboard")).content.decode())
    assert re.search(rf'id="vr-form-dialog" lang="{code}"', dialog)
    assert re.search(rf'id="vr-form-discard" lang="{code}"', dialog)
    assert 'lang="en"' not in dialog
    for text in DIALOG_WORDS:
        assert re.search(rf'[">]{re.escape(text)}["<]', english), text
        assert translated(code, text) != text, f"{code}: {text!r} is not translated"
        assert translated(code, text) in dialog
        assert not re.search(rf'[">]{re.escape(text)}["<]', dialog), f"{code}: {text!r}"
    assert f'aria-label="{translated(code, "Close")}"' in dialog


@pytest.mark.django_db
def test_the_form_dialog_carries_every_word_its_script_shows(client, staff):
    client.force_login(staff("tech-words", "technologist"))
    dialog = form_dialog(client.get(reverse("dashboard")).content.decode())
    script = (ROOT / "static/js/form-dialog.js").read_text()
    calls = re.findall(r"(?<!function )\blabel\(((?:[^()]|\([^()]*\))*)\)", script)
    # A call may choose between two names; a status or an event's name in its condition is not one.
    read = set()
    for call in calls:
        read.update(re.findall(r'"([a-z]+)"', call.rpartition("?")[2]))
    carried = dict(re.findall(r'data-vr-label-([a-z]+)="([^"]*)"', dialog))
    assert read == set(carried) and len(read) == 8
    assert all(carried.values())


def field_errors():
    """Each way a field's errors are drawn: the shared field, Django's own error list, the search
    box of a list."""
    from django import forms
    from django.template.loader import render_to_string

    class Example(forms.Form):
        code = forms.CharField()
        kinds = forms.MultipleChoiceField(choices=[("a", "A")], widget=forms.CheckboxSelectMultiple)
        agreed = forms.BooleanField()

    form = Example({})
    assert not form.is_valid()
    return [
        *(str(form[name].as_field_group()) for name in form.fields),
        str(form["code"].errors),
        render_to_string("includes/grid_search.html", {"errors": ["No such code."]}),
    ]


def test_the_word_before_a_fields_error_is_in_the_persons_language():
    for drawn in field_errors():
        assert '<li><span class="vr-error-prefix" data-vr-label="Error:"></span>' in drawn
    for code in CHOSEN:
        with translation.override(code):
            word = translation.gettext("Error:")
            if code != "es":  # the same word in Spanish
                assert word != "Error:", code
            mark = f'<li><span class="vr-error-prefix" data-vr-label="{word}" lang="{code}"></span>'
            for drawn in field_errors():
                assert mark in drawn, code
    css = (ROOT / "static/css/app.css").read_text()
    assert 'content: attr(data-vr-label) " ";' in css and '"Error: "' not in css


def test_a_forms_own_errors_have_no_word_before_them():
    """Errors of the whole form are drawn in a notice, which says Error itself."""
    from django import forms

    class Example(forms.Form):
        def clean(self):
            raise forms.ValidationError("Choose another day.")

    drawn = str(Example({}).non_field_errors())
    assert "<li>Choose another day.</li>" in drawn and "vr-error-prefix" not in drawn


def test_every_template_that_draws_field_errors_names_them():
    """A template that writes its own field errors keeps the word (never colour alone), and loads
    the tag that draws it."""
    from django.template import engines

    missing, drawn = [], 0
    for folder in [ROOT / "templates", *ROOT.glob("*/templates")]:
        for path in folder.rglob("*.html"):
            text = path.read_text()
            if "vr-field-errors" not in text:
                continue
            engines["django"].from_string(text)  # refuses a tag that is not loaded
            for tag in re.finditer(r'<(ul|p) class="[^>]*vr-field-errors.*?</\1>', text, re.S):
                drawn += 1
                if tag.group(0).count("{{ error }}") != tag.group(0).count("{% error_prefix %}"):
                    missing.append(str(path.relative_to(ROOT)))
    assert not missing
    assert drawn >= 10


def main_tag(body):
    return re.search(r'<main [^>]*id="main"[^>]*>', body).group(0)


def main_part(body):
    """<main> alone: the Help panel beside it keeps the page's help in English."""
    return body[body.index(main_tag(body)) : body.index("</main>")]


@pytest.mark.django_db
def test_the_portal_home_is_in_the_persons_language_with_records_as_entered(
    client, client_org, portal_user
):
    """The portal home is translated, so its <main> says it is in the person's language. Records
    stay as the laboratory entered them, and the laboratory's announcements say they are English."""
    from datetime import timedelta

    from django.utils import timezone

    from clients.models import ClientSite, PortalAccess
    from core.models import Announcement

    account = portal_user(client_org, "portal-words")
    PortalAccess.objects.create(user=account, client=client_org, whole_organization=True)
    ClientSite.objects.create(client=client_org, name="North Barn", kind=ClientSite.Kind.CLINIC)
    Announcement.objects.create(
        title="Synthetic closure",
        body="Closed on a synthetic holiday.",
        show_to_clients=True,
        starts_at=timezone.now() - timedelta(hours=1),
    )
    client.force_login(account)
    english = client.get(reverse("portal:home")).content.decode()
    assert "lang=" not in main_tag(english)
    assert "Your organization" in english and "Clinic or hospital" in english

    choose(client, "fr")
    body = main_part(client.get(reverse("portal:home")).content.decode())
    assert 'lang="fr"' in main_tag(body)
    for text in (
        "Your organization",
        "Contacts on file",
        "Your laboratory",
        "Your work at the laboratory",
        "Whole organization",
        "No new reports",
        "Nothing at the laboratory",
        "All requests",
    ):
        assert translated("fr", text) in body, text
        assert text not in body, text
    assert translated("fr", "Clinic or hospital", "site kind") in body
    assert "Clinic or hospital" not in body
    assert 'Compte <span class="vr-id">EXCLIN</span>' in body
    assert "Example Clinic" in body and "North Barn" in body
    assert re.search(r'<section class="vr-announcements"[^>]*lang="en"', body)
    assert "Synthetic closure" in body


@pytest.mark.django_db
def test_the_portal_home_counts_take_the_languages_plural_forms(client, client_org, portal_user):
    from django.template.loader import render_to_string

    def panel(code, count):
        figures = {"access": True, "new": count, "at_laboratory": 0, "preliminary": 0}
        with translation.override(code):
            return render_to_string(
                "reports/portal/_home_panel.html",
                {"portal_work": figures, "portal_work_urls": {"new": "/portal/accessions/"}},
            )

    assert "<strong>1</strong> new report<" in panel("en", 1)
    assert "<strong>2</strong> new reports<" in panel("en", 2)
    assert "<strong>2</strong> تقريران جديدان" in panel("ar", 2)
    assert "<strong>5</strong> تقارير جديدة" in panel("ar", 5)
    assert "<strong>5</strong> nouveaux rapports" in panel("fr", 5)


@pytest.mark.django_db
def test_portal_preferences_are_in_the_persons_language(client, client_org, portal_user):
    account = portal_user(client_org, "portal-prefs")
    client.force_login(account)
    choose(client, "es")
    page = client.get(reverse("portal_reports:preferences")).content.decode()
    assert re.search(r"<title>Preferencias · ", page)
    body = main_part(page)
    assert 'lang="es"' in main_tag(body)
    # The form dialog shows the same page and keeps its language (static/js/form-dialog.js).
    fragment = client.get(reverse("portal_reports:preferences"), headers={"X-VR-Form": "1"})
    assert re.search(r'<section lang="es" data-vr-form-page', fragment.content.decode())
    for text in ("Email me when a report is ready", "Save preferences", "Report emails"):
        assert translated("es", text) in body and text not in body, text
    assert f'<a href="{reverse("portal:home")}">{translated("es", "Home")}</a>' in body

    token = re.search(r'name="original_state" value="([^"]+)"', body).group(1)
    stale = client.post(
        reverse("portal_reports:preferences"), {"original_state": token + "x", "enabled": ""}
    ).content.decode()
    assert "Su preferencia de correo cambió después de abrirla." in stale

    saved = client.post(
        reverse("portal_reports:preferences"), {"original_state": token, "enabled": ""}, follow=True
    ).content.decode()
    assert translated("es", "Report emails turned off for this account.") in saved
    # The notice's own label and Dismiss are the frame's, in the person's language.
    assert re.search(
        r'<span class="vr-status vr-status-plain" data-tone="success" lang="es">', saved
    )
    assert f'aria-label="{translated("es", "Dismiss")}" lang="es"' in saved


def test_a_notices_default_label_says_its_language_inside_english_content():
    from django.template import Context, Template

    notice = Template(
        '{% load ui %}{% notice tone="success" dismissible=True %}Saved.{% endnotice %}'
        '{% notice tone="warning" label="Declined" %}Version 2 declined.{% endnotice %}'
    )
    english = notice.render(Context())
    assert "lang=" not in english and "Done</span>" in english and 'aria-label="Dismiss"' in english
    with translation.override("ar"):
        arabic = notice.render(Context())
    done = translated("ar", "Done", "notice tone")
    assert re.search(rf'data-tone="success" lang="ar">.*{done}</span>', arabic, re.S)
    # A label the page gives is its own text: it carries no language of its own.
    assert re.search(r'data-tone="warning">.*Declined</span>', arabic, re.S)


def test_every_site_kind_has_a_portal_name():
    from clients.models import ClientSite
    from clients.portal import SITE_KINDS

    assert set(SITE_KINDS) == set(ClientSite.Kind)
    assert all(str(SITE_KINDS[kind]) == kind.label for kind in ClientSite.Kind)


@pytest.mark.django_db
def test_the_signed_in_notice_is_in_the_persons_language(client, client_org, portal_user):
    """The first page after sign-in is in the person's language, and so is its notice, also in a
    language django-allauth does not translate (Portuguese)."""
    from tests.conftest import PASSWORD

    account = portal_user(client_org, "portal-signin")
    client.force_login(account)
    choose(client, "pt")
    client.logout()
    page = client.post(
        reverse("account_login"), {"login": account.username, "password": PASSWORD}, follow=True
    ).content.decode()
    assert 'lang="pt"' in main_tag(page)
    assert "Sessão iniciada como portal-signin." in page
    assert "Successfully signed in" not in page


@pytest.mark.django_db
def test_a_lists_shared_parts_are_translated_inside_an_english_page(client, staff):
    """The toolbar, chips, footer and pager are the frame's: on a staff list, whose content is
    still English, each says it is in the person's language, and a noun the frame does not have
    stays the page's and says it is English. In English nothing is marked."""
    from animals.models import Species, TaxonomicGroup

    Species.objects.create(
        code="EXAMPLE", common_name="Example species", group=TaxonomicGroup.choices[0][0]
    )
    client.force_login(staff("tech-lists", "technologist"))
    url = reverse("animals:species-list")
    english = main_part(client.get(url, {"q": "Example"}).content.decode())
    assert "lang=" not in main_tag(english)
    assert re.search(
        r'<button class="btn btn-outline-secondary" type="submit">Apply</button>', english
    )
    assert "of <strong>1</strong> species matching filters" in english
    assert 'aria-label="Species pages"' not in english  # one page: no pager

    choose(client, "ar")
    body = main_part(client.get(url, {"q": "Example"}).content.decode())
    assert 'lang="en"' in main_tag(body)
    apply = translated("ar", "Apply")
    assert (
        f'<button class="btn btn-outline-secondary" type="submit" lang="ar">{apply}</button>'
        in body
    )
    sheet = re.escape(translated("ar", "Filter and sort"))
    button = rf'aria-describedby="[^"]+" lang="ar"><svg[^>]*>.*?</svg>\s*{sheet}<'
    assert re.search(button, body, re.S)
    assert (
        f'<label class="form-label" for="grid-q" lang="ar">{translated("ar", "Search")}</label>'
        in body
    )
    showing = translated(
        "ar",
        "Showing <strong>%(start)s–%(end)s</strong> of <strong>%(total)s</strong> %(noun)s "
        "matching filters",
    ) % {"start": 1, "end": 1, "total": 1, "noun": '<span lang="en">species</span>'}
    assert f'<p class="vr-count" lang="ar">\n    {showing}' in body
    assert f'aria-label="{translated("ar", "Active filters")}"' in body
    search = f'<span class="vr-muted">{translated("ar", "Search")}:</span>'
    assert f'{search} <span class="vr-id-text">Example</span>' in body
    # The page's own empty-state title stays English.
    nothing = main_part(client.get(url, {"q": "no-such-species"}).content.decode())
    assert '<p class="vr-empty-title">No species match these filters</p>' in nothing
    # Its body is the frame's default, so it says it is in the person's language.
    spelling = translated("ar", "Check the spelling or clear the filters.")
    assert f'<p class="vr-empty-body" lang="ar">{spelling}</p>' in nothing
    # So do the filter sheet's title and its Close button (the pager: the test below).
    assert re.search(r'class="offcanvas-title vr-sheet-title" id="[^"]+" lang="ar">', body)
    close = translated("ar", "Close %(title)s") % {"title": translated("ar", "Filter and sort")}
    assert f'aria-label="{close}" lang="ar">' in body
    # Another sheet's title is the page's, so its Close label stays English and whole.
    from django.template import Context, Template

    other = Template(
        '{% load ui %}{% sheet id="queues" title="Queue definitions" %}x{% endsheet %}'
    )
    with translation.override("ar"):
        plain = other.render(Context({}))
    assert 'aria-label="Close Queue definitions">' in plain and "lang=" not in plain


def test_a_list_noun_the_frame_has_is_translated_and_its_pager_named():
    from django.core.paginator import Paginator
    from django.template import Context, Template

    pager = Template('{% load ui %}{% pagination page_obj=page noun="accessions" %}')
    page = Paginator(list(range(30)), 10).page(2)
    with translation.override("fr"):
        french = pager.render(Context({"page": page}))
    noun = translated("fr", "accessions", "list noun")
    assert f"<strong>30</strong> {noun}" in french and 'lang="en"' not in french
    pages = translated("fr", "%(noun)s pages") % {"noun": noun}
    assert f'aria-label="{pages[:1].upper()}{pages[1:]}" lang="fr"' in french
    assert f'aria-label="{translated("fr", "Next page")}" lang="fr"' in french
    page_of = translated("fr", "Page %(number)s of %(count)s") % {"number": 2, "count": 3}
    assert page_of in french
    english = pager.render(Context({"page": page}))
    assert 'aria-label="Accessions pages">' in english and "Page 2 of 3" in english
    assert 'aria-label="Next page">' in english


@pytest.mark.django_db
def test_an_accounts_language_for_its_email_notices(staff):
    """core.language.of_account: what the account keeps, read away from any request; English for
    no choice, a value that cannot be chosen, no account, and a shared demonstration account."""
    from core.language import of_account

    person = staff("notice-language", "technologist")
    assert of_account(person) == "en" and of_account(None) == "en"
    UserPreference.objects.create(user=person, key="language", value="bn")
    assert of_account(person) == "bn" and of_account(person.pk) == "bn"
    UserPreference.objects.filter(user=person).update(value="xx")
    assert of_account(person) == "en"
    UserPreference.objects.filter(user=person).update(value="ar")
    person.credentials_locked = True
    person.save(update_fields=["credentials_locked"])
    assert of_account(person) == "en"
