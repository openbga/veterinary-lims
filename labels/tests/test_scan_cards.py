"""The Scan page's cards (labels.scan_cards): the card alone for the page's script (part=card), a
code that is an animal's identifier or number naming the animal and its specimens on open
accessions, another system's number pointing to Find by identifier, and nothing recorded. The
specimen card's next steps by role and authorization: results/tests/test_scan_cards.py."""

import html as htmllib
import re

import pytest
from django.urls import reverse

from accessions.services import cancel_accession
from animals.models import AnimalIdentifier
from core.models import AuditEvent
from external_ids.services import add_identifier, create_system

pytestmark = pytest.mark.django_db

SCAN = reverse("labels:scan")
EAR_TAG = "840 003 456 789 012"


def card(client, code):
    response = client.get(SCAN, {"code": code, "part": "card"})
    assert response.status_code == 200
    return response


def text(response):
    page = htmllib.unescape(response.content.decode())
    return " ".join(re.sub(r"<[^>]+>", " ", page).split()).replace(" :", ":")


def links(response):
    return re.findall(r'<a\b[^>]*\bhref="([^"]*)"', response.content.decode())


@pytest.fixture
def staff_client(client, make_user):
    client.force_login(make_user("scanner", "technologist"))
    return client


@pytest.fixture
def tagged(rex, cs):
    return AnimalIdentifier.objects.create(
        animal=rex, scheme="ear_tag", value=EAR_TAG, created_by=cs
    )


def test_the_card_alone_is_one_list_item_never_cached(staff_client, add):
    specimen = add()
    response = card(staff_client, specimen.code)
    page = response.content.decode().strip()
    assert page.startswith("<li data-scan-card") and page.endswith("</li>")
    assert "<html" not in page and "scan-form" not in page
    assert "no-cache" in response["Cache-Control"] or "max-age=0" in response["Cache-Control"]
    # Each card's ids are its own, however often the same code is scanned.
    first = re.search(r'id="([^"]+)"', page).group(1)
    again = re.search(r'id="([^"]+)"', card(staff_client, specimen.code).content.decode())
    assert first != again.group(1)


def test_a_blank_code_gives_an_empty_card(staff_client):
    assert card(staff_client, "  ").content.decode().strip() == ""


def test_the_card_alone_is_refused_to_those_the_page_refuses(client, make_user, clinic, add):
    specimen = add()
    for account in (make_user("portal", client=clinic), make_user("norole")):
        client.force_login(account)
        response = client.get(SCAN, {"code": specimen.code, "part": "card"})
        assert response.status_code == 403
        assert specimen.code.encode() not in response.content
    client.logout()
    response = client.get(SCAN, {"code": specimen.code, "part": "card"})
    assert response.status_code == 302 and reverse("account_login") in response["Location"]


def test_an_unknown_code_gets_the_not_found_card(staff_client):
    response = card(staff_client, "ZZZ-9999-9")
    assert 'data-scan-kind="not_found"' in response.content.decode()
    assert "No specimen has this identifier" in text(response)
    assert links(response) == []


def test_an_ear_tag_names_the_animal_and_its_specimens_on_open_accessions(
    staff_client, tagged, rex, add, receive, cs
):
    current = add()
    response = card(staff_client, "840003456789012")  # spaced or not, as identifiers compare
    words = text(response)
    assert f"Ear tag {EAR_TAG}: Rex AN-000901" in words
    assert reverse("animal:detail", args=[rex.pk]) in links(response)
    assert reverse("accessions:specimen-detail", args=[current.pk]) in links(response)
    assert "Not a specimen identifier" in words
    # A specimen on a cancelled accession is no longer listed.
    cancel_accession(actor=cs, accession_id=current.accession_id, expected_revision=1, reason="x")
    response = card(staff_client, EAR_TAG)
    assert reverse("accessions:specimen-detail", args=[current.pk]) not in links(response)
    assert "No specimens on open accessions" in text(response)


def test_the_animals_own_number_names_it_too(staff_client, rex):
    words = text(card(staff_client, "an-000901"))
    assert "Animal number AN-000901: Rex" in words


def test_an_ended_identifier_names_no_animal(staff_client, tagged):
    AnimalIdentifier.objects.filter(pk=tagged.pk).update(is_active=False)
    response = card(staff_client, EAR_TAG)
    assert 'data-scan-kind="not_found"' in response.content.decode()


def test_another_systems_number_points_to_find_by_identifier(staff_client, make_user, accession):
    keeper = make_user("keeper", "admin")
    system = create_system(actor=keeper, code="HUB", name="Example hub", scheme="Hub numbers")
    add_identifier(
        actor=keeper,
        kind="accession",
        record_id=accession.pk,
        system=system,
        value="HX-77/1",
        system_shown=str(system),
    )
    response = card(staff_client, " hx-77/1 ")  # compared without case, as Find compares
    assert "Another system's number" in text(response)
    assert links(response) == [reverse("external_ids:find") + "?q=hx-77/1"]
    # Part of a number is not the number.
    assert 'data-scan-kind="not_found"' in card(staff_client, "HX-77").content.decode()


def test_the_scanned_text_is_escaped_in_every_card(staff_client, tagged):
    for raw in ('<script>alert("x")</script>', '"><img src=x onerror=alert(1)>'):
        page = card(staff_client, raw).content.decode()
        assert "<script>alert" not in page and "<img src=x" not in page


def test_scanning_records_nothing(staff_client, tagged, add):
    specimen = add()
    before = AuditEvent.objects.count()
    for code in (specimen.code, EAR_TAG, "nothing"):
        card(staff_client, code)
        staff_client.get(SCAN, {"code": code})
    assert AuditEvent.objects.count() == before


def test_the_page_keeps_ten_recent_scans_in_the_browser_only():
    from pathlib import Path

    source = (Path(__file__).resolve().parents[2] / "static/js/scan_cards.js").read_text()
    assert 'credentials: "same-origin"' in source and 'redirect: "error"' in source
    assert not re.search(r"https?://", source)
    for forbidden in ("localStorage", "sessionStorage", "indexedDB", "document.cookie", "eval("):
        assert forbidden not in source, forbidden
    assert "window.location.href" not in source and "location.assign" not in source


def test_another_systems_number_with_markup_is_escaped_in_the_title_and_the_link(
    staff_client, make_user, accession
):
    keeper = make_user("keeper", "admin")
    system = create_system(actor=keeper, code="HUB", name="Example hub", scheme="Hub numbers")
    raw = 'Q"<b>&1'
    add_identifier(
        actor=keeper,
        kind="accession",
        record_id=accession.pk,
        system=system,
        value=raw,
        system_shown=str(system),
    )
    page = card(staff_client, raw).content.decode()
    assert "Another system's number" in page and "<b>" not in page
    assert 'href="/external-identifiers/?q=Q%22%3Cb%3E%261"' in page.replace("&amp;", "&")


def test_many_animals_with_one_code_are_listed_ten_by_number_in_bounded_queries(
    staff_client, clinic, dog, cs, django_assert_max_num_queries
):
    from animals.models import Animal

    for n in range(12):
        animal = Animal.objects.create(
            number=f"AN-0090{n:02d}", client=clinic, species=dog, name=f"Pup {n}"
        )
        AnimalIdentifier.objects.create(
            animal=animal, scheme="client_own", value="7", created_by=cs
        )
    Animal.objects.filter(number="AN-009000").update(is_active=False)
    with django_assert_max_num_queries(35):
        response = card(staff_client, "7")
    words = text(response)
    assert "12 animals carry it; the first 10 by number are listed" in words
    assert "Pup 0" in words and "Pup 9" in words and "Pup 11" not in words
    assert "Inactive" in words  # Pup 0 is no longer active
