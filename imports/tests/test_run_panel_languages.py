"""The Result files panel on a run's page in the person's language (core.language), like the page.
File, test and people's names stay as recorded; the import and mapping pages are in English."""

import pytest
from django.urls import reverse

from accessions.tests.language_fixtures import CHOSEN, in_words, left_in_english, main_part, texts
from imports.tests.conftest import csv_bytes, imported, mapping_for
from runs.models import Decision
from runs.services import DECIDED
from runs.tests.conftest import decide

pytest_plugins = ["accessions.tests.language_fixtures"]

HEADER = ("Well", "Albumin", "Glucose", "Heartworm", "Note")
FILE = "plate (2).csv"
COLUMNS = ("File", "Imported", "Values set")


def panel_in(read_in, code, user, run):
    body = main_part(read_in(code, user).get(reverse("runs:detail", args=[run.pk])))[1]
    return body.split('aria-labelledby="result-files-heading"', 1)[1].split("</section>")[0]


def own_words(code, text, context=None):
    own = in_words(code, text, context)
    assert (own == text) is (code == "en" or (code, text) == ("id", "File")), f"{code}: {text!r}"
    return own


@pytest.mark.django_db
@pytest.mark.parametrize("code", ["en", *CHOSEN])
def test_a_test_without_a_mapping_says_who_sets_one_up(sup, tech, plate_run, read_in, code):
    missing = own_words(code, "<bdi>%(test)s</bdi> has no result file mapping.")
    link = own_words(
        code, '<a href="%(mapping_url)s">Set up the mapping</a> to import its files.'
    ) % {"mapping_url": reverse("imports:mapping-edit", args=[plate_run.test_id])}
    ask = own_words(code, "A supervisor sets one up before files can be imported.")
    for user, keeps in ((sup, True), (tech, False)):
        panel = panel_in(read_in, code, user, plate_run)
        assert missing % {"test": plate_run.test.name} in panel
        assert (link in panel) is keeps and (ask in panel) is not keeps
        assert own_words(code, "Result files") in texts(panel)
        assert own_words(code, "No result files") in texts(panel)
        body = "Files imported onto this run appear here, each with the values it set."
        assert own_words(code, body) in texts(panel)


@pytest.mark.django_db
def test_the_files_on_a_run_before_and_after_its_decision(sup, tech, order, plate_run, read_in):
    mapping_for(sup, plate_run.test)
    imported(tech, plate_run, csv_bytes(HEADER, ("A1", "31.5", "", "", "")), name=FILE)
    english = panel_in(read_in, "en", tech, plate_run)
    for code in ("en", *CHOSEN):
        panel = panel_in(read_in, code, tech, plate_run)
        assert {own_words(code, text, "result file") for text in COLUMNS} <= texts(panel)
        assert own_words(code, "Import result file") in texts(panel)
        assert f"<bdi>{FILE}</bdi></a>" in panel
        if code == "es":
            person = tech.get_full_name() or tech.username
            assert not left_in_english(english, panel, {FILE, person})
    decide(sup, plate_run, Decision.REJECTED, "Wrong lot.")
    for code in ("en", *CHOSEN):
        panel = panel_in(read_in, code, tech, plate_run)
        decided = "The run is decided, so no more files are imported onto it."
        assert own_words(code, decided).replace("\xa0", " ") in texts(panel)
        assert own_words(code, "Import result file") not in texts(panel)
        # The import page returns to the run, which says why in its own language.
        url = reverse("imports:import", args=[plate_run.pk])
        page = read_in(code, tech).get(url, follow=True)
        assert page.redirect_chain == [(reverse("runs:detail", args=[plate_run.pk]), 302)]
        said = texts(main_part(page)[1])
        assert own_words(code, DECIDED).replace("\xa0", " ") in said
