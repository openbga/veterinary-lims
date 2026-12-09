"""Verify comment retries from the rendered HTML, and independent service claim comparisons."""

from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlencode

import pytest
from django.core.exceptions import NON_FIELD_ERRORS, ValidationError
from django.db import connections, transaction
from django.test import Client
from django.urls import reverse

from catalog.choice_lists import update_choice_value
from catalog.models import ChoiceValue, Component, Unit
from catalog.services import update_unit
from results import services, views
from results.forms import parse_claim
from results.models import TEXT_MAX, OrderComment, Result
from results.tests.conftest import as_lines, claim_now, enter
from results.tests.test_review_forms import Controls, change_unit, field

pytestmark = pytest.mark.django_db


class EntryControls(Controls):
    """Successful inputs of the entry form, plus its visible note beside the comment."""

    def __init__(self, response):
        self.in_form = False
        self.textarea = None
        self.note = None
        self.in_note = False
        super().__init__(response)

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if tag == "form":
            self.in_form = "vr-form" in attributes.get("class", "").split()
        if not self.in_form:
            return
        super().handle_starttag(tag, attrs)
        if tag == "textarea":
            self.textarea = attributes["name"]
            self.inputs[self.textarea] = ""
        if tag == "p" and attributes.get("id") == "comment-typed":
            self.in_note = True
            self.note = ""

    def handle_data(self, data):
        if self.textarea is not None:
            self.inputs[self.textarea] += data
        if self.in_note:
            self.note += data

    def handle_endtag(self, tag):
        super().handle_endtag(tag)
        if tag == "form":
            self.in_form = False
        if tag == "p":
            self.in_note = False
        if tag == "textarea" and self.textarea is not None:
            # HTML ignores the first line feed immediately after a textarea's start tag.
            self.inputs[self.textarea] = self.inputs[self.textarea].removeprefix("\n")
            self.textarea = None

    def submission(self):
        selected = {
            name: self.selected.get(name, options[0]) for name, options in self.options.items()
        }
        # Browsers submit textarea newlines as CRLF. Django's test client preserves what it gets.
        return {
            name: value.replace("\r\n", "\n").replace("\r", "\n").replace("\n", "\r\n")
            for name, value in (self.inputs | selected).items()
        }


def submit(client, url, data):
    return client.post(url, urlencode(data), content_type="application/x-www-form-urlencoded")


ORIGINAL = "Synthetic aliquot A."
COLLEAGUE = "Synthetic aliquot B."
TYPED = "My draft <aliquot> & note."


@pytest.mark.parametrize(
    ("original", "typed", "colleague_edits"),
    [
        pytest.param(ORIGINAL, None, [COLLEAGUE], id="untouched"),
        pytest.param(ORIGINAL, TYPED, [COLLEAGUE], id="both-edited"),
        pytest.param(ORIGINAL, TYPED, ["Intermediate aliquot.", COLLEAGUE], id="changed-twice"),
        pytest.param(ORIGINAL, TYPED, [""], id="colleague-cleared"),
        pytest.param(ORIGINAL, "", [COLLEAGUE], id="entrant-cleared"),
        pytest.param("Aliquot A.\nAliquot B.", None, [COLLEAGUE], id="untouched-multiline"),
    ],
)
def test_retry_uses_the_visible_comment_and_preserves_what_was_edited(
    tech, sup, order, original, typed, colleague_edits
):
    enter(tech, order, {"ALB": "4.0"}, comment=original)
    client = Client(enforce_csrf_checks=True)
    client.force_login(tech)
    url = reverse("results:enter", args=[order.pk])
    data = EntryControls(client.get(url)).submission()
    alb = field(order, "ALB")
    data[alb] = "4.5"
    data["reason"] = "Correct the synthetic numeric transcription."
    if typed is not None:
        data["comment"] = typed
    for edit in colleague_edits:
        enter(sup, order, {}, comment=edit, reason="Correct the aliquot description.")

    refused = submit(client, url, data)
    assert refused.status_code == 200
    drawn = EntryControls(refused)
    current = OrderComment.objects.get(order=order)
    assert current.text == colleague_edits[-1]
    assert current.text == drawn.inputs["comment"]
    assert parse_claim(drawn.inputs["shown"]).comment == current.revision
    assert services.COMMENT_CHANGED in refused.context["form"].errors["comment"]
    assert Result.objects.get(order=order).value_text == "4.0"

    retry = submit(client, url, drawn.submission())
    assert retry.status_code == 302, retry.context["form"].errors
    current.refresh_from_db()
    assert (current.text, current.revision, current.written_by) == (
        colleague_edits[-1],
        len(colleague_edits) + 1,
        sup,
    )
    assert Result.objects.get(order=order).value_text == "4.5"
    if typed is None:
        assert drawn.note is None, (
            f"Unedited comment misidentified as the entrant's own: {drawn.note!r}"
        )
    elif typed:
        assert drawn.note is not None and typed in drawn.note
    else:
        assert drawn.note is not None, (
            "The redraw omits the entrant's attempt to clear the comment."
        )


def test_a_refusal_for_an_absent_comment_claim_cannot_authorize_unseen_text(tech, sup, order):
    enter(tech, order, {"ALB": "4.0"}, comment=ORIGINAL)
    client = Client(enforce_csrf_checks=True)
    client.force_login(tech)
    url = reverse("results:enter", args=[order.pk])
    data = EntryControls(client.get(url)).submission()
    # Incomplete first submission, unlike the intact-browser cases above. The subsequent
    # submission is exactly what the server renders after refusing the incomplete claim.
    data["shown"] = " ".join(t for t in data["shown"].split() if not t.startswith("c"))
    data[field(order, "ALB")] = "4.5"
    data["reason"] = "Correct the synthetic numeric transcription."
    enter(sup, order, {}, comment=COLLEAGUE, reason="Correct the aliquot description.")
    refused = submit(client, url, data)
    assert refused.status_code == 200
    assert services.COMMENT_SHOWN_MISSING in refused.context["form"].errors["comment"]
    assert OrderComment.objects.get(order=order).text == COLLEAGUE
    redraw = EntryControls(refused)
    retry = submit(client, url, redraw.submission())
    after = OrderComment.objects.get(order=order)
    assert (after.text, after.revision) == (COLLEAGUE, 2), (
        redraw.inputs["comment"],
        redraw.inputs["shown"],
        retry.status_code,
        after.text,
    )


def test_unchanged_retry_preserves_the_author_of_a_multiline_service_comment(tech, sup, order):
    enter(tech, order, {"ALB": "4.0"}, comment=ORIGINAL)
    client = Client(enforce_csrf_checks=True)
    client.force_login(tech)
    url = reverse("results:enter", args=[order.pk])
    data = EntryControls(client.get(url)).submission()
    data[field(order, "ALB")] = "4.5"
    data["reason"] = "Correct the synthetic numeric transcription."
    latest = "Synthetic aliquot B.\nStored separately."
    enter(sup, order, {}, comment=latest, reason="Record the revised aliquot description.")

    refused = submit(client, url, data)
    assert refused.status_code == 200
    drawn = EntryControls(refused)
    assert drawn.inputs["comment"] == latest
    assert parse_claim(drawn.inputs["shown"]).comment == 2
    assert submit(client, url, drawn.submission()).status_code == 302
    assert Result.objects.get(order=order).value_text == "4.5"
    saved = OrderComment.objects.get(order=order)
    assert (saved.text, saved.revision, saved.written_by_id) == (latest, 2, sup.pk)


@pytest.mark.parametrize("other_error", ["retired-choice", "foreign-component"])
def test_a_separate_error_does_not_mask_a_changed_choice_label(
    tech, sup, order, grams, value, chem, other_error
):
    enter(tech, order, {"ALB": "4.0"}, comment=ORIGINAL)
    order.refresh_from_db()
    shown = claim_now(order)
    pos = value("POS")
    lines = as_lines(order, {"ALB": "4.5", "HW": pos.pk})
    change_unit(sup, grams)
    update_choice_value(
        actor=sup,
        choice_value_id=pos.pk,
        expected_revision=pos.revision,
        reason="Correct the synthetic list entry.",
        label="Reactive",
        is_active=other_error != "retired-choice",
    )
    enter(sup, order, {}, comment=COLLEAGUE, reason="Correct the aliquot description.")
    if other_error == "foreign-component":
        foreign = Component.objects.get(test=chem, code="NA")
        lines[foreign.pk] = services.Line("3")
    with pytest.raises(ValidationError) as caught:
        services.save_results(
            actor=tech,
            order_id=order.pk,
            expected_revision=order.revision,
            lines=lines,
            shown=shown,
            comment=ORIGINAL,
            reason="Synthetic numeric recheck.",
        )
    assert OrderComment.objects.get(order=order).text == COLLEAGUE
    assert list(Result.objects.filter(order=order).values_list("value_text", flat=True)) == ["4.0"]
    errors = getattr(caught.value, "message_dict", {NON_FIELD_ERRORS: caught.value.messages})
    unrelated = (
        services.CHOICE_NOT_OFFERED if other_error == "retired-choice" else services.UNKNOWN_LINE
    )
    assert unrelated in caught.value.messages
    expected = {
        NON_FIELD_ERRORS: services.ORDER_CHANGED,
        "comment": services.COMMENT_CHANGED,
        field(order, "ALB"): services.UNIT_CHANGED.format(symbol="g/dL"),
        field(order, "HW"): services.CHOICE_CHANGED.format(label="Reactive"),
    }
    missing = [message for key, message in expected.items() if message not in errors.get(key, [])]
    assert not missing, {"missing": missing, "reported": errors}


def test_each_additional_comment_change_requires_seeing_the_new_editable_value(tech, sup, order):
    enter(tech, order, {"ALB": "4.0"}, comment=ORIGINAL)
    client = Client(enforce_csrf_checks=True)
    client.force_login(tech)
    url = reverse("results:enter", args=[order.pk])
    submitted = EntryControls(client.get(url)).submission()
    submitted[field(order, "ALB")] = "4.5"
    submitted["reason"] = "Correct the synthetic numeric transcription."
    submitted["comment"] = TYPED
    for revision, current in enumerate([COLLEAGUE, "Synthetic aliquot C."], start=2):
        enter(sup, order, {}, comment=current, reason="Correct the aliquot description.")
        refused = submit(client, url, submitted)
        assert refused.status_code == 200
        drawn = EntryControls(refused)
        assert drawn.inputs["comment"] == current
        assert parse_claim(drawn.inputs["shown"]).comment == revision
        assert OrderComment.objects.get(order=order).revision == revision
        assert Result.objects.get(order=order).value_text == "4.0"
        if revision == 2:
            assert drawn.note and TYPED in drawn.note
        else:
            assert drawn.note is None
        submitted = drawn.submission()
    assert submit(client, url, submitted).status_code == 302
    saved = OrderComment.objects.get(order=order)
    assert (saved.text, saved.revision, saved.written_by) == ("Synthetic aliquot C.", 3, sup)
    assert Result.objects.get(order=order).value_text == "4.5"


@pytest.mark.django_db(transaction=True)
def test_refusal_only_names_the_current_unit_that_the_redraw_shows(
    client, tech, sup, order, grams, monkeypatch
):
    client.force_login(tech)
    url = reverse("results:enter", args=[order.pk])
    submitted = EntryControls(client.get(url)).submission()
    alb = field(order, "ALB")
    note = field(order, "NOTE")
    submitted[alb] = "4.5"
    submitted[note] = "x" * (TEXT_MAX + 1)
    change_unit(sup, grams)
    grams.refresh_from_db()
    assert grams.symbol == "g/dL"
    compare = views.compare_claims

    def correct_again():
        try:
            update_unit(
                actor=sup,
                unit_id=grams.pk,
                expected_revision=grams.revision,
                reason="Correct the synthetic unit label a second time.",
                symbol="mg/L",
            )
        finally:
            connections.close_all()

    def compare_then_correct(**kwargs):
        errors = compare(**kwargs)
        assert services.UNIT_CHANGED.format(symbol="g/dL") in errors[alb]
        # The comparison's transaction has released its locks; the redraw has not yet read.
        with ThreadPoolExecutor(max_workers=1) as executor:
            executor.submit(correct_again).result(timeout=30)
        return errors

    monkeypatch.setattr(views, "compare_claims", compare_then_correct)
    refused = submit(client, url, submitted)
    assert refused.status_code == 200 and not Result.objects.filter(order=order).exists()
    grams.refresh_from_db()
    drawn = EntryControls(refused)
    assert parse_claim(drawn.inputs["shown"]).units[grams.pk] == grams.revision
    errors = refused.context["form"].errors
    assert note in errors
    assert services.UNIT_CHANGED.format(symbol="mg/L") in errors[alb]
    assert services.UNIT_CHANGED.format(symbol="g/dL") not in errors[alb], errors[alb]


@pytest.mark.django_db(transaction=True)
def test_refused_form_holds_comment_unit_and_choice_together(
    client, tech, order, grams, mmol, value, monkeypatch
):
    enter(tech, order, {}, comment=ORIGINAL)
    client.force_login(tech)
    url = reverse("results:enter", args=[order.pk])
    data = EntryControls(client.get(url)).submission()
    chosen, unchosen = value("POS"), value("NEG")
    data[field(order, "ALB")] = "4.5"
    data[field(order, "HW")] = str(chosen.pk)
    data[field(order, "NOTE")] = "x" * (TEXT_MAX + 1)
    compared = []

    def lockable(model, ids):
        return set(
            model.objects.select_for_update(skip_locked=True)
            .filter(pk__in=ids)
            .values_list("pk", flat=True)
        )

    def available_rows():
        try:
            with transaction.atomic():
                comment = OrderComment.objects.get(order_id=order.pk)
                return (
                    lockable(OrderComment, [comment.pk]),
                    lockable(Unit, [grams.pk, mmol.pk]),
                    lockable(ChoiceValue, [chosen.pk, unchosen.pk]),
                )
        finally:
            connections.close_all()

    compare = services._compare_claims

    def compare_and_observe(*args, **kwargs):
        result = compare(*args, **kwargs)
        with ThreadPoolExecutor(max_workers=1) as pool:
            compared.append(pool.submit(available_rows).result(timeout=30))
        return result

    monkeypatch.setattr(services, "_compare_claims", compare_and_observe)
    response = submit(client, url, data)
    assert response.status_code == 200
    assert field(order, "NOTE") in response.context["form"].errors
    assert not Result.objects.filter(order=order).exists()
    assert compared == [(set(), {mmol.pk}, {unchosen.pk})]
