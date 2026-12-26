"""A request's staff page in the person's language (core.language): what was submitted, what arrived
and its history are worded in the reader's language, while records stay as entered and the receipt
keeps its differences in English. Receive request is still in English."""

import re
from dataclasses import replace

import pytest
from django.urls import reverse
from django.utils import translation

from accessions.tests.language_fixtures import (
    CHOSEN,
    in_words,
    left_in_english,
    main_part,
    shown,
    texts,
)
from animals.models import Animal
from catalog.panels import create_panel
from submissions import comparison
from submissions.choices import Choices
from submissions.declarations import AnimalLine, SpecimenLine
from submissions.models import Receipt

pytest_plugins = ["accessions.tests.language_fixtures"]
pytestmark = pytest.mark.django_db

REASON = "Second animal in the box."
CHANGED = [
    ["Site", "Main clinic (MAIN)", ""],
    ["Reference", "RX-121", "RX-122"],
    ["Animal 1, specimen 1", "Serum (SERUM) × 1", "Serum (SERUM) × 3"],
    ["Animal 2", "", "Aster · Dog (DOG) · Ear tag · EX 22"],
    ["Animal 2, specimen 2", "", "Serum (SERUM) × 1"],
    [
        "Animal 2, specimen 2, requests",
        "",
        "Panel · Package (PK) · Chemistry panel (CHEM) v1 (CHEM v4)",
    ],
    ["Animal 1, name on matched record", "Hazel", "Cedar"],
    ["Animal 1, identifier on matched record", "ABC-22", "No match"],
]


def page_of(client, record, name="detail"):
    return client.get(reverse(f"submissions:{name}", args=[record.pk]))


def rows(body):
    """The differences History lists: [what, before, after]."""
    table = re.search(r'<table class="table vr-table vr-history-changes">.*?</table>', body, re.S)
    return [
        [shown(cell).strip() for cell in re.findall(r"<t[hd][ >].*?</t[hd]>", row, re.S)]
        for row in re.findall(r"<tr>.*?</tr>", table.group(0), re.S)
    ]


@pytest.fixture
def received(submit, receive, cs, sup, chem, dog, clinic, actual):
    """A request received with every kind of difference, by someone who reads French."""
    create_panel(actor=sup, code="PK", name="Package", tests=[chem], species=[dog])
    known = Animal.objects.create(client=clinic, number="AN-000908", species=dog, name="Cedar")
    record = submit()
    options = Choices(cs, record)
    first = actual.animals[0]
    match = next(iter(options.matches(first.species, known.number)))
    item = first.specimens[0]
    panel = next(k for k in options.offer(first.species, item.specimen_type) if k[:5] == "panel")
    first = replace(first, match=match, specimens=(replace(item, containers=3),))
    second = SpecimenLine("s2", item.specimen_type, 1, (panel,), coolant="none")
    second = AnimalLine("a2", "Aster", first.species, (second,), "ear_tag", "EX 22")
    data = replace(actual, reference="RX-122", site="", animals=(first, second))
    with translation.override("fr"):
        receive(record, data, reason=REASON)
    return record


def test_a_receipt_keeps_its_differences_in_english_whoever_receives(received):
    assert Receipt.objects.get().differences == CHANGED


def test_every_text_of_the_page_changes_or_is_a_record(received, cs, read_in):
    english = page_of(read_in("en", cs), received)
    tag, body = main_part(english)
    assert "lang=" not in tag and 'lang="' not in body
    assert rows(body) == [
        ["Field", "Was", "Now"],
        *([what, was or "blank", now or "blank"] for what, was, now in CHANGED),
    ]
    arabic = page_of(read_in("ar", cs), received)
    tag, own = main_part(arabic)
    assert 'lang="ar"' in tag and 'lang="en"' not in own
    receipt = Receipt.objects.get()
    records = {received.number, received.organization, received.site_name, received.sender}
    records |= {receipt.receiver, receipt.accession.number, REASON, "RX-121", "RX-122"}
    records |= {"ABC-22", "EX 22", "Hazel", "Cedar", "Chemistry panel", "Package", "Serum", "Dog"}
    records |= {"CHEM", "PK", "SERUM", "DOG", "v1", "v4", "AN-000908"}
    for animal in receipt.actual["animals"]:
        records |= {animal["number"], *(item["code"] for item in animal["specimens"])}
    records |= {cell for _what, *cells in CHANGED[:3] for cell in cells}
    records |= {"· Serum", "(PDF)"}
    kept = left_in_english(body, own, records)
    assert not kept, f"still in English {sorted(kept)}"
    for name in ("submission", "receipt", "accession"):
        assert english.context[name] == arabic.context[name]


@pytest.mark.parametrize("code", ["en", *CHOSEN])
def test_the_differences_in_each_language(received, cs, read_in, code):
    def own(text, context=None, **values):
        words = in_words(code, text, context)
        same = {"fr": {"Site"}}.get(code, ())
        assert (words == text) is (code == "en" or text in same), f"{code}: {text!r}"
        return words % values if values else words

    first, second = {"animal": "1", "specimen": "1"}, {"animal": "2", "specimen": "2"}
    blank = own("blank", "history")
    tag = own("Ear tag", "identifier scheme")
    # "Panel" is written the same in some of the languages.
    panel = in_words(code, "Panel · %(name)s · %(members)s", "request line") % {
        "name": "Package (PK)",
        "members": "Chemistry panel (CHEM)",
    }
    animal = in_words(code, "Animal %(number)s") % {"number": "2"}
    body = main_part(page_of(read_in(code, cs), received))[1]
    assert rows(body) == [
        [own("Field", "history"), own("Was", "history"), own("Now", "history")],
        [own("Site"), "Main clinic (MAIN)", blank],
        [own("Reference"), "RX-121", "RX-122"],
        [
            own("Animal %(animal)s, specimen %(specimen)s", **first),
            "Serum (SERUM) × 1",
            "Serum (SERUM) × 3",
        ],
        [animal, blank, f"Aster · Dog (DOG) · {tag} · EX 22"],
        [own("Animal %(animal)s, specimen %(specimen)s", **second), blank, "Serum (SERUM) × 1"],
        [
            own("Animal %(animal)s, specimen %(specimen)s, requests", **second),
            blank,
            f"{panel} v1 (CHEM v4)",
        ],
        [own("Animal %(number)s, name on matched record", number="1"), "Hazel", "Cedar"],
        [
            own("Animal %(number)s, identifier on matched record", number="1"),
            "ABC-22",
            own("No match"),
        ],
    ]
    assert f'{tag} · <span class="vr-id-text">EX 22</span></td>' in body  # keeps its order
    assert f'<span class="vr-history-label">{own("Reason")}</span> <bdi>{REASON}</bdi>' in body


@pytest.mark.parametrize("code", ["en", *CHOSEN])
def test_the_words_around_the_records(submit, received, cs, read_in, code):
    client = read_in(code, cs)
    found = texts(main_part(page_of(client, received))[1])
    for text in ("Submission requests", "Request details", "As submitted", "At receipt"):
        assert in_words(code, text) in found, text
    for text in ("Accession opened", "Request submitted", "History", "Newest first"):
        assert in_words(code, text) in found, text
    assert in_words(code, "Received", "request status") in found
    assert in_words(code, "Receive request") not in found  # it has been received

    waiting = texts(main_part(page_of(client, submit()))[1])
    assert in_words(code, "Waiting for receipt", "request status") in waiting
    assert in_words(code, "Receive request") in waiting
    assert in_words(code, "At receipt") not in waiting


def test_markup_in_a_name_is_escaped_in_the_differences(submit, receive, actual, cs, read_in):
    animal = replace(actual.animals[0], name="<b>Rex</b>", identifier="A&B <1>")
    record = submit()
    receive(record, replace(actual, animals=(animal,)), reason=REASON)
    ((_what, _before, after),) = Receipt.objects.get().differences
    assert after == "<b>Rex</b> · Dog (DOG) · Client's own number · A&B <1>"
    body = main_part(page_of(read_in("fr", cs), record))[1]
    assert "&lt;b&gt;Rex&lt;/b&gt; · Dog (DOG)" in body and "<b>Rex" not in body
    assert '<span class="vr-id-text">A&amp;B &lt;1&gt;</span>' in body


def test_rows_a_later_comparison_words_otherwise_are_shown_as_stored(
    received, cs, read_in, monkeypatch
):
    """The page never states a difference the receipt did not record."""
    monkeypatch.setattr(comparison, "_offering", lambda item: "other words")
    body = main_part(page_of(read_in("es", cs), received))[1]
    blank = in_words("es", "blank", "history")
    assert rows(body)[1:] == [[what, was or blank, now or blank] for what, was, now in CHANGED]


def test_what_arrived_names_the_laboratorys_records_for_staff_alone(received, cs, sender, read_in):
    code = Receipt.objects.get().accession.specimens.first().code
    body = main_part(page_of(read_in("ar", cs), received))[1]
    assert re.search(rf'<a class="vr-id flex-shrink-0" href="[^"]+">{code}</a>', body)
    assert '<span class="vr-id">AN-000908</span>' in body
    portal = read_in("ar", sender).get(reverse("portal_submissions:detail", args=[received.pk]))
    html = portal.content.decode()
    assert portal.status_code == 200 and not portal.context["received"]
    assert not portal.context["changes"]
    for text in (code, "AN-000908", REASON, "Aster", in_words("ar", "At receipt")):
        assert text not in html, text


def test_receive_request_is_still_in_english_and_a_received_one_says_so_in_the_persons_language(
    submit, received, cs, read_in
):
    client = read_in("fr", cs)
    tag, body = main_part(page_of(client, submit(), "receive"))
    assert 'lang="en"' in tag
    assert {"Submission requests", "Animal name", "Requested work", "Animal 1 · Hazel"} <= texts(
        body
    )
    again = client.get(reverse("submissions:receive", args=[received.pk]), follow=True)
    assert again.redirect_chain[-1][0] == reverse("submissions:detail", args=[received.pk])
    tag, body = main_part(again)
    assert 'lang="fr"' in tag
    assert in_words("fr", "This request has already been received.") in shown(body)


def test_the_page_keeps_its_readers_in_every_language(received, make_user, sender, read_in):
    for user in (sender, make_user("bench", "technologist")):
        assert page_of(read_in("fr", user), received).status_code == 403
