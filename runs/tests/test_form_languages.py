"""The forms that set up a run and change what is on it, record its control values and decide it, in
the person's language (core.language): titles, fields, help, choices, buttons and every refusal a
person can meet are translated, while numbers, tests, lines, animals, controls, materials, values,
units and names stay as recorded. Entering results by line and the run sheet are in English."""

import html
import re
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from django.core.exceptions import ValidationError
from django.db import OperationalError
from django.urls import reverse
from django.utils import translation

from accessions.days import laboratory_today
from accessions.models import Priority
from accessions.orders import cancel_order
from accessions.specimens import CONFLICT
from accessions.tests.language_fixtures import (
    CHOSEN,
    in_words,
    left_in_english,
    main_part,
    shown,
    texts,
)
from core.forms import REASON_HELP
from runs import acceptance, forms, materials, services, wording
from runs.materials import change_material
from runs.models import ControlMaterial, Decision, Layout, Run

from .conftest import (
    add_ctrl,
    add_material,
    add_to,
    decide,
    line_id,
    new_run,
    place,
    record,
    revision,
)
from .test_material_form_languages import DIALOG, errors_of, markup, says_its_language

pytest_plugins = ["accessions.tests.language_fixtures"]
pytestmark = pytest.mark.django_db

EVERY = ["en", *CHOSEN]
LAB_RUN = "laboratory run"
VALUE = "control value"
RANGE = "control range"
NEW = reverse("runs:create")
# Written the same in these languages.
SAME = {
    ("Control", "es"),
    ("Instrument", "fr"),
    ("Operator", "id"),
    ("Position", "fr"),
    ("Run", "id"),
    ("Routine", "fr"),
    ("(0 d)", "es"),
    ("(0 d)", "pt"),
}
CORRECTION_HELP = (
    "Needed only when a recorded value is changed, or recorded again after its range changed. Kept "
    "with the change in the record's history."
)
REFUSALS = (
    *(services.STALE, services.FULL, services.TAKEN, services.OPERATOR, services.TEST_RETIRED),
    *(services.FAR_DAY, services.NO_WELL, services.NO_POSITION, services.PLACE_TAKEN),
    *(services.NO_REASON, services.DECIDED, services.MATERIAL, services.REVIEWED_STAYS),
    *(acceptance.OPERATOR_DECIDES, acceptance.NOTHING_RECORDED, acceptance.CONTROL_MISSING),
    *(acceptance.CONTROL_OUTSIDE, acceptance.CONTROL_UNJUDGED, acceptance.ORDERS_OPEN),
    *(acceptance.REENTRY_OPEN, acceptance.REVIEWED_ON_RUN, acceptance.NO_VALUES),
    *(acceptance.REASON_UNUSED, acceptance.REJECTION_REASON, acceptance.VALUES_UNCHANGED),
    *(acceptance.STALE_VALUES, materials.NOT_A_NUMBER, materials.TOO_MANY_DIGITS),
)


def own_words(code, text, context=None):
    """`text` in the language `code`, which must have words of its own for it."""
    own = in_words(code, text, context)
    assert (own == text) is (code == "en" or (text, code) in SAME), f"{code}: {text!r}"
    return shown(own)


def url_of(name, run, *args):
    return reverse(f"runs:{name}", args=[run.pk, *args])


def has(code, body, *wanted):
    """Every one of `wanted`, a text or a text with its context, is on the page in `code`."""
    words = {own_words(code, *([each] if isinstance(each, str) else each)) for each in wanted}
    assert words <= texts(body), words - texts(body)


def titled(page, code, title, heading=None):
    """The page is in `code`, with the title in the tab and in the heading."""
    body = markup(page)
    assert says_its_language(page, code)
    assert f"<title>{title} · " in re.sub(r"\s+", " ", page.content.decode())
    assert f'<h1 class="vr-page-title">{heading or title}</h1>' in body
    return body


def refused(client, code, url, given, field, message, **values):
    """Posting `given` is refused at `field` (None: above the form) with `message` only."""
    page = client.post(url, given)
    words = own_words(code, message)
    assert errors_of(page, field, code) == [shown(words % values if values else words)]
    return page


def ranges_changed(actor, material, ranges):
    current = ControlMaterial.objects.get(pk=material.pk)
    change_material(
        actor=actor,
        material_id=material.pk,
        expected_revision=current.revision,
        name=current.name,
        is_active=True,
        ranges=ranges,
        reason="New lot.",
    )


@pytest.mark.parametrize("code", EVERY)
def test_the_form_that_sets_up_a_run(tech, panel, read_in, code):
    page = read_in(code, tech).get(NEW)
    body = titled(page, code, own_words(code, "New run"))
    has(
        code,
        body,
        *("Runs", "Test", "Choose a test", "A run holds the orders of one test.", "Set-up day"),
        "Instrument",
        "The instrument or bench as staff name it, such as its asset tag.",
        *(("Operator", LAB_RUN), "Choose the operator", ("Layout", LAB_RUN)),
        "Plate wells are filled down each column: A1, B1, C1 and on.",
        "Gather the open orders of this test",
        "STAT first, then the oldest received, up to the layout's places. Orders already on a run "
        "or sent out are left out.",
        "Set up run",
    )
    # A plate's rows × columns keep their order: an option holds no markup, so an isolate does it.
    options = re.findall(r'<option value="(\w+)"[^>]*>([^<]+)</option>', body)
    drawn = {value: html.unescape(text) for value, text in options if value in Layout.values}
    plate = in_words(code, "{wells}-well plate ({size})")
    size = "\u20668 × 12\u2069" if code in ("ar", "ur") else "8 × 12"
    assert set(drawn) == set(Layout.values)
    assert drawn[Layout.PLATE_96] == plate.format(wells=96, size=size)
    assert drawn[Layout.LIST] == own_words(code, "No plate: numbered positions")
    if code == "en":
        assert drawn == {value: str(label) for value, label in Layout.choices}


@pytest.mark.parametrize("code", EVERY)
def test_the_form_that_adds_orders(tech, add, panel, more_orders, read_in, code):
    [routine] = more_orders(1)
    [stat] = more_orders(1, priority=Priority.STAT)
    [marked] = place(tech, add(decision="accepted", is_demonstration=True), panel)
    run = new_run(tech, panel, gather=False, layout=Layout.PLATE_24)
    client = read_in(code, tech)
    page = client.get(url_of("add-orders", run))
    body = titled(page, code, own_words(code, "Add orders"))
    has(
        code,
        body,
        *("Runs", "Orders", "Add orders"),
        "STAT first, then the oldest received. Each takes the next free place.",
    )
    day = run.set_up_on.isoformat()
    setup = in_words(code, 'Set-up day <time datetime="%(iso)s">%(day)s</time>')
    assert (
        f'<p>{own_words(code, "Run", LAB_RUN)} <span class="vr-id">{run.number}</span> · '
        f'<bdi>{panel.name}</bdi> (<span class="vr-id">{panel.code}</span>) · '
        f"{re.sub(chr(160), ' ', setup) % {'iso': day, 'day': day}}</p>" in body
    )
    labels = {
        int(pk): label
        for pk, label in re.findall(
            r'value="(\d+)"[^>]*>\s*<label class="form-check-label"[^>]*>(.*?)</label>', body
        )
    }
    subject = routine.specimen.subject
    received = in_words(code, "received {day} ({days} d)").format(
        day=f'<span class="vr-id-text text-nowrap">{laboratory_today().isoformat()}</span>', days=0
    )
    for order, priority in ((routine, "Routine"), (stat, "STAT"), (marked, "Routine")):
        mark = f" {in_words(code, '(demonstration)')}" if order == marked else ""
        urgency = priority if priority == "STAT" else own_words(code, priority, "priority")
        assert html.unescape(labels[order.pk]) == (
            f'<span><span class="vr-id-text">{order.specimen.code}</span>{mark} · '
            f"<bdi>{subject.label}</bdi> (<bdi>{subject.species_name}</bdi>) · {urgency} · "
            f"{received}</span>"
        )
    assert next(iter(labels)) == stat.pk
    # Nothing left to add.
    add_to(tech, run, [routine, stat, marked])
    has(
        code,
        main_part(client.get(url_of("add-orders", run)))[1],
        *("No orders to add", "Every open order of this test is on a run or sent out."),
    )


def test_an_order_says_the_day_the_laboratory_received_it_and_what_it_is_from(settings):
    """The day is the laboratory's, like the days counted since; a group and a pool are named."""
    settings.TIME_ZONE = "America/New_York"

    def order(**subject):
        subject = {"is_pool": False, "label": "", "species_name": "Bovine", **subject}
        specimen = SimpleNamespace(
            code="26-000009-1", is_demonstration=False, subject=SimpleNamespace(**subject)
        )
        accession = SimpleNamespace(received_at=datetime(2026, 3, 11, 1, 30, tzinfo=UTC))
        return SimpleNamespace(
            specimen=specimen, accession=accession, priority=Priority.ROUTINE, days_waiting=3
        )

    def label(code, **subject):
        with translation.override(code):
            return html.unescape(re.sub(r"<[^>]+>", "", wording.order_name(order(**subject))))

    end = "· Routine · received 2026-03-10 (3 d)"
    assert label("en") == f"26-000009-1 · Bovine {end}"
    herd = "GR-000004 North {herd} <b>"
    assert label("en", label=herd) == f"26-000009-1 · {herd} (Bovine) {end}"
    pool = {"is_pool": True, "number": "26-000009-P1", "label": "Pool 26-000009-P1"}
    assert label("en", **pool) == f"26-000009-1 · Pool 26-000009-P1 (Bovine) {end}"
    for code in CHOSEN:
        named = in_words(code, "Pool %(number)s") % {"number": "26-000009-P1"}
        assert named in re.sub("[\u2066\u2069]", "", label(code, **pool))
        assert "2026-03-10" in label(code) and "received" not in label(code)
    assert "\u206626-000009-P1\u2069" in label("ar", **pool)


@pytest.mark.parametrize("code", EVERY)
def test_the_form_that_adds_a_control(tech, panel, material, read_in, code):
    client = read_in(code, tech)
    for layout, place_name, help_text in (
        (Layout.LIST, ("Position", LAB_RUN), "Leave blank for the first free place."),
        (
            Layout.PLATE_24,
            ("Well", "plate"),
            "Such as H12. Leave blank for the first free well.",
        ),
    ):
        run = new_run(tech, panel, gather=False, layout=layout)
        page = client.get(url_of("add-control", run))
        body = titled(page, code, own_words(code, "Add control"))
        has(
            code,
            body,
            *("Control material", "None: a named control without values", place_name, help_text),
            "Its values are recorded on the run and judged against the material's ranges.",
            ("Control", LAB_RUN),
            "As staff name it on the bench, such as Positive control or Blank. Leave blank to use "
            "the material's name.",
            "Add control",
        )
        assert material.name in texts(body)


@pytest.mark.parametrize("code", EVERY)
def test_the_form_that_takes_something_off_a_run(tech, add, panel, read_in, code):
    [order] = place(tech, add(decision="accepted", is_demonstration=True), panel)
    run = new_run(tech, panel)
    control = add_ctrl(tech, run, "<b>Low</b> {2} (C)")
    client = read_in(code, tech)
    safe = "&lt;b&gt;Low&lt;/b&gt; {2} (C)"

    def apart(text):
        return f"\u2066{text}\u2069" if code in ("ar", "ur") else text

    text = own_words(code, "Remove {control}")
    page = client.get(url_of("remove", run, control.pk))
    heading = text.replace("{control}", f"<bdi>{safe}</bdi>")
    body = titled(page, code, text.replace("{control}", apart(safe)), heading)
    assert f'aria-current="page">{heading}</li>' in body and "<b>Low" not in body
    has(
        code,
        body,
        "Remove from run",
        "The position becomes free. Results already entered stay with the order, and an open order "
        "can go on another run.",
        *("Reason", REASON_HELP),
    )
    text = own_words(code, "Remove {test} on {specimen}")
    mark = own_words(code, "(demonstration)")
    number = order.specimen.code
    titled(
        client.get(url_of("remove", run, run.positions.get(order=order).pk)),
        code,
        text.format(test=apart(panel.code), specimen=f"{apart(number)} {mark}"),
        text.format(
            test=f'<span class="vr-id-text">{panel.code}</span>',
            specimen=f'<span class="vr-id-text">{number}</span> {mark}',
        ),
    )


@pytest.mark.parametrize("code", EVERY)
def test_the_form_that_records_control_values(sup, tech, panel, material, read_in, code):
    run = new_run(tech, panel, gather=False, layout=Layout.PLATE_24)
    first, second = add_material(tech, run, material), add_material(tech, run, material)
    alb, glu, ratio = (line_id(panel, line) for line in ("ALB", "GLU", "RATIO"))
    record(tech, run, {(first.pk, alb): "31.0", (first.pk, glu): "1", (first.pk, ratio): "2"})
    ranges_changed(sup, material, {alb: ("40", "44"), ratio: ("", "3")})
    page = read_in(code, tech).get(url_of("record-controls", run))
    body = titled(page, code, own_words(code, "Record control values"))
    has(
        code,
        body,
        *(("Line", "test line"), ("Range", RANGE), ("Recorded", VALUE), ("Value", VALUE)),
        *(("No range", RANGE), ("None", VALUE), ("Why", VALUE), "Reason", CORRECTION_HELP),
        *(("Within range", VALUE), ("Outside range", VALUE), ("No range set", VALUE)),
        "Save control values",
    )
    values = own_words(code, "Values of %(control)s") % {"control": material.name}
    assert f'aria-label="{values}"' in body
    well = own_words(code, "Well", "plate")
    assert f'· {well} <span class="vr-id-text">A1</span></span></legend>' in body
    rows = [
        [shown(cell).strip() for cell in re.findall(r"<t[hd][ >].*?</t[hd]>", row, re.S)]
        for row in body.split("<tbody>")[1].split("</tbody>")[0].split("</tr>")[:-1]
    ]
    between = own_words(code, "{low} to {high}", RANGE)
    judged = own_words(
        code,
        "Judged against %(range)s. Type the value again to judge it against the range now.",
    )
    unjudged = own_words(
        code, "Judged against no range. Type the value again to judge it against the range now."
    )

    def close(text):
        """Without the space a tag leaves: only the words are compared."""
        return re.sub(r"\s", "", html.unescape(text))

    by_line = {row[0].split()[0]: row for row in rows}
    named = {pk: panel.components.get(pk=pk).name.split()[0] for pk in (alb, glu, ratio)}
    now, was = between.format(low="40", high="44"), between.format(low="30", high="34")
    assert close(by_line[named[alb]][1]) == close(now)
    assert close(judged % {"range": was}) in close(by_line[named[alb]][2])
    assert close(by_line[named[glu]][1]) == close(own_words(code, "No range", RANGE))
    highest = own_words(code, "at most {high}", RANGE).format(high="3")
    assert close(by_line[named[ratio]][1]) == close(highest)
    assert close(unjudged) in close(by_line[named[ratio]][2])
    # Each box says its line and its control aloud, and shows the value as it was typed.
    spoken = in_words(code, "{line} on {control}")
    line = panel.components.get(pk=alb).name
    both = (line, material.name)
    if code in ("ar", "ur"):
        both = tuple(f"\u2066{each}\u2069" for each in both)
    assert f'aria-label="{spoken.format(line=both[0], control=both[1])}"' in body
    assert f'name="value_{second.pk}_{alb}"' in body and '<span class="vr-id-text">31.0<' in body


@pytest.mark.parametrize("code", EVERY)
def test_the_form_that_decides_a_run(tech, second, panel, material, read_in, code):
    run = new_run(tech, panel, gather=False)
    page = read_in(code, second).get(url_of("decide", run))
    body = titled(page, code, own_words(code, "Accept or reject run"))
    has(
        code,
        body,
        *("Decision", "Reason", "Record decision"),
        "Accept the run: its results go on to review",
        "Reject the run: its orders come off it to be run again",
        "Needed to reject the run. Kept with the change in the record's history.",
    )


def test_no_english_is_left_on_the_forms(sup, tech, second, order, panel, material, read_in):
    run = new_run(tech, panel, gather=False, layout=Layout.PLATE_24)
    control = add_material(tech, run, material)
    record(tech, run, {(control.pk, line_id(panel, "ALB")): "31"})
    ranges_changed(sup, material, {line_id(panel, "ALB"): ("40", "44")})
    subject = order.specimen.subject
    people = {user.get_full_name() or user.username for user in services.eligible_operators()}
    records = {run.number, panel.name, panel.code, str(panel), material.name, *people}
    records |= {order.specimen.code, subject.label, subject.species_name, "*", "(", ")", "A1"}
    records |= {"STAT", "31"}
    for line in panel.components.select_related("unit"):
        records |= {line.name, line.code, line.unit.symbol if line.unit else ""}
    urls = (
        NEW,
        *(url_of(name, run) for name in ("add-orders", "add-control", "record-controls")),
        *(url_of("remove", run, control.pk), url_of("decide", run)),
    )
    english = {url: main_part(read_in("en", second).get(url))[1] for url in urls}
    for code in CHOSEN:
        client = read_in(code, second)
        for url in urls:
            own = main_part(client.get(url))[1]
            assert own_words(code, "Cancel") in texts(own)
            left = left_in_english(english[url], own, records)
            assert left <= {text for text, same in SAME if same == code}, (code, url)


@pytest.mark.parametrize("code", CHOSEN)
def test_every_refusal_has_words_in_every_language(code):
    for text in REFUSALS:
        assert own_words(code, text)


@pytest.mark.parametrize("code", EVERY)
def test_what_a_new_run_is_refused_for(tech, panel, read_in, code):
    client = read_in(code, tech)
    day = laboratory_today()
    typed = {
        "test": panel.pk,
        "set_up_on": day.isoformat(),
        "instrument": "Example analyser 1",
        "operator": tech.pk,
        "layout": Layout.LIST,
    }
    for field in typed:
        refused(client, code, NEW, {**typed, field: ""}, field, "This field is required.")
    far = (day + timedelta(days=400)).isoformat()
    page = refused(client, code, NEW, {**typed, "set_up_on": far}, "set_up_on", services.FAR_DAY)
    assert 'value="Example analyser 1"' in main_part(page)[1]
    refused(client, code, NEW, {**typed, "set_up_on": "soon"}, "set_up_on", "Enter a valid date.")
    choice = "Select a valid choice. That choice is not one of the available choices."
    for field in ("test", "operator"):
        refused(client, code, NEW, {**typed, field: "999999"}, field, choice)
    page = client.post(NEW, {**typed, "instrument": "x" * 121})
    [error] = errors_of(page, "instrument", code)
    assert "120" in error and "121" in error and ("Ensure" in error) is (code == "en")
    assert not Run.objects.exists()


@pytest.mark.parametrize("code", EVERY)
def test_what_a_change_to_a_run_is_refused_for(
    tech, cs, second, panel, material, more_orders, read_in, code
):
    client = read_in(code, tech)
    kept, gone = more_orders(2)
    run = new_run(tech, panel, gather=False, layout=Layout.PLATE_24)
    numbered = new_run(tech, panel, gather=False)
    control = add_ctrl(tech, run, "Blank")
    seen = {"expected_revision": revision(run)}
    orders, controls = url_of("add-orders", run), url_of("add-control", run)
    required = "This field is required."

    refused(client, code, orders, seen, "orders", required)
    cancel_order(
        actor=cs, order_id=gone.pk, expected_revision=gone.revision, reason="Ordered twice."
    )
    given = {**seen, "orders": [gone.pk]}
    refused(client, code, orders, given, "orders", "An order you chose is no longer available.")

    nameless = "Name the control or choose a control material."
    refused(client, code, controls, {**seen, "label": " "}, "label", nameless)
    typed = {**seen, "label": "Calibrator"}
    refused(client, code, controls, {**typed, "place": "Z1"}, "place", services.NO_WELL)
    page = refused(client, code, controls, {**typed, "place": "a1"}, "place", services.PLACE_TAKEN)
    assert 'value="Calibrator"' in main_part(page)[1]
    given = {"expected_revision": revision(numbered), "label": "Calibrator", "place": "385"}
    refused(
        client,
        code,
        url_of("add-control", numbered),
        given,
        "place",
        services.NO_POSITION,
        last=384,
    )
    refused(client, code, url_of("remove", run, control.pk), seen, "reason", required)

    # Someone changed the run, or decided it, while the form was open.
    add_to(tech, run, [kept])
    refused(client, code, controls, typed, None, services.STALE)
    given = {**seen, "reason": "Tube 2 empty."}
    refused(client, code, url_of("remove", run, control.pk), given, None, services.STALE)
    decide(second, numbered, Decision.REJECTED, "Calibration failed.")
    given = {"expected_revision": revision(numbered), "label": "Calibrator"}
    refused(client, code, url_of("add-control", numbered), given, None, services.DECIDED)


@pytest.mark.parametrize("code", EVERY)
def test_a_run_without_room_says_so(tech, panel, more_orders, read_in, code):
    [waiting] = more_orders(1)
    run = new_run(tech, panel, gather=False, layout=Layout.PLATE_24)
    for number in range(24):
        add_ctrl(tech, run, f"Blank {number}")
    client, seen = read_in(code, tech), {"expected_revision": revision(run)}
    given = {**seen, "orders": [waiting.pk]}
    refused(client, code, url_of("add-orders", run), given, None, services.FULL)
    given = {**seen, "label": "Calibrator"}
    refused(client, code, url_of("add-control", run), given, None, services.FULL)


@pytest.mark.parametrize("code", EVERY)
def test_what_control_values_are_refused_for(tech, panel, material, read_in, code):
    run = new_run(tech, panel, gather=False)
    control = add_material(tech, run, material)
    alb, glu = (f"value_{control.pk}_{line_id(panel, line)}" for line in ("ALB", "GLU"))
    client, url = read_in(code, tech), url_of("record-controls", run)
    seen = {"expected_revision": revision(run)}
    refused(client, code, url, seen, None, acceptance.NO_VALUES)
    page = refused(client, code, url, {**seen, alb: "4,2"}, alb, materials.NOT_A_NUMBER)
    assert 'value="4,2"' in main_part(page)[1]
    most = {"whole": 12, "places": 6}
    page = refused(
        client,
        code,
        url,
        {**seen, alb: "low", glu: "1" * 13},
        glu,
        materials.TOO_MANY_DIGITS,
        **most,
    )
    assert errors_of(page, alb, code) == [own_words(code, materials.NOT_A_NUMBER)]
    given = {**seen, alb: "31", "reason": "First reading."}
    refused(client, code, url, given, "reason", acceptance.VALUES_UNCHANGED)
    record(tech, run, {(control.pk, line_id(panel, "ALB")): "31"})
    refused(client, code, url, given, None, services.STALE)
    given = {"expected_revision": revision(run), alb: "32"}
    refused(client, code, url, given, "reason", services.NO_REASON)


@pytest.mark.parametrize("code", EVERY)
def test_what_a_decision_is_refused_for(tech, second, panel, material, read_in, code):
    run = new_run(tech, panel, gather=False)
    control = add_material(tech, run, material)
    client, url = read_in(code, second), url_of("decide", run)
    seen = {"expected_revision": revision(run)}
    accept, reject = ({**seen, "decision": each} for each in Decision.values)
    refused(client, code, url, seen, "decision", "This field is required.")
    refused(client, code, url, accept, None, acceptance.NOTHING_RECORDED)
    refused(client, code, url, reject, "reason", acceptance.REJECTION_REASON)
    given = {**accept, "reason": "Looks good."}
    refused(client, code, url, given, "reason", acceptance.REASON_UNUSED)
    record(tech, run, {(control.pk, line_id(panel, "ALB")): "31"})
    accept["expected_revision"] = revision(run)
    refused(client, code, url, accept, None, acceptance.CONTROL_MISSING)
    assert not Run.objects.get(pk=run.pk).decision


@pytest.mark.parametrize("code", EVERY)
def test_a_change_at_the_same_moment_is_refused_in_the_persons_language(
    tech, second, panel, material, more_orders, read_in, code
):
    """What only another person's change between this one's checks and its write can cause."""
    [order] = more_orders(1)
    run = new_run(tech, panel, gather=False)
    control = add_material(tech, run, material)
    client, seen = read_in(code, second), {"expected_revision": revision(run)}
    new = {
        "test": panel.pk,
        "set_up_on": laboratory_today().isoformat(),
        "instrument": "Example analyser 1",
        "operator": tech.pk,
        "layout": Layout.LIST,
    }
    named = {**seen, "material": material.pk}
    adding = {**seen, "orders": [order.pk]}
    values = {**seen, f"value_{control.pk}_{line_id(panel, 'ALB')}": "31"}
    accept = {**seen, "decision": Decision.ACCEPTED}
    for module, service, url, given, field, message in (
        (services, "create_run", NEW, new, "operator", services.OPERATOR),
        (services, "create_run", NEW, new, "test", services.TEST_RETIRED),
        (services, "add_orders", url_of("add-orders", run), adding, None, services.TAKEN),
        (services, "add_control", url_of("add-control", run), named, "material", services.MATERIAL),
        (acceptance, "record_controls", url_of("record-controls", run), values, None, None),
        (acceptance, "decide_run", url_of("decide", run), accept, None, acceptance.REVIEWED_ON_RUN),
    ):
        message = message or acceptance.STALE_VALUES
        error = ValidationError({field: message} if field else message)
        with patch.object(module, service, side_effect=error):
            refused(client, code, url, given, field, message)
        with (
            patch.object(module, service, side_effect=OperationalError),
            patch("runs.views.is_conflict", return_value=True),
        ):
            refused(client, code, url, given, None, CONFLICT)


def test_the_dialog_says_the_forms_language(tech, second, panel, material, read_in):
    run = new_run(tech, panel, gather=False)
    control = add_material(tech, run, material)
    client = read_in("ar", second)
    for url in (
        NEW,
        *(url_of(name, run) for name in ("add-orders", "add-control", "record-controls", "decide")),
        url_of("remove", run, control.pk),
    ):
        body = client.get(url, headers=DIALOG).content.decode()
        assert "<html" not in body and re.search(r'<section lang="ar"[^>]* data-vr-form-page', body)


def test_a_label_reads_in_the_language_active_when_the_form_is_drawn(tech, panel, read_in):
    """The fields are declared once for the process: one person's language never stays in them."""
    run = new_run(tech, panel, gather=False)
    for code in ("ar", "en", "fr"):
        client = read_in(code, tech)
        has(code, main_part(client.get(NEW))[1], "Set-up day", "No plate: numbered positions")
        has(code, main_part(client.get(url_of("add-control", run)))[1], ("Position", LAB_RUN))
    assert forms.RunForm.base_fields["set_up_on"].label == "Set-up day"
    assert forms.ControlForm.base_fields["place"].label == "Position"


def test_who_opens_the_forms_in_any_language(tech, clinic, panel, make_user, read_in):
    run = new_run(tech, panel, gather=False)
    desk, portal = make_user("desk", "client_services"), make_user("portal", client=clinic)
    for user in (desk, portal):
        for url in (NEW, url_of("add-orders", run), url_of("add-control", run)):
            assert read_in("fr", user).get(url).status_code in (403, 404)
