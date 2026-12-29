"""The Control materials list in the person's language (core.language): its columns, filters, range
wording, messages and what it confirms after a material is saved are translated, while names, codes,
values and units stay as recorded. The forms that add and change a material are still in English."""

import html
import re
from decimal import Decimal

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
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
from catalog.models import Unit
from runs.forms import MaterialFilter
from runs.materials import change_material, create_material
from runs.models import ControlMaterial, ControlReading

from .conftest import add_material, line_id, new_run, record

pytest_plugins = ["accessions.tests.language_fixtures"]

URL = reverse("runs:materials")
KEPT = "control material"  # the catalogues' context for a material's status and ranges
# Written the same in these languages.
SAME = {"Material": {"es", "pt"}, "Status": {"id"}}


def own_words(code, text, context=None):
    """`text` in the language `code`, which must have words of its own for it."""
    own = in_words(code, text, context)
    assert (own == text) is (code == "en" or code in SAME.get(text, ())), f"{code}: {text!r}"
    return own


def row_of(page, material):
    """The list's row of `material`, with its markup."""
    body = main_part(page)[1]
    rows = body[body.index("<tbody>") : body.index("</tbody>")].split("</tr>")
    [row] = [row for row in rows if f"<bdi>{material.name}</bdi>" in row]
    return row


def ranges_in(code, line, *, low="", high=""):
    """How the language `code` words a range of `line`, as a reader gets it."""
    ends = {"line": line}
    if low and high:
        text, ends["low"], ends["high"] = "<bdi>%(line)s</bdi>: %(low)s to %(high)s", low, high
    elif low:
        text, ends["low"] = "<bdi>%(line)s</bdi>: at least %(low)s", low
    else:
        text, ends["high"] = "<bdi>%(line)s</bdi>: at most %(high)s", high
    return re.sub(r"</?bdi>", "", own_words(code, text) % ends)


def read(markup):
    """What a reader gets of `markup`: the tags add no space of their own."""
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", markup)).strip()


@pytest.fixture
def kept(sup, panel, material):
    """`material` (ALB from 30 to 34, GLU at least 4.5), one with a highest value only that is
    inactive, and one without a range."""
    alb = line_id(panel, "ALB")
    high = create_material(
        actor=sup, test_id=panel.pk, name="Level 2 (high)", ranges={alb: ("", "61.50")}
    )
    change_material(
        actor=sup,
        material_id=high.pk,
        expected_revision=high.revision,
        name=high.name,
        is_active=False,
        ranges={alb: ("", "61.50")},
        reason="The lot ran out.",
    )
    bare = create_material(actor=sup, test_id=panel.pk, name="Blank water", ranges={})
    return {"both": material, "high": high, "bare": bare}


@pytest.mark.parametrize("code", CHOSEN)
def test_the_filter_is_worded_in_every_language(code):
    test, active = MaterialFilter.base_fields["test"], MaterialFilter.base_fields["active"]
    assert [value for value, _label in active.choices] == ["", "all", "yes", "no"]
    marked = [test.label, test.empty_label, active.label, *dict(active.choices).values()]
    for word in marked:
        with translation.override("en"):
            english = str(word)
        with translation.override(code):
            same = code in SAME.get(english, ())
            assert (str(word) == english) is same, f"{code}: {english!r}"


@pytest.mark.django_db
def test_the_list_is_in_the_persons_language_with_records_as_recorded(kept, sup, read_in):
    """Every text of the English page either changes or is a record. The rows are the same."""
    english = read_in("en", sup).get(URL)
    tag, body = main_part(english)
    assert "lang=" not in tag and 'lang="' not in body
    words = {"Control materials", "New control material", "Ranges", "No ranges", "Inactive"}
    assert words <= texts(body)
    french = read_in("fr", sup).get(URL)
    tag, own = main_part(french)
    assert 'lang="fr"' in tag and 'lang="en"' not in own
    assert "<title>Matériaux de contrôle · " in french.content.decode()
    assert ">Séries analytiques</a>" in own  # the way back to the runs
    test = kept["both"].test
    records = {material.name for material in kept.values()} | {test.code, test.name}
    for limit in kept["both"].ranges.select_related("component__unit"):
        records |= {limit.component.name, limit.lowest, limit.highest}
    records.add(kept["high"].ranges.get().highest)
    left = left_in_english(body, own, records)
    assert not left, f"still in English {sorted(left)}"
    assert len(english.context["page_obj"]) == 3
    assert list(english.context["page_obj"]) == list(french.context["page_obj"])


@pytest.mark.django_db
@pytest.mark.parametrize("code", ["en", *CHOSEN])
def test_the_columns_ranges_and_statuses(kept, sup, read_in, code):
    page = read_in(code, sup).get(URL)
    body = main_part(page)[1]
    for text, context in (("Material", KEPT), ("Test", None), ("Ranges", KEPT), ("Status", None)):
        assert f'data-vr-col-label="{own_words(code, text, context)}"' in body, text
    for text in ("Control materials", "New control material"):
        assert own_words(code, text) in texts(body), text
    assert f'placeholder="{own_words(code, "Material or test")}"' in body
    both, high, bare = (row_of(page, kept[name]) for name in ("both", "high", "bare"))
    alb, glu = (
        kept["both"].ranges.select_related("component__unit").get(component__code=line)
        for line in ("ALB", "GLU")
    )
    unit = f" {alb.component.unit.symbol}" if alb.component.unit else ""
    assert ranges_in(code, alb.component.name, low="30", high=f"34{unit}") in read(both)
    assert glu.highest == "" and glu.lowest.startswith("4.5")
    assert ranges_in(code, glu.component.name, low=glu.lowest) in read(both)
    assert ranges_in(code, alb.component.name, high=f"61.5{unit}") in read(high)
    none = own_words(code, "No ranges", KEPT)
    assert none in texts(bare) and none not in texts(both) | texts(high)
    active, inactive = own_words(code, "Active", KEPT), own_words(code, "Inactive", KEPT)
    assert active in texts(both) and inactive not in texts(both)
    assert inactive in texts(high) and active not in texts(high)


@pytest.mark.django_db
def test_the_unit_follows_the_last_value_of_a_range(sup, panel, material):
    """Once, after the highest value or, without one, the lowest; a line without a unit has none."""
    line = panel.components.get(code="ALB")
    line.unit = Unit(symbol="g/L")
    limit = material.ranges.get(component=line)
    limit.component = line
    assert (limit.lowest, limit.highest, limit.text) == ("30", "34 g/L", "30 to 34")
    limit.high = None
    assert (limit.lowest, limit.highest, limit.text) == ("30 g/L", "", "at least 30")
    limit.low, limit.high = None, 34 * limit.low / 30
    assert (limit.lowest, limit.highest, limit.text) == ("", "34 g/L", "at most 34")
    line.unit = None
    assert limit.highest == "34"
    limit.low, limit.high = Decimal(0), Decimal("0.000")  # zero is a limit, not a missing one
    assert (limit.lowest, limit.highest, limit.text) == ("0", "0", "0 to 0")
    limit.high = None
    assert (limit.lowest, limit.highest, limit.text) == ("0", "", "at least 0")


@pytest.mark.django_db
def test_more_materials_take_no_more_queries(sup, tech, panel, material, read_in):
    client = read_in("ar", tech)
    client.get(URL)
    with CaptureQueriesContext(connection) as one:
        assert len(client.get(URL).context["page_obj"]) == 1
    ranges = {line_id(panel, "ALB"): ("30", "34"), line_id(panel, "GLU"): ("0", "")}
    for number in range(4):
        create_material(actor=sup, test_id=panel.pk, name=f"Level {number}", ranges=ranges)
    with CaptureQueriesContext(connection) as several:
        page = client.get(URL)
    assert len(page.context["page_obj"]) == 5
    assert len(several) == len(one)


@pytest.mark.django_db
def test_each_status_filters_the_list_in_every_language(kept, tech, read_in):
    active, inactive = {kept["both"], kept["bare"]}, {kept["high"]}
    for code in ("en", *CHOSEN):
        client = read_in(code, tech)
        for value, text, materials in (
            ("all", "All", active | inactive),
            ("yes", "Active", active),
            ("no", "Inactive", inactive),
        ):
            page = client.get(URL, {"active": value})
            assert set(page.context["page_obj"]) == materials, (code, value)
            body, words = main_part(page)[1], own_words(code, text, KEPT)
            assert re.search(rf'<option value="{value}" selected[^>]*>{words}</option>', body)
            if value == "all":  # narrows nothing, so the list names no filter
                assert 'class="vr-chips"' not in body
                continue
            chips = shown(body.split('class="vr-chips"')[1].split("</table>")[0])
            assert f"{own_words(code, 'Status')}: {words}" in chips, (code, value)


@pytest.mark.django_db
@pytest.mark.parametrize("code", CHOSEN)
def test_the_empty_refused_and_unmatched_states(tech, read_in, code):
    client = read_in(code, tech)
    adds = "A supervisor adds a control material of a test with the range of each numeric line."
    refusal = (
        "Correct the highlighted filter above. No control materials are shown until it is valid."
    )
    for query, wanted in (
        ({}, ("No control materials yet", adds)),
        ({"q": "nothing"}, ("No control materials match these filters",)),
        ({"q": "x" * 201}, (refusal,)),
        ({"active": "someday"}, (refusal,)),
    ):
        body = main_part(client.get(URL, query))[1]
        assert 'lang="en"' not in body
        for text in wanted:
            assert own_words(code, text) in shown(body), (query, text)


@pytest.mark.django_db
@pytest.mark.parametrize("code", CHOSEN)
def test_the_footer_counts_materials_in_words(material, tech, read_in, code):
    body = main_part(read_in(code, tech).get(URL))[1]
    foot = body[body.index("vr-pagination") :]
    assert own_words(code, "control materials", "list noun") in shown(foot)
    assert 'lang="en"' not in foot


@pytest.mark.django_db
def test_right_to_left_sets_each_record_apart(sup, tech, panel, read_in):
    alb = line_id(panel, "ALB")
    name = "<b>Level</b> 3 (C)"
    made = create_material(actor=sup, test_id=panel.pk, name=name, ranges={alb: ("-2.5", "4")})
    line = made.ranges.select_related("component__unit").get()
    page = read_in("ar", tech).get(URL)
    assert 'lang="ar"' in main_part(page)[0]
    body = main_part(page)[1]
    assert '<th scope="row"><bdi>&lt;b&gt;Level&lt;/b&gt; 3 (C)</bdi></th>' in body
    code = f'<span class="vr-id vr-muted">{panel.code}</span>'
    assert f"<td><div><bdi>{panel.name}</bdi> {code}</div></td>" in body
    # One element for the whole cell: on a phone each element directly in it is a column.
    low, high = (f'<span class="vr-id-text">{end}</span>' for end in ("-2.5", line.highest))
    assert (
        f"<td><div><div><bdi>{line.component.name}</bdi>: من {low} إلى {high}</div></div>" in body
    )


@pytest.mark.django_db
def test_a_saved_material_is_confirmed_in_the_persons_language(sup, panel, read_in):
    alb = line_id(panel, "ALB")
    values = {"name": "Level <1>", f"low_{alb}": "30", f"high_{alb}": "34"}
    for number, code in enumerate(("en", *CHOSEN)):
        client = read_in(code, sup)
        name = f"Level <{number}>"
        create = reverse("runs:material-create") + f"?test={panel.pk}"
        page = client.post(create, {**values, "name": name}, follow=True)
        assert page.redirect_chain == [(URL, 302)]
        text = own_words(code, "Control material {material} added.")
        assert text.format(material=name) in notices_of(page), code
        made = ControlMaterial.objects.get(name=name)
        given = {"expected_revision": made.revision, "is_active": "on", "reason": "New lot."}
        changed = {**values, **given, "name": name, f"high_{alb}": "35"}
        page = client.post(reverse("runs:material-edit", args=[made.pk]), changed, follow=True)
        assert page.redirect_chain == [(URL, 302)]
        text = own_words(code, "Control material {material} changed.")
        assert text.format(material=name) in notices_of(page), code
        assert "<bdi>Level &lt;" in main_part(page)[1]


def notices_of(page):
    """The page's notices as a reader gets them."""
    return html.unescape(
        read(main_part(page)[1].split('class="vr-messages"')[1].split("<table")[0])
    )


@pytest.mark.django_db
def test_the_forms_stay_in_english(sup, tech, order, panel, material, read_in):
    """The material's, and the one that records its values on a run, which shows the same range."""
    client = read_in("fr", sup)
    for url, wanted in (
        (reverse("runs:material-create"), {"New control material", "Continue"}),
        (reverse("runs:material-edit", args=[material.pk]), {"Active", "Save changes"}),
    ):
        tag, body = main_part(client.get(url))
        assert 'lang="en"' in tag and wanted <= texts(body), url
    run = new_run(tech, panel, gather=False)
    control = add_material(tech, run, material)
    given = {(control.pk, line_id(panel, line)): "31" for line in ("ALB", "GLU")}
    record(tech, run, given)
    assert ControlReading.objects.count() == 2
    tag, body = main_part(client.get(reverse("runs:record-controls", args=[run.pk])))
    assert 'lang="en"' in tag and "30 to 34" in shown(body) and "at least 4.5" in shown(body)


@pytest.mark.django_db
def test_who_reads_the_list_and_who_adds_a_material_in_any_language(
    material, sup, tech, clinic, make_user, read_in
):
    edit = reverse("runs:material-edit", args=[material.pk])
    for user, keeps in ((sup, True), (tech, False), (make_user("desk", "client_services"), False)):
        page = read_in("fr", user).get(URL)
        assert page.status_code == 200 and len(page.context["page_obj"]) == 1
        body = main_part(page)[1]
        assert (in_words("fr", "New control material") in texts(body)) is keeps
        assert (f'href="{edit}"' in body) is keeps
    portal = make_user("portal", client=clinic)
    assert read_in("fr", portal).get(URL).status_code in (403, 404)
