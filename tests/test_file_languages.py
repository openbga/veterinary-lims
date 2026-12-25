"""What the two file pickers say (widgets/file.html with controls.js, attachment_files.html with
attachments.js) is in the person's language (core.language), on staff pages still in English too."""

import re
from html import unescape

import pytest
from django import forms
from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.http import QueryDict
from django.urls import reverse
from django.utils import translation
from django.utils.datastructures import MultiValueDict

from attachments.forms import AttachmentsField
from attachments.inspection import ALLOWED_TEXT
from attachments.limits import human_size, size_in_words
from core.models import Lab, UserPreference
from core.templatetags.ui import accepted_files
from referrals.forms import ReportInput

CHOSEN = [code for code, _name in settings.LANGUAGES if code != "en"]

SIZES = {"bytes": "%(size)s bytes", "kb": "%(size)s KB", "mb": "%(size)s MB"}
# Each sentence attachments.js shows, by its name on the field's box.
PICKER = {
    "remove": ("file picker", "Remove"),
    "remove-file": ("file picker", "Remove %(name)s"),
    "not-accepted": "%(name)s: this type of file is not accepted.",
    "empty": "%(name)s: the file is empty.",
    "too-large": "%(name)s: larger than %(limit)s.",
    "too-much": "The files add up to %(total)s; the limit is %(limit)s.",
    "missing": "Choose the listed files again or confirm you want to leave some out.",
}
SHOWN = [
    "Add photos or files",
    "camera, photo library or files",
    "Files are not scanned for viruses.",
]


def says(code, text):
    """The translation of `text`, or of a (context, text), which a language other than English
    must have."""
    context, text = text if isinstance(text, tuple) else (None, text)
    with translation.override(code):
        found = translation.pgettext(context, text) if context else translation.gettext(text)
    # A unit's symbol is the same in most languages.
    if code != "en" and text not in SIZES.values():
        assert found != text, f"{code}: {text!r} is not translated"
    return found


def carried(html):
    """The words a field's box carries for its script, by name, and the box's language."""
    box = re.search(r'<div class="vr-file-field[^"]*"([^>]*)>', html).group(1)
    words = {n: unescape(t) for n, t in re.findall(r'data-vr-label-([a-z-]+)="([^"]*)"', box)}
    named = re.search(r'\slang="([^"]*)"', box)
    return words, named and named.group(1)


def in_braces(text):
    return re.sub(r"%\((\w+)\)s", r"{\1}", text)


def files_widget(code, previous=None):
    with translation.override(code):
        return unescape(AttachmentsField().widget.render("files", previous, {"id": "id_files"}))


@pytest.mark.django_db
@pytest.mark.parametrize("code", ["en", *CHOSEN])
def test_the_drop_zone_is_in_the_persons_language_on_an_english_page(client, staff, code):
    Lab.objects.create(name="Example Reference Laboratory")
    user = staff("admin-files", "admin")
    if code != "en":
        UserPreference.objects.create(user=user, key="language", value=code)
    client.force_login(user)
    page = client.get(reverse("lab-logo-edit")).content.decode()
    assert ('id="main" tabindex="-1" lang="en"' in page) == (code != "en")
    zone = re.search(r'<div class="vr-file-field".*?</div>', page, re.S).group(0)
    words, language = carried(zone)
    assert language == (None if code == "en" else code)
    assert words == {name: in_braces(says(code, text)) for name, text in SIZES.items()}
    for text in ("Choose a file", "or drop it here"):
        assert f">{says(code, text)}</span>" in zone
    empty = says(code, "No file chosen")
    assert f'data-vr-file-empty="{empty}"' in zone and f">{empty}</p>" in zone
    types = says(code, "%(types)s or %(last)s files") % {"types": "PNG", "last": "JPEG"}
    assert f'<span class="vr-drop-hint">{types}</span>' in zone


@pytest.mark.parametrize("code", ["en", *CHOSEN])
def test_the_attachments_picker_is_in_the_persons_language(code):
    html = files_widget(code)
    words, language = carried(html)
    assert language == (None if code == "en" else code)
    with translation.override(code):
        many = translation.ngettext(
            "Attach at most %(count)s file at a time.",
            "Attach at most %(count)s files at a time.",
            5,
        ) % {"count": 5}
        room = translation.ngettext(
            "Up to %(count)s file, <bdi>%(size)s</bdi> together.",
            "Up to %(count)s files, <bdi>%(size)s</bdi> together.",
            5,
        ) % {"count": 5, "size": translation.gettext("%(size)s MB") % {"size": "10.0"}}
    expected = {name: in_braces(says(code, text)) for name, text in (SIZES | PICKER).items()}
    assert words == expected | {"too-many": many}
    types = says(code, "%(types)s.") if code in ("hi", "bn", "ur", "zh-hans") else "%(types)s."
    assert types % {"types": says(code, ALLOWED_TEXT)} in html
    assert room in html
    for text in SHOWN:
        assert says(code, text) in html
    if code != "en":
        for text in ("Attach at most", "Up to 5", "together", "Remove "):
            assert text not in html
    # The name a screen reader hears for the button holds the word that is on it.
    assert words["remove"] in words["remove-file"]


def test_the_english_pickers_read_as_before():
    html = files_widget("en")
    assert (
        f"{ALLOWED_TEXT}. Up to 5 files, <bdi>10.0 MB</bdi> together. "
        "Files are not scanned for viruses." in html
    )
    assert carried(html)[0]["too-many"] == "Attach at most 5 files at a time."
    for accept, hint in {
        "image/png,image/jpeg": "PNG or JPEG files",
        ".csv,text/csv": "CSV files",
        ".csv,.tsv,.txt,.xlsx": "CSV, TSV, TXT or XLSX files",
        "image/*,.pdf": "images or PDF files",
        "application/zip": "application/zip files",
    }.items():
        assert accepted_files(accept) == hint
    assert "vr-drop-hint" not in forms.FileInput().render("plain", None, {"id": "id_plain"})


@pytest.mark.parametrize(
    "code, hint",
    [
        ("es", "Archivos de imagen, PDF o CSV"),
        ("pt", "Ficheiros de imagem, PDF ou CSV"),
        ("ar", "ملفات صور، PDF أو CSV"),
        ("zh-hans", "图片、PDF 或 CSV 文件"),
    ],
)
def test_the_accepted_types_read_as_a_phrase(code, hint):
    with translation.override(code):
        assert accepted_files("image/*,.pdf,.csv,text/csv") == hint


@pytest.mark.parametrize("code", ["en", *CHOSEN])
def test_the_limit_takes_the_languages_plural_and_one_file_has_its_own_words(settings, code):
    # A returned report is one file whatever the setting.
    with translation.override(code):
        report = unescape(ReportInput().render("files", None, {"id": "id_files"}))
        one = translation.gettext("One file up to <bdi>%(size)s</bdi>.") % {
            "size": translation.gettext("%(size)s MB") % {"size": "10.0"}
        }
    assert carried(report)[0]["too-many"] == says(code, "Choose one file.")
    assert one in report
    if code == "ar":
        for count, noun in ((2, "2 ملفين"), (5, "5 ملفات"), (12, "12 ملفًا"), (100, "100 ملف ")):
            settings.ATTACHMENT_MAX_FILES = count
            assert noun in carried(files_widget("ar"))[0]["too-many"]


def test_files_to_choose_again_are_listed_in_the_persons_language():
    html = files_widget("ur", ["scan (1).pdf", "<b>.txt"])
    for text in (
        "Choose files again",
        "The browser cleared these files. Choose each one again to attach it.",
        "Leave out any listed files I do not choose again",
    ):
        assert says("ur", text) in html and text not in html
    assert "<li><bdi>scan (1).pdf</bdi></li>" in html
    with translation.override("ur"):
        raw = AttachmentsField().widget.render("files", ["<b>.txt"], {"id": "id_files"})
    assert "<bdi>&lt;b&gt;.txt</bdi>" in raw and "<b>.txt" not in raw


def test_sizes_outside_the_picker_and_a_refusal_stay_in_english():
    """A refusal is the form's message, in the page's English: no half-translated sentence."""
    with translation.override("fr"):
        assert size_in_words(2048) == "2 Ko" and size_in_words(1536 * 1024) == "1.5 Mo"
        assert size_in_words(7) == "7 octets"
        assert human_size(2048) == "2 KB"
        field = AttachmentsField()
        files = MultiValueDict({"files": [SimpleUploadedFile("run.exe", b"MZ")]})
        chosen = field.widget.value_from_datadict(QueryDict(""), files, "files")
        with pytest.raises(ValidationError) as refused:
            field.clean(chosen)
    assert f"this type of file is not accepted. Use {ALLOWED_TEXT}." in refused.value.messages[0]


def test_the_scripts_name_every_word_and_keep_none_of_their_own():
    root = settings.BASE_DIR / "static/js"
    picker = re.sub(r"^\s*//.*$|\s// .*$", "", (root / "attachments.js").read_text(), flags=re.M)
    named = set(re.findall(r'\b(?:words|sentence)\("([a-z-]+)"', picker))
    assert named == {*PICKER, "too-many"}
    controls = (root / "controls.js").read_text()
    files = controls[controls.index("---- files") : controls.index("---- search boxes")]
    assert set(SIZES) <= set(re.findall(r"\b[a-z]+\b", files))
    texts = [text for text in PICKER.values() if isinstance(text, str)]
    for text in [*texts, "Attach at most", "Choose one file.", "No file chosen"]:
        for part in re.split(r"%\(\w+\)s", text):
            part = part.strip(" .:;")
            if " " in part:
                assert part not in picker + files, f"a script words {part!r} itself"
    for word in ('"Remove', " KB", " MB", ' bytes"', "images"):
        assert word not in picker + files, f"a script words {word!r} itself"
