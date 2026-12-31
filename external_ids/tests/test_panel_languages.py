"""The External identifiers panel in the person's language on an animal's page, which is translated
(core.language), and in English on an accession's and a specimen's, which are not: identifiers, and
the names of systems and their schemes, stay as entered."""

import re

import pytest
from django.urls import reverse

from accessions.services import cancel_accession
from accessions.tests.language_fixtures import CHOSEN, in_words, main_part, shown, texts
from animals.models import Animal
from external_ids.models import ExternalIdentifier, ExternalSystem
from external_ids.services import ANIMAL_INACTIVE, CANCELLED, add_identifier, end_identifier
from external_ids.views import ADDED_TO_ANIMAL, CORRECTED, ENDED_NOW, NOT_ANIMAL_OWN

pytest_plugins = ["accessions.tests.language_fixtures"]
pytestmark = pytest.mark.django_db

EVERY = ["en", *CHOSEN]
HEADING = 'id="external-identifiers-heading"'
CLOSED = (
    "Reactivate the animal to add or correct identifiers of other systems; they can still be ended."
)
REASON = "Read again (2)."


def own_words(code, text, context=None):
    """`text` in the language `code`, which must have words of its own for it."""
    own = in_words(code, text, context)
    assert (own == text) is (code == "en"), f"{code}: {text!r}"
    return shown(own).strip()


def panel_of(page):
    body = main_part(page)[1]
    return body[body.index(HEADING) :].split("</section>")[0]


def said(page):
    """What the page says of the last save."""
    text = main_part(page)[1].split('class="vr-messages"')[1].split("</div>")[0]
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", text)).strip()


def offered(client, url):
    """The systems as the form showed them, which it sends back."""
    page = client.get(url).content.decode()
    return re.search(r'name="shown" value="([^"]+)"', page).group(1)


@pytest.fixture
def on_animal(add, rex, visits):
    return add(rex, visits, "P {0} (7)")


@pytest.mark.parametrize("code", EVERY)
def test_an_animals_panel_is_in_the_persons_language(
    rex, on_animal, visits, add, cs, read_in, code
):
    other = ExternalSystem.objects.create(code="OLD", name="Old clinic", scheme="Visit (old)")
    ended = add_identifier(
        actor=cs,
        kind="animal",
        record_id=rex.pk,
        system=other,
        system_shown=str(other),
        value="P-78",
        demonstration=True,
    )
    end_identifier(actor=cs, identifier_id=ended.pk, expected_revision=1, reason=REASON)
    url = reverse("animal:detail", args=[rex.pk])
    client = read_in(code, cs)
    panel = panel_of(client.get(url))
    assert 'lang="en"' not in panel
    system = "external identifier"
    words = {
        own_words(code, "External identifiers"),
        own_words(code, "Add external identifier"),
        own_words(code, NOT_ANIMAL_OWN),
        own_words(code, "Identifier"),
        own_words(code, "Added", "column"),
        shown(in_words(code, "Status")),
        shown(in_words(code, "Actions")),
        own_words(code, "System", system),
        own_words(code, "Current", system),
        own_words(code, "Ended", system),
        own_words(code, "(external identifier)"),
        own_words(code, "Demonstration value"),
        own_words(code, "External identifier actions"),
        own_words(code, "Correct external identifier"),
        own_words(code, "End external identifier"),
    }
    assert words <= texts(panel), words - texts(panel)
    assert {"P {0} (7)", "P-78", visits.name, visits.scheme, "Old clinic", "Visit (old)"} <= {
        text.removeprefix("· ") for text in texts(panel)
    }
    assert own_words(code, CLOSED) not in texts(panel)
    Animal.objects.filter(pk=rex.pk).update(is_active=False)
    closed = texts(panel_of(client.get(url)))
    assert own_words(code, CLOSED) in closed
    assert not {own_words(code, "Add external identifier")} & closed
    assert own_words(code, "End external identifier") in closed


def test_an_accessions_and_a_specimens_panel_stay_in_english(
    accession, specimen, visits, referral, add, cs, read_in
):
    add(accession, visits, "V-1")
    add(specimen, referral, "R-1")
    for name, record in (
        ("accessions:detail", accession),
        ("accessions:specimen-detail", specimen),
    ):
        url = reverse(name, args=[record.pk])
        english, own = (panel_of(read_in(code, cs).get(url)) for code in ("en", "ar"))
        assert english == own and "Correct external identifier" in own


@pytest.mark.parametrize("code", EVERY)
def test_an_animals_page_confirms_in_words(rex, visits, cs, read_in, code):
    client = read_in(code, cs)
    page_url, url = (
        reverse("animal:detail", args=[rex.pk]),
        reverse("external_ids:add", args=["animal", rex.pk]),
    )
    token = offered(client, url)
    page = client.post(url, {"system": visits.pk, "value": "P-1", "shown": token}, follow=True)
    assert page.redirect_chain[-1][0] == page_url
    wanted = own_words(code, ADDED_TO_ANIMAL)
    assert wanted.replace("{number}", rex.number).replace("{system}", str(visits)) in said(page)
    added = ExternalIdentifier.objects.get()
    for name, revision, given, text in (
        ("correct", 1, {"value": "P-2"}, CORRECTED),
        ("end", 2, {}, ENDED_NOW),
    ):
        page = client.post(
            reverse(f"external_ids:{name}", args=[added.pk]),
            {**given, "reason": REASON, "expected_revision": revision},
            follow=True,
        )
        assert page.redirect_chain[-1][0] == page_url
        assert own_words(code, text) in said(page)
    Animal.objects.filter(pk=rex.pk).update(is_active=False)
    page = client.get(url, follow=True)
    assert page.redirect_chain[-1][0] == page_url
    assert own_words(code, ANIMAL_INACTIVE) in said(page)


@pytest.mark.parametrize("kind", ["accession", "specimen"])
def test_an_accessions_and_a_specimens_page_confirm_in_english(
    request, kind, accession, visits, cs, read_in
):
    record = request.getfixturevalue(kind)
    client = read_in("ar", cs)
    url = reverse("external_ids:add", args=[kind, record.pk])
    token = offered(client, url)
    page = client.post(url, {"system": visits.pk, "value": "V-1", "shown": token}, follow=True)
    assert f"Identifier of {visits} added to {kind.title()} " in said(page)
    added = ExternalIdentifier.objects.get()
    for name, revision, given, text in (
        ("correct", 1, {"value": "V-2"}, CORRECTED),
        ("end", 2, {}, ENDED_NOW),
    ):
        page = client.post(
            reverse(f"external_ids:{name}", args=[added.pk]),
            {**given, "reason": REASON, "expected_revision": revision},
            follow=True,
        )
        assert text in said(page) and in_words("ar", text) not in said(page)


def test_a_cancelled_accession_refuses_in_english(accession, visits, cs, read_in):
    client = read_in("ar", cs)
    cancel_accession(actor=cs, accession_id=accession.pk, expected_revision=1, reason="Twice")
    url = reverse("external_ids:add", args=["accession", accession.pk])
    assert CANCELLED in said(client.get(url, follow=True))
