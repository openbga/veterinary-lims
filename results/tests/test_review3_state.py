"""Third review (2026-12-10): state changed between a results form being opened and saved.

The enter, comment and complete forms, each drawn and then posted after another entrant's save,
the order cancelled, the accession cancelled, or (the comment) a real session end with a
colleague's change before sign-in (rule 29). A refused save keeps what was typed (rule 7) and the
write decides from what it re-reads under lock (rule 1); the comment's own service against the
order's and the accession's cancellation and against results entry, in real transactions."""

import re
from datetime import timedelta

import pytest
from django.core.exceptions import ValidationError
from django.db.models.functions import Now
from django.test import Client
from django.urls import reverse

from accessions.models import Accession
from accessions.order_models import OrderedTest, OrderStatus
from accessions.services import cancel_accession
from accessions.tests.order_fixtures import cancel
from accessions.tests.test_order_concurrency import race
from accounts import kept, sessions
from accounts.models import AccountSession
from accounts.tests.conftest import PASSWORD
from core.models import AuditEvent
from results import services
from results.models import OrderComment, Result
from results.tests.conftest import complete, enter, write_comment
from results.tests.test_concurrency import entering
from results.tests.test_verify2_claims import EntryControls, submit

pytestmark = pytest.mark.django_db

TYPED = "Synthetic comment typed while the page was open."


def comment_state(order):
    held = OrderComment.objects.filter(order_id=order.pk).first()
    return None if held is None else (held.text, held.revision, held.written_by_id)


def cancel_the_accession(cs, order):
    accession = Accession.objects.get(pk=order.accession_id)
    cancel_accession(
        actor=cs,
        accession_id=accession.pk,
        expected_revision=accession.revision,
        reason="Synthetic duplicate accession.",
    )


# --- Forms drawn, then the order or the accession closed ----------------------------------------


@pytest.mark.parametrize("closure", ["order", "accession"])
@pytest.mark.parametrize("form", ["enter", "comment"])
def test_a_page_drawn_before_a_cancellation_keeps_the_typing(
    client, tech, cs, order, form, closure
):
    client.force_login(tech)
    url = reverse(f"results:{form}", args=[order.pk])
    data = EntryControls(client.get(url)).submission()
    if form == "enter":
        name = next(key for key in data if key.startswith("line-") and key.count("-") == 1)
        typed_field, typed_value = name, "4.5"
    else:
        typed_field, typed_value = "text", TYPED
    data[typed_field] = typed_value
    events = AuditEvent.objects.count()
    if closure == "order":
        cancel(cs, order, reason="Synthetic: ordered twice.")
        expected = services.CANCELLED_ORDER
    else:
        cancel_the_accession(cs, order)
        expected = services.CANCELLED_ACCESSION
    events = AuditEvent.objects.count()
    response = submit(client, url, data)
    assert response.status_code == 200
    assert expected in response.context["form"].non_field_errors()
    assert EntryControls(response).inputs[typed_field] == typed_value
    assert AuditEvent.objects.count() == events
    assert not Result.objects.filter(order=order).exists()
    assert comment_state(order) is None


def test_a_completion_drawn_before_the_accession_is_cancelled(client, tech, cs, order, value):
    enter(
        tech,
        order,
        {"ALB": "4.0", "GLU": "5.00", "RATIO": "1", "HW": value("NEG").pk, "NOTE": "Synthetic."},
    )
    client.force_login(tech)
    url = reverse("results:complete", args=[order.pk])
    data = EntryControls(client.get(url)).submission()
    cancel_the_accession(cs, order)
    events = AuditEvent.objects.count()
    response = submit(client, url, data)
    assert response.status_code == 200
    assert services.CANCELLED_ACCESSION in response.context["form"].non_field_errors()
    assert OrderedTest.objects.get(pk=order.pk).status == OrderStatus.IN_PROGRESS
    assert AuditEvent.objects.count() == events


def test_a_completion_drawn_before_a_colleague_changes_a_value(client, tech, sup, order, value):
    enter(
        tech,
        order,
        {"ALB": "4.0", "GLU": "5.00", "RATIO": "1", "HW": value("NEG").pk, "NOTE": "Synthetic."},
    )
    client.force_login(tech)
    url = reverse("results:complete", args=[order.pk])
    data = EntryControls(client.get(url)).submission()
    enter(sup, order, {"ALB": "4.4"}, reason="Synthetic recheck.")
    refused = submit(client, url, data)
    assert refused.status_code == 200
    assert services.ORDER_CHANGED in refused.context["form"].non_field_errors()
    assert OrderedTest.objects.get(pk=order.pk).status == OrderStatus.IN_PROGRESS
    redrawn = EntryControls(refused)
    assert redrawn.inputs["expected_revision"] == str(OrderedTest.objects.get(pk=order.pk).revision)
    assert "4.4" in refused.content.decode()
    assert submit(client, url, redrawn.submission()).status_code == 302
    assert OrderedTest.objects.get(pk=order.pk).status == OrderStatus.COMPLETE


def test_the_comment_and_the_entry_forms_never_refuse_each_other(client, tech, sup, order):
    """Each carries its own revision: a comment written while the entry page is open, and values
    saved while the comment page is open, refuse neither."""
    client.force_login(tech)
    entry_url = reverse("results:enter", args=[order.pk])
    comment_url = reverse("results:comment", args=[order.pk])
    entry = EntryControls(client.get(entry_url)).submission()
    comment = EntryControls(client.get(comment_url)).submission()
    write_comment(sup, order, "Synthetic colleague comment.")
    alb = next(key for key in entry if key.startswith("line-") and key.count("-") == 1)
    entry[alb] = "4.5"
    assert submit(client, entry_url, entry).status_code == 302
    comment = EntryControls(client.get(comment_url)).submission()
    enter(sup, order, {"NOTE": "Synthetic colleague note."})
    comment["text"] = TYPED
    comment["reason"] = "Synthetic: a fuller description."
    assert submit(client, comment_url, comment).status_code == 302
    assert comment_state(order) == (TYPED, 2, tech.pk)


# --- The comment service under lock, in real transactions ---------------------------------------


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("closure", ["order", "accession"])
def test_a_comment_waits_for_a_cancellation_and_then_refuses(tech, cs, order, closure):
    revision = OrderedTest.objects.get(pk=order.pk).revision
    accession = Accession.objects.get(pk=order.accession_id)
    if closure == "order":

        def first():
            return cancel(cs, order, reason="Synthetic: ordered twice.", expected_revision=revision)

        expected = services.CANCELLED_ORDER
    else:

        def first():
            return cancel_accession(
                actor=cs,
                accession_id=accession.pk,
                expected_revision=accession.revision,
                reason="Synthetic duplicate accession.",
            )

        expected = services.CANCELLED_ACCESSION
    _, outcome = race(
        first,
        lambda: save_comment_now(tech, order, TYPED),
    )
    assert isinstance(outcome, ValidationError), outcome
    assert expected in outcome.messages
    assert comment_state(order) is None


def save_comment_now(actor, order, text, revision=0, reason=""):
    return services.save_comment(
        actor=actor, order_id=order.pk, expected_revision=revision, text=text, reason=reason
    )


@pytest.mark.django_db(transaction=True)
def test_two_comment_writers_one_wins_the_other_is_refused(tech, sup, order):
    first, second = race(
        lambda: save_comment_now(tech, order, "Synthetic first writer."),
        lambda: save_comment_now(sup, order, "Synthetic second writer."),
    )
    assert isinstance(first, OrderComment)
    assert isinstance(second, ValidationError) and services.COMMENT_CHANGED in second.messages
    assert comment_state(order) == ("Synthetic first writer.", 1, tech.pk)


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("comment_first", [True, False], ids=["comment-first", "entry-first"])
def test_a_comment_and_an_entry_at_once_both_save(tech, sup, order, comment_first):
    comment = lambda: save_comment_now(sup, order, "Synthetic concurrent comment.")  # noqa: E731
    values = entering(tech, order, {"ALB": "4.0"})
    first, second = race(comment, values) if comment_first else race(values, comment)
    assert not isinstance(first, Exception) and not isinstance(second, Exception), (first, second)
    order_now = OrderedTest.objects.get(pk=order.pk)
    assert order_now.status == OrderStatus.IN_PROGRESS and order_now.revision == 2
    assert comment_state(order) == ("Synthetic concurrent comment.", 1, sup.pk)


@pytest.mark.django_db(transaction=True)
def test_a_completion_and_a_comment_at_once_both_save(tech, sup, order, value):
    enter(
        tech,
        order,
        {"ALB": "4.0", "GLU": "5.00", "RATIO": "1", "HW": value("NEG").pk, "NOTE": "Synthetic."},
    )
    revision = OrderedTest.objects.get(pk=order.pk).revision
    first, second = race(
        lambda: complete(tech, order, expected_revision=revision),
        lambda: save_comment_now(sup, order, "Synthetic comment at completion."),
    )
    assert not isinstance(first, Exception) and not isinstance(second, Exception), (first, second)
    assert OrderedTest.objects.get(pk=order.pk).status == OrderStatus.COMPLETE


# --- Rule 29: a real session end on the comment page --------------------------------------------


def hidden(response, name):
    match = re.search(rf'<input[^>]*name="{name}"[^>]*value="([^"]+)"', response.content.decode())
    assert match, name
    return match[1]


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("existing", [False, True], ids=["first-comment", "changing"])
def test_a_comment_typed_before_a_session_end_is_given_back_and_refused_as_changed(
    client, make_result_user, order, existing
):
    typist = make_result_user("review3-typist", "technologist")
    colleague = make_result_user("review3-colleague", "supervisor")
    if existing:
        write_comment(colleague, order, "Synthetic comment as first written.")
    url = reverse("results:comment", args=[order.pk])
    signed_in = client.post(
        reverse("account_login"), {"login": typist.username, "password": PASSWORD}
    )
    assert signed_in.status_code == 302
    page = client.get(url)
    assert page.status_code == 200
    drawn = page.context["form"]["expected_revision"].value()
    typed = {"expected_revision": str(drawn), "text": TYPED}
    if existing:
        typed["reason"] = "Synthetic: a fuller description."
    session = client.session[sessions.SESSION_KEY]
    AccountSession.objects.filter(pk=session).update(
        started_at=Now() - timedelta(hours=2), last_active_at=Now() - timedelta(hours=1)
    )
    expired = client.post(url, {**typed, kept.FIELD: hidden(page, kept.FIELD)})
    assert expired.status_code == 302
    assert AccountSession.objects.get(pk=session).ending == AccountSession.Ending.INACTIVITY

    other = Client()
    other.force_login(colleague)
    write_comment(
        colleague,
        order,
        "Synthetic colleague change while the session was over.",
        reason="Synthetic correction." if existing else "",
    )
    after_colleague = comment_state(order)
    back = client.post(expired.url, {"login": typist.username, "password": PASSWORD})
    assert back.status_code == 302 and back.url == url
    restored = client.get(url)
    html = restored.content.decode()
    assert "is back in the form" in html
    form = restored.context["form"]
    assert str(form["expected_revision"].value()) == str(drawn)
    assert form["text"].value() == TYPED
    events = AuditEvent.objects.count()
    retry = client.post(url, {name: form[name].value() for name in typed})
    assert retry.status_code == 200
    assert services.COMMENT_CHANGED in retry.context["form"].non_field_errors()
    assert retry.context["form"]["text"].value() == TYPED
    assert comment_state(order) == after_colleague
    assert AuditEvent.objects.count() == events
