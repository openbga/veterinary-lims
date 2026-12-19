"""The results pages: who reaches each address, entering through the form (kinds, qualifier, not
done, comment, reason), what a refused save keeps and says (another person's save, a unit or value
corrected while the page was open, a malformed post), completing an order, the Results panels on
the accession's and the order's pages, and the entry worklist's query budget."""

import re

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from accessions.order_models import OrderedTest, OrderStatus
from accessions.tests.conftest import READERS
from accessions.tests.order_fixtures import place
from catalog.choice_lists import update_choice_value
from catalog.services import update_unit
from results import services
from results.forms import claim_text, parse_claim
from results.models import OrderComment, Result
from results.services import ShownClaim
from results.tests.conftest import ENTRANTS, claim_now, enter

pytestmark = pytest.mark.django_db

NOT_ENTRANTS = tuple(role for role in READERS if role not in ENTRANTS)


@pytest.fixture
def pages(order, clinpath):
    return {
        "worklists": reverse("results:worklists"),
        "worklist": reverse("results:worklist", args=[clinpath.pk]),
        "order": reverse("results:order", args=[order.pk]),
        "enter": reverse("results:enter", args=[order.pk]),
        "complete": reverse("results:complete", args=[order.pk]),
        "accession": reverse("accessions:detail", args=[order.accession_id]),
        "order-page": reverse("accessions:order-detail", args=[order.pk]),
    }


READ = ("worklists", "worklist", "order", "accession", "order-page")


def lines_of(order):
    from catalog.revisions import revision_components

    revision = OrderedTest.objects.get(pk=order.pk).test_revision
    return {line.code: line.component_id for line in revision_components(revision)}


def post_data(order, values=None, **extra):
    """What the entry form posts, drawn now: revision, claim, and `values` by code."""
    claim = claim_now(order)
    shown = " ".join(
        [f"u{pk}.{rev}" for pk, rev in claim.units.items()]
        + [f"v{pk}.{rev}" for pk, rev in claim.values.items()]
    )
    data = {
        "expected_revision": OrderedTest.objects.get(pk=order.pk).revision,
        "shown": shown,
        "reason": "",
    }
    ids = lines_of(order)
    for code, value in (values or {}).items():
        data[f"line-{ids[code]}"] = value
    data.update(extra)
    return data


@pytest.mark.parametrize("role", READERS)
def test_each_staff_role_reaches_what_its_role_allows(client, make_result_user, pages, role):
    client.force_login(make_result_user(f"u-{role}", role))
    for name in READ:
        assert client.get(pages[name]).status_code == 200, name
    for name in ("enter", "complete"):
        if role in ENTRANTS:
            assert client.get(pages[name]).status_code == 200, name
        else:
            assert client.get(pages[name]).status_code == 403, name
            assert client.post(pages[name], {}).status_code == 403, name
    assert not Result.objects.exists()


def test_staff_without_a_role_and_portal_accounts_are_refused_and_anonymous_signs_in(
    client, make_user, pages, clinic, other
):
    results_pages = {k: v for k, v in pages.items() if k not in ("accession", "order-page")}
    for user in (
        make_user("norole"),
        make_user("portal-own", client=clinic),
        make_user("portal-other", client=other),
    ):
        client.force_login(user)
        for name, url in results_pages.items():
            assert client.get(url).status_code in (403, 404), (user.username, name)
            assert client.post(url, {}).status_code in (403, 404), (user.username, name)
    client.logout()
    for name, url in results_pages.items():
        response = client.get(url)
        assert response.status_code == 302 and "login" in response["Location"], name
        assert client.post(url, {}).status_code == 302, name
    assert not Result.objects.exists()


def test_a_missing_order_or_section_is_not_found(client, tech):
    client.force_login(tech)
    for name in ("results:order", "results:enter", "results:complete", "results:worklist"):
        assert client.get(reverse(name, args=[999999])).status_code == 404, name


def test_entering_through_the_form(client, tech, order, value):
    client.force_login(tech)
    ids = lines_of(order)
    data = post_data(
        order,
        {"ALB": "31.5", "GLU": "0.50", "RATIO": "", "HW": str(value("POS").pk), "NOTE": "Seen."},
    )
    data[f"line-{ids['GLU']}-qualifier"] = "<"
    data[f"line-{ids['RATIO']}-not-done"] = "Insufficient volume."
    response = client.post(reverse("results:enter", args=[order.pk]), data)
    assert response.status_code == 302, response.context["form"].errors
    glu = Result.objects.get(order=order, component_id=ids["GLU"])
    assert glu.value_text == "<0.50" and glu.qualifier == "<"
    ratio = Result.objects.get(order=order, component_id=ids["RATIO"])
    assert ratio.not_done_reason == "Insufficient volume."
    page = client.get(reverse("results:order", args=[order.pk])).content.decode()
    assert "&lt;0.50 mmol/L" in page
    assert "No reference interval matches this animal." in page
    # The form drawn again shows each saved value in its fields.
    drawn = client.get(reverse("results:enter", args=[order.pk])).content.decode()
    assert re.search(rf'name="line-{ids["GLU"]}"[^>]*value="0.50"', drawn)


def test_a_refused_save_keeps_the_typing_and_says_why(client, tech, order):
    client.force_login(tech)
    ids = lines_of(order)
    response = client.post(
        reverse("results:enter", args=[order.pk]),
        post_data(order, {"ALB": "1,5", "NOTE": "Typed note."}),
    )
    assert response.status_code == 200
    page = response.content.decode()
    assert "Use a point for decimal places" in page
    assert 'value="1,5"' in page and "Typed note." in page
    assert not Result.objects.exists()
    assert f'name="line-{ids["ALB"]}"' in page


def test_another_persons_save_meanwhile_refuses_and_redraws_the_current_revision(
    client, tech, sup, order
):
    client.force_login(tech)
    data = post_data(order, {"ALB": "31.5"})
    enter(sup, order, {"NOTE": "Seen first."})
    response = client.post(reverse("results:enter", args=[order.pk]), data)
    page = response.content.decode()
    assert response.status_code == 200 and services.ORDER_CHANGED in page.replace("&#x27;", "'")
    assert 'value="31.5"' in page
    revision = OrderedTest.objects.get(pk=order.pk).revision
    assert f'name="expected_revision" value="{revision}"' in page
    assert not Result.objects.filter(component__code="ALB").exists()


def test_a_unit_corrected_while_the_page_was_open_is_said_on_its_line(
    client, tech, sup, order, grams
):
    client.force_login(tech)
    data = post_data(order, {"ALB": "31.5", "RATIO": "2.5"})  # RATIO refused: whole numbers
    update_unit(actor=sup, unit_id=grams.pk, expected_revision=1, reason="Symbol.", symbol="g/dL")
    response = client.post(reverse("results:enter", args=[order.pk]), data)
    page = response.content.decode().replace("&#x27;", "'")
    assert "unit was corrected in the catalog" in page and "g/dL" in page
    assert "whole numbers" in page
    # Drawn again with the current claim: saving again goes through.
    shown = re.search(r'name="shown" value="([^"]*)"', page).group(1)
    data.update(shown=shown)
    data[f"line-{lines_of(order)['RATIO']}"] = "3"
    assert client.post(reverse("results:enter", args=[order.pk]), data).status_code == 302
    assert Result.objects.get(component__code="ALB").unit_symbol == "g/dL"


def test_a_value_corrected_while_the_page_was_open_is_refused(client, tech, sup, order, value):
    client.force_login(tech)
    pos = value("POS")
    data = post_data(order, {"HW": str(pos.pk)})
    update_choice_value(
        actor=sup, choice_value_id=pos.pk, expected_revision=1, reason="Wording.", label="Reactive"
    )
    response = client.post(reverse("results:enter", args=[order.pk]), data)
    assert response.status_code == 200
    assert "now Reactive" in response.content.decode()
    assert not Result.objects.exists()


@pytest.mark.parametrize(
    "tamper",
    [
        {"expected_revision": "x"},
        {"expected_revision": ""},
        {"shown": "u.x v1.2.3 zz"},
        {"line-999999": "5"},
        {"reason": "x" * 3000},
    ],
)
def test_a_malformed_post_is_an_ordinary_refusal(client, tech, order, tamper):
    client.force_login(tech)
    data = post_data(order, {"NOTE": "Seen."})
    data.update(tamper)
    response = client.post(reverse("results:enter", args=[order.pk]), data)
    assert response.status_code in (200, 302)
    if "line-999999" not in tamper and "shown" not in tamper:
        assert response.status_code == 200


def test_a_choice_that_is_not_on_the_list_is_refused_by_the_form(client, tech, order):
    client.force_login(tech)
    response = client.post(
        reverse("results:enter", args=[order.pk]), post_data(order, {"HW": "999999"})
    )
    assert response.status_code == 200 and not Result.objects.exists()


def test_completing_through_the_page(client, tech, order, value):
    client.force_login(tech)
    url = reverse("results:complete", args=[order.pk])
    revision = OrderedTest.objects.get(pk=order.pk).revision
    response = client.post(url, {"expected_revision": revision})
    assert response.status_code == 200 and "Still to enter" in response.content.decode()
    enter(
        tech,
        order,
        {"ALB": "31.5", "GLU": "5.1", "RATIO": "3", "HW": value("NEG").pk, "NOTE": "Seen."},
    )
    revision = OrderedTest.objects.get(pk=order.pk).revision
    assert client.post(url, {"expected_revision": revision}).status_code == 302
    assert OrderedTest.objects.get(pk=order.pk).status == OrderStatus.COMPLETE
    page = client.get(reverse("results:order", args=[order.pk])).content.decode()
    assert "Marked complete" in page


def test_a_cancelled_order_shows_no_entry(client, tech, cs, order):
    from accessions.tests.order_fixtures import cancel

    cancel(cs, order)
    client.force_login(tech)
    page = client.get(reverse("results:order", args=[order.pk])).content.decode()
    assert "This order is cancelled" in page
    assert reverse("results:enter", args=[order.pk]) not in page
    response = client.get(reverse("results:enter", args=[order.pk]))
    assert response.status_code == 302


def test_the_accession_and_order_pages_show_the_results_panel(client, tech, order):
    enter(tech, order, {"ALB": "31.5"})
    client.force_login(tech)
    page = client.get(reverse("accessions:detail", args=[order.accession_id])).content.decode()
    assert 'id="results-heading"' in page and "1 of 5" in page
    assert reverse("results:enter", args=[order.pk]) in page
    page = client.get(reverse("accessions:order-detail", args=[order.pk])).content.decode()
    assert 'id="order-results-heading"' in page and "31.5 g/L" in page


def test_the_history_shows_the_earlier_value_and_the_reason(client, tech, sup, order):
    enter(tech, order, {"ALB": "31.5"})
    enter(sup, order, {"ALB": "33.0"}, reason="Transcription error corrected.")
    client.force_login(tech)
    page = client.get(reverse("results:order", args=[order.pk])).content.decode()
    assert "Result changed" in page and "Transcription error corrected." in page
    assert re.search(r"<del[^>]*>31.5 g/L</del>", page)


def test_the_worklist_query_count_does_not_grow_with_rows(
    client, tech, specimen, panel, chem, clinpath, add
):
    client.force_login(tech)
    url = reverse("results:worklist", args=[clinpath.pk])
    place(tech, specimen, panel)
    client.get(url)
    with CaptureQueriesContext(connection) as few:
        assert client.get(url).status_code == 200
    for _ in range(6):
        place(tech, add(decision="accepted"), panel, chem)
    with CaptureQueriesContext(connection) as many:
        response = client.get(url)
    assert response.status_code == 200 and response.content.decode().count("of 5") >= 7
    assert len(many.captured_queries) <= len(few.captured_queries)


def test_the_claim_text_is_drawn_from_the_records_shown(grams, value):
    pos = value("POS")
    assert claim_text([grams], [pos]) == f"u{grams.pk}.1 v{pos.pk}.1"
    # The entry form claims no comment: a token of any other kind (an earlier page's "c1") is
    # ignored, and a record given two revisions is left out.
    claim = parse_claim(f"u{grams.pk}.1 c1 v{pos.pk}.1 v{pos.pk}.2")
    assert claim == ShownClaim(units={grams.pk: 1}, values={})


def test_unbounded_claims_are_read_whole():
    """No token cap below what the catalog accepts: a list of any length is claimed whole."""
    text = " ".join(f"v{pk}.1" for pk in range(1, 5001))
    claim = parse_claim(text)
    assert len(claim.values) == 5000


def test_a_value_retired_while_the_page_was_open_stays_chosen_and_is_refused(
    client, tech, order, value
):
    client.force_login(tech)
    pos = value("POS")
    data = post_data(order, {"HW": str(pos.pk)})
    type(pos).objects.filter(pk=pos.pk).update(is_active=False)
    response = client.post(reverse("results:enter", args=[order.pk]), data)
    page = response.content.decode().replace("&#x27;", "'")
    assert response.status_code == 200 and services.CHOICE_NOT_OFFERED in page
    assert re.search(rf'<option value="{pos.pk}"[^>]*selected', page)
    assert not Result.objects.exists()


def test_the_entry_form_field_limit_follows_its_order_and_no_other_route_changes(
    client, tech, order, settings
):
    """core.request_limits: the entry route reads its form with the order's own limit (above the
    setting), refusing a form over it as Django does; every other route keeps the setting."""
    from urllib.parse import urlencode

    from results.forms import posted_fields

    settings.DATA_UPLOAD_MAX_NUMBER_FIELDS = 10
    client.force_login(tech)
    from types import SimpleNamespace

    from django.contrib.auth.models import AnonymousUser

    from core.request_limits import FIELDS_CAP

    limit = posted_fields(SimpleNamespace(user=tech), order.pk)
    assert limit == 20 + 3 * len(lines_of(order)) < FIELDS_CAP
    assert posted_fields(SimpleNamespace(user=tech), 0) is None
    assert posted_fields(SimpleNamespace(user=AnonymousUser()), order.pk) is None
    data = post_data(order, {"NOTE": "Clear"})
    padding = {f"x{i}": "" for i in range(limit - len(data))}
    url = reverse("results:enter", args=[order.pk])
    form = "application/x-www-form-urlencoded"
    response = client.post(url, urlencode({**data, **padding}), content_type=form)
    assert response.status_code == 302 and Result.objects.filter(order=order).exists()
    over = {**data, **padding, "one_more": ""}
    assert client.post(url, urlencode(over), content_type=form).status_code == 400
    complete = reverse("results:complete", args=[order.pk])
    assert client.post(complete, urlencode(padding), content_type=form).status_code == 400


def test_the_comment_is_written_and_changed_on_its_own_page(client, tech, order):
    client.force_login(tech)
    url = reverse("results:comment", args=[order.pk])
    page = client.get(url)
    assert page.status_code == 200 and "reason" not in page.context["form"].fields
    order_page = reverse("results:order", args=[order.pk])
    assert "Write a comment" in client.get(order_page).content.decode()
    response = client.post(url, {"expected_revision": 0, "text": "Slightly lipaemic.\r\nRepeat."})
    assert response.status_code == 302
    comment = OrderComment.objects.get(order=order)
    assert (comment.text, comment.revision) == ("Slightly lipaemic.\nRepeat.", 1)
    shown = client.get(order_page).content.decode()
    assert "Slightly lipaemic.<br>Repeat." in shown and "Change the comment" in shown
    assert (
        "Slightly lipaemic."
        in client.get(reverse("results:enter", args=[order.pk])).content.decode()
    )
    refused = client.post(url, {"expected_revision": 1, "text": "Lipaemic."})
    assert refused.status_code == 200
    assert services.COMMENT_REASON_NEEDED in refused.context["form"].errors["reason"]
    saved = client.post(url, {"expected_revision": 1, "text": "Lipaemic.", "reason": "Wording."})
    assert saved.status_code == 302
    comment.refresh_from_db()
    assert (comment.text, comment.revision) == ("Lipaemic.", 2)
    held = OrderedTest.objects.get(pk=order.pk)
    assert (held.revision, held.status) == (order.revision, OrderStatus.ORDERED)


def test_the_comment_page_is_for_those_who_enter_on_an_open_order(client, cs, tech, order):
    from accessions.tests.order_fixtures import cancel

    url = reverse("results:comment", args=[order.pk])
    client.force_login(cs)
    assert client.get(url).status_code == 403
    assert client.post(url, {"expected_revision": 0, "text": "Seen."}).status_code == 403
    page = client.get(reverse("results:order", args=[order.pk])).content.decode()
    assert f'href="{url}"' not in page  # a reader gets no link to the comment's page
    client.force_login(tech)
    assert client.get(reverse("results:comment", args=[999999])).status_code == 404
    cancel(cs, order, reason="Synthetic duplicate order.")
    assert client.get(url).status_code == 302
    refused = client.post(url, {"expected_revision": 0, "text": "Late note."})
    assert refused.status_code == 200
    assert services.CANCELLED_ORDER in refused.context["form"].non_field_errors()
    assert not OrderComment.objects.exists()
