"""Worklists and a section's worklist in the person's language (core.language): their columns,
statuses, filters and messages are translated, while sections, names and tests stay as the
laboratory entered them. An order's own page is still in English."""

import re

import pytest
from django.urls import reverse
from django.utils import translation

from accessions.order_forms import WorklistFilter
from accessions.order_models import OPEN_STATUSES, OrderedTest, OrderStatus
from accessions.orders import order_panel
from accessions.specimen_models import Specimen
from accessions.wording import OPEN_ORDER_NAMES
from catalog.models import Section
from catalog.panels import create_panel

from .language_fixtures import CHOSEN, in_words, left_in_english, main_part, shown, texts
from .order_fixtures import place
from .order_fixtures import shown as revision_numbers
from .pool_fixtures import set_limit, store

pytest_plugins = [
    "accessions.tests.language_fixtures",
    "accessions.tests.order_fixtures",
    "accessions.tests.pool_fixtures",
]

INDEX = reverse("accessions:worklists")


def worklist(section):
    return reverse("accessions:worklist", args=[section.pk])


def cells(body):
    return body[body.index("<tbody>") : body.index("</tbody>")]


def test_every_open_status_has_a_name():
    assert set(OPEN_ORDER_NAMES) == set(OPEN_STATUSES)
    assert all(str(OPEN_ORDER_NAMES[status]) == status.label for status in OPEN_STATUSES)


@pytest.mark.parametrize("code", CHOSEN)
def test_every_filter_is_worded_in_every_language(code):
    marked = []
    for field in WorklistFilter.base_fields.values():
        marked += [field.label, *(label for _value, label in getattr(field, "choices", ()))]
    assert len(marked) == 8
    for word in marked:
        with translation.override("en"):
            english = str(word)
        with translation.override(code):
            own = str(word)
        if (code, english) != ("fr", "Routine"):  # the same word in French
            assert (own == english) is (english == "STAT"), f"{code}: {english!r}"


@pytest.mark.django_db
def test_both_pages_are_in_the_persons_language_with_records_as_entered(make_user, seeded, read_in):
    """Every text of the English pages either changes or is a record. The rows are the same."""
    reader = make_user("work-words", "technologist")
    sections = list(Section.objects.filter(is_active=True))
    urls = [INDEX, *(worklist(section) for section in sections)]
    english = {url: read_in("en", reader).get(url, {"per_page": 100}) for url in urls}
    spanish = {url: read_in("es", reader).get(url, {"per_page": 100}) for url in urls}
    orders = OrderedTest.objects.select_related(
        "accession", "specimen__specimen_type", "specimen__subject__species", "test_revision"
    )
    records = {"STAT", *(section.name for section in sections)}
    for order in orders:
        records |= {
            order.accession.number,
            order.specimen.code,
            order.specimen.specimen_type.name,
            order.specimen.subject.label,
            order.specimen.subject.species_name,
            order.test_name,
            order.test_code,
        }
    listed = 0
    for url in urls:
        tag, body = main_part(english[url])
        assert "lang=" not in tag and 'lang="' not in body
        tag, own = main_part(spanish[url])
        assert 'lang="es"' in tag and 'lang="en"' not in own
        kept = left_in_english(body, own, records)
        assert not kept, f"{url}: still in English {sorted(kept)}"
        if url != INDEX:
            rows = [order.pk for order in english[url].context["page_obj"]]
            assert rows == [order.pk for order in spanish[url].context["page_obj"]]
            listed += len(rows)
    assert listed
    assert "<title>Listas de trabajo · " in spanish[INDEX].content.decode()
    named = f"<title>Lista de trabajo de {sections[0].name} · "
    assert named in spanish[worklist(sections[0])].content.decode()


@pytest.mark.django_db
@pytest.mark.parametrize("code", CHOSEN)
def test_the_empty_unmatched_and_refused_states(make_user, read_in, clinpath, code):
    client = read_in(code, make_user("work-states", "technologist"))
    url = worklist(clinpath)
    empty = shown(main_part(client.get(url))[1])
    for text in (
        "Nothing to work",
        "Orders of this section's tests appear here when they are placed, and leave when they are "
        "complete or cancelled.",
    ):
        assert in_words(code, text) != text and in_words(code, text) in empty
    unmatched = shown(main_part(client.get(url, {"q": "nothing", "outside": "yes"}))[1])
    assert in_words(code, "No open orders match these filters") in unmatched
    assert in_words(code, "Ordered outside the rule") in unmatched  # the filter's chip
    refused = shown(main_part(client.get(url, {"priority": "rush"}))[1])
    assert (
        in_words(
            code, "Correct the highlighted filter above. No orders are hidden by an invalid filter."
        )
        in refused
    )


@pytest.mark.django_db
@pytest.mark.parametrize("code", CHOSEN)
def test_worklists_before_the_first_section(make_user, read_in, code):
    assert not Section.objects.exists()
    body = shown(main_part(read_in(code, make_user("work-none", "billing")).get(INDEX))[1])
    for text in (
        "No sections yet",
        "A supervisor adds the laboratory's sections in the catalog; each section gets a worklist.",
    ):
        assert in_words(code, text) != text and in_words(code, text) in body


@pytest.fixture
def work(sup, specimen, chem, cbc, titre):
    """Clinical pathology's STAT order in progress and its order outside the catalog's rule, and
    serology's order from a panel."""
    (started,) = place(sup, specimen, chem, priority="stat")
    OrderedTest.objects.filter(pk=started.pk).update(status=OrderStatus.IN_PROGRESS)
    place(sup, specimen, cbc, outside_reason="Asked by the clinic.")
    panel = create_panel(actor=sup, code="SCREEN", name="Screening panel", tests=[titre])
    order_panel(
        actor=sup,
        specimen_id=specimen.pk,
        expected_revision=Specimen.objects.get(pk=specimen.pk).revision,
        panel=panel,
        panel_revision_shown=panel.current_revision.number,
        revisions_shown=revision_numbers(titre),
    )
    return started


@pytest.mark.django_db
@pytest.mark.parametrize("code", ["en", *CHOSEN])
def test_each_status_priority_and_mark_is_worded(
    make_user, read_in, work, clinpath, serology, code
):
    client = read_in(code, make_user("work-marks", "supervisor"))
    _tag, body = main_part(client.get(worklist(clinpath)))
    table = texts(cells(body))
    for text, context in (
        ("Ordered", "order status"),
        ("In progress", "order status"),
        ("Routine", "priority"),
        ("Outside the catalog's rule", None),
    ):
        assert in_words(code, text, context) in table, text
    assert "STAT" in table
    assert ("Outside the catalog's rule" in table) is (code == "en")
    assert "<bdi>Chemistry panel</bdi>" in body
    _tag, body = main_part(client.get(worklist(serology)))
    assert f'{in_words(code, "Panel")} <span class="vr-id">SCREEN</span>' in body


@pytest.mark.django_db
def test_a_retired_section_with_open_orders_says_so(make_user, read_in, work, clinpath):
    Section.objects.filter(pk=clinpath.pk).update(is_active=False)
    _tag, body = main_part(read_in("fr", make_user("work-retired", "technologist")).get(INDEX))
    assert f"<bdi>{clinpath.name}</bdi></a> <span" in body
    assert "(retirée)" in body and "(retired)" not in body


@pytest.mark.django_db
def test_right_to_left_sets_each_record_apart(make_user, sup, sources, titre, serology, read_in):
    pool = store(sup, sources, reference="EX 114 77")
    set_limit(sup, titre, sources)
    place(sup, pool, titre)
    place(sup, sources[0], titre)
    client = read_in("ar", make_user("work-rtl", "technologist"))
    tag, body = main_part(client.get(worklist(serology)))
    assert 'lang="ar"' in tag
    assert 'عينة مجمَّعة <span class="vr-id-text">EX 114 77</span> <bdi class="vr-muted">' in body
    subject = sources[0].subject
    named = f'<bdi>{subject.label}</bdi> <bdi class="vr-muted">{subject.species_name}</bdi>'
    assert named in body and '<bdi class="vr-muted">Serum</bdi>' in body
    name = f'<span class="vr-id-text">{serology.name}</span>'
    assert f"قائمة عمل {name}</h1>" in body
    assert f'aria-current="page">{name}</li>' in body


@pytest.mark.django_db
def test_the_demonstration_mark_follows_the_identifier(make_user, sup, read_in, add, chem):
    """Outside the identifier's own span, which never wraps: on a phone the mark can take the next
    line instead of running off the card."""
    specimen = add(decision="accepted", is_demonstration=True)
    place(sup, specimen, chem)
    reader = make_user("work-demo", "technologist")
    for code, mark in (("en", "demonstration"), ("fr", "démonstration"), ("ar", "تجريبية")):
        _tag, body = main_part(read_in(code, reader).get(worklist(chem.section)))
        assert f'<span class="vr-id vr-id-wrap">{specimen.code}</span> ({mark}) <bdi' in body


@pytest.mark.django_db
def test_a_list_of_orders_still_in_english_counts_them_in_the_persons_language(
    make_user, read_in, work
):
    page = read_in("fr", make_user("work-count", "technologist")).get(
        reverse("results:worklist", args=[work.test.section_id])
    )
    tag, body = main_part(page)
    assert 'lang="en"' in tag and "No due date" in body
    count = body[re.search(r'class="vr-count[" ]', body).start() :]
    assert "analyses" in count[: count.index("</p>")]


@pytest.mark.django_db
def test_an_orders_own_page_is_still_in_english(make_user, read_in, work):
    page = read_in("fr", make_user("work-detail", "technologist")).get(
        reverse("accessions:order-detail", args=[work.pk])
    )
    tag, body = main_part(page)
    assert 'lang="en"' in tag
    assert "In progress" in shown(body) and not re.search(r"\bEn cours\b", shown(body))
