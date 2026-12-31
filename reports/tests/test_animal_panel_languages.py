"""The accessions and earlier results of an animal's page in the person's language, like the page
(core.language): numbers, codes, names, results and deviations stay as released."""

import re

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import translation

from accessions.tests.language_fixtures import (
    CHOSEN,
    in_words,
    left_in_english,
    main_part,
    shown,
    texts,
)
from accessions.wording import STATUS_NAMES
from accounts.models import User
from core.grids import INVALID_PAGE_SIZE
from core.models import AccessRecord
from reports.display import COPIED_KINDS, KIND_NAMES
from reports.models import Kind, ReportVersion

from .earlier_examples import repeat_submission

pytest_plugins = ["accessions.tests.language_fixtures"]
pytestmark = pytest.mark.django_db

EVERY = ["en", *CHOSEN]
TITLE = "Accessions and earlier results"
NO_VALUES = "No eligible released values."
DEVIATION = "Deviation on receipt: <bdi>%(statement)s</bdi>"
# Written the same in these languages.
SAME = {("Animal", "es"), ("Animal", "fr"), ("Animal", "pt"), ("Status", "id")}


def panel_of(page):
    body = main_part(page)[1]
    return body[body.index('id="animal-accessions-heading"') :].split("</section>")[0]


def own_words(code, text, context=None):
    own = in_words(code, text, context)
    assert (own == text) is (code == "en" or (text, code) in SAME), f"{code}: {text!r}"
    return shown(own).strip()


def test_the_panel_reads_in_the_persons_language(seeded, read_in, monkeypatch):
    from reports import earlier

    urls = repeat_submission()
    staff = User.objects.get(username="demo_technologist")
    line = re.compile(r"[A-Z0-9-]+ / [A-Z0-9-]+")
    frozen = earlier.animal_values

    def with_a_deviation(rows):
        """The first value of each report says how its specimen came."""
        values = frozen(rows)
        for group in values.values():
            group[0]["statement"] = "Clotted <1 ml> (2)"
        return values

    monkeypatch.setattr(earlier, "animal_values", with_a_deviation)
    english = panel_of(read_in("en", staff).get(urls["animal"]))
    version = ReportVersion.objects.get(code=urls["report"])
    counts = set()
    for code in EVERY:
        client = read_in(code, staff)
        client.get(urls["animal"])
        with CaptureQueriesContext(connection) as queries:
            page = client.get(urls["animal"])
        counts.add(len(queries))
        panel = panel_of(page)
        assert 'lang="en"' not in panel
        words = {
            own_words(code, TITLE),
            own_words(code, "Component", "test line"),
            own_words(code, "All components"),
            own_words(code, "Apply"),
            own_words(code, "Accession"),
            own_words(code, "Status"),
            own_words(code, "Submitter"),
            own_words(code, "Report"),
            own_words(code, "Released results"),
            own_words(code, NO_VALUES),
            own_words(code, "(demonstration value)"),
        }
        assert words <= texts(panel), (code, words - texts(panel))
        shown_accessions = page.context["animal_accessions"]
        with translation.override(code):
            kind = str(COPIED_KINDS[version.kind_label])
            statuses = {str(STATUS_NAMES[item.status]) for item in shown_accessions}
        assert {kind, *statuses} <= texts(panel)
        # Results, codes and the deviation stay as released, each set apart.
        value = next(item.earlier_values[0] for item in shown_accessions if item.earlier_values)
        assert f"<bdi>{value['test']} / {value['line']}</bdi>" in panel
        assert f"<bdi>{value['value']} {value['unit']}</bdi>" in panel
        said = in_words(code, DEVIATION)
        assert (said == DEVIATION) is (code == "en")
        assert said.replace("%(statement)s", "Clotted &lt;1 ml&gt; (2)") in panel
        for text, given in (
            ('Received <time datetime="%(iso)s">%(day)s</time>', None),
            ('Collected <time datetime="%(day)s">%(day)s</time>', value["collected_on"]),
        ):
            own = in_words(code, text)
            assert (own == text) is (code == "en"), code
            if given:
                assert own.replace("%(day)s", given) in panel
        if code != "en":
            records = {text for text in texts(english) if line.fullmatch(text)}
            records |= {kind}  # Final is the same word in some languages
            records |= {urls["report"], "BILE-ACIDS", "Clotted <1 ml> (2)"}
            records |= {item.submitter.name for item in page.context["animal_accessions"]}
            records |= {
                item.submitter_site.name
                for item in page.context["animal_accessions"]
                if item.submitter_site
            }
            records |= {item.number for item in page.context["animal_accessions"]}
            for item in page.context["animal_accessions"]:
                for each in item.earlier_values:
                    records |= {each["report"], each["specimen"]}
                    records |= {f"{each['value']} {each['unit']}".strip()}
            left = left_in_english(english, panel, records)
            assert left <= {text for text, same in SAME if same == code}, code
    assert len(counts) == 1
    seen = AccessRecord.objects.count()
    read_in("ar", staff).get(urls["animal"])
    assert AccessRecord.objects.count() > seen  # reading earlier results is still recorded


def test_a_filter_that_cannot_be_applied_says_so(seeded, read_in):
    urls = repeat_submission()
    staff = User.objects.get(username="demo_technologist")
    title = "These filters cannot be applied"
    for code in EVERY:
        client = read_in(code, staff)
        panel = panel_of(client.get(urls["animal"], {"per_page": "7"}))
        assert {own_words(code, INVALID_PAGE_SIZE), own_words(code, title)} <= texts(panel)
        panel = panel_of(client.get(urls["animal"], {"component": "0"}))
        assert {own_words(code, title), own_words(code, "Component", "test line")} <= texts(panel)


def test_every_kind_a_copy_names_is_worded():
    """A copy keeps ReportVersion.kind_label; the page finds the same name back from it."""
    labels = {
        ReportVersion(kind=kind, amendment_id=amendment).kind_label: KIND_NAMES[
            kind, amendment is not None
        ]
        for kind in Kind
        for amendment in (None, 1)
    }
    assert COPIED_KINDS == labels
    assert all(str(name) == label for label, name in COPIED_KINDS.items())
