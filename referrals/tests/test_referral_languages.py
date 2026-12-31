"""An order's referral and its forms in the person's language (core.language): titles, facts,
stages, notices, help, history and every refusal a person can meet are translated, while tests,
laboratories, codes, numbers, file names and reasons stay as recorded."""

import html
import io
import re
from datetime import timedelta
from unittest.mock import patch

import pytest
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import OperationalError
from django.urls import reverse
from django.utils import translation
from PIL import Image

from accessions.days import laboratory_date, laboratory_today
from accessions.specimens import CONFLICT
from accessions.tests.language_fixtures import (
    CHOSEN,
    in_words,
    left_in_english,
    main_part,
    shown,
    texts,
)
from accessions.tests.order_fixtures import place
from attachments import inspection
from attachments.forms import AttachmentsField
from attachments.models import Attachment
from attachments.tests.conftest import PDF, image_bytes, ooxml_bytes
from core.forms import REASON_HELP, TOO_LONG
from referrals import services
from referrals.models import Referral
from referrals.views import ACTIONS, UNAVAILABLE
from reports.tests.conftest import finish, release
from reports.tests.test_amendments import amend
from results.tests.conftest import enter

from .conftest import DATA, NAME, NUMBER, TRACKING, assign, receive_file, ship, shown_now
from .test_referrals import VALUE, edit, withdraw

pytest_plugins = ["accessions.tests.language_fixtures"]
pytestmark = pytest.mark.django_db

EVERY = ["en", *CHOSEN]
LAB = "<b>Harbor</b> {2} (3)"
SAFE = "&lt;b&gt;Harbor&lt;/b&gt; {2} (3)"
REASON = "Read again (note 2)."
DIALOG = {"X-VR-Form": "1", "HX-Request": "true"}
NOTHING_BLANK = "This field is required."
NOTICES = {
    "withdraw": "Only supervisors will be able to download this report. Result entry waits for a "
    "replacement. Staff must check every saved line again.",
    "receive": "The earlier version stays in the history. Check every saved line against the "
    "replacement before marking the order complete again.",
}


def own_words(code, text, context=None):
    """`text` in the language `code`, which must have words of its own for it."""
    own = in_words(code, text, context)
    assert (own == text) is (code == "en"), f"{code}: {text!r}"
    return own


def read(markup):
    """What a reader gets of `markup`: the tags add no space of their own."""
    return html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", markup))).strip()


def url(action, order):
    return reverse(f"referrals:{action}", args=[order.pk])


def in_the_language(page, code):
    tag, body = main_part(page)
    assert page.status_code == 200
    assert (f'lang="{code}"' in tag) is (code != "en") and 'lang="en"' not in tag + body
    return body


def entries_of(body):
    """Each entry of the History panel, oldest first: its title and the lines under it."""
    history = body[body.index('id="history-heading"') :].split("</ol>")[0]
    found = []
    for entry in history.split('<li class="vr-history-item"')[1:]:
        title = re.search(r'<span class="vr-timeline-title">(.*?)</span>', entry, re.S)[1]
        found.append((read(title), [read(x) for x in re.findall(r"<div>(.*?)</div>", entry, re.S)]))
    return found[::-1]


def upload(name="sample.txt", data=DATA):
    return SimpleUploadedFile(name, data)


def receipt(order, **given):
    return {
        "shown": shown_now(order),
        "received_on": laboratory_today().isoformat(),
        "outside_accession": NUMBER,
        "confirmed": "on",
        "files": upload(),
        **given,
    }


def errors_of(page, field, code):
    """The messages for `field`, or those above the form for None, which the page shows."""
    form = page.context["form"]
    with translation.override(code):  # the form is read again here, after the answer
        errors = [str(e) for e in (form.errors[field] if field else form.non_field_errors())]
    body = shown(in_the_language(page, code))
    assert errors and all(shown(html.escape(error)) in body for error in errors), errors
    return errors


@pytest.fixture
def named(sup, outside):
    return edit(sup, outside, name=LAB)


@pytest.mark.parametrize("code", EVERY)
def test_a_new_referral_names_its_facts(cs, second, named, read_in, code):
    row = assign(cs, second, named)
    page = read_in(code, cs).get(url("detail", second))
    body = in_the_language(page, code)
    wanted = {
        own_words(code, text, context)
        for text, context in (
            ("Referral", None),
            ("Original order", None),
            ("Referral laboratory", None),
            ("Referral recorded", None),
            ("Shipping date", None),
            ("Tracking number", None),
            ("Report due", None),
            ("Correct referral", None),
            ("Record shipment", None),
            ("Not shipped", "send-out"),
            ("Accession", None),
            ("History", None),
            ("Send-outs", None),
        )
    }
    assert wanted <= texts(body), wanted - texts(body)
    assert own_words(code, "Revision %(number)s") % {"number": 1} in texts(body)
    # Records are set apart, so that they keep their order right to left, and never markup.
    text = own_words(code, "{test} on {specimen}")
    specimen = f'<span class="vr-id-text">{second.specimen.code}</span>'
    heading = text.format(test=f"<bdi>{second.test_name}</bdi>", specimen=specimen)
    assert f'<h1 class="vr-page-title">{heading}</h1>' in body
    title = re.search(r"<title>(.*?)</title>", page.content.decode(), re.S)[1]
    plain = text.format(test=second.test_name, specimen=second.specimen.code)
    assert re.sub("[\u2066\u2069]", "", title).startswith(f"{plain} · ")
    assert ("\u2066" in title) is (code in ("ar", "ur"))
    code_name = f'<span class="vr-id-text">{second.test_code}</span>'
    order_page = reverse("accessions:order-detail", args=[second.pk])
    assert f'<a href="{order_page}">{text.format(test=code_name, specimen=specimen)}</a>' in body
    assert f"<bdi>{SAFE}</bdi></a>" in body and "<b>Harbor" not in body
    assert entries_of(body) == [
        (
            own_words(code, "{event} · revision {number}").format(
                event=own_words(code, "Order referred"), number=row.number
            ),
            [f"{LAB} ({named.code})"],
        )
    ]


@pytest.mark.parametrize("code", EVERY)
def test_the_history_names_each_step(cs, sup, tech, second, named, read_in, code):
    assign(cs, second, named)
    ship(cs, second)
    ship(cs, second, tracking_number="DEMO (7)", reason=REASON)
    first = receive_file(cs, second)
    enter(tech, second, VALUE)
    withdraw(sup, second, first)
    receive_file(cs, second, b"Second copy", outside_accession="OUT {8}", reason=REASON)
    today = laboratory_today().isoformat()
    body = in_the_language(read_in(code, sup).get(url("detail", second)), code)

    def title(event, number):
        text = own_words(code, "{event} · revision {number}")
        return text.format(event=own_words(code, event), number=number)

    def words(text, context=None, **values):
        return read(own_words(code, text, context) % values)

    day = '<time datetime="%(day)s">%(day)s</time>'
    tag = '<span class="vr-id vr-id-wrap">%(number)s</span>'

    def sent(number):
        shipped = words(f"Shipped {day}", "send-out", day=today)
        tracking = words(f"Tracking {tag}", "send-out", number=number)
        return f"{LAB} ({named.code}) · {shipped} · {tracking}"

    def back(number):
        received = words(f"Received {day}", "outside report", day=today)
        confirmed = own_words(code, "The recorder confirmed the report belongs to this order.")
        return f"{received} · {words(f'Outside accession {tag}', number=number)}. {confirmed}"

    line = own_words(code, "{line} revision {number}").format(line="RESULT", number=1)
    if code in ("ar", "ur"):
        line = line.replace("RESULT", "\u2066RESULT\u2069")
    assert entries_of(body) == [
        (title("Order referred", 1), [f"{LAB} ({named.code})"]),
        (title("Shipment recorded", 2), [sent(TRACKING)]),
        (title("Referral corrected", 3), [sent("DEMO (7)")]),
        (
            title("Report received", 4),
            [
                sent("DEMO (7)"),
                back(NUMBER),
                words("Download withdrawn report from revision %(number)s", number=4),
                words("Used for %(uses)s.", uses=line),
            ],
        ),
        (title("Report withdrawn", 4), []),
        (
            title("Report replaced", 5),
            [
                sent("DEMO (7)"),
                back("OUT {8}"),
                words("Download report from revision %(number)s", number=5),
            ],
        ),
    ]
    assert f"<bdi>{REASON}</bdi>" in body and "<bdi>Wrong file</bdi>" in body
    wanted = {
        own_words(code, text)
        for text in (
            "Returned report",
            "Date report received",
            "Referral laboratory’s accession number",
            "Staff only",
            "Download returned report",
            "Replace report",
            "Withdraw report",
            "Order results",
        )
    }
    assert wanted <= texts(body), wanted - texts(body)


@pytest.mark.parametrize("code", EVERY)
def test_a_withdrawn_a_reviewed_and_an_amended_report(
    cs, sup, tech, second, order, received, accession, reviewer, read_in, code
):
    client, page = read_in(code, sup), url("detail", second)
    withdraw(sup, second, received)
    body = in_the_language(client.get(page), code)
    assert own_words(code, "Record a replacement before entering results.") in texts(body)
    receive_file(cs, second, reason=REASON)
    finish(second, tech, reviewer, values=VALUE)
    body = in_the_language(client.get(page), code)
    kept = (
        "The review keeps this report. To correct released results, reopen the whole order in an "
        "amendment."
    )
    assert own_words(code, kept) in texts(body)
    review = own_words(code, "review {number}").format(number=1)
    assert review in read(body[body.index('id="history-heading"') :])
    with patch("referrals.services.correction_of") as correction:
        correction.return_value.components = []
        body = in_the_language(client.get(page), code)
    assert {own_words(code, "Amendment"), own_words(code, services.ALL_LINES)} <= texts(body)


def test_an_amendment_of_every_line_offers_a_replacement(
    cs, sup, tech, second, received, accession, reviewer, read_in
):
    """No refusal is drawn where there is none: the catalogue's header stands for no words."""
    finish(second, tech, reviewer, values=VALUE)
    release(reviewer, accession)
    amend(sup, accession, second.results.get())
    body = in_the_language(read_in("ar", cs).get(url("detail", second)), "ar")
    assert url("receive", second) in body and "Project-Id-Version" not in body
    assert own_words("ar", "Amendment") not in texts(body)


@pytest.mark.parametrize("code", CHOSEN)
def test_a_demonstration_specimen_says_so(cs, tech, add, titre, outside, read_in, code):
    order = place(tech, add(decision="accepted", is_demonstration=True), titre)[0]
    client = read_in(code, cs)
    mark = own_words(code, "(demonstration)")
    pages = [client.get(url("refer", order))]
    assign(cs, order, outside)
    pages.append(client.get(url("detail", order)))
    for page in pages:
        body = in_the_language(page, code)
        assert f'<span class="vr-id-text">{order.specimen.code}</span> {mark}' in body
        assert "(demonstration)" not in body
        assert "(demonstration)" not in page.context["page_title"]


def drawn_forms(cs, sup, second, outside):
    """The state and the form of each action, first entry and correction: (action, title, user)."""
    yield "refer", "Refer order", cs
    row = assign(cs, second, outside)
    yield "refer", "Correct referral", cs
    yield "ship", "Record shipment", cs
    ship(cs, second)
    yield "ship", "Correct shipment", cs
    yield "receive", "Record report", cs
    row = receive_file(cs, second)
    yield "receive", "Replace report", cs
    yield "withdraw", "Withdraw report", sup
    assert row.received_on


LABELS = {
    "refer": ("Referral laboratory", "Choose a laboratory"),
    "ship": ("Shipping date", "Tracking number"),
    "receive": (
        "Date report received",
        "Referral laboratory’s accession number",
        "Returned report",
        "Choose one report. Only staff can read it.",
        "I checked that this report belongs to this order.",
    ),
    "withdraw": ("Reason for withdrawal", REASON_HELP, NOTICES["withdraw"]),
}
CORRECTING = {
    "Correct referral": ("Reason for correction", REASON_HELP),
    "Correct shipment": ("Reason for correction", REASON_HELP),
    "Replace report": (
        "Reason for correction",
        "Referral laboratory",
        "Keep the recorded laboratory",
        "Shipping date",
        "Tracking number",
        NOTICES["receive"],
    ),
}


@pytest.mark.parametrize("code", EVERY)
def test_each_form_is_in_the_persons_language(cs, sup, second, outside, read_in, code):
    for action, name, user in drawn_forms(cs, sup, second, outside):
        page = read_in(code, user).get(url(action, second))
        body = in_the_language(page, code)
        title = own_words(code, name)
        assert f"<title>{title} · " in page.content.decode(), name
        assert re.search(rf"<h1[^>]*>\s*{re.escape(title)}\s*</h1>", body), name
        assert re.search(rf'<button[^>]*type="submit"[^>]*>\s*{re.escape(title)}', body), name
        wanted = {own_words(code, x) for x in (*LABELS[action], *CORRECTING.get(name, ()))}
        assert wanted <= texts(body), (name, wanted - texts(body))
        line = own_words(
            code,
            "<bdi>%(test)s</bdi> (%(code)s) on specimen %(specimen)s, accession %(accession)s.",
        ) % {
            "test": second.test_name,
            "code": second.test_code,
            "specimen": second.specimen.code,
            "accession": second.accession.number,
        }
        assert read(line) in read(body), name


def test_no_english_is_left_on_the_page_or_a_form(cs, sup, second, outside, read_in):
    records = {
        NAME,
        outside.code,
        NUMBER,
        TRACKING,
        second.test_name,
        second.test_code,
        "*",
        "(",
        ")",
    }
    records |= {"10.0 MB", "{size} bytes", "{size} KB", "{size} MB"}  # units some languages keep
    records |= {second.accession.number, second.specimen.code, str(outside), sup.get_full_name()}
    records |= {cs.get_full_name(), sup.username, cs.username}

    def check(action, user):
        path = url(action, second)
        english = main_part(read_in("en", user).get(path))[1]
        for code in CHOSEN:
            own = main_part(read_in(code, user).get(path))[1]
            same = {"Corrections"} if code == "fr" else set()  # French spells it as English does
            assert not left_in_english(english, own, records | same), (code, action)

    for action, name, user in drawn_forms(cs, sup, second, outside):
        check(action, user)
        if not name.startswith("Refer "):
            check("detail", user)


@pytest.mark.parametrize("code", EVERY)
def test_what_a_referral_and_a_shipment_are_refused_for(cs, sup, second, outside, read_in, code):
    client = read_in(code, cs)
    lab = f"{outside.pk}.{outside.revision}"

    def refused(action, field, message, **given):
        page = client.post(url(action, second), {"shown": shown_now(second), **given})
        assert errors_of(page, field, code) == [own_words(code, message)], (action, given)
        return page

    refused("refer", "laboratory", NOTHING_BLANK)
    unknown = "Choose an active laboratory from the current list."
    refused("refer", "laboratory", unknown, laboratory=f"{outside.pk}.99")
    refused("refer", None, services.STALE, laboratory=lab, shown="0")
    refused("refer", None, services.STALE, laboratory=lab, shown="")
    assign(cs, second, outside)
    page = client.get(url("refer", second))
    assert page.status_code == 200
    same = "The referral already names this laboratory."
    refused("refer", None, same, laboratory=lab, reason=REASON)
    refused("refer", "reason", NOTHING_BLANK, laboratory=lab)

    received = laboratory_date(second.accession.received_at)
    day = laboratory_today()
    outside_range = "Use a date from the accession’s receipt to today."
    for given in (received - timedelta(days=1), day + timedelta(days=1)):
        page = refused(
            "ship", "shipped_on", outside_range, shipped_on=given.isoformat(), tracking_number="T 1"
        )
        assert 'value="T 1"' in main_part(page)[1]
    ship(cs, second)
    unchanged = "The shipment details have not changed."
    given = {"shipped_on": day.isoformat(), "tracking_number": TRACKING, "reason": REASON}
    refused("ship", None, unchanged, **given)
    page = client.post(
        url("ship", second),
        {"shown": shown_now(second), **given, "reason": "\r\n".join(["x" * 199] * 10)},
    )
    with translation.override(code):
        limit = str(TOO_LONG % {"limit_value": 2000, "show_value": 2008})
    assert errors_of(page, "reason", code) == [limit] and ("Ensure" in limit) is (code == "en")
    assert Referral.objects.filter(order=second).count() == 2


@pytest.mark.parametrize("code", EVERY)
def test_what_a_report_is_refused_for(cs, sup, second, shipped, read_in, code):
    client = read_in(code, cs)

    def refused(field, message, **given):
        page = client.post(url("receive", second), receipt(second, **given))
        assert errors_of(page, field, code) == [own_words(code, message)], given

    early = (laboratory_today() - timedelta(days=1)).isoformat()
    refused("received_on", "Use a date from the shipping date to today.", received_on=early)
    refused("confirmed", NOTHING_BLANK, confirmed="")
    unclear = "Confirm that the selected file belongs to this order."
    refused("confirmed", unclear, confirmed=["on", "on"])
    refused("files", NOTHING_BLANK, files=[])
    for count in (2, 6):  # more than one, and more than any upload may have
        refused("files", "Choose exactly one report.", files=[upload()] * count)
    refused(None, services.STALE, shown="0")
    assert not Attachment.objects.exists()

    assert client.post(url("receive", second), receipt(second)).status_code == 302
    given = {
        "reason": REASON,
        "shipped_on": shipped.shipped_on.isoformat(),
        "tracking_number": TRACKING,
    }
    refused(None, "The report and its details have not changed.", **given)
    client = read_in(code, sup)
    page = client.post(url("withdraw", second), {"shown": shown_now(second), "reason": REASON})
    assert errors_of(page, None, code) == [own_words(code, services.STALE)]  # no source_id


@pytest.mark.parametrize("code", ["en", "ar"])
def test_what_the_service_refuses_about_a_file_is_on_its_field(
    cs, second, shipped, read_in, code, monkeypatch
):
    text = "%(name)s: the file is empty."

    def refuse(**values):
        raise ValidationError({"files": ValidationError(text, params={"name": "a (1).txt"})})

    drawn, _service, *titles = ACTIONS["receive"]
    monkeypatch.setitem(ACTIONS, "receive", (drawn, refuse, *titles))
    page = read_in(code, cs).post(url("receive", second), receipt(second))
    named = "a (1).txt" if code == "en" else "\u2066a (1).txt\u2069"
    assert errors_of(page, "files", code) == [own_words(code, text) % {"name": named}]


def unreadable():
    """Each file the server refuses by its content, with the sentence and what that names."""
    kinds = {"types": inspection.ALLOWED_TEXT}
    frames = {"count": inspection.MAX_FRAMES}
    return [
        ("run (1).exe", b"MZ", "this type of file is not accepted. Use %(types)s.", kinds),
        ("empty.txt", b"", "the file is empty.", {}),
        ("large.txt", b"x" * 3000, "the file is larger than %(limit)s.", {"limit": "2 KB"}),
        ("a.pdf", b"text", "this is not a PDF file.", {}),
        ("b.pdf", PDF[:20], "the PDF file is incomplete or not a document.", {}),
        (
            "c.webp",
            b"text",
            "this is not a %(format)s image, or it is damaged.",
            {"format": "WebP"},
        ),
        ("wide.png", None, "the image is too large in pixels.", {}),
        ("pages.gif", None, "an image may have at most %(count)s pages or frames.", frames),
        ("page.txt", b"<html></html>", "web page or markup content is not accepted.", {}),
        ("d.txt", b"\x00", "this is not a text file.", {}),
        ("e.csv", b"\x00", "this is not a CSV file.", {}),
        ("f.docx", b"text", "this is not a Word document.", {}),
        ("g.xlsx", b"text", "this is not an Excel workbook.", {}),
        ("h.docx", b"PK\x03\x04", "this is not a Word document, or it is damaged.", {}),
        ("i.xlsx", b"PK\x03\x04", "this is not an Excel workbook, or it is damaged.", {}),
        (
            "j.docx",
            ooxml_bytes(extra=["word/vbaProject.bin"]),
            "documents with macros are not accepted.",
            {},
        ),
        ("k.docx", None, "the document is too complex or protected.", {}),
    ]


@pytest.mark.parametrize("code", EVERY)
def test_why_a_file_is_refused(settings, cs, second, shipped, read_in, code):
    settings.ATTACHMENT_MAX_FILE_BYTES = 2048
    client = read_in(code, cs)
    again = own_words(code, "Choose the files again: a browser cannot keep them after an error.")
    small = image_bytes("PNG", size=(4, 4))
    for name, data, sentence, values in unreadable():
        patched = {}
        if name == "wide.png":
            data, patched = small, {"MAX_SIDE": 2}
        elif name == "pages.gif":
            data, patched = two_frames(), {"MAX_FRAMES": 1}
            values = {"count": 1}
        elif name == "k.docx":
            data, patched = ooxml_bytes(), {"OOXML_MAX_PARTS": 1}
        with patch.multiple(inspection, **patched) if patched else patch.dict({}):
            page = client.post(url("receive", second), receipt(second, files=upload(name, data)))
        with translation.override(code):
            said = {
                key: translation.gettext(value) if key == "types" else value
                for key, value in values.items()
            }
            if "limit" in said:
                said["limit"] = translation.gettext("%(size)s KB") % {"size": 2}
        file = f"\u2066{name}\u2069" if code in ("ar", "ur") else name
        text = own_words(code, "%(name)s: " + sentence)
        assert errors_of(page, "files", code) == [text % {"name": file, **said}, again], name
    assert not Attachment.objects.exists()


def two_frames():
    out = io.BytesIO()
    first, other = Image.new("RGB", (4, 4), "white"), Image.new("RGB", (4, 4), "black")
    first.save(out, format="GIF", save_all=True, append_images=[other])
    return out.getvalue()


@pytest.mark.parametrize("code", EVERY)
def test_a_large_or_a_missing_file_is_named_in_the_persons_language(
    settings, cs, second, shipped, read_in, code
):
    client = read_in(code, cs)
    settings.ATTACHMENT_MAX_ENTRY_BYTES = 1024
    page = client.post(url("receive", second), receipt(second, files=upload(data=b"x" * 3072)))
    with translation.override(code):
        total, limit = (translation.gettext("%(size)s KB") % {"size": n} for n in (3, 1))
    text = own_words(
        code,
        "The files add up to %(total)s; the limit is %(limit)s at a time. Choose the files again.",
    )
    assert errors_of(page, "files", code) == [text % {"total": total, "limit": limit}]
    given = receipt(second, **{"files-previous": ["scan (1).txt", "b.txt"]})
    page = client.post(url("receive", second), given)
    text = own_words(
        code, "Choose these files again or confirm you want to leave them out: %(names)s."
    )
    names = "scan (1).txt, b.txt"
    if code in ("ar", "ur"):
        names = f"\u2066{names}\u2069"
    assert errors_of(page, "files", code) == [text % {"names": names}]


def test_other_upload_forms_keep_their_refusals_in_english():
    """Their pages are in English still: the sentence and what it names, in any language."""
    field = AttachmentsField()
    with translation.override("fr"):
        for name, data in (("run.exe", b"MZ"), ("a.png", b"x"), ("b.csv", b"\x00")):
            with pytest.raises(ValidationError) as refused:
                field.clean([upload(name, data)])
            english = refused.value.messages
            with translation.override("en"), pytest.raises(ValidationError) as again:
                field.clean([upload(name, data)])
            assert english == again.value.messages and english[0].startswith(f"{name}: this ")


@pytest.mark.parametrize("code", EVERY)
def test_a_changed_laboratory_and_a_save_at_the_same_moment(cs, second, outside, read_in, code):
    client = read_in(code, cs)
    given = {"shown": shown_now(second), "laboratory": f"{outside.pk}.{outside.revision}"}
    form, _service, *titles = ACTIONS["refer"]
    for error, message in (
        (ValidationError(services.LAB_CHANGED), services.LAB_CHANGED),
        (OperationalError(), CONFLICT),
    ):

        def fail(error=error, **_given):
            raise error

        with (
            patch.dict(ACTIONS, refer=(form, fail, *titles)),
            patch("referrals.views.is_conflict", return_value=True),
        ):
            page = client.post(url("refer", second), given)
        assert errors_of(page, None, code) == [own_words(code, message)]


@pytest.mark.parametrize("code", EVERY)
def test_a_save_is_confirmed_on_the_referrals_page(cs, second, outside, read_in, code):
    client = read_in(code, cs)
    given = {"shown": shown_now(second), "laboratory": f"{outside.pk}.{outside.revision}"}
    page = client.post(url("refer", second), given, follow=True)
    assert own_words(code, "Referral updated.") in shown(in_the_language(page, code))


def test_an_action_that_is_not_offered_says_so_in_the_language_of_the_page(
    cs, second, outside, read_in
):
    client = read_in("fr", cs)
    page = client.get(url("ship", second), follow=True)  # the order's own page is in English
    tag, body = main_part(page)
    assert 'lang="en"' in tag and UNAVAILABLE in shown(body)
    assign(cs, second, outside)
    page = client.get(url("receive", second), follow=True)
    assert own_words("fr", UNAVAILABLE) in shown(in_the_language(page, "fr"))


def test_the_dialog_and_an_option_right_to_left(cs, second, outside, read_in):
    body = read_in("ar", cs).get(url("refer", second), headers=DIALOG).content.decode()
    assert re.search(r'<section lang="ar"[^>]* data-vr-form-page', body)
    assert f">\u2066{outside}\u2069</option>" in body
    body = read_in("fr", cs).get(url("refer", second), headers=DIALOG).content.decode()
    assert f">{outside}</option>" in body


def test_who_may_read_and_change_a_referral_in_any_language(
    cs, sup, tech, second, received, clinic, make_user, read_in
):
    withdraw(sup, second, received)
    download = reverse("attachments:download", args=[Attachment.objects.get().pk])
    for user, changes, reads in ((sup, True, True), (cs, True, False), (tech, False, False)):
        body = in_the_language(read_in("fr", user).get(url("detail", second)), "fr")
        assert (url("receive", second) in body) is changes, user
        assert (download in body) is reads, user
    client = read_in("fr", make_user("viewer", client=clinic))
    assert client.get(url("detail", second)).status_code == 403
