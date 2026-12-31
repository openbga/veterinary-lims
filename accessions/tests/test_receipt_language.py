"""Receive accession uses the animal form's fields, refusals and duplicate notice. That form is in
the person's language (animals/tests/test_animal_form_languages.py), and this page is still in
English: it reads the same whatever language the person chose (core.language)."""

import re

import pytest
from django.utils import timezone

from accessions.models import Accession

from .language_fixtures import CHOSEN, main_part
from .test_views import receive_data, receive_url, row

pytest_plugins = ["accessions.tests.language_fixtures"]
pytestmark = pytest.mark.django_db

CHIP = "985112003456789"


PARTS = re.compile(
    r'<fieldset.*?</fieldset>|<table.*?</table>|<p class="mb-[01]">(?!<span).*?</p>'
    r"|Check identifier",
    re.S,
)


def drawn(page):
    """The page's sections, comparison and notice with its label, without what differs from one
    answer to the next (its tokens and times). What is around them is the frame's, translated on
    every page."""
    tag, body = main_part(page)
    assert page.status_code == 200
    assert ('lang="en"' in tag) is (page.context["LANGUAGE_CODE"] != "en")
    body = "\n".join(PARTS.findall(body))
    body = re.sub(r"<span[^>]*></span>", "", body)  # the word before a refusal, an attribute
    body = re.sub(r'<input type="hidden"[^>]*>', "", body)
    return re.sub(r"\d{2}:\d{2}(:\d{2}(\.\d+)?)?", "", body)


@pytest.mark.parametrize("code", CHOSEN)
def test_the_new_animal_rows_stay_in_english(cs, clinic, dog, rex, read_in, code):
    rex.identifiers.create(scheme="microchip", value=CHIP)
    now = timezone.now()

    def pages(language):
        client = read_in(language, cs)
        animal = {"client": clinic.pk, "species": dog.pk, "sex": "female"}

        def post(**given):
            rows = {**animal, **given}
            count = {"animal-TOTAL_FORMS": "1"}
            return client.post(
                receive_url(clinic), receive_data(cs, clinic, now, **count, **row(0, **rows))
            )

        yield client.get(receive_url(clinic))
        yield post(breed_text="Cross", estimated_age_value="2", identifier_value="AB12")
        yield post(estimated_age_unit="years", identifier_scheme="tattoo")
        yield post(identifier_scheme="microchip", identifier_value="12")
        yield post(identifier_scheme="microchip", identifier_value=CHIP)

    english, own = [list(map(drawn, pages(language))) for language in ("en", code)]
    assert "Choose the unit of the estimated age." in english[1]
    assert "Write the identifier, or clear its scheme." in english[2]
    assert "Check identifier" in english[4] and "is held by" in english[4]
    assert "save anyway" in english[4]
    for number, body in enumerate(own):
        assert body == english[number], number
    assert not Accession.objects.exists()
