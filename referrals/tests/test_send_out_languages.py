"""Send-outs in the person's language (core.language): its columns, filters, stages, due dates,
messages and each row's signalment tags are translated, while organizations, laboratories, animals,
species, breeds, tests and identifiers stay as entered. The order's own page is still in English."""

from datetime import timedelta
from unittest.mock import patch

import pytest
from django.urls import reverse
from django.utils import translation

from accessions.days import laboratory_today
from accessions.models import Accession
from accessions.tests.language_fixtures import (
    CHOSEN,
    in_words,
    left_in_english,
    main_part,
    shown,
    texts,
)
from accessions.tests.order_fixtures import cancel, place
from accessions.wording import SEX_NAMES, worded_age
from referrals.forms import SendOutFilter
from reports.tests.subject_examples import GROUP_NAME, POOL, group_specimen, pooled_order

from .conftest import NAME, assign, receive_file, ship
from .test_referrals import edit, withdraw

pytest_plugins = ["accessions.tests.language_fixtures", "accessions.tests.pool_fixtures"]

URL = reverse("referrals:list")
STAGES = {
    "unshipped": ("Not shipped", "send-out"),
    "waiting": ("Waiting for a report", None),
    "received": ("Report received", None),
    "withdrawn": ("Report withdrawn", None),
    "cancelled": ("Cancelled", "send-out"),
}


def own_words(code, text, context=None):
    """`text` in the language `code`, which must have words of its own for it."""
    own = in_words(code, text, context)
    assert (own == text) is (code == "en"), f"{code}: {text!r}"
    return own


def cells(page):
    body = main_part(page)[1]
    return body[body.index("<tbody>") : body.index("</tbody>")]


@pytest.fixture
def deadline(sup, outside):
    """The register gives a report no days: one shipped today is overdue from tomorrow."""
    return edit(sup, outside, deadline_days=0)


@pytest.mark.parametrize("code", CHOSEN)
def test_the_filters_are_worded_in_every_language(code):
    show = SendOutFilter.base_fields["state"]
    laboratory = SendOutFilter.base_fields["laboratory"]
    marked = [show.label, *(label for _value, label in show.choices)]
    marked += [laboratory.label, laboratory.empty_label]
    assert len(marked) == 9
    for word in marked:
        with translation.override("en"):
            english = str(word)
        with translation.override(code):
            assert str(word) != english, f"{code}: {english!r}"


@pytest.mark.django_db
def test_the_list_is_in_the_persons_language_with_records_as_entered(
    cs, second, shipped, subject, outside, clinic, farm, read_in
):
    """Every text of the English page either changes or is a record. The rows are the same."""
    Accession.objects.filter(pk=second.accession_id).update(owner=farm)
    english = read_in("en", cs).get(URL)
    tag, body = main_part(english)
    assert "lang=" not in tag and 'lang="' not in body
    assert {"Referral recorded", "Waiting for a report", "No deadline", "· Owner"} <= texts(body)
    spanish = read_in("es", cs).get(URL)
    tag, own = main_part(spanish)
    assert 'lang="es"' in tag and 'lang="en"' not in own
    assert "<title>Derivaciones · " in spanish.content.decode()
    records = {second.accession.number, second.specimen.code, second.test_code, second.test_name}
    records |= {clinic.name, farm.name, "Rex", subject.number, "Dog", "Beagle", NAME, str(outside)}
    kept = left_in_english(body, own, records)
    assert not kept, f"still in English {sorted(kept)}"
    for page in (english, spanish):
        assert [row.pk for row in page.context["page_obj"]] == [shipped.pk]


@pytest.mark.django_db
@pytest.mark.parametrize("code", ["en", *CHOSEN])
def test_the_columns_tags_and_an_overdue_report(cs, second, deadline, subject, read_in, code):
    assign(cs, second, deadline)
    ship(cs, second)
    client = read_in(code, cs)
    late = laboratory_today() + timedelta(days=3)
    with patch("referrals.views.laboratory_today", return_value=late):
        page = client.get(URL)
    body = main_part(page)[1]
    for text, context in (
        ("Accession", None),
        ("Specimen", None),
        ("Test", None),
        ("Laboratory", None),
        ("Status", None),
        ("Referral recorded", None),
        ("Shipped", "column"),
        ("Due", "column"),
        ("Report received", None),
    ):
        # "Status" is one word in Indonesian too.
        own = in_words(code, text, context)
        assert (own == text) is (code == "en" or (code, text) == ("id", "Status")), text
        assert f'data-vr-col-label="{own}"' in body, text
    row = shown(cells(page))
    with translation.override(code):
        overdue = translation.pgettext("due pill", "Overdue %(days)d d") % {"days": 3}
        words = [overdue, str(SEX_NAMES[subject.sex]), worded_age(subject.age)]
    assert (overdue == "Overdue 3 d") is (code == "en")
    for text in (*words, "Rex", "Beagle", NAME, second.accession.number, second.test_name):
        assert text in row, text
    link = own_words(code, "%(test)s on %(specimen)s") % {
        "test": second.test_code,
        "specimen": second.specimen.code,
    }
    assert f'<span class="visually-hidden"> {link}' in cells(page)


@pytest.mark.django_db
def test_each_stage_is_worded_in_every_language(cs, sup, second, outside, read_in):
    """The list and the referral a row opens. The order's own page names the stage in English."""

    def check(stage, query=None):
        text, context = STAGES[stage]
        for code in ("en", *CHOSEN):
            client = read_in(code, cs)
            row = cells(client.get(URL, query or {}))
            pill = row.split('<span class="vr-status', 1)[1].split("</svg>", 1)[1]
            assert pill.split("</span>", 1)[0].strip() == own_words(code, text, context), (
                code,
                stage,
            )
            stated = main_part(client.get(reverse("referrals:detail", args=[second.pk])))[1]
            assert own_words(code, text, context) in texts(stated), (code, stage)
        client = read_in("ar", cs)
        tag, body = main_part(client.get(reverse("accessions:order-detail", args=[second.pk])))
        assert 'lang="en"' in tag and text in texts(body), stage
        assert in_words("ar", text, context) not in texts(body), stage

    assign(cs, second, outside)
    check("unshipped")
    ship(cs, second)
    check("waiting")
    entry = receive_file(cs, second)
    check("received")
    withdraw(sup, second, entry)
    check("withdrawn")
    cancel(sup, second)
    check("cancelled", {"state": "cancelled"})


@pytest.mark.django_db
@pytest.mark.parametrize("code", ["en", *CHOSEN])
def test_a_referral_says_how_late_its_report_is(cs, second, deadline, read_in, code):
    assign(cs, second, deadline)
    ship(cs, second)
    late = laboratory_today() + timedelta(days=3)
    with patch("referrals.views.laboratory_today", return_value=late):
        page = read_in(code, cs).get(reverse("referrals:detail", args=[second.pk]))
    with translation.override(code):
        overdue = translation.pgettext("due pill", "Overdue %(days)d d") % {"days": 3}
    assert (overdue == "Overdue 3 d") is (code == "en") and overdue in texts(main_part(page)[1])


@pytest.mark.django_db
@pytest.mark.parametrize("code", CHOSEN)
def test_no_deadline_and_the_demonstration_mark(cs, tech, add, titre, outside, read_in, code):
    specimen = add(decision="accepted", is_demonstration=True)
    order = place(tech, specimen, titre)[0]
    assign(cs, order, outside)
    ship(cs, order)
    row = cells(read_in(code, cs).get(URL))
    assert f'<span class="vr-muted">{own_words(code, "No deadline")}</span>' in row
    assert f'<div class="vr-muted small">{own_words(code, "Demonstration")}</div>' in row
    assert f" {own_words(code, '(demonstration)')}</span></a>" in row


@pytest.mark.django_db
@pytest.mark.parametrize("code", CHOSEN)
def test_the_empty_refused_and_unmatched_states(cs, read_in, code):
    client = read_in(code, cs)
    refusal = "Correct the highlighted filter above. No orders are shown until it is valid."
    empty = (
        "To refer a test before entering results, open its order and choose Refer order. "
        "Cancelled orders are available under Show."
    )
    for query, wanted in (
        ({}, ("No send-outs yet", empty)),
        ({"q": "nothing"}, ("No send-outs match these filters",)),
        ({"state": "overdue"}, ("No send-outs match these filters",)),
        ({"q": "x" * 201}, (refusal,)),
        ({"state": "someday"}, (refusal,)),
        ({"laboratory": "0"}, (refusal,)),
    ):
        body = main_part(client.get(URL, query))[1]
        for text in wanted:
            assert own_words(code, text) in shown(body), (query, text)
    # The button is on an English page; the filter it names beside it is not.
    message = own_words(code, empty)
    assert "Refer order" in message and in_words(code, "Show") in message
    searched = own_words(code, "Accession, submitter, animal, test, laboratory or tracking number")
    assert f'placeholder="{searched}"' in body


@pytest.mark.django_db
@pytest.mark.parametrize("code", CHOSEN)
def test_the_chips_name_the_filters_and_they_still_narrow(
    cs, second, order, shipped, outside, read_in, code
):
    assign(cs, order, outside)
    page = read_in(code, cs).get(URL, {"state": "waiting", "laboratory": outside.pk})
    chips = shown(main_part(page)[1].split('class="vr-chips"')[1].split("</table>")[0])
    assert f"{own_words(code, 'Show')}: {own_words(code, 'Waiting for a report')}" in chips
    assert f"{own_words(code, 'Laboratory')}: {outside}" in chips
    assert [row.pk for row in page.context["page_obj"]] == [shipped.pk]


@pytest.mark.django_db
def test_right_to_left_sets_each_record_apart(cs, second, shipped, subject, clinic, farm, read_in):
    Accession.objects.filter(pk=second.accession_id).update(owner=farm)
    tag, body = main_part(read_in("ar", cs).get(URL))
    assert 'lang="ar"' in tag
    assert f"<bdi>{clinic.name}</bdi> · المالك: <bdi>{farm.name}</bdi> · </span>" in body
    assert f'<bdi>Rex</bdi> <span class="vr-id vr-muted">{subject.number}</span>' in body
    assert '<li class="vr-signalment-species" dir="auto">Dog</li><li dir="auto">Beagle</li>' in body
    assert f"<td><bdi>{NAME}</bdi></td>" in body
    day = shipped.shipped_on.isoformat()
    assert f'<time datetime="{day}"><span class="vr-nowrap">{day}</span></time>' in body


@pytest.mark.django_db
def test_a_group_and_a_pool_in_arabic(
    cs, sup, tech, receive, add, farm, site, dog, titre, sources, outside, read_in
):
    herd = group_specimen(cs, receive, add, farm, site, dog)
    assign(cs, place(tech, herd, titre)[0], outside)
    assign(cs, pooled_order(cs, sup, sources, titre), outside)
    client = read_in("ar", cs)
    group = cells(client.get(URL, {"q": GROUP_NAME}))
    assert f"<bdi>{herd.subject.number} {GROUP_NAME}</bdi></div>" in group
    assert 'dir="auto">Dog</li><li>حظيرة</li></ul>' in group
    pool = cells(client.get(URL, {"q": POOL}))
    assert f'عينة مجمَّعة <span class="vr-id-text">{POOL}</span></div>' in pool
    assert 'dir="auto">Dog</li></ul>' in pool


@pytest.mark.django_db
def test_who_reads_the_list_is_unchanged(tech, clinic, make_user, read_in):
    """Every staff role reads the list, and a portal account does not."""
    assert read_in("fr", make_user("viewer", client=clinic)).get(URL).status_code == 403
    assert read_in("fr", tech).get(URL).status_code == 200
