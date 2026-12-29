"""The forms that place and lift a hold in the person's language (core.language): their titles,
fields, help, buttons and every refusal a supervisor can meet are translated, while tests,
specimens, accession and run numbers, instruments, the time zone and reasons stay as entered."""

import re
from datetime import timedelta
from unittest.mock import patch

import pytest
from django.core.validators import MaxLengthValidator
from django.db import OperationalError
from django.urls import reverse
from django.utils import translation

from accessions.days import laboratory_date
from accessions.specimens import CONFLICT
from accessions.tests.language_fixtures import (
    CHOSEN,
    in_words,
    left_in_english,
    main_part,
    shown,
    texts,
)
from accessions.tests.order_fixtures import cancel
from catalog.lab_tests import update_test
from core.forms import TOO_LONG
from holds import rules, services
from holds.forms import LiftForm, OrderHoldForm, RunHoldForm, TestHoldForm
from holds.models import Hold, Lift
from holds.tests.examples import place
from runs.models import Decision
from runs.tests.conftest import decide, new_run

pytest_plugins = ["accessions.tests.language_fixtures"]
pytestmark = pytest.mark.django_db

EVERY = ["en", *CHOSEN]
DIALOG = {"X-VR-Form": "1", "HX-Request": "true"}
RUN = "laboratory run"
REASON = "Check tube 2 (rack B)."
PAUSE = "Review and release pause during the hold. Earlier reports remain available."
LIFTING = "Lifting this hold ends it immediately. Other holds still apply."
PERIOD = (
    "First day",
    "Last day",
    "Both days count in the laboratory’s time zone.",
    "Reason",
    "Kept in the hold history. Leave out personal information.",
    "External reference",
    "Optional reference to a nonconformance record kept elsewhere.",
)
TOO_LONG_TEXTS = (
    "Ensure this value has at most %(limit_value)d character (it has %(show_value)d).",
    "Ensure this value has at most %(limit_value)d characters (it has %(show_value)d).",
)
# route: the title, the field that names the scope with its context, and that field's help.
PLACES = {
    "place": (
        "New test hold",
        ("Test", None),
        "Covers every revision, including orders placed later. Search by code or name.",
    ),
    "place-orders": (
        "New order hold",
        ("Orders", None),
        "Search by accession number, specimen or test. Select orders of one accession.",
    ),
    "place-run": (
        "New run hold",
        ("Run", RUN),
        "Covers each order while it stays on the run. Search by run number, test or instrument.",
    ),
}
# Written the same in these languages.
SAME = {("Run", "id")}


def own_words(code, text, context=None):
    """`text` in the language `code`, which must have words of its own for it."""
    own = in_words(code, str(text), context)
    assert (own == str(text)) is (code == "en" or (text, code) in SAME), f"{code}: {text!r}"
    return shown(own)


def period(**fields):
    today = laboratory_date(rules.clock()).isoformat()
    return {"starts_on": today, "ends_on": today, "reason": REASON, **fields}


def error_of(page, field, code):
    """The messages for `field`, or those above the form for None, which the page shows."""
    form = page.context["form"]
    with translation.override(code):  # the form is read again here, after the answer
        errors = [
            shown(str(error))
            for error in (form.errors[field] if field else form.non_field_errors())
        ]
    body = shown(main_part(page)[1])
    assert errors and all(error in body for error in errors), errors
    return errors


@pytest.mark.parametrize("code", EVERY)
@pytest.mark.parametrize("route", PLACES)
def test_each_form_that_places_a_hold(sup, read_in, route, code):
    title, (label, context), covers = PLACES[route]
    page = read_in(code, sup).get(reverse(f"holds:{route}"))
    tag, body = main_part(page)
    assert (f'lang="{code}"' in tag) is (code != "en") and 'lang="en"' not in tag
    title = own_words(code, title)
    assert f"<title>{title} · " in page.content.decode()
    assert re.search(rf"<h1[^>]*>\s*{re.escape(title)}\s*</h1>", body)
    wanted = {own_words(code, text) for text in (*PERIOD, PAUSE, covers, "Holds", "Hold register")}
    wanted |= {own_words(code, label, context), own_words(code, "Create hold")}
    assert wanted <= texts(body), wanted - texts(body)


def test_no_english_is_left_on_any_form(sup, order, read_in):
    hold = place(sup, order, reason=REASON)
    ended = place(sup, order, reason=REASON)
    services.lift_hold(actor=sup, hold_id=ended.pk, reason=REASON)
    urls = [reverse(f"holds:{route}") for route in PLACES]
    urls += [reverse("holds:lift", args=[each.pk]) for each in (hold, ended)]
    records = {hold.accession.number, hold.zone, REASON, "*"}
    english = {url: main_part(read_in("en", sup).get(url))[1] for url in urls}
    for code in CHOSEN:
        client = read_in(code, sup)
        for url in urls:
            left = left_in_english(english[url], main_part(client.get(url))[1], records)
            assert left <= {text for text, same in SAME if same == code}, (code, url)


@pytest.mark.parametrize("code", EVERY)
def test_the_form_that_lifts_a_hold(sup, order, read_in, code):
    hold = place(sup, order, reason="First <b>line</b>\nSecond (2)")
    page = read_in(code, sup).get(reverse("holds:lift", args=[hold.pk]))
    tag, body = main_part(page)
    assert (f'lang="{code}"' in tag) is (code != "en") and 'lang="en"' not in tag
    name = own_words(code, "Hold %(number)s") % {"number": hold.pk}
    wanted = {own_words(code, text) for text in ("Lift hold", "Reason", LIFTING, "Hold register")}
    assert {name, *wanted} <= texts(body)
    # Records stay as entered and are set apart, so that they keep their order right to left.
    assert f'<span class="vr-id-text">{hold.accession.number}</span> · ' in body
    assert f"<bdi>{hold.zone}</bdi>" in body
    assert "<bdi>First &lt;b&gt;line&lt;/b&gt;<br>Second (2)</bdi>" in body
    day = f'<time datetime="{hold.starts_on.isoformat()}">{hold.starts_on.isoformat()}</time>'
    assert body.count(day) == 2
    assert own_words(code, services.CLOSED) not in texts(body)


@pytest.mark.parametrize("code", EVERY)
def test_a_hold_that_has_ended_cannot_be_lifted(sup, order, read_in, code):
    hold = place(sup, order)
    url = reverse("holds:lift", args=[hold.pk])
    client = read_in(code, sup)

    def lifted_first(**given):
        lift(**{**given, "reason": "Lifted by someone else."})
        return lift(**given)

    lift = services.lift_hold
    with patch.object(services, "lift_hold", lifted_first):
        page = client.post(url, {"reason": REASON})
    closed = own_words(code, services.CLOSED)
    assert error_of(page, None, code) == [closed]
    assert Lift.objects.get().reason == "Lifted by someone else."
    body = main_part(client.get(url))[1]
    assert {own_words(code, "Hold ended"), closed} <= texts(body)
    assert own_words(code, LIFTING) not in texts(body)
    assert 'type="submit"' not in body


@pytest.mark.parametrize("code", EVERY)
def test_the_days_are_refused_in_the_persons_language(sup, order, read_in, code):
    client, url = read_in(code, sup), reverse("holds:place")
    today = laboratory_date(rules.clock())
    before, earlier = ((today - timedelta(days=n)).isoformat() for n in (1, 2))
    for days, message in (
        ({"ends_on": before}, services.INVALID_PERIOD),
        ({"starts_on": earlier, "ends_on": before}, services.EXPIRED),
    ):
        page = client.post(url, period(test=order.test_id, reference="NC-7 (2)", **days))
        assert error_of(page, "ends_on", code) == [own_words(code, message)]
        # What was typed is still there.
        body = main_part(page)[1]
        assert f'value="{before}"' in body and 'value="NC-7 (2)"' in body and REASON in body
    assert not Hold.objects.exists()


@pytest.mark.parametrize("code", EVERY)
def test_a_reason_that_is_too_long_is_refused_in_the_persons_language(sup, order, read_in, code):
    """A browser counts a line break as one character and sends two, so a reason it lets through
    can still be too long."""
    hold = place(sup, order)
    page = read_in(code, sup).post(
        reverse("holds:lift", args=[hold.pk]), {"reason": "\r\n".join(["x" * 99] * 10)}
    )
    values = {"limit_value": 1000, "show_value": 1008}
    with translation.override(code):
        wanted = translation.ngettext(*TOO_LONG_TEXTS, 1000) % values
    assert ("Ensure" in wanted) is (code == "en")
    assert error_of(page, "reason", code) == [shown(wanted)]
    assert not Lift.objects.exists()


def test_the_length_message_is_the_one_django_gives():
    text = str(MaxLengthValidator(1).message % {"limit_value": 1, "show_value": 2})
    assert text == TOO_LONG_TEXTS[0] % {"limit_value": 1, "show_value": 2}
    assert str(TOO_LONG % {"limit_value": 1, "show_value": 2}) == text


@pytest.mark.parametrize("code", EVERY)
def test_a_selection_with_a_cancelled_order_names_it(sup, cs, order, second, read_in, code):
    cancel(cs, second)
    page = read_in(code, sup).post(
        reverse("holds:place-orders"), period(orders=[order.pk, second.pk])
    )
    assert error_of(page, "orders", code) == [own_words(code, services.ORDERS)]
    named = {
        each.pk: f"{each.specimen.code} · {each.test_code} · {each.test_name}"
        for each in (order, second)
    }
    cancelled = f"{named[second.pk]} · {own_words(code, 'Cancelled', 'order status')}"
    assert {named[order.pk], cancelled} <= texts(main_part(page)[1])
    assert not Hold.objects.exists()


@pytest.mark.parametrize("code", EVERY)
def test_a_decided_run_without_orders_is_refused(
    sup, tech, make_result_user, order, panel, read_in, code
):
    run = new_run(tech, panel)
    client = read_in(code, sup)
    body = main_part(client.get(reverse("holds:place-run"), {"run": run.pk}))[1]
    chosen = f"{run.number} · {run.test.code} · {run.set_up_on:%Y-%m-%d} · {run.instrument}"
    assert chosen in texts(body)  # the run's page opens the form with the run chosen
    decide(make_result_user("bench", "technologist"), run, Decision.REJECTED, reason="Clot.")
    page = client.post(reverse("holds:place-run"), period(run=run.pk))
    assert error_of(page, "run", code) == [own_words(code, services.RUN_EMPTY)]
    assert chosen in texts(main_part(page)[1]) and not Hold.objects.exists()


@pytest.mark.parametrize("code", EVERY)
def test_a_change_saved_at_the_same_moment_is_worded(sup, order, read_in, code):
    client = read_in(code, sup)
    with (
        patch.object(services, "place_hold", side_effect=OperationalError),
        patch("holds.views.is_conflict", return_value=True),
    ):
        page = client.post(reverse("holds:place"), period(test=order.test_id))
    assert error_of(page, None, code) == [own_words(code, CONFLICT)]


def test_a_retired_test_is_worded_wherever_it_is_chosen(sup, order, read_in):
    test = order.test
    update_test(
        actor=sup,
        test_id=test.pk,
        expected_revision=test.revision,
        is_active=False,
        reason="Retire the old catalog entry.",
    )
    for code in EVERY:
        client = read_in(code, sup)
        named = f"{test.code} · {test.name} · {own_words(code, 'Retired', 'test')}"
        offered = client.get(reverse("lookup", args=["hold-tests"]), {"q": test.code}).json()
        assert named in [row["text"] for row in offered["results"]]
        page = client.post(reverse("holds:place"), period(test=test.pk, reason=" "))
        assert error_of(page, "reason", code) and named in texts(main_part(page)[1])


def test_the_dialog_says_the_forms_language(sup, order, read_in):
    hold = place(sup, order)
    client = read_in("ar", sup)
    for route, args in (*((route, []) for route in PLACES), ("lift", [hold.pk])):
        page = client.get(reverse(f"holds:{route}", args=args), headers=DIALOG)
        body = page.content.decode()
        assert "<html" not in body and re.search(r'<section lang="ar"[^>]* data-vr-form-page', body)


def test_a_label_reads_in_the_language_active_when_the_form_is_drawn(sup, read_in):
    """The labels are declared once for the process: one person's language never stays in them."""
    for code in ("ar", "en", "fr"):
        assert own_words(code, "First day") in texts(
            main_part(read_in(code, sup).get(reverse("holds:place")))[1]
        )
    for form in (TestHoldForm, OrderHoldForm, RunHoldForm, LiftForm):
        assert form.base_fields["reason"].label == "Reason"
