"""A hold's own page in the person's language (core.language): its facts, orders, notices, history
and what is confirmed after it is placed or lifted are translated, while numbers, tests, specimens,
the time zone, reasons and the external reference stay as entered. The forms are in English."""

import html
import re
from datetime import timedelta
from unittest.mock import patch

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import translation

from accessions.days import laboratory_date
from accessions.order_models import OrderedTest, OrderStatus
from accessions.orders import cancel_order
from accessions.tests.language_fixtures import (
    CHOSEN,
    in_words,
    left_in_english,
    main_part,
    shown,
    texts,
)
from accessions.tests.order_fixtures import place as order_tests_on
from accessions.wording import ORDER_NAMES
from core.models import AccessKind, AccessRecord
from holds import rules, services
from holds.models import Hold
from holds.tests.examples import place
from runs.tests.conftest import add_to, more_orders, new_run, take_off  # noqa: F401

pytest_plugins = ["accessions.tests.language_fixtures"]

REFERENCE = "NC-EXAMPLE-7 (2)"
REASON = "Check the recorded order number."  # what holds.tests.examples.place gives
LIFTED = "The number matches (tube 2)."
RUN = "laboratory run"
SCOPE = "hold scope"
COLUMNS = ("Test", "Specimen", "Order status")
ACTIVE = "Review and release are paused for these results. Earlier reports remain available."
ENDED = "This hold has ended. Other holds on the same orders may still apply."


def own_words(code, text, context=None):
    """`text` in the language `code`, which must have words of its own for it."""
    own = in_words(code, text, context)
    assert (own == text) is (code == "en"), f"{code}: {text!r}"
    return own


def read(markup):
    """What a reader gets of `markup`: the tags add no space of their own."""
    return html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", markup))).strip()


def page_of(hold):
    return reverse("holds:detail", args=[hold.pk])


def facts_of(body):
    listed = body.split('<dl class="vr-facts"')[1].split("</dl>")[0]
    return {
        read(label): read(value)
        for label, value in re.findall(r"<dt>(.*?)</dt><dd[^>]*>(.*?)</dd>", listed, re.S)
    }


def orders_of(body):
    """The orders panel: its title with the count, its columns and its rows."""
    panel = body.split('aria-labelledby="selection-heading"', 1)[1].split("</section>")[0]
    head = read(panel.split("</h2>")[0].split("<h2")[1].split(">", 1)[1])
    count = read(re.search(r'<span class="vr-count">(.*?)</span>', panel, re.S)[1])
    columns = [read(cell) for cell in re.findall(r'<th scope="col">(.*?)</th>', panel, re.S)]
    rows = [
        [read(cell) for cell in re.findall(r"<t[hd][ >].*?</t[hd]>", row, re.S)]
        for row in panel.split("<tbody>")[1].split("</tbody>")[0].split("</tr>")[:-1]
    ]
    return head, count, columns, rows


def days_of(code, hold):
    """The meta line's first and last day, as the language words them."""
    text = (
        '<time datetime="%(first_day)s">%(first)s</time> to '
        '<time datetime="%(last_day)s">%(last)s</time>'
    )
    first, last = hold.starts_on.isoformat(), hold.ends_on.isoformat()
    values = {"first_day": first, "first": first, "last_day": last, "last": last}
    return own_words(code, text) % values


@pytest.fixture
def on_run(sup, tech, order, panel):
    return place(sup, run_id=new_run(tech, panel).pk, reference=REFERENCE)


@pytest.mark.parametrize("code", CHOSEN)
def test_each_order_status_is_worded_in_every_language(code):
    assert list(ORDER_NAMES) == list(OrderStatus)
    for status, word in ORDER_NAMES.items():
        with translation.override("en"):
            assert str(word) == OrderStatus(status).label
        with translation.override(code):
            assert str(word) != OrderStatus(status).label, status


@pytest.mark.django_db
def test_each_scope_is_in_the_persons_language_with_records_as_entered(
    sup, order, second, on_run, read_in
):
    """Every text of the English pages either changes or is a record."""
    on_orders = place(sup, order, second, reference=REFERENCE)
    on_test = place(sup, test_id=order.test_id)
    services.lift_hold(actor=sup, hold_id=on_test.pk, reason=LIFTED)
    records = {REFERENCE, REASON, LIFTED, on_orders.zone, on_run.run.number}
    records |= {order.accession.number, sup.get_full_name(), sup.username}
    for item in (order, second):
        records |= {item.test_code, item.test_name, item.specimen.code}
    records |= {on_run.run.test.code, on_run.run.test.name}
    for hold, words in (
        (on_orders, {"Accession", "Selected orders", "Lift hold", "Reports for this accession"}),
        (on_test, {"Hold ended", "Hold lifted", "Reports for this test"}),
        (on_run, {"Each order while it stays on the run", "Reports for this run"}),
    ):
        english = read_in("en", sup).get(page_of(hold))
        tag, body = main_part(english)
        assert "lang=" not in tag and 'lang="' not in body
        assert {f"Hold {hold.pk}", "Hold details", "Time zone", *words} <= texts(body)
        spanish = read_in("es", sup).get(page_of(hold))
        tag, own = main_part(spanish)
        assert 'lang="es"' in tag and 'lang="en"' not in own
        assert f"<title>Retención {hold.pk} · " in spanish.content.decode()
        left = left_in_english(body, own, records)
        assert not left, f"still in English {sorted(left)}"
        assert f'<a href="{reverse("holds:register")}">Registro de retenciones</a>' in own


@pytest.mark.django_db
@pytest.mark.parametrize("code", ["en", *CHOSEN])
def test_a_hold_on_selected_orders(sup, cs, order, second, read_in, code):
    hold = place(sup, order, second, reference=REFERENCE)
    # The selection keeps an order cancelled later, with its status now.
    second.refresh_from_db()
    cancel_order(
        actor=cs, order_id=second.pk, expected_revision=second.revision, reason="Ordered twice."
    )
    body = main_part(read_in(code, sup).get(page_of(hold)))[1]
    number = order.accession.number
    meta = body.split('class="vr-page-meta"')[1].split("</ul>")[0]
    assert own_words(code, "In force", "hold") in texts(meta)
    assert f'{own_words(code, "Accession")} <span class="vr-id">{number}</span>' in meta
    assert days_of(code, hold) in meta
    assert own_words(code, ACTIVE) in shown(body)
    assert facts_of(body) == {
        own_words(code, "Accession"): number,
        own_words(code, "Selected orders"): "2",
        own_words(code, "Time zone"): hold.zone,
        own_words(code, "Reason"): REASON,
        own_words(code, "External reference"): REFERENCE,
    }
    head, count, columns, rows = orders_of(body)
    assert (head, count) == (own_words(code, "Selected orders"), "2")
    assert columns == [own_words(code, text) for text in COLUMNS]
    statuses = {order.pk: "Ordered", second.pk: "Cancelled"}
    wanted = [
        [
            f"{item.test_code} · {item.test_name}",
            item.specimen.code,
            own_words(code, statuses[item.pk], "order status"),
        ]
        for item in (order, second)
    ]
    assert rows == sorted(wanted, key=lambda row: row[1])
    link = f'href="{reverse("holds:lift", args=[hold.pk])}">{own_words(code, "Lift hold")}</a>'
    assert link in body
    assert f"?q={number}" in body and own_words(code, "Reports for this accession") in texts(body)


@pytest.mark.django_db
@pytest.mark.parametrize("code", ["en", *CHOSEN])
def test_a_hold_on_a_test(sup, order, read_in, code):
    hold = place(sup, test_id=order.test_id)
    body = main_part(read_in(code, sup).get(page_of(hold)))[1]
    scope = own_words(code, 'Test <span class="vr-id">%(code)s</span>', SCOPE)
    assert scope % {"code": order.test.code} in body
    assert facts_of(body) == {
        own_words(code, "Test"): f"{order.test.code} · {order.test.name}",
        own_words(code, "Applies to"): own_words(code, "All revisions, including later orders"),
        own_words(code, "Time zone"): hold.zone,
        own_words(code, "Reason"): REASON,
        own_words(code, "External reference"): "—",
    }
    assert "selection-heading" not in body
    assert own_words(code, "Reports for this test") in texts(body)


@pytest.mark.django_db
@pytest.mark.parametrize("code", ["en", *CHOSEN])
def test_a_hold_on_a_run_with_and_without_orders(sup, tech, order, on_run, read_in, code):
    run = on_run.run
    client = read_in(code, sup)
    body = main_part(client.get(page_of(on_run)))[1]
    scope = in_words(code, 'Run <span class="vr-id">%(number)s</span>', SCOPE)
    assert scope % {"number": run.number} in body
    # A run is "run" in Indonesian too.
    label = in_words(code, "Run", RUN)
    assert (label == "Run") is (code in ("en", "id"))
    assert facts_of(body) == {
        label: f"{run.number} · {run.test.code} · {run.test.name}",
        own_words(code, "Applies to"): own_words(code, "Each order while it stays on the run"),
        own_words(code, "Time zone"): on_run.zone,
        own_words(code, "Reason"): REASON,
        own_words(code, "External reference"): REFERENCE,
    }
    head, count, columns, rows = orders_of(body)
    assert (head, count) == (own_words(code, "Orders on the run now"), "1")
    assert columns == [own_words(code, text) for text in COLUMNS]
    status = own_words(code, "Ordered", "order status")
    assert rows == [[f"{order.test_code} · {order.test_name}", order.specimen.code, status]]
    assert own_words(code, "Reports for this run") in texts(body)
    take_off(tech, run, run.positions.get(order=order))
    body = main_part(client.get(page_of(on_run)))[1]
    assert own_words(code, "No orders are on this run now.") in texts(body)
    assert "<tbody>" not in body.split('aria-labelledby="selection-heading"', 1)[1]


@pytest.mark.django_db
def test_each_state_has_its_own_notice_and_action(sup, order, read_in):
    now, day = rules.clock(), timedelta(days=1)
    tomorrow = laboratory_date(now) + day
    with patch("holds.rules.clock", return_value=now - day):
        expired = place(sup, test_id=order.test_id)
    scheduled = place(sup, test_id=order.test_id, starts_on=tomorrow, ends_on=tomorrow)
    lifted = place(sup, test_id=order.test_id)
    services.lift_hold(actor=sup, hold_id=lifted.pk, reason=LIFTED)
    for code in ("en", *CHOSEN):
        client = read_in(code, sup)
        for hold, state in ((scheduled, "Scheduled"), (expired, "Expired"), (lifted, "Lifted")):
            body = main_part(client.get(page_of(hold)))[1]
            meta = body.split('class="vr-page-meta"')[1].split("</ul>")[0]
            assert own_words(code, state, "hold") in texts(meta), (code, state)
            assert own_words(code, ACTIVE) not in shown(body)
            lift, ended = own_words(code, "Lift hold"), hold is not scheduled
            assert (f'<span id="ended">{own_words(code, ENDED)}</span>' in body) is ended
            assert (own_words(code, "Hold ended") in texts(body)) is ended
            assert (f'aria-describedby="ended" disabled>{lift}</button>' in body) is ended
            assert (f"{lift}</a>" in body) is not ended


@pytest.mark.django_db
def test_the_history_words_both_decisions(sup, order, read_in):
    hold = place(sup, order)
    services.lift_hold(actor=sup, hold_id=hold.pk, reason=LIFTED)
    for code in ("en", *CHOSEN):
        body = main_part(read_in(code, sup).get(page_of(hold)))[1]
        history = body[body.index('id="history-heading"') :]
        assert {own_words(code, "Hold placed"), own_words(code, "Hold lifted")} <= texts(history)
        who = own_words(code, "by <bdi>%(name)s</bdi>", "history")
        who = who % {"name": sup.get_full_name() or sup.username}
        assert history.count(f'<span class="vr-timeline-actor">{who}</span>') == 2
        assert f"<bdi>{REASON}</bdi>" in history and f"<bdi>{LIFTED}</bdi>" in history


@pytest.mark.django_db
def test_right_to_left_sets_each_record_apart_and_shows_markup_as_typed(sup, order, read_in):
    hold = place(sup, order, reference="<b>NC-7</b> (2)", reason="<i>Tube 2</i>\nsecond line")
    tag, body = main_part(read_in("ar", sup).get(page_of(hold)))
    assert 'lang="ar"' in tag
    assert "<dd><bdi>&lt;b&gt;NC-7&lt;/b&gt; (2)</bdi></dd>" in body
    assert "<dd><bdi>&lt;i&gt;Tube 2&lt;/i&gt;<br>second line</bdi></dd>" in body
    assert f"<dd><bdi>{hold.zone}</bdi></dd>" in body
    code = f'<span class="vr-id-text">{order.test_code}</span>'
    # One element in the link: on a phone it is a flex box, which would drop the spaces.
    assert f"<span>{code} · <bdi>{order.test_name}</bdi></span></a></th>" in body
    assert f'<td><span class="vr-id-text">{order.specimen.code}</span></td>' in body


@pytest.mark.django_db
def test_the_selected_orders_are_in_specimen_order(sup, tech, add, panel, read_in):
    first, last = add(decision="accepted"), add(decision="accepted")
    assert first.code < last.code
    orders = [order_tests_on(tech, specimen, panel)[0] for specimen in (last, first)]
    hold = place(sup, *orders)
    rows = orders_of(main_part(read_in("fr", sup).get(page_of(hold)))[1])[3]
    assert [row[1] for row in rows] == [first.code, last.code]


@pytest.mark.django_db
def test_the_orders_on_a_run_are_in_position_order(
    sup,
    tech,
    order,
    panel,
    more_orders,  # noqa: F811
    read_in,
):
    later, last = more_orders(2)
    run = new_run(tech, panel, gather=False)
    for item in (last, order, later):
        add_to(tech, run, [item])
    hold = place(sup, run_id=run.pk)
    rows = orders_of(main_part(read_in("fr", sup).get(page_of(hold)))[1])[3]
    assert [row[1] for row in rows] == [item.specimen.code for item in (last, order, later)]


@pytest.mark.django_db
def test_a_hold_on_a_test_reads_no_orders(sup, order, read_in):
    """It covers later orders too, so the page lists none and asks for none."""
    on_test, on_orders = place(sup, test_id=order.test_id), place(sup, order)
    client = read_in("fr", sup)
    table = f'FROM "{OrderedTest._meta.db_table}"'
    for hold, reads in ((on_test, 0), (on_orders, 1)):
        with CaptureQueriesContext(connection) as queries:
            assert client.get(page_of(hold)).status_code == 200
        assert sum(table in query["sql"] for query in queries) == reads


@pytest.mark.django_db
def test_placing_and_lifting_are_confirmed_in_the_persons_language(sup, order, read_in):
    today = laboratory_date(rules.clock()).isoformat()
    given = {"starts_on": today, "ends_on": today, "reason": REASON, "test": order.test_id}
    for code in ("en", *CHOSEN):
        client = read_in(code, sup)
        page = client.post(reverse("holds:place"), given, follow=True)
        hold = Hold.objects.latest("pk")
        assert page.redirect_chain == [(page_of(hold), 302)]
        notices = main_part(page)[1].split('class="vr-messages"')[1].split("vr-facts")[0]
        assert own_words(code, "Hold created.") in shown(notices), code
        lift = reverse("holds:lift", args=[hold.pk])
        page = client.post(lift, {"reason": LIFTED}, follow=True)
        assert page.redirect_chain == [(page_of(hold), 302)]
        notices = main_part(page)[1].split('class="vr-messages"')[1].split("vr-facts")[0]
        assert own_words(code, "Hold lifted.") in shown(notices), code


@pytest.mark.django_db
def test_the_form_that_lifts_a_hold_stays_in_english_and_says_so(sup, order, read_in):
    hold = place(sup, order)
    tag, body = main_part(read_in("fr", sup).get(reverse("holds:lift", args=[hold.pk])))
    assert 'lang="en"' in tag
    assert {"Holds", "Hold register", str(hold), "Lift hold", "Reason"} <= texts(body)


@pytest.mark.django_db
def test_only_supervisors_read_the_page_and_each_reading_is_recorded(
    sup, tech, order, make_user, read_in
):
    hold = place(sup, order)
    admin = make_user("admin", "admin")
    for user, status in ((tech, 403), (sup, 200), (admin, 200)):
        assert read_in("fr", user).get(page_of(hold)).status_code == status
    kept = AccessRecord.objects.filter(
        kind=AccessKind.HISTORY, object_type="holds.hold", object_id=str(hold.pk)
    )
    assert sorted(kept.values_list("account", flat=True)) == sorted([sup.pk, admin.pk])
