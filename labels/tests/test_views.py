"""The label pages: an accession's labels (who reaches it, what it shows, printing, every refusal
and what it keeps), the buttons on the accession and specimen pages, and the label size."""

import html as htmllib
import re
from decimal import Decimal

import pypdfium2 as pdfium
import pytest
import zxingcpp
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from accessions.services import cancel_accession
from accessions.specimen_models import Specimen
from accessions.specimens import correct_specimen
from accessions.tests.conftest import READERS
from animals.models import Animal
from catalog.models import SpecimenType
from core.models import AuditEvent
from labels.models import LabelPrint, LabelSettings, PrintedSpecimen
from labels.services import update_label_size

from .conftest import NOT_PRINTERS, NOT_SIZE_KEEPERS, PRINTERS, SIZE_KEEPERS

pytestmark = pytest.mark.django_db

STALE = "A specimen changed since this page was drawn"
SIZE_CHANGED = "The label size changed to"
COPIES_MESSAGE = "Give a number of copies from 1 to 10."
NOT_CHOSEN = "Choose at least one specimen."
NOT_THIS_ACCESSION = "Choose specimens of this accession that take a label."
NO_CACHE = ("no-store", "no-cache")


# --- Helpers ------------------------------------------------------------------------------------


def labels_url(accession):
    return reverse("labels:accession", args=[accession.pk])


def text(response):
    """The page's main content as text: not the page help, which describes every notice."""
    page = htmllib.unescape(response.content.decode())
    start, end = page.find("<main"), page.find("</main>")
    return page[start:end] if start != -1 and end != -1 else page


def claim_in(page):
    return re.search(r'name="shown" value="([^"]+)"', page).group(1)


def ticks(page):
    """{specimen id: ticked} of the checkboxes that carry a value."""
    found = {}
    for tag in re.findall(r"<input\b[^>]*>", page):
        if 'name="specimens"' in tag and 'value="' in tag:
            found[int(re.search(r'value="(\d+)"', tag).group(1))] = " checked" in tag
    return found


def copies_in(page):
    tag = re.search(r'<input[^>]*name="copies"[^>]*>', page).group(0)
    value = re.search(r' value="([^"]*)"', tag)
    return value.group(1) if value else ""


def print_button(page):
    return re.search(r"<button[^>]*type=\"submit\"[^>]*>\s*Print labels\s*</button>", page)


def post_print(client, accession, specimens, copies="1", shown=None, **extra):
    if shown is None:
        shown = claim_in(client.get(labels_url(accession)).content.decode())
    data = {"specimens": specimens, "copies": copies, "shown": shown, **extra}
    return client.post(labels_url(accession), data)


def pdf_of(response):
    assert response["Content-Type"] == "application/pdf", response.content[:3000]
    return pdfium.PdfDocument(response.content)


def codes_of(page):
    image = page.render(scale=600 / 72).to_pil()
    return {found.text for found in zxingcpp.read_barcodes(image)}


def nothing_printed():
    return not (
        LabelPrint.objects.exists()
        or PrintedSpecimen.objects.exists()
        or AuditEvent.objects.filter(action="labels.printed").exists()
    )


@pytest.fixture
def staff(client, make_user):
    def sign_in(role):
        user = make_user(f"u-{role}", role)
        client.force_login(user)
        return user

    return sign_in


@pytest.fixture
def rejected(add, leaked):
    return add(decision="rejected", rejection_reason=leaked, rejection_note="Empty")


@pytest.fixture
def three(add, leaked):
    """An undecided, an accepted and a rejected specimen."""
    return (
        add(),
        add(decision="accepted"),
        add(decision="rejected", rejection_reason=leaked, rejection_note="Empty"),
    )


@pytest.fixture
def other_accession(receive, rex):
    return receive(animals=[rex])


@pytest.fixture
def cancelled(cs, accession, add):
    specimen = add()
    cancel_accession(actor=cs, accession_id=accession.pk, expected_revision=1, reason="Twice")
    accession.refresh_from_db()
    return specimen


# --- Who reaches the page -----------------------------------------------------------------------


@pytest.mark.parametrize("role", PRINTERS)
def test_every_printer_role_sees_each_specimen_with_its_label_decision_and_prints(
    client, make_user, accession, three, print_now, rex, role
):
    undecided, accepted, refused = three
    print_now([accepted], copies=2)
    print_now([accepted], copies=3)
    client.force_login(make_user(f"u-{role}", role))
    response = client.get(labels_url(accession))
    assert response.status_code == 200
    page = text(response)
    for specimen in three:
        assert specimen.code in page
    assert page.count(f"Rex · {rex.number}") == 2  # the two that take a label, not the rejected
    assert "Serum" in page
    assert "Not decided yet" in page and "Accepted" in page and "Rejected" in page
    assert "2 times, 5 labels" in page
    assert page.count("Not yet") == 2
    assert "No label: rejected" in page
    assert ticks(page) == {undecided.pk: False, accepted.pk: False}  # nothing ticked to begin with
    assert print_button(page)
    assert "Label size 50.8 × 25.4 mm" in page and "(the default)" in page


@pytest.mark.parametrize("role", NOT_PRINTERS)
def test_roles_that_do_not_print_are_refused_the_page_and_the_print(
    client, make_user, accession, add, role
):
    specimen = add()
    client.force_login(make_user(f"u-{role}", role))
    assert client.get(labels_url(accession)).status_code == 403
    response = client.post(
        labels_url(accession), {"specimens": [specimen.pk], "copies": "1", "shown": "x"}
    )
    assert response.status_code == 403
    assert nothing_printed()


def test_staff_without_a_role_and_portal_accounts_are_refused_get_and_post(
    client, make_user, clinic, accession, add
):
    specimen = add()
    for account in (
        make_user("norole", is_staff=True, is_superuser=True),
        make_user("norole-plain"),
        make_user("portal", client=clinic),
    ):
        client.force_login(account)
        assert client.get(labels_url(accession)).status_code == 403, account.username
        assert client.get(labels_url(accession), {"specimen": specimen.pk}).status_code == 403
        response = client.post(
            labels_url(accession), {"specimens": [specimen.pk], "copies": "1", "shown": "x"}
        )
        assert response.status_code == 403, account.username
    assert nothing_printed()


def test_an_inactive_account_gets_nothing_and_is_sent_to_sign_in(client, make_user, accession, add):
    specimen = add()
    person = make_user("leaving", "client_services")
    client.force_login(person)
    assert client.get(labels_url(accession)).status_code == 200
    person.is_active = False
    person.save()
    for response in (
        client.get(labels_url(accession)),
        client.post(labels_url(accession), {"specimens": [specimen.pk], "copies": "1"}),
    ):
        assert response.status_code == 302
        assert reverse("account_login") in response["Location"]
    assert nothing_printed()


def test_a_visitor_who_is_not_signed_in_is_sent_to_sign_in(client, accession, add):
    specimen = add()
    for response in (
        client.get(labels_url(accession)),
        client.post(labels_url(accession), {"specimens": [specimen.pk], "copies": "1"}),
    ):
        assert response.status_code == 302
        assert reverse("account_login") in response["Location"]
    assert nothing_printed()


def test_an_account_whose_role_was_removed_after_the_page_was_drawn_cannot_print(
    client, make_user, accession, add
):
    specimen = add()
    person = make_user("leaving", "client_services")
    client.force_login(person)
    shown = claim_in(client.get(labels_url(accession)).content.decode())
    person.groups.clear()
    assert post_print(client, accession, [specimen.pk], shown=shown).status_code == 403
    assert nothing_printed()


def test_an_accession_that_does_not_exist_is_not_found(client, staff, add):
    add()
    staff("client_services")
    assert client.get(reverse("labels:accession", args=[999999])).status_code == 404
    response = client.post(
        reverse("labels:accession", args=[999999]), {"specimens": ["1"], "copies": "1"}
    )
    assert response.status_code == 404


# --- What the page shows ------------------------------------------------------------------------


def test_no_specimen_is_ticked_when_the_page_opens_and_the_heading_box_selects_all(
    client, staff, three
):
    staff("technologist")
    page = client.get(labels_url(three[0].accession)).content.decode()
    assert ticks(page) == {three[0].pk: False, three[1].pk: False}
    assert 'data-vr-select-all="specimens"' in page
    assert "tick the specimens again" in page  # ticks are not kept when a session ends


def test_the_specimen_parameter_marks_that_specimen_and_ticks_nothing(client, staff, three):
    staff("technologist")
    undecided, accepted, _refused = three
    response = client.get(labels_url(undecided.accession), {"specimen": accepted.pk})
    assert ticks(response.content.decode()) == {undecided.pk: False, accepted.pk: False}
    rows = {row["specimen"].pk: row["from_link"] for row in response.context["rows"]}
    assert rows == {undecided.pk: False, accepted.pk: True, three[2].pk: False}


@pytest.mark.parametrize(
    "asked", ["rejected", "other", "unknown", "abc", "١", "1e3", "-1", "0", "9" * 40, ""]
)
def test_a_specimen_parameter_that_names_no_printable_specimen_marks_and_ticks_nothing(
    client, staff, three, add, other_accession, asked
):
    foreign = add(accession_id=other_accession.pk, subject=other_accession.subjects.get().pk)
    staff("technologist")
    value = {"rejected": three[2].pk, "other": foreign.pk, "unknown": 987654}.get(asked, asked)
    response = client.get(labels_url(three[0].accession), {"specimen": value})
    assert response.status_code == 200
    assert ticks(response.content.decode()) == {three[0].pk: False, three[1].pk: False}
    assert not any(row["from_link"] for row in response.context["rows"])


def test_a_rejected_specimen_has_no_checkbox_value_and_says_why(client, staff, three):
    staff("client_services")
    page = text(client.get(labels_url(three[0].accession)))
    row = page[page.index(three[2].code) :]
    box = re.search(
        rf"<input[^>]*aria-describedby=\"label-problem-{three[2].code}\"[^>]*>", page
    ) or re.search(rf"<input[^>]*describedby[^>]*label-problem-{three[2].code}[^>]*>", page)
    assert box and "disabled" in box.group(0) and "value=" not in box.group(0)
    assert three[2].pk not in ticks(page)
    assert "No label: rejected" in row


def test_the_specimens_of_a_cancelled_accession_have_no_value_say_why_and_there_is_no_print_button(
    client, staff, cancelled, accession
):
    staff("client_services")
    response = client.get(labels_url(accession))
    assert response.status_code == 200
    page = text(response)
    assert ticks(page) == {}
    assert "No label: the accession is cancelled" in page
    assert "This accession is cancelled: no label is printed for its specimens." in page
    assert not print_button(page)
    assert 'name="copies"' not in page


def test_the_page_of_an_accession_without_specimens_offers_no_print_button(
    client, staff, accession
):
    staff("client_services")
    page = text(client.get(labels_url(accession)))
    assert "No specimens yet" in page
    assert not print_button(page)


def test_names_the_font_lacks_are_listed_in_the_printed_differently_notice(
    client, staff, accession, add, rex, serum, edta
):
    plain = add()
    second = add(specimen_type=edta.pk)
    Animal.objects.filter(pk=rex.pk).update(name="ポチ")
    SpecimenType.objects.filter(pk=edta.pk).update(name="שושנה")
    staff("technologist")
    page = text(client.get(labels_url(accession)))
    assert "Printed differently" in page
    assert page.count("the animal's number instead of its name") == 2
    assert page.count("the specimen type's code instead of its name") == 1
    notice = page[page.index("Printed differently") :]
    assert plain.code in notice and second.code in notice
    # The label says the number, not the name.
    assert "ポチ" not in page and "שושנה" not in page
    assert f"{rex.number}" in page and "WB-EDTA" in page


def test_no_printed_differently_notice_when_every_name_can_be_drawn(client, staff, add, accession):
    add()
    staff("technologist")
    assert "Printed differently" not in text(client.get(labels_url(accession)))


def test_a_name_with_markup_is_escaped_on_the_page(client, staff, accession, add, rex):
    add()
    Animal.objects.filter(pk=rex.pk).update(name="<b>Rex</b>")
    staff("technologist")
    page = client.get(labels_url(accession)).content.decode()
    assert "<b>Rex</b>" not in page
    assert "&lt;b&gt;Rex&lt;/b&gt;" in page


def test_the_page_lists_earlier_prints_with_who_when_what_copies_and_size(
    client, staff, accession, add, print_now, cs, sup
):
    first, second = add(), add()
    print_now([first, second], copies=2)
    update_label_size(
        actor=sup,
        expected_revision=1,
        width_mm=Decimal("57"),
        height_mm=Decimal("32"),
        reason="New",
    )
    print_now([second], actor=sup)
    staff("technologist")
    page = text(client.get(labels_url(accession)))
    prints = page[page.index("Earlier prints") :]
    assert prints.index("sup") < prints.index("cs")  # newest first
    assert "50.8 × 25.4 mm" in prints and "57 × 32 mm" in prints
    assert first.code in prints and second.code in prints
    assert "No labels printed yet" not in page
    assert "1 time, 2 labels" in page and "2 times, 3 labels" in page


def test_the_page_says_no_labels_printed_yet_when_there_is_no_print(client, staff, add, accession):
    add()
    staff("technologist")
    assert "No labels printed yet" in text(client.get(labels_url(accession)))


def test_the_page_shows_at_most_twenty_prints(client, staff, accession, add, print_now):
    specimen = add()
    for _ in range(22):
        print_now([specimen])
    staff("technologist")
    page = text(client.get(labels_url(accession)))
    assert page.count('<th scope="row"><time') == 20


# --- Printing -----------------------------------------------------------------------------------


@pytest.mark.parametrize("role", PRINTERS)
def test_each_printer_role_prints_the_pdf_inline_with_no_cache_headers_and_a_record(
    client, make_user, accession, three, role
):
    undecided, accepted, _refused = three
    user = make_user(f"u-{role}", role)
    client.force_login(user)
    response = post_print(client, accession, [undecided.pk, accepted.pk], copies="2")
    assert response.status_code == 200
    record = LabelPrint.objects.get()
    assert response["Content-Type"] == "application/pdf"
    assert response["Content-Disposition"] == (
        f'inline; filename="labels-{accession.number}-{record.pk}.pdf"'
    )
    cache = response["Cache-Control"]
    assert all(token in cache for token in NO_CACHE)
    assert record.printed_by == user and record.copies == 2 and record.accession_id == accession.pk
    assert [item.code for item in record.items.order_by("position")] == [
        undecided.code,
        accepted.code,
    ]
    event = AuditEvent.objects.get(action="labels.printed")
    assert event.after["labels"] == 4
    pdf = pdf_of(response)
    assert len(pdf) == 4
    assert [codes_of(pdf[index]) for index in range(4)] == [
        {undecided.code},
        {undecided.code},
        {accepted.code},
        {accepted.code},
    ]
    assert pdf.get_metadata_dict()["Title"] == f"Specimen labels {accession.number}"
    assert pdf[0].get_size() == pytest.approx((144.0, 72.0), abs=0.01)


def test_a_print_keeps_the_order_of_the_specimens_not_the_order_ticked(
    client, staff, accession, add
):
    first, second = add(), add()
    staff("client_services")
    response = post_print(client, accession, [second.pk, first.pk])
    pdf = pdf_of(response)
    assert [codes_of(pdf[0]), codes_of(pdf[1])] == [{first.code}, {second.code}]


def test_the_next_page_shows_the_print_count_after_a_print(client, staff, accession, add):
    specimen = add()
    staff("client_services")
    post_print(client, accession, [specimen.pk], copies="3")
    page = text(client.get(labels_url(accession)))
    assert "1 time, 3 labels" in page


def test_printing_uses_the_laboratory_label_size_in_force(client, staff, accession, add, sup):
    specimen = add()
    update_label_size(
        actor=sup,
        expected_revision=1,
        width_mm=Decimal("101.6"),
        height_mm=Decimal("50.8"),
        reason="Large stock",
    )
    staff("client_services")
    pdf = pdf_of(post_print(client, accession, [specimen.pk]))
    assert pdf[0].get_size() == pytest.approx((101.6 * 72 / 25.4, 50.8 * 72 / 25.4), abs=0.01)


def test_csrf_is_enforced_on_printing(make_user, accession, add):
    specimen = add()
    person = make_user("csrf", "client_services")
    guarded = Client(enforce_csrf_checks=True)
    guarded.force_login(person)
    page = guarded.get(labels_url(accession))
    data = {"specimens": [specimen.pk], "copies": "1", "shown": claim_in(page.content.decode())}
    assert guarded.post(labels_url(accession), data).status_code == 403
    assert nothing_printed()
    token = re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"', page.content.decode()).group(1)
    response = guarded.post(labels_url(accession), {**data, "csrfmiddlewaretoken": token})
    assert response["Content-Type"] == "application/pdf"
    assert LabelPrint.objects.count() == 1


def refused(client, accession, specimens, message, copies="1", shown=None, ticked=None):
    """A refused post: status 200, the message, the ticks and copies as typed, a fresh claim."""
    response = post_print(client, accession, specimens, copies=copies, shown=shown)
    assert response.status_code == 200
    page = text(response)
    assert message in page
    assert response["Content-Type"].startswith("text/html")
    assert nothing_printed()
    assert copies_in(page) == copies
    if ticked is not None:
        assert {key for key, on in ticks(page).items() if on} == set(ticked)
    return page


def test_a_stale_claim_after_a_specimen_correction_keeps_the_typing_and_a_fresh_claim_prints(
    client, staff, cs, accession, three
):
    undecided, accepted, _refused = three
    staff("client_services")
    shown = claim_in(client.get(labels_url(accession)).content.decode())
    correct_specimen(
        actor=cs,
        specimen_id=accepted.pk,
        expected_revision=accepted.revision,
        reason="More containers",
        containers=3,
    )
    page = refused(
        client,
        accession,
        [accepted.pk],
        STALE,
        copies="4",
        shown=shown,
        ticked=[accepted.pk],
    )
    assert accepted.code in page
    fresh = claim_in(page)
    assert fresh != shown
    response = post_print(client, accession, [accepted.pk], copies="4", shown=fresh)
    assert len(pdf_of(response)) == 4
    assert LabelPrint.objects.count() == 1


def test_a_stale_claim_after_a_label_size_change_keeps_the_typing_and_a_fresh_claim_prints(
    client, staff, sup, accession, three
):
    undecided, accepted, _refused = three
    staff("technologist")
    shown = claim_in(client.get(labels_url(accession)).content.decode())
    update_label_size(
        actor=sup,
        expected_revision=1,
        width_mm=Decimal("57"),
        height_mm=Decimal("32"),
        reason="New",
    )
    page = refused(
        client,
        accession,
        [accepted.pk],
        f"{SIZE_CHANGED} 57 × 32 mm",
        copies="2",
        shown=shown,
        ticked=[accepted.pk],
    )
    assert "Label size 57 × 32 mm" in page and "(the default)" not in page
    response = post_print(client, accession, [accepted.pk], copies="2", shown=claim_in(page))
    assert pdf_of(response)[0].get_size() == pytest.approx(
        (57 * 72 / 25.4, 32 * 72 / 25.4), abs=0.01
    )


def test_a_specimen_rejected_after_the_page_was_drawn_is_refused_and_the_rest_prints_on_review(
    client, staff, cs, accession, leaked, add
):
    first, second = add(), add()
    staff("client_services")
    shown = claim_in(client.get(labels_url(accession)).content.decode())
    correct_specimen(
        actor=cs,
        specimen_id=second.pk,
        expected_revision=second.revision,
        reason="Leaked",
        decision="rejected",
        rejection_reason=leaked.pk,
        reason_shown=leaked.label,
        rejection_note="Leaked",
    )
    page = refused(client, accession, [first.pk, second.pk], NOT_THIS_ACCESSION, shown=shown)
    # Re-rendered: the rejected one takes no checkbox now; the first stays ticked.
    assert ticks(page) == {first.pk: True}
    assert "No label: rejected" in page
    response = post_print(client, accession, [first.pk], shown=claim_in(page))
    assert len(pdf_of(response)) == 1


def test_an_accession_cancelled_after_the_page_was_drawn_is_refused_and_prints_nothing(
    client, staff, cs, accession, add
):
    specimen = add()
    staff("client_services")
    shown = claim_in(client.get(labels_url(accession)).content.decode())
    cancel_accession(actor=cs, accession_id=accession.pk, expected_revision=1, reason="Twice")
    response = post_print(client, accession, [specimen.pk], shown=shown)
    assert response.status_code == 200
    page = text(response)
    assert "cancelled" in page
    assert not print_button(page)
    assert nothing_printed()


def test_a_rejected_specimen_id_forged_into_the_post_is_refused(client, staff, accession, three):
    undecided, _accepted, refusedone = three
    staff("client_services")
    page = refused(
        client,
        accession,
        [undecided.pk, refusedone.pk],
        NOT_THIS_ACCESSION,
        copies="2",
        ticked=[undecided.pk],
    )
    response = post_print(client, accession, [undecided.pk], copies="2", shown=claim_in(page))
    assert len(pdf_of(response)) == 2


def test_a_specimen_of_another_accession_is_refused(client, staff, accession, add, other_accession):
    mine = add()
    foreign = add(accession_id=other_accession.pk, subject=other_accession.subjects.get().pk)
    staff("client_services")
    refused(client, accession, [foreign.pk], NOT_THIS_ACCESSION)
    page = refused(client, accession, [mine.pk, foreign.pk], NOT_THIS_ACCESSION)
    response = post_print(client, accession, [mine.pk], shown=claim_in(page))
    assert len(pdf_of(response)) == 1


def test_a_claim_of_another_accession_is_refused_and_the_page_carries_the_right_one(
    client, staff, accession, add, other_accession
):
    mine = add()
    staff("client_services")
    elsewhere = claim_in(client.get(labels_url(other_accession)).content.decode())
    page = refused(
        client, accession, [mine.pk], "Reload the page", shown=elsewhere, ticked=[mine.pk]
    )
    assert len(pdf_of(post_print(client, accession, [mine.pk], shown=claim_in(page)))) == 1


@pytest.mark.parametrize("shown", ["", "garbage", "a:b:c", "x" * 5000, "١٢٣"])
def test_a_missing_or_forged_claim_is_refused_with_a_fresh_one(
    client, staff, accession, add, shown
):
    specimen = add()
    staff("client_services")
    response = client.post(
        labels_url(accession), {"specimens": [specimen.pk], "copies": "1", "shown": shown}
    )
    assert response.status_code == 200
    assert "Reload the page" in text(response)
    assert nothing_printed()
    assert (
        len(pdf_of(post_print(client, accession, [specimen.pk], shown=claim_in(text(response)))))
        == 1
    )


def test_a_claim_with_a_null_character_is_refused_with_a_fresh_one(client, staff, accession, add):
    specimen = add()
    staff("client_services")
    response = client.post(
        labels_url(accession), {"specimens": [specimen.pk], "copies": "1", "shown": "a\u0000b"}
    )
    assert response.status_code == 200
    assert nothing_printed()
    assert (
        len(pdf_of(post_print(client, accession, [specimen.pk], shown=claim_in(text(response)))))
        == 1
    )


def test_a_post_without_the_claim_field_is_refused_with_a_fresh_one(client, staff, accession, add):
    specimen = add()
    staff("client_services")
    response = client.post(labels_url(accession), {"specimens": [specimen.pk], "copies": "1"})
    assert response.status_code == 200
    assert "Reload the page" in text(response)
    assert nothing_printed()


@pytest.mark.parametrize(
    "copies", ["abc", "0", "11", "-1", "", " ", "1.5", "1e1", "9" * 5000, "٣x"]
)
def test_copies_that_are_not_a_number_from_one_to_ten_are_refused_with_the_typing_kept(
    client, staff, accession, three, copies
):
    undecided, accepted, _refused = three
    staff("client_services")
    page = refused(
        client, accession, [accepted.pk], COPIES_MESSAGE, copies=copies, ticked=[accepted.pk]
    )
    response = post_print(client, accession, [accepted.pk], copies="2", shown=claim_in(page))
    assert len(pdf_of(response)) == 2


def test_copies_written_in_arabic_indic_digits_are_never_a_server_error(
    client, staff, accession, add
):
    specimen = add()
    staff("client_services")
    response = post_print(client, accession, [specimen.pk], copies="٣")
    assert response.status_code == 200
    if response["Content-Type"] == "application/pdf":
        # Taken as three by the form's number field: it must then print exactly three.
        assert len(pdf_of(response)) == 3
        assert LabelPrint.objects.get().copies == 3
    else:
        assert COPIES_MESSAGE in text(response)
        assert nothing_printed()


@pytest.mark.parametrize("copies", ["3", "3 ", " 3", "03", "10", "1"])
def test_copies_typed_with_spaces_or_a_leading_zero_print_that_many(
    client, staff, accession, add, copies
):
    specimen = add()
    staff("client_services")
    response = post_print(client, accession, [specimen.pk], copies=copies)
    assert len(pdf_of(response)) == int(copies)


@pytest.mark.parametrize(
    "bad", ["1e3", "١", "9" * 30, "9" * 5000, "-1", "0", "", " ", "abc", "1.0", "+1"]
)
def test_a_specimen_id_that_is_not_a_listed_id_is_refused_with_a_message_never_a_500(
    client, staff, accession, add, bad
):
    good = add()
    staff("client_services")
    page = refused(client, accession, [good.pk, bad], NOT_THIS_ACCESSION, copies="3")
    assert ticks(page) == {good.pk: True}
    alone = refused(client, accession, [bad], NOT_THIS_ACCESSION, copies="3")
    assert ticks(alone) == {good.pk: False}
    response = post_print(client, accession, [good.pk], copies="3", shown=claim_in(page))
    assert len(pdf_of(response)) == 3


def test_no_specimen_chosen_is_refused_and_keeps_the_copies_typed(client, staff, accession, add):
    add()
    staff("client_services")
    page = refused(client, accession, [], NOT_CHOSEN, copies="7", ticked=[])
    assert claim_in(page)


def test_more_than_two_hundred_labels_are_refused_with_the_typing_kept(
    client, staff, accession, add
):
    specimens = [add() for _ in range(21)]
    staff("client_services")
    page = refused(
        client,
        accession,
        [specimen.pk for specimen in specimens],
        "Print at most 200 labels at a time",
        copies="10",
        ticked=[specimen.pk for specimen in specimens],
    )
    assert (
        len(
            pdf_of(
                post_print(client, accession, [s.pk for s in specimens[:20]], "10", claim_in(page))
            )
        )
        == 200
    )


def test_a_label_that_does_not_fit_the_size_is_refused_with_the_reason_and_nothing_recorded(
    client, staff, sup, accession, add, rex
):
    add()
    update_label_size(
        actor=sup,
        expected_revision=1,
        width_mm=Decimal("47.1"),  # Ruled (Question 1): the smallest width accepted (was 45)
        height_mm=Decimal("20"),
        reason="Small",
    )
    Animal.objects.filter(pk=rex.pk).update(name="W" * 80)
    staff("client_services")
    page = refused(client, accession, [Specimen.objects.get().pk], "does not fit")
    assert "Choose a larger label size" in page


def test_a_post_with_the_specimen_fields_repeated_does_not_print_a_specimen_twice(
    client, staff, accession, add
):
    specimen = add()
    staff("client_services")
    response = post_print(client, accession, [specimen.pk, specimen.pk], copies="2")
    assert len(pdf_of(response)) == 2
    assert LabelPrint.objects.get().items.count() == 1


def test_a_get_never_records_a_print(client, staff, accession, add):
    add()
    staff("client_services")
    for _ in range(3):
        assert client.get(labels_url(accession)).status_code == 200
    assert nothing_printed()


# --- Query budget -------------------------------------------------------------------------------


def count_queries(client, url):
    with CaptureQueriesContext(connection) as queries:
        response = client.get(url)
    assert response.status_code == 200
    return len(queries)


def test_the_labels_page_keeps_its_query_count_with_many_specimens_and_prints(
    client, staff, make_user, accession, add, leaked, print_now, rex
):
    staff("client_services")
    small = [add() for _ in range(3)]
    print_now(small[:1])
    baseline = count_queries(client, labels_url(accession))
    more = [add() for _ in range(22)]
    more.append(add(decision="rejected", rejection_reason=leaked, rejection_note="Empty"))
    for number, chunk in enumerate((small, more[:5], more[5:12], more[12:20], more[20:22])):
        print_now(chunk, actor=make_user(f"printer-{number}", "technologist"), copies=2)
    Animal.objects.filter(pk=rex.pk).update(name="ポチ")
    assert count_queries(client, labels_url(accession)) <= baseline + 3
    with CaptureQueriesContext(connection) as again:
        client.get(labels_url(accession))
    assert len(again) <= baseline + 3
    assert Specimen.objects.count() == 26


def test_the_refused_post_page_keeps_the_same_budget(client, staff, accession, add, print_now):
    staff("client_services")
    first = [add() for _ in range(3)]
    print_now(first)
    with CaptureQueriesContext(connection) as small:
        client.post(
            labels_url(accession), {"specimens": [first[0].pk], "copies": "0", "shown": "x"}
        )
    more = [add() for _ in range(20)]
    print_now(more[:10])
    with CaptureQueriesContext(connection) as large:
        client.post(
            labels_url(accession), {"specimens": [first[0].pk], "copies": "0", "shown": "x"}
        )
    assert len(large) <= len(small) + 3


# --- Buttons on the accession and specimen pages -------------------------------------------------


def accession_page(client, accession):
    return text(client.get(reverse("accessions:detail", args=[accession.pk])))


def specimen_page(client, specimen):
    return text(client.get(reverse("accessions:specimen-detail", args=[specimen.pk])))


@pytest.mark.parametrize("role", READERS)
def test_the_accession_page_offers_print_labels_to_printers_only(
    client, make_user, accession, add, role
):
    add()
    client.force_login(make_user(f"u-{role}", role))
    page = accession_page(client, accession)
    link = f'href="{labels_url(accession)}"'
    assert (link in page) is (role in PRINTERS)


def test_the_accession_page_offers_no_print_labels_without_specimens_or_when_cancelled(
    client, staff, accession, add, cs
):
    staff("client_services")
    link = f'href="{labels_url(accession)}"'
    assert link not in accession_page(client, accession)
    add()
    assert link in accession_page(client, accession)
    cancel_accession(actor=cs, accession_id=accession.pk, expected_revision=1, reason="Twice")
    assert link not in accession_page(client, accession)


@pytest.mark.parametrize("role", READERS)
def test_the_specimen_page_links_to_the_labels_page_with_the_specimen_for_printers_only(
    client, make_user, accession, add, role
):
    specimen = add()
    client.force_login(make_user(f"u-{role}", role))
    page = specimen_page(client, specimen)
    link = f'href="{labels_url(accession)}?specimen={specimen.pk}"'
    assert (link in page) is (role in PRINTERS)


def test_the_specimen_page_offers_no_print_labels_for_a_rejected_specimen_or_a_cancelled_accession(
    client, staff, cs, accession, rejected, add
):
    staff("client_services")
    fine = add()
    assert f"{labels_url(accession)}?specimen={fine.pk}" in specimen_page(client, fine)
    assert f"{labels_url(accession)}?specimen={rejected.pk}" not in specimen_page(client, rejected)
    cancel_accession(actor=cs, accession_id=accession.pk, expected_revision=1, reason="Twice")
    assert f"{labels_url(accession)}?specimen={fine.pk}" not in specimen_page(client, fine)


def test_the_link_from_the_specimen_page_opens_the_page_with_that_specimen_marked(
    client, staff, accession, add
):
    first, second = add(), add()
    staff("client_services")
    page = specimen_page(client, second)
    address = re.search(r'href="([^"]*\?specimen=\d+)"', page).group(1)
    opened = client.get(address)
    assert ticks(opened.content.decode()) == {first.pk: False, second.pk: False}
    assert [row["from_link"] for row in opened.context["rows"]] == [False, True]


# --- The label size -----------------------------------------------------------------------------


SIZE = reverse("labels:size")


def assert_default_size():
    """The label size row as labels.0001 made it, and no save in the history."""
    assert LabelSettings.objects.get().revision == 1
    assert not AuditEvent.objects.filter(action="labels.size_set").exists()


def size_data(**values):
    data = {
        "width_mm": "57",
        "height_mm": "32",
        "reason": "New stock",
        "expected_revision": "1",  # the default as labels.0001 made it
    }
    data.update(values)
    return data


@pytest.mark.parametrize("role", SIZE_KEEPERS)
def test_the_supervisor_and_the_admin_open_the_label_size_page(client, make_user, role):
    client.force_login(make_user(f"u-{role}", role))
    response = client.get(SIZE)
    assert response.status_code == 200
    page = text(response)
    assert "50.8 × 25.4 mm" in page and "the default" in page
    assert 'name="width_mm"' in page and 'value="50.8"' in page


@pytest.mark.parametrize("role", NOT_SIZE_KEEPERS)
def test_the_other_staff_roles_are_refused_the_label_size_get_and_post(client, make_user, role):
    client.force_login(make_user(f"u-{role}", role))
    assert client.get(SIZE).status_code == 403
    assert client.post(SIZE, size_data()).status_code == 403
    assert_default_size()


def test_portal_accounts_and_staff_without_a_role_are_refused_the_label_size(
    client, make_user, clinic
):
    for account in (
        make_user("norole", is_staff=True, is_superuser=True),
        make_user("portal", client=clinic),
    ):
        client.force_login(account)
        assert client.get(SIZE).status_code == 403
        assert client.post(SIZE, size_data()).status_code == 403
    assert_default_size()


def test_a_visitor_who_is_not_signed_in_is_sent_to_sign_in_from_the_label_size(client):
    for response in (client.get(SIZE), client.post(SIZE, size_data())):
        assert response.status_code == 302
        assert reverse("account_login") in response["Location"]
    assert_default_size()


def test_an_inactive_supervisor_is_sent_to_sign_in_from_the_label_size(client, make_user):
    person = make_user("leaving", "supervisor")
    client.force_login(person)
    person.is_active = False
    person.save()
    assert client.post(SIZE, size_data()).status_code == 302
    assert_default_size()


def test_saving_a_size_redirects_with_a_success_message_and_the_page_shows_it(client, staff):
    staff("supervisor")
    response = client.post(SIZE, size_data())
    # Away from the form, as the other settings forms do, so the form dialog closes.
    assert response.status_code == 302 and response["Location"] == reverse("dashboard")
    assert "Label size saved: 57 × 32 mm." in text(client.get(reverse("dashboard")))
    page = text(client.get(SIZE))
    assert "57 × 32 mm" in page and "the default" not in page
    row = LabelSettings.objects.get()
    assert (row.width_mm, row.height_mm, row.revision) == (Decimal("57.0"), Decimal("32.0"), 2)
    event = AuditEvent.objects.get(action="labels.size_set")
    assert event.reason == "New stock"


def test_a_saved_size_is_the_size_of_the_next_print(client, staff, accession, add):
    specimen = add()
    staff("supervisor")
    assert client.post(SIZE, size_data(width_mm="57.2", height_mm="31.8")).status_code == 302
    page = text(client.get(labels_url(accession)))
    assert "Label size 57.2 × 31.8 mm" in page
    pdf = pdf_of(post_print(client, accession, [specimen.pk]))
    assert pdf[0].get_size() == pytest.approx((57.2 * 72 / 25.4, 31.8 * 72 / 25.4), abs=0.01)


@pytest.mark.parametrize(
    ("changes", "message", "revision"),
    [
        ({"expected_revision": "1"}, "The label size changed", 1),
        ({"expected_revision": "0"}, "The label size changed", 0),  # 0 is no revision
        ({"width_mm": "50.8", "height_mm": "25.4"}, "Change at least one detail", 0),
        ({"width_mm": "50", "height_mm": "60"}, "A label is landscape", 0),
        ({"width_mm": "35", "height_mm": "15"}, "too small", 0),
        ({"width_mm": "40", "height_mm": "15"}, "Choose a larger label size", 0),
        ({"width_mm": "abc"}, "number", 0),
        ({"height_mm": "abc"}, "number", 0),
        ({"width_mm": "50.85"}, "decimal place", 0),
        ({"width_mm": "29"}, "from 30 to 150", 0),
        ({"height_mm": "101"}, "from 15 to 100", 0),
        ({"width_mm": "1e1"}, "", 0),
        ({"width_mm": "NaN"}, "", 0),
        ({"width_mm": "Infinity"}, "", 0),
        ({"width_mm": "-0"}, "", 0),
        ({"width_mm": "9" * 400}, "", 0),
        ({"reason": ""}, "required", 0),
        ({"reason": "   "}, "required", 0),
        ({"expected_revision": "abc"}, "", 0),
        ({"expected_revision": ""}, "", 0),
        ({"expected_revision": "-1"}, "", 0),
    ],
)
def test_a_refused_size_keeps_what_was_typed_and_says_why(
    client, staff, sup, changes, message, revision
):
    if revision:  # somebody saved while the form was open
        update_label_size(
            actor=sup,
            expected_revision=1,
            width_mm=Decimal("60"),
            height_mm=Decimal("40"),
            reason="Meanwhile",
        )
    staff("supervisor")
    data = size_data(**changes)
    response = client.post(SIZE, data)
    assert response.status_code == 200, response.status_code
    page = text(response)
    assert message in page
    assert f'value="{data["width_mm"]}"' in page
    assert f'value="{data["height_mm"]}"' in page
    assert data["reason"] in page
    assert AuditEvent.objects.filter(action="labels.size_set").count() == revision
    assert LabelSettings.objects.get().revision == 1 + revision


def test_a_stale_size_form_is_refused_again_until_the_page_is_loaded_again(client, staff, sup):
    update_label_size(
        actor=sup,
        expected_revision=1,
        width_mm=Decimal("60"),
        height_mm=Decimal("40"),
        reason="First",
    )
    staff("supervisor")
    first = client.post(SIZE, size_data(expected_revision="1"))
    assert "The label size changed" in text(first)
    again = client.post(SIZE, size_data(expected_revision="1"))
    assert again.status_code == 200 and "The label size changed" in text(again)
    assert LabelSettings.objects.get().revision == 2
    # The page loaded again carries the current revision, 2, so saving then goes ahead.
    page = text(client.get(SIZE))
    revision = re.search(r'name="expected_revision"[^>]*value="(\d+)"', page)
    assert revision and revision.group(1) == "2"
    assert client.post(SIZE, size_data(expected_revision="2")).status_code == 302
    assert LabelSettings.objects.get().revision == 3


def test_a_width_in_arabic_indic_digits_is_never_a_server_error(client, staff):
    staff("supervisor")
    response = client.post(SIZE, size_data(width_mm="٥٧"))
    assert response.status_code in (200, 302)
    if response.status_code == 302:  # the number field reads the digits as 57
        assert LabelSettings.objects.get().width_mm == Decimal("57.0")
    else:
        assert_default_size()


def test_a_size_that_is_saved_twice_in_a_row_with_the_same_values_is_refused_the_second_time(
    client, staff
):
    staff("supervisor")
    assert client.post(SIZE, size_data()).status_code == 302
    again = client.post(SIZE, size_data(expected_revision="2"))  # the first save made 2
    assert again.status_code == 200
    assert "Change at least one detail" in text(again)
    assert LabelSettings.objects.get().revision == 2


def test_csrf_is_enforced_on_the_label_size(make_user):
    guarded = Client(enforce_csrf_checks=True)
    guarded.force_login(make_user("csrf", "supervisor"))
    assert guarded.post(SIZE, size_data()).status_code == 403
    assert_default_size()


def test_the_admin_can_save_the_label_size_too(client, staff):
    staff("admin")
    assert client.post(SIZE, size_data()).status_code == 302
    assert LabelSettings.objects.get().revision == 2
