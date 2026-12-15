"""Third review (2026-12-10): the four rulings left by the second verification (ER-05, ER-08,
ER-13, ER-07), checked on the integrated candidate with synthetic data."""

import inspect
from concurrent.futures import ThreadPoolExecutor

import pytest
from django.core.exceptions import ValidationError
from django.db import connections
from django.urls import reverse
from django.utils.html import strip_tags

from accessions.order_models import OrderedTest, OrderStatus
from core.models import AuditEvent
from results import services, views
from results.models import OrderComment, Result
from results.tests.conftest import complete, enter, write_comment
from results.tests.test_verify2_claims import EntryControls, submit
from results.tests.test_verify2_request_limits import client_with_csrf_cookie, post_without_token
from results.tests.test_verify_request_limits import parser_budgets  # noqa: F401
from results.tests.test_views import post_data

pytestmark = pytest.mark.django_db

ORIGINAL = "Synthetic aliquot A.\nSecond synthetic line."
POSTED = "Synthetic aliquot Z, posted on the entry form."


def comment_events(order):
    held = OrderComment.objects.filter(order_id=order.pk).first()
    if held is None:
        return 0
    return AuditEvent.objects.filter(
        object_type="results.ordercomment", object_id=str(held.pk)
    ).count()


def comment_state(order):
    held = OrderComment.objects.filter(order_id=order.pk).first()
    if held is None:
        return None
    return (held.text, held.revision, held.written_by_id, held.written_at)


# --- ER-05: the entry form cannot change the comment at all -------------------------------------


def test_save_results_takes_no_comment_argument():
    assert "comment" not in inspect.signature(services.save_results).parameters


@pytest.mark.parametrize("with_comment", [True, False], ids=["comment-saved", "no-comment"])
@pytest.mark.parametrize(
    "posted",
    [
        pytest.param({"comment": POSTED}, id="comment-field"),
        pytest.param({"comment": "Synthetic aliquot A.\r\nSecond synthetic line."}, id="crlf"),
        pytest.param({"comment": ""}, id="cleared"),
        pytest.param({"comment": POSTED, "claim": "c{pk}.{revision}"}, id="claim-token"),
        pytest.param(
            {"comment": POSTED, "claim": "c{pk}.{revision}", "comment_revision": "{revision}"},
            id="claim-and-revision",
        ),
    ],
)
def test_the_entry_form_never_writes_the_comment(client, tech, sup, order, posted, with_comment):
    if with_comment:
        write_comment(sup, order, ORIGINAL)
    before, events = comment_state(order), comment_events(order)
    held = OrderComment.objects.filter(order_id=order.pk).first()
    fill = {"pk": held.pk if held else 0, "revision": held.revision if held else 0}
    client.force_login(tech)
    url = reverse("results:enter", args=[order.pk])
    data = post_data(order, {"ALB": "4.5"})
    if "claim" in posted:
        data["shown"] = f"{data['shown']} {posted['claim'].format(**fill)}"
    if "comment_revision" in posted:
        data["comment_revision"] = posted["comment_revision"].format(**fill)
    data["comment"] = posted["comment"]
    saved = client.post(url, data)
    assert saved.status_code == 302, saved.context and saved.context["form"].errors
    assert Result.objects.get(order=order).value_text == "4.5"
    assert comment_state(order) == before
    assert comment_events(order) == events

    # A post of the comment alone saves nothing at all, and says nothing changed.
    alone = post_data(order, {"ALB": "4.5"}, comment=POSTED)
    refused = client.post(url, alone)
    assert refused.status_code == 200
    assert services.NOTHING_CHANGED in refused.context["form"].non_field_errors()
    assert comment_state(order) == before
    assert comment_events(order) == events


def test_the_entry_page_has_no_comment_control_and_links_the_comment_page(client, tech, sup, order):
    write_comment(sup, order, ORIGINAL)
    client.force_login(tech)
    page = client.get(reverse("results:enter", args=[order.pk]))
    html = page.content.decode()
    controls = EntryControls(page)
    assert not [name for name in controls.inputs if "comment" in name]
    assert "<textarea" not in html.split('id="entry-comment-heading"', 1)[1].split("</section>")[0]
    assert f'href="{reverse("results:comment", args=[order.pk])}"' in html
    assert "Synthetic aliquot A." in strip_tags(html)


# --- ER-05: the comment page --------------------------------------------------------------------


@pytest.mark.parametrize(
    "status", [OrderStatus.ORDERED, OrderStatus.IN_PROGRESS, OrderStatus.COMPLETE]
)
def test_writing_the_comment_moves_neither_the_order_nor_its_accession(
    client, tech, sup, order, value, status
):
    if status != OrderStatus.ORDERED:
        enter(tech, order, {"ALB": "4.0", "GLU": "5.00", "RATIO": "1", "NOTE": "Synthetic."})
    if status == OrderStatus.COMPLETE:
        enter(tech, order, {"HW": value("NEG").pk})
        complete(tech, order)
    order.refresh_from_db()
    assert order.status == status
    accession = order.accession
    accession.refresh_from_db()
    before = (order.revision, order.status, accession.revision, accession.status)
    order_events = AuditEvent.objects.filter(
        object_type="accessions.orderedtest", object_id=str(order.pk)
    ).count()
    accession_events = AuditEvent.objects.filter(
        object_type="accessions.accession", object_id=str(accession.pk)
    ).count()

    client.force_login(tech)
    url = reverse("results:comment", args=[order.pk])
    page = EntryControls(client.get(url)).submission()
    page["text"] = "Synthetic first comment.\r\nWith a second line."
    assert submit(client, url, page).status_code == 302
    page = EntryControls(client.get(url)).submission()
    page["text"] = "Synthetic second comment."
    page["reason"] = "Synthetic correction of the comment."
    assert submit(client, url, page).status_code == 302

    order.refresh_from_db()
    accession.refresh_from_db()
    assert (order.revision, order.status, accession.revision, accession.status) == before
    assert (
        AuditEvent.objects.filter(
            object_type="accessions.orderedtest", object_id=str(order.pk)
        ).count()
        == order_events
    )
    assert (
        AuditEvent.objects.filter(
            object_type="accessions.accession", object_id=str(accession.pk)
        ).count()
        == accession_events
    )
    held = OrderComment.objects.get(order=order)
    assert (held.text, held.revision) == ("Synthetic second comment.", 2)


def test_the_comment_is_stored_with_lf_whatever_line_ending_is_posted(client, tech, order):
    client.force_login(tech)
    url = reverse("results:comment", args=[order.pk])
    data = EntryControls(client.get(url)).submission()
    data["text"] = "Old Mac line one.\rLine two.\r\nLine three.\n"
    assert submit(client, url, data).status_code == 302
    held = OrderComment.objects.get(order=order)
    assert held.text == "Old Mac line one.\nLine two.\nLine three."
    # The same text with other line endings is nothing changed, on the page and in the service.
    data = EntryControls(client.get(url)).submission()
    data["text"] = "Old Mac line one.\r\nLine two.\rLine three."
    data["reason"] = "Synthetic: no real change."
    same = submit(client, url, data)
    assert same.status_code == 200
    assert services.COMMENT_UNCHANGED in same.context["form"].non_field_errors()
    with pytest.raises(ValidationError) as caught:
        write_comment(tech, order, "Old Mac line one.\rLine two.\rLine three.", reason="Same.")
    assert services.COMMENT_UNCHANGED in caught.value.messages
    held.refresh_from_db()
    assert held.revision == 1


@pytest.mark.parametrize("ending", ["\r\n", "\r"], ids=["crlf", "lone-cr"])
def test_an_untouched_stale_comment_redraws_the_current_text(client, tech, sup, order, ending):
    """Shown A (two lines), a colleague saves B; the untouched A posted with another line ending
    is recognized as untouched: the box holds B, the page carries B's revision, nothing saved."""
    write_comment(sup, order, ORIGINAL)
    client.force_login(tech)
    url = reverse("results:comment", args=[order.pk])
    drawn = EntryControls(client.get(url))
    data = dict(drawn.inputs)
    data["text"] = ORIGINAL.replace("\n", ending)
    data["reason"] = "Synthetic: nothing changed by me."
    write_comment(sup, order, "Synthetic colleague text.", reason="Synthetic colleague change.")
    refused = submit(client, url, data)
    assert refused.status_code == 200
    redrawn = EntryControls(refused)
    assert redrawn.inputs["text"] == "Synthetic colleague text."
    assert redrawn.inputs["expected_revision"] == "2"
    assert services.COMMENT_CHANGED in refused.context["form"].non_field_errors()
    held = OrderComment.objects.get(order=order)
    assert (held.text, held.revision, held.written_by_id) == (
        "Synthetic colleague text.",
        2,
        sup.pk,
    )


# --- ER-08: a refused page's warnings come only from its final reading ---------------------------


@pytest.mark.django_db(transaction=True)
def test_the_completion_page_redrawn_after_a_refusal_says_only_what_it_reads(
    client, tech, sup, order, value, monkeypatch
):
    """Rule 30 / ER-08 on the completion page: an INCOMPLETE refusal is read at the service's
    moment; a colleague fills the last line before the page is drawn again. The redrawn page
    shows every line filled and carries the new revision, so it must not still say a line is to
    enter (which a retry from that very page then contradicts by succeeding)."""
    enter(tech, order, {"ALB": "4.0", "GLU": "5.00", "RATIO": "1", "NOTE": "Synthetic."})
    client.force_login(tech)
    url = reverse("results:complete", args=[order.pk])
    drawn = EntryControls(client.get(url))
    real = views.complete_order

    def colleague_fills_last_line():
        try:
            enter(sup, order, {"HW": value("NEG").pk})
        finally:
            connections.close_all()

    def refuse_then_fill(**kwargs):
        try:
            return real(**kwargs)
        except ValidationError:
            with ThreadPoolExecutor(max_workers=1) as pool:
                pool.submit(colleague_fills_last_line).result(timeout=60)
            raise

    monkeypatch.setattr(views, "complete_order", refuse_then_fill)
    refused = client.post(url, dict(drawn.inputs))
    assert refused.status_code == 200
    assert Result.objects.filter(order=order).count() == 5
    order.refresh_from_db()
    redrawn = EntryControls(refused)
    assert redrawn.inputs["expected_revision"] == str(order.revision)
    assert refused.context["missing"] == []
    errors = refused.context["form"].non_field_errors()
    stale = [error for error in errors if error.startswith("Every line needs a value")]
    assert not stale, f"The redrawn page shows every line entered yet says: {stale}"


# --- ER-13: no other route gets the larger budget; a completed order still takes results ---------


@pytest.mark.parametrize("route", ["comment", "complete", "order"])
def test_other_results_routes_keep_the_default_budget_for_an_entrant(
    tech,
    order,
    settings,
    parser_budgets,  # noqa: F811
    route,
):
    settings.DATA_UPLOAD_MAX_NUMBER_FIELDS = 10
    client = client_with_csrf_cookie(tech)
    body, budgets = parser_budgets
    post_without_token(client, reverse(f"results:{route}", args=[order.pk]), body)
    assert budgets == [10]


def test_a_completed_order_still_takes_results_and_keeps_the_entry_budget(
    tech,
    order,
    value,
    settings,
    parser_budgets,  # noqa: F811
):
    settings.DATA_UPLOAD_MAX_NUMBER_FIELDS = 10
    enter(
        tech,
        order,
        {"ALB": "4.0", "GLU": "5.00", "RATIO": "1", "HW": value("NEG").pk, "NOTE": "Synthetic."},
    )
    complete(tech, order)
    assert OrderedTest.objects.get(pk=order.pk).status == OrderStatus.COMPLETE
    client = client_with_csrf_cookie(tech)
    body, budgets = parser_budgets
    assert client.get(reverse("results:enter", args=[order.pk])).status_code == 200
    post_without_token(client, reverse("results:enter", args=[order.pk]), body)
    assert budgets == [35]


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("refusal", ["nothing-changed", "reason-unused"])
def test_the_entry_page_redrawn_after_a_refusal_says_only_what_it_reads(
    client, tech, sup, order, monkeypatch, refusal
):
    """ER-08 / rule 30 on the entry page: NOTHING_CHANGED and REASON_UNUSED are decided from the
    saved results the service read. A colleague saves a value of the line before the page is
    drawn again: the redrawn page (which shows the colleague's value and says the order changed)
    must not still say nothing differs from what is saved, or that no saved value is changed."""
    if refusal == "nothing-changed":
        enter(tech, order, {"ALB": "4.0"})
    client.force_login(tech)
    url = reverse("results:enter", args=[order.pk])
    data = EntryControls(client.get(url)).submission()
    alb = next(key for key in data if key.startswith("line-") and key.count("-") == 1)
    if refusal == "reason-unused":
        data[alb] = "4.0"
        data["reason"] = "Synthetic reason given where none is asked."
    expected = services.NOTHING_CHANGED if refusal == "nothing-changed" else services.REASON_UNUSED
    real = views.save_results
    seen = []

    def colleague_changes_the_line():
        try:
            first = refusal == "reason-unused"  # the line was not saved yet: no reason
            reason = "" if first else "Synthetic recheck by a colleague."
            enter(sup, order, {"ALB": "4.4"}, reason=reason)
        finally:
            connections.close_all()

    def refuse_then_change(**kwargs):
        try:
            return real(**kwargs)
        except ValidationError as exc:
            seen.extend(exc.messages)
            with ThreadPoolExecutor(max_workers=1) as pool:
                pool.submit(colleague_changes_the_line).result(timeout=60)
            raise

    monkeypatch.setattr(views, "save_results", refuse_then_change)
    refused = submit(client, url, data)
    assert expected in seen  # the service's refusal, read before the colleague's save
    assert refused.status_code == 200
    assert Result.objects.get(order=order).value_text == "4.4"
    assert "4.4" in refused.content.decode()  # the page shows the colleague's value
    errors = refused.context["form"].errors.as_data()
    messages = [message for found in errors.values() for e in found for message in e.messages]
    assert services.ORDER_CHANGED in messages  # said from the final reading
    assert expected not in messages, f"A warning from the earlier reading survives: {messages}"


@pytest.mark.django_db(transaction=True)
def test_the_comment_page_redrawn_after_a_refusal_says_only_what_it_reads(
    client, tech, sup, order, monkeypatch
):
    """ER-08 / rule 30 on the comment page: COMMENT_UNCHANGED is decided from the comment the
    service read. A colleague changes the comment before the page is drawn again: the redrawn
    page says the comment changed (from its final reading) and must not also say nothing
    changed."""
    write_comment(sup, order, "Synthetic comment A.")
    client.force_login(tech)
    url = reverse("results:comment", args=[order.pk])
    data = EntryControls(client.get(url)).submission()
    data["reason"] = "Synthetic: posted unchanged."
    real = views.save_comment
    seen = []

    def colleague_changes_the_comment():
        try:
            write_comment(sup, order, "Synthetic comment B.", reason="Synthetic correction.")
        finally:
            connections.close_all()

    def refuse_then_change(**kwargs):
        try:
            return real(**kwargs)
        except ValidationError as exc:
            seen.extend(exc.messages)
            with ThreadPoolExecutor(max_workers=1) as pool:
                pool.submit(colleague_changes_the_comment).result(timeout=60)
            raise

    monkeypatch.setattr(views, "save_comment", refuse_then_change)
    refused = submit(client, url, data)
    assert services.COMMENT_UNCHANGED in seen
    assert refused.status_code == 200
    errors = refused.context["form"].non_field_errors()
    assert services.COMMENT_CHANGED in errors  # said from the final reading
    assert EntryControls(refused).inputs["text"] == "Synthetic comment B."
    assert services.COMMENT_UNCHANGED not in errors, f"An earlier reading survives: {errors}"
