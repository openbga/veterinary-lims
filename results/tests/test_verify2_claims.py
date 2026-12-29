"""Verify comment retries from the rendered HTML, and independent service claim comparisons."""

from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlencode

import pytest
from django.core.exceptions import NON_FIELD_ERRORS, ValidationError
from django.db import connections, transaction
from django.test import Client
from django.urls import reverse
from django.utils.html import strip_tags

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
    # Ruled (ER-05): the comment left the entry form for its own page, with its own revision. The
    # entry form cannot change the comment at all: a numeric correction posted from a page drawn
    # before the colleague's edits saves, and the colleague's comment stands. The comment page
    # refuses a stale save with what was typed kept in its box (the current comment shown above
    # it), or, when the person changed nothing they were shown (after normalizing line endings),
    # with the current comment in the box; a retry then writes only what the person typed.
    enter(tech, order, {"ALB": "4.0"}, comment=original)
    client = Client(enforce_csrf_checks=True)
    client.force_login(tech)
    url = reverse("results:enter", args=[order.pk])
    entry = EntryControls(client.get(url))
    assert "comment" not in entry.inputs
    data = entry.submission()
    alb = field(order, "ALB")
    data[alb] = "4.5"
    data["reason"] = "Correct the synthetic numeric transcription."
    if typed is not None:
        data["comment"] = typed  # as a page drawn by the earlier form would post it
    comment_url = reverse("results:comment", args=[order.pk])
    page = EntryControls(client.get(comment_url))
    assert page.inputs["text"] == original
    edited = page.submission()
    if typed is not None:
        edited["text"] = typed
    edited["reason"] = "Correct the aliquot description."
    for edit in colleague_edits:
        enter(sup, order, {}, comment=edit, reason="Correct the aliquot description.")

    saved = submit(client, url, data)
    assert saved.status_code == 302, saved.context and saved.context["form"].errors
    assert Result.objects.get(order=order).value_text == "4.5"
    current = OrderComment.objects.get(order=order)
    assert (current.text, current.revision, current.written_by) == (
        colleague_edits[-1],
        len(colleague_edits) + 1,
        sup,
    )

    refused = submit(client, comment_url, edited)
    assert refused.status_code == 200
    assert services.COMMENT_CHANGED in refused.context["form"].non_field_errors()
    drawn = EntryControls(refused)
    now = strip_tags(refused.content.decode().split('id="comment-now"', 1)[1].split("</div>")[0])
    assert (current.text or "No text: the comment was cleared.") in now
    assert drawn.inputs["expected_revision"] == str(current.revision)
    current.refresh_from_db()
    assert (current.text, current.written_by) == (colleague_edits[-1], sup)
    assert drawn.inputs["text"] == (current.text if typed is None else typed)

    retry = submit(client, comment_url, drawn.submission())
    current.refresh_from_db()
    if typed is None:
        assert retry.status_code == 200
        assert services.COMMENT_UNCHANGED in retry.context["form"].non_field_errors()
        assert (current.text, current.revision, current.written_by) == (
            colleague_edits[-1],
            len(colleague_edits) + 1,
            sup,
        )
    else:
        assert retry.status_code == 302, retry.context["form"].errors
        assert (current.text, current.revision, current.written_by) == (
            typed,
            len(colleague_edits) + 2,
            tech,
        )


def test_a_refusal_for_an_absent_comment_claim_cannot_authorize_unseen_text(tech, sup, order):
    # Ruled (ER-05): the entry form has no comment and no comment claim; a post that still carries
    # a comment (as the earlier form did) saves its values and leaves the comment as it is.
    enter(tech, order, {"ALB": "4.0"}, comment=ORIGINAL)
    client = Client(enforce_csrf_checks=True)
    client.force_login(tech)
    url = reverse("results:enter", args=[order.pk])
    data = EntryControls(client.get(url)).submission()
    data["shown"] = " ".join(t for t in data["shown"].split() if not t.startswith("c"))
    data[field(order, "ALB")] = "4.5"
    data["reason"] = "Correct the synthetic numeric transcription."
    data["comment"] = ORIGINAL
    enter(sup, order, {}, comment=COLLEAGUE, reason="Correct the aliquot description.")
    saved = submit(client, url, data)
    assert saved.status_code == 302
    assert Result.objects.get(order=order).value_text == "4.5"
    after = OrderComment.objects.get(order=order)
    assert (after.text, after.revision, after.written_by) == (COLLEAGUE, 2, sup)


def test_unchanged_retry_preserves_the_author_of_a_multiline_service_comment(tech, sup, order):
    # Ruled (ER-05): the entry form never writes the comment, whatever its line endings; the
    # comment page compares what the person posted after normalizing them (a browser posts the
    # LF the service stored as CR LF), so an untouched multiline comment is nothing changed.
    enter(tech, order, {"ALB": "4.0"}, comment=ORIGINAL)
    client = Client(enforce_csrf_checks=True)
    client.force_login(tech)
    url = reverse("results:enter", args=[order.pk])
    data = EntryControls(client.get(url)).submission()
    data[field(order, "ALB")] = "4.5"
    data["reason"] = "Correct the synthetic numeric transcription."
    latest = "Synthetic aliquot B.\nStored separately."
    enter(sup, order, {}, comment=latest, reason="Record the revised aliquot description.")

    assert submit(client, url, data).status_code == 302
    assert Result.objects.get(order=order).value_text == "4.5"
    saved = OrderComment.objects.get(order=order)
    assert (saved.text, saved.revision, saved.written_by_id) == (latest, 2, sup.pk)

    comment_url = reverse("results:comment", args=[order.pk])
    drawn = EntryControls(client.get(comment_url))
    assert drawn.inputs["text"] == latest
    posted = drawn.submission()
    assert "\r\n" in posted["text"]
    unchanged = submit(client, comment_url, posted)
    assert unchanged.status_code == 200
    assert services.COMMENT_UNCHANGED in unchanged.context["form"].non_field_errors()
    saved.refresh_from_db()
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
    # Ruled (ER-05): save_results takes no comment, and a comment change no longer moves the
    # order's revision; the colleague's change that does is a saved result. The comment stands.
    change_unit(sup, grams)
    update_choice_value(
        actor=sup,
        choice_value_id=pos.pk,
        expected_revision=pos.revision,
        reason="Correct the synthetic list entry.",
        label="Reactive",
        is_active=other_error != "retired-choice",
    )
    enter(
        sup,
        order,
        {"NOTE": "Synthetic colleague note."},
        comment=COLLEAGUE,
        reason="Correct the aliquot description.",
    )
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
            reason="Synthetic numeric recheck.",
        )
    assert OrderComment.objects.get(order=order).text == COLLEAGUE
    assert Result.objects.get(order=order, component__code="ALB").value_text == "4.0"
    assert not Result.objects.filter(order=order, component__code="HW").exists()
    errors = getattr(caught.value, "message_dict", {NON_FIELD_ERRORS: caught.value.messages})
    unrelated = (
        services.CHOICE_NOT_OFFERED if other_error == "retired-choice" else services.UNKNOWN_LINE
    )
    assert unrelated in caught.value.messages
    expected = {
        NON_FIELD_ERRORS: services.ORDER_CHANGED,
        field(order, "ALB"): services.UNIT_CHANGED % {"symbol": "g/dL"},
        field(order, "HW"): services.CHOICE_CHANGED % {"label": "Reactive"},
    }
    missing = [message for key, message in expected.items() if message not in errors.get(key, [])]
    assert not missing, {"missing": missing, "reported": errors}


def test_each_additional_comment_change_requires_seeing_the_new_editable_value(tech, sup, order):
    # Ruled (ER-05): on the comment's own page. Each change by a colleague refuses the save again,
    # shows the comment as it reads now above the box and keeps what the person typed in it; the
    # page then carries the current revision, and the save that follows writes the typed text.
    enter(tech, order, {"ALB": "4.0"}, comment=ORIGINAL)
    client = Client(enforce_csrf_checks=True)
    client.force_login(tech)
    url = reverse("results:comment", args=[order.pk])
    submitted = EntryControls(client.get(url)).submission()
    submitted["text"] = TYPED
    submitted["reason"] = "Correct the aliquot description."
    for revision, current in enumerate([COLLEAGUE, "Synthetic aliquot C."], start=2):
        enter(sup, order, {}, comment=current, reason="Correct the aliquot description.")
        refused = submit(client, url, submitted)
        assert refused.status_code == 200
        drawn = EntryControls(refused)
        assert drawn.inputs["text"] == TYPED
        assert drawn.inputs["expected_revision"] == str(revision)
        now = refused.content.decode().split('id="comment-now"', 1)[1].split("</div>")[0]
        assert current in strip_tags(now)
        assert OrderComment.objects.get(order=order).revision == revision
        assert OrderComment.objects.get(order=order).text == current
        submitted = drawn.submission()
    assert submit(client, url, submitted).status_code == 302
    saved = OrderComment.objects.get(order=order)
    assert (saved.text, saved.revision, saved.written_by) == (TYPED, 4, tech)
    assert Result.objects.get(order=order).value_text == "4.0"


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
        assert services.UNIT_CHANGED % {"symbol": "g/dL"} in ValidationError(errors[alb]).messages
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
    assert services.UNIT_CHANGED % {"symbol": "mg/L"} in errors[alb]
    assert services.UNIT_CHANGED % {"symbol": "g/dL"} not in errors[alb], errors[alb]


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
    # Ruled (ER-05): results entry never writes the comment, so its comparison no longer holds it.
    comment = OrderComment.objects.get(order_id=order.pk)
    assert compared == [({comment.pk}, {mmol.pk}, {unchosen.pk})]
