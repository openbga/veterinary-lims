"""A run's own page in the person's language (core.language): where it stands, its controls, lines,
plate, positions, removals, history and what is confirmed after a change are translated, while
numbers, tests, lines, instruments, controls, values, units, names and reasons stay as recorded (its
forms: test_form_languages.py). The run sheet is in English."""

import html
import re

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import translation

from accessions.orders import cancel_order
from accessions.tests.language_fixtures import (
    CHOSEN,
    in_words,
    left_in_english,
    main_part,
    shown,
    texts,
)
from results.tests.conftest import place
from runs import acceptance, services, views, wording
from runs.materials import change_material
from runs.models import ControlMaterial, Decision, Layout, Outcome, Run
from runs.tests.conftest import (
    add_ctrl,
    add_material,
    add_to,
    decide,
    line_id,
    new_run,
    record,
    revision,
    take_off,
)

pytest_plugins = ["accessions.tests.language_fixtures"]

LAB_RUN = "laboratory run"
STANDS = "run decision"
VALUE = "control value"
RANGE = "control range"
WHY = "Calibration failed (lot 2)."
# The refusals the page can show: without anything recorded it shows none of them.
REFUSALS = (
    acceptance.CONTROL_MISSING,
    acceptance.CONTROL_OUTSIDE,
    acceptance.CONTROL_UNJUDGED,
    acceptance.ORDERS_OPEN,
    acceptance.REENTRY_OPEN,
)
SAID = (
    services.DECIDED,
    services.REVIEWED_STAYS,
    acceptance.OPERATOR_DECIDES,
    views.NOT_AUTHORIZED,
)
# Written the same in these languages.
SAME = {
    "Control": {"es"},
    "Instrument": {"fr"},
    "Position": {"fr"},
    "Positions": {"fr"},
    "Run": {"id"},
    "Actions": {"fr"},
    "Operator": {"id"},
    "Routine": {"fr"},
    "Control: <bdi>%(control)s</bdi>": {"es"},
}


def own_words(code, text, context=None):
    """`text` in the language `code`, which must have words of its own for it."""
    own = in_words(code, text, context)
    assert (own == text) is (code == "en" or code in SAME.get(text, ())), f"{code}: {text!r}"
    return own


def read(markup):
    """What a reader gets of `markup`: the tags add no space of their own, and a space that does
    not break stays one."""
    return html.unescape(re.sub(r"[ \n]+", " ", re.sub(r"<[^>]+>", "", markup))).strip(" ")


def page_of(run):
    return reverse("runs:detail", args=[run.pk])


def body_in(read_in, code, user, run):
    return main_part(read_in(code, user).get(page_of(run)))[1]


def facts_of(body):
    listed = body.split('<dl class="vr-facts"')[1].split("</dl>")[0]
    return {
        read(label): read(value)
        for label, value in re.findall(r"<dt>(.*?)</dt><dd[^>]*>(.*?)</dd>", listed, re.S)
    }


def panel_of(body, name):
    return body.split(f'aria-labelledby="{name}-heading"', 1)[1].split("</section>")[0]


def table_of(body, name):
    """A panel's columns and rows."""
    panel = panel_of(body, name)
    columns = [read(cell) for cell in re.findall(r'<th scope="col"[^>]*>(.*?)</th>', panel, re.S)]
    rows = [
        [read(cell) for cell in re.findall(r"<t[hd][ >].*?</t[hd]>", row, re.S)]
        for row in panel.split("<tbody>")[1].split("</tbody>")[0].split("</tr>")[:-1]
    ]
    return columns, rows


def notices_of(page):
    part = main_part(page)[1].split('class="vr-messages"')[1]
    return read(part.split("vr-facts")[0])


def ranges_changed(actor, material, ranges):
    current = ControlMaterial.objects.get(pk=material.pk)
    return change_material(
        actor=actor,
        material_id=material.pk,
        expected_revision=current.revision,
        name=current.name,
        is_active=True,
        ranges=ranges,
        reason="New lot.",
    )


@pytest.fixture
def full(sup, tech, order, panel, material):
    """A plate run waiting for acceptance with something in every panel of this app: an order, a
    control material with a corrected value whose range changed since, and a control removed."""
    run = new_run(tech, panel, layout=Layout.PLATE_24, instrument="Reader 7 (B)")
    control = add_material(tech, run, material)
    alb, glu = line_id(panel, "ALB"), line_id(panel, "GLU")
    record(tech, run, {(control.pk, alb): "-3.10"})
    record(tech, run, {(control.pk, alb): "31.20"}, reason="Read again (print 2).")
    ranges_changed(sup, material, {alb: ("40", "44"), glu: ("4.5", "")})
    take_off(tech, run, add_ctrl(tech, run, "Blank (B)"), reason="Tube 2 empty.\nSet up again.")
    return Run.objects.get(pk=run.pk)


@pytest.mark.parametrize("code", CHOSEN)
def test_each_outcome_event_layout_refusal_and_message_is_worded_in_every_language(code):
    assert set(wording.OUTCOME_NAMES) == set(Outcome)
    for outcome, name in wording.OUTCOME_NAMES.items():
        with translation.override("en"):
            assert str(name) == outcome.label
        assert own_words(code, outcome.label, VALUE)
    for name in wording.EVENT_NAMES.values():
        with translation.override("en"):
            english = str(name)
        assert own_words(code, english)
    for layout in Layout:
        with translation.override("en"):
            assert read(wording.layout_name(layout)) == layout.label
        with translation.override(code):
            assert read(wording.layout_name(layout)) != layout.label
    for text in (*REFUSALS, *SAID):
        assert own_words(code, text)


@pytest.mark.django_db
def test_the_page_is_in_the_persons_language_with_records_as_recorded(full, second, read_in):
    """Every text of the English page either changes or is a record."""
    english = read_in("en", second).get(page_of(full))
    tag, body = main_part(english)
    assert "lang=" not in tag and 'lang="' not in body
    assert {"Run sheet", "Control values", "Plate", "Positions", "Result files"} <= texts(body)
    spanish = read_in("es", second).get(page_of(full))
    tag, own = main_part(spanish)
    assert 'lang="es"' in tag and 'lang="en"' not in own
    assert f'<a href="{reverse("runs:list")}">Series analíticas</a>' in own
    order = full.positions.get(order__isnull=False).order
    subject = order.specimen.subject
    records = {full.number, full.test.code, full.test.name, full.instrument, "Blank (B)"}
    records |= {order.accession.number, order.specimen.code, order.specimen.specimen_type.name}
    records |= {subject.label, subject.species_name, "Chemistry control level 1"}
    records |= {"Read again (print 2).", "Tube 2 empty.", "Set up again."}
    records |= {full.operator.get_full_name() or full.operator.username}
    for line in full.test.components.select_related("unit"):
        records |= {line.code, line.name}
    records |= {"34 g/L", "44 g/L", "4.5 mmol/L", *(f"{r}{c}" for r in "ABCD" for c in range(1, 7))}
    records |= set("ABCD")
    left = left_in_english(body, own, records)
    # "Control" is the same word in Spanish; a position's number and a plate's size have no words.
    left = {text for text in left if re.search("[a-z]", text)} - {"Control", "Control:"}
    assert not left, f"still in English {sorted(left)}"


@pytest.mark.django_db
@pytest.mark.parametrize("code", ["en", *CHOSEN])
def test_the_header_facts_and_buttons(full, second, read_in, code):
    body = body_in(read_in, code, second, full)
    day = full.set_up_on.isoformat()
    meta = body.split('class="vr-page-meta"')[1].split("</ul>")[0]
    assert own_words(code, "Waiting for acceptance", STANDS) in texts(meta)
    text = own_words(code, 'Set-up day <time datetime="%(iso)s">%(day)s</time>')
    assert text % {"iso": day, "day": day} in meta
    with translation.override(code):
        layout = read(wording.layout_name(Layout.PLATE_24))
        places = translation.pgettext("progress", "%(done)s of %(total)s")
    assert facts_of(body) == {
        own_words(code, "Test"): f"{full.test.name} {full.test.code}",
        own_words(code, "Set-up day"): day,
        own_words(code, "Instrument"): "Reader 7 (B)",
        own_words(code, "Operator", LAB_RUN): full.operator.get_full_name()
        or full.operator.username,
        own_words(code, "Decision"): own_words(code, "Waiting for acceptance", STANDS),
        own_words(code, "Layout", LAB_RUN): layout,
        own_words(code, "Places in use"): places % {"done": 2, "total": 24},
    }
    buttons = body.split('class="vr-page-meta"')[0] + body.split("</ul>", 1)[1]
    for text in ("Run sheet", "Run sheet CSV", "Run sheet PDF", "Add control"):
        assert own_words(code, text) in texts(buttons)
    for text in ("Record control values", "Add orders", "Accept or reject run"):
        assert own_words(code, text) in texts(buttons)


@pytest.mark.django_db
@pytest.mark.parametrize("code", ["en", *CHOSEN])
def test_the_controls_with_their_ranges_and_outcomes(full, second, read_in, code):
    body = body_in(read_in, code, second, full)
    columns, rows = table_of(body, "controls")
    assert columns == [
        own_words(code, "Line", "test line"),
        own_words(code, "Control", LAB_RUN),
        own_words(code, "Range", RANGE),
        own_words(code, "Value", VALUE),
        own_words(code, "Recorded", VALUE),
    ]
    alb, glu = rows
    between = own_words(code, "{low} to {high}", RANGE)
    now = own_words(code, "Range now: %(range)s")
    assert alb[2] == between.format(low="30", high="34 g/L") + now % {
        "range": between.format(low="40", high="44 g/L")
    }
    assert alb[3] == f"31.20 {own_words(code, 'Within range', VALUE)}"
    corrected = read(own_words(code, "corrected: <bdi>%(reason)s</bdi>", VALUE))
    assert alb[4].endswith(corrected % {"reason": "Read again (print 2)."})
    assert glu[2] == own_words(code, "at least {low}", RANGE).format(low="4.5 mmol/L")
    assert glu[3:] == [own_words(code, "Not recorded", VALUE), "—"]


@pytest.mark.django_db
def test_a_range_cleared_or_never_set_says_so(sup, tech, panel, material, read_in):
    run = new_run(tech, panel, gather=False)
    control = add_material(tech, run, material)
    alb, glu, ratio = (line_id(panel, line) for line in ("ALB", "GLU", "RATIO"))
    numeric = {alb: "35", glu: "5"}
    ranges_changed(sup, material, {alb: ("", "34")})
    record(tech, run, {(control.pk, line): value for line, value in numeric.items()})
    ranges_changed(sup, material, {glu: ("4.5", "")})
    for code in ("en", *CHOSEN):
        rows = table_of(body_in(read_in, code, tech, run), "controls")[1]
        first = own_words(code, "at most {high}", RANGE).format(high="34 g/L")
        assert rows[0][2] == first + own_words(code, "Range now: none")
        assert rows[0][3] == f"35 {own_words(code, 'Outside range', VALUE)}"
        now = own_words(code, "at least {low}", RANGE).format(low="4.5 mmol/L")
        assert rows[1][2] == own_words(code, "No range", RANGE) + (
            own_words(code, "Range now: %(range)s") % {"range": now}
        )
        assert rows[1][3] == f"5 {own_words(code, 'No range set', VALUE)}"


@pytest.mark.django_db
@pytest.mark.parametrize("code", ["en", *CHOSEN])
def test_the_lines_to_enter_and_the_positions(full, second, read_in, code):
    body = body_in(read_in, code, second, full)
    order = full.positions.get(order__isnull=False).order
    actions = own_words(code, "Actions")
    columns, rows = table_of(body, "enter")
    assert columns == [
        own_words(code, "Line", "test line"),
        own_words(code, "Test revision"),
        own_words(code, "Empty cells"),
        actions,
    ]
    number = str(order.test_revision.number)
    hidden = own_words(code, "%(line)s, revision %(number)s")
    enter_results = own_words(code, "Enter results")
    named = {line.code: line.name for line in full.test.components.all()}
    assert rows and all(
        row
        == [
            f"{named[row[0].rsplit(' ', 1)[1]]} {row[0].rsplit(' ', 1)[1]}",
            number,
            "1",
            f"{enter_results}: {hidden % {'line': row[0].rsplit(' ', 1)[0], 'number': number}}",
        ]
        for row in rows
    )
    columns, rows = table_of(body, "positions")
    assert columns == [
        own_words(code, "Well", "plate"),
        own_words(code, "Accession or control"),
        own_words(code, "Subject"),
        own_words(code, "Specimen"),
        own_words(code, "Priority"),
        own_words(code, "Lines entered"),
        actions,
    ]
    specimen = order.specimen
    lines = in_words(code, "%(done)s of %(total)s", "progress")
    assert rows[0][:5] == [
        "A1 (1)",
        order.accession.number,
        f"{specimen.subject.label} {specimen.subject.species_name}",
        f"{specimen.code} {specimen.specimen_type.name}",
        own_words(code, "Routine", "priority"),
    ]
    assert rows[0][5] in {lines % {"done": 0, "total": total} for total in range(1, 9)}
    remove = own_words(code, 'Remove<span class="visually-hidden"> %(place)s</span>', LAB_RUN)
    assert rows[0][6] == f"{enter_results}: {specimen.code} {read(remove % {'place': 'A1'})}"
    material = f"Chemistry control level 1 {own_words(code, 'Control material')}"
    assert rows[1] == ["B1 (2)", material, "—", "—", "—", "—", read(remove % {"place": "B1"})]


@pytest.mark.django_db
def test_a_demonstration_specimen_and_a_cancelled_order_say_so(cs, tech, add, panel, read_in):
    specimen = add(decision="accepted", is_demonstration=True)
    order = place(tech, specimen, panel)[0]
    run = new_run(tech, panel, layout=Layout.PLATE_24)
    cancel_order(
        actor=cs, order_id=order.pk, expected_revision=order.revision, reason="Ordered twice."
    )
    for code in ("en", *CHOSEN):
        body = body_in(read_in, code, tech, run)
        marked = f"{specimen.code} {own_words(code, '(demonstration)')}"
        assert marked in read(panel_of(body, "plate"))
        row = table_of(body, "positions")[1][0]
        assert row[3] == f"{marked} {specimen.specimen_type.name}"
        cancelled = own_words(code, "Cancelled", "order status")
        assert row[1] == f"{order.accession.number} {cancelled}"


@pytest.mark.django_db
def test_the_plate_is_never_mirrored(full, tech, read_in):
    """The well A1 is at the top left of a plate, whichever way the page is written."""
    for code in ("en", "ar", "ur"):
        plate = panel_of(body_in(read_in, code, tech, full), "plate")
        assert '<div class="vr-table-wrap" dir="ltr">' in plate
        title = own_words(code, "Plate wells, filled down each column")
        assert f'aria-label="{title}"' in plate
        assert own_words(code, "Empty", "well") in texts(plate)


@pytest.mark.django_db
def test_each_notice_says_where_the_run_stands(sup, tech, second, order, panel, material, read_in):
    empty = new_run(tech, panel, gather=False)
    runs = {}
    for decision in ("", Decision.ACCEPTED, Decision.REJECTED):
        run = runs[decision] = new_run(tech, panel, gather=decision == Decision.REJECTED)
        control = add_material(tech, run, material)
        values = {"ALB": "31", **({"GLU": "5"} if decision else {})}
        record(tech, run, {(control.pk, line_id(panel, k)): v for k, v in values.items()})
    decide(second, runs[Decision.ACCEPTED], Decision.ACCEPTED)
    decide(second, runs[Decision.REJECTED], Decision.REJECTED, WHY)
    who = second.get_full_name() or second.username
    for code in ("en", *CHOSEN):
        said = {name: read(body_in(read_in, code, second, run)) for name, run in runs.items()}
        waiting = [
            own_words(code, "Before it can be accepted:"),
            own_words(code, acceptance.CONTROL_MISSING),
        ]
        assert " ".join(waiting) in said[""]
        accepted = body_in(read_in, code, second, runs[Decision.ACCEPTED])
        run = Run.objects.get(pk=runs[Decision.ACCEPTED].pk)
        with translation.override(code):
            text = translation.gettext(
                'Accepted by <bdi>%(name)s</bdi> on <time datetime="%(iso)s">%(at)s</time>.'
            )
        before, after = (read(part) for part in re.split(r"<time.*?</time>", text))
        assert before % {"name": who} in read(accepted)
        assert after % {"name": who} in read(accepted)
        review = "Its orders' results go on to review. The run no longer changes."
        assert own_words(code, review) in said[Decision.ACCEPTED]
        assert f"<bdi>{WHY}</bdi>" in body_in(read_in, code, second, runs[Decision.REJECTED])
        again = (
            "Its orders came off the run; their results are entered again on a new run before "
            "review."
        )
        assert own_words(code, again) in said[Decision.REJECTED]
        for name, label in ((Decision.ACCEPTED, "Run accepted"), (Decision.REJECTED, None)):
            assert own_words(code, label or "Run rejected") in said[name]
        body = read(body_in(read_in, code, second, empty))
        assert own_words(code, "Nothing on this run") in body
        text = own_words(
            code,
            "Add the open orders of <bdi>%(test)s</bdi> and any controls before setting up the "
            "instrument.",
        )
        assert read(text % {"test": panel.name}) in body
        assert own_words(code, "No positions") in body
        assert run.decided_by == second


@pytest.mark.django_db
def test_the_removals_say_why_as_written_or_that_the_run_was_rejected(
    tech, second, order, panel, material, more_orders, read_in
):
    more_orders(1)
    run = new_run(tech, panel)
    control = add_material(tech, run, material)
    record(tech, run, {(control.pk, line_id(panel, "ALB")): "31"})
    written = "Run RUN-00-0000 was rejected: see <b>note</b>."  # typed by a person: kept as it is
    take_off(tech, run, run.positions.get(order=order), reason=written)
    take_off(tech, run, add_ctrl(tech, run, "Blank (B)"), reason="Empty.\nAgain.")
    decide(second, run, Decision.REJECTED, WHY)
    for code in ("en", *CHOSEN):
        body = body_in(read_in, code, tech, run)
        columns, rows = table_of(body, "removed")
        assert columns == [
            own_words(code, "Position", LAB_RUN),
            own_words(code, "Order or control"),
            own_words(code, "Removed", LAB_RUN),
            own_words(code, "Reason"),
        ]
        assert [row[3] for row in rows] == [
            written,
            "Empty.Again.",
            own_words(code, "Run {run} was rejected: {reason}").format(run=run.number, reason=WHY),
        ]
        control = read(own_words(code, "Control: <bdi>%(control)s</bdi>") % {"control": "X"})
        assert rows[1][1] == control.replace("X", "Blank (B)")
        assert "<b>note</b>" not in body
    # In English, exactly what the position keeps.
    kept = run.positions.filter(removed_at__isnull=False).order_by("removed_at", "pk")
    english = body_in(read_in, "en", tech, run)
    assert [row[3] for row in table_of(english, "removed")[1]] == [
        read(row.removed_reason.replace("\n", "")) if "<b>" not in row.removed_reason else written
        for row in kept
    ]


@pytest.mark.django_db
def test_the_history_words_each_change(tech, second, order, panel, material, more_orders, read_in):
    run = new_run(tech, panel)
    added = more_orders(2)
    add_to(tech, run, added)
    control = add_material(tech, run, material)
    take_off(tech, run, run.positions.get(order=added[0]))
    values = {(control.pk, line_id(panel, line)): "31" for line in ("ALB", "GLU")}
    record(tech, run, values)
    decide(second, run, Decision.REJECTED, WHY)
    for code in ("en", *CHOSEN):
        body = body_in(read_in, code, tech, run)
        history = body[body.index('id="history-heading"') :]
        for name in ("Run set up", "Orders added", "Control added", "Removed from the run"):
            assert own_words(code, name) in texts(history), name
        assert {own_words(code, "Control values recorded"), own_words(code, "Run rejected")} <= (
            texts(history)
        )
        details = [
            read(line)
            for line in re.findall(r'<p class="vr-timeline-meta">(.*?)</p>', history, re.S)
        ]
        with translation.override(code):
            assert details[::-1] == [  # the newest is first
                translation.ngettext("%(count)d order gathered", "%(count)d orders gathered", 1)
                % {"count": 1},
                translation.ngettext("%(count)d order added", "%(count)d orders added", 2)
                % {"count": 2},
                translation.gettext("{control} at position {position}").format(
                    control="Chemistry control level 1", position=4
                ),
                translation.gettext("Order at position %(position)s") % {"position": 2},
                translation.ngettext("%(count)d value", "%(count)d values", 2) % {"count": 2},
                translation.ngettext(
                    "%(count)d order taken off the run", "%(count)d orders taken off the run", 2
                )
                % {"count": 2},
            ]
        by = own_words(code, "by <bdi>%(name)s</bdi>", "history")
        assert by % {"name": second.get_full_name() or second.username} in history
    english = shown(body_in(read_in, "en", tech, run))
    assert "1 order gathered" in english and "2 orders added" in english


@pytest.mark.django_db
def test_right_to_left_sets_each_record_apart_and_shows_markup_as_typed(
    full, tech, second, panel, read_in
):
    add_ctrl(tech, full, "<b>Low</b> (2)")
    other = new_run(tech, panel, gather=False, instrument="<i>Reader</i> 7 (B)")
    other = main_part(read_in("ar", second).get(page_of(other)))[1]
    assert "<bdi>&lt;i&gt;Reader&lt;/i&gt; 7 (B)</bdi>" in other and "<i>Reader" not in other
    tag, body = main_part(read_in("ar", second).get(page_of(full)))
    assert 'lang="ar"' in tag
    assert "<bdi>&lt;b&gt;Low&lt;/b&gt; (2)</bdi>" in body
    assert "<b>Low" not in body
    assert '<span class="vr-id-text">4 × 6</span>' in body
    assert '<span class="vr-id-text">31.20</span>' in body
    assert '<span class="vr-id-text">34 g/L</span>' in body
    assert '<span class="vr-id-text">A1 <span class="vr-muted">(1)</span></span>' in body
    assert "<bdi>Read again (print 2).</bdi>" in body


@pytest.mark.django_db
def test_each_change_is_confirmed_in_the_persons_language(
    tech, second, order, panel, material, more_orders, read_in
):
    """The page a form returns to says what was done in the person's language, like the form."""
    for code in ("en", "es", "ar", "zh-hans"):
        before = set(Run.objects.values_list("pk", flat=True))
        client = read_in(code, tech)
        create = {
            "test": panel.pk,
            "set_up_on": order.accession.received_at.date().isoformat(),
            "instrument": "Example analyser 1",
            "operator": tech.pk,
            "layout": Layout.LIST,
        }
        page = client.get(reverse("runs:create"))
        create["set_up_on"] = page.context["form"]["set_up_on"].value() or create["set_up_on"]
        page = client.post(reverse("runs:create"), create, follow=True)
        run = Run.objects.exclude(pk__in=before).get()
        assert page.redirect_chain == [(page_of(run), 302)]
        text = own_words(code, "Run {run} set up.").format(run=run.number)
        assert text in notices_of(page)

        def post(name, values, *args, run=run, client=client):
            url = reverse(f"runs:{name}", args=[run.pk, *args])
            page = client.post(url, {"expected_revision": revision(run), **values}, follow=True)
            assert page.redirect_chain == [(page_of(run), 302)], name
            assert 'lang="en"' not in main_part(page)[1]
            return notices_of(page)

        extra = more_orders(1)[0]
        said = post("add-orders", {"orders": [extra.pk]})
        assert own_words(code, "Orders added to the run.") in said
        said = post("add-control", {"material": material.pk, "label": "", "place": ""})
        assert own_words(code, "Control added to the run.") in said
        placed = run.positions.get(order=extra)
        said = post("remove", {"reason": "Clotted."}, placed.pk)
        assert own_words(code, "Removed from the run.") in said
        control = run.positions.get(material=material)
        values = {
            f"value_{control.pk}_{line_id(panel, 'ALB')}": "31",
            f"value_{control.pk}_{line_id(panel, 'GLU')}": "5",
        }
        said = post("record-controls", values)
        assert own_words(code, "Control values recorded.") in said
        said = notices_of(client.get(reverse("runs:decide", args=[run.pk]), follow=True))
        assert own_words(code, acceptance.OPERATOR_DECIDES) in said
        client = read_in(code, second)
        said = post("decide", {"decision": Decision.ACCEPTED, "reason": ""}, client=client)
        assert own_words(code, "Decision recorded.") in said
        for name in ("decide", "record-controls"):
            said = notices_of(client.get(reverse(f"runs:{name}", args=[run.pk]), follow=True))
            assert own_words(code, services.DECIDED) in said


@pytest.mark.django_db
def test_a_form_that_cannot_open_says_why_in_the_persons_language(
    tech, order, panel, read_in, monkeypatch
):
    from runs import sheet

    def unavailable(*args, **kwargs):
        raise sheet.Unavailable

    monkeypatch.setattr(sheet, "pdf_bytes", unavailable)
    run = new_run(tech, panel)
    for code in ("en", *CHOSEN):
        client = read_in(code, tech)
        for name, text in (
            ("record-controls", "No control on this run names a material."),
            ("sheet-pdf", "The run sheet PDF could not be drawn. Download the CSV."),
        ):
            page = client.get(reverse(f"runs:{name}", args=[run.pk]), follow=True)
            assert page.redirect_chain == [(page_of(run), 302)]
            assert own_words(code, text) in notices_of(page)


@pytest.mark.django_db
def test_more_rows_read_nothing_more(tech, order, panel, material, more_orders, read_in):
    """Removed orders, controls and history entries are worded without a query for each. (Whether
    an order still on the run can be accepted has queries of its own.)"""
    counts = {}
    for code in ("en", "fr"):
        client = read_in(code, tech)
        for size in (1, 4):
            run = new_run(tech, panel, layout=Layout.PLATE_24, gather=False)
            orders = more_orders(size + 1)
            add_to(tech, run, orders)
            for left in orders[:size]:
                take_off(tech, run, run.positions.get(order=left))
            for number in range(size):
                add_ctrl(tech, run, f"Blank {number}")
            client.get(page_of(run))
            with CaptureQueriesContext(connection) as queries:
                assert client.get(page_of(run)).status_code == 200
            counts[code, size] = len(queries)
    assert len(set(counts.values())) == 1, counts


@pytest.mark.django_db
def test_who_reads_a_run_and_who_changes_it_in_any_language(full, tech, clinic, make_user, read_in):
    desk, portal = make_user("desk", "client_services"), make_user("portal", client=clinic)
    add = reverse("runs:add-orders", args=[full.pk])
    for user, changes in ((tech, True), (desk, False)):
        body = body_in(read_in, "fr", user, full)
        assert (f'href="{add}"' in body) is changes
        assert (own_words("fr", "Add orders") in texts(body)) is changes
    assert read_in("fr", portal).get(page_of(full)).status_code in (403, 404)
