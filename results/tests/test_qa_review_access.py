"""Independent QA of independent review (reviewer `review-independent`, 2026-12-11): who reaches
the queue, the review page, accept, return and the returned list on direct addresses; the
capability after setup_lab and its grant; the review page's claim (values, comment, completion,
the reader becoming an author) and the reason kept on a refusal. Synthetic data only."""

import pytest
from django.contrib.auth.models import Group, Permission
from django.urls import reverse

from accessions.order_models import OrderedTest, OrderStatus
from accessions.tests.order_fixtures import place
from authorizations.tests.helpers import authorize
from core.models import AuditEvent
from results import reviews
from results.forms import review_claim_text
from results.models import OrderComment, Review
from results.permissions import REVIEW_CAPABILITY
from results.review_selectors import (
    returned_figures,
    returned_orders,
    review_figures,
    review_queue,
)
from results.tests.conftest import complete, enter, grant_review, review, write_comment

pytestmark = pytest.mark.django_db

WHY = "Synthetic reason: the albumin reads high for this sample."
CHANGE = "Synthetic reason: read again on the analyser."
ROLES = ("admin", "supervisor", "technologist", "pathologist", "client_services", "billing")


def drawn(order):
    found = OrderedTest.objects.select_related("accession", "specimen").get(pk=order.pk)
    return {
        "expected_revision": found.revision,
        "shown": review_claim_text(found, OrderComment.objects.filter(order=found).first()),
    }


@pytest.fixture
def done(order, complete_order_of):
    return complete_order_of(order)


@pytest.fixture
def another(add, tech, panel, complete_order_of):
    """A second complete order of the panel on a new specimen of the same animal."""

    def make():
        specimen = add(decision="accepted")
        return complete_order_of(place(tech, specimen, panel)[0])

    return make


def accounts(authorize_review, make_user, clinic):
    """(label, account or None, may review, may read the returned list)."""
    found = []
    for role in ROLES:
        found.append(
            (f"{role}+capability", authorize_review(make_user(f"h-{role}", role)), True, True)
        )
        found.append((f"{role}", make_user(f"n-{role}", role), False, True))
    found.append(("no-role+capability", grant_review(make_user("h-norole")), False, False))
    found.append(("no-role", make_user("n-norole"), False, False))
    inactive = grant_review(make_user("h-inactive", "pathologist"))
    inactive.is_active = False
    inactive.save(update_fields=["is_active"])
    found.append(("inactive-pathologist+capability", inactive, False, False))
    portal = make_user("h-portal", client=clinic)
    try:
        portal = grant_review(portal)
    except Exception:  # noqa: BLE001  a grant the frame refuses for a portal account
        pass
    found.append(("portal(+capability if allowed)", portal, False, False))
    found.append(("anonymous", None, False, False))
    return found


def test_who_reaches_each_review_address(
    authorize_review, client, make_user, clinic, done, another, tech
):
    queue = reverse("results:review-queue")
    returned = reverse("results:returned")
    problems = []
    for label, account, may_review, may_read in accounts(authorize_review, make_user, clinic):
        client.logout()
        if account is not None:
            client.force_login(account)
        order = another() if may_review else done
        page = reverse("results:review", args=[order.pk])
        before = Review.objects.count()
        got = {
            "queue": client.get(queue).status_code,
            "page": client.get(page).status_code,
            "returned": client.get(returned).status_code,
            "return": client.post(
                page, {**drawn(order), "decision": "returned", "reason": WHY}
            ).status_code,
        }
        if may_review:
            complete(tech, order)
        got["accept"] = client.post(page, {**drawn(order), "decision": "accepted"}).status_code
        written = Review.objects.count() - before
        allowed = {"queue": 200, "page": 200, "return": 302, "accept": 302}
        for name, status in got.items():
            if name == "returned":
                ok = status == 200 if may_read else status in (302, 403, 404)
            elif may_review:
                ok = status == allowed[name]
            else:
                ok = status in (302, 403, 404) and (account is not None or status == 302)
            if not ok:
                problems.append((label, name, status))
        if may_review:
            if written != 2 or OrderedTest.objects.get(pk=order.pk).status != "reviewed":
                problems.append((label, "written", written))
        elif written:
            problems.append((label, "written", written))
    assert not problems, problems
    assert OrderedTest.objects.get(pk=done.pk).status == OrderStatus.COMPLETE


def test_nobody_holds_the_capability_after_setup_lab(monkeypatch):
    from io import StringIO

    from django.core.management import call_command

    from accounts.models import User
    from accounts.tests.test_password_rules import FIFTEEN

    monkeypatch.setenv("SETUP_ADMIN_PASSWORD", FIFTEEN)
    call_command(
        "setup_lab",
        "--lab-name=Example Laboratory",
        "--admin-username=first_admin",
        "--admin-email=first-admin@example.invalid",
        stdout=StringIO(),
    )
    permission = Permission.objects.get(
        content_type__app_label="accounts", codename=REVIEW_CAPABILITY
    )
    assert not permission.user_set.exists()
    assert not permission.group_set.exists()
    from results.permissions import can_review

    assert not any(can_review(user) for user in User.objects.all())


def test_a_grant_through_a_role_group_is_audited_and_only_a_superuser_grants(
    client, make_user, done
):
    owner = make_user("owner", "admin", is_staff=True, is_superuser=True)
    clerk = make_user("clerk", "admin", is_staff=True)
    permission = Permission.objects.get(
        content_type__app_label="accounts", codename=REVIEW_CAPABILITY
    )
    group = Group.objects.get_or_create(name="pathologist")[0]
    url = reverse("admin:auth_group_change", args=[group.pk])
    client.force_login(clerk)
    assert client.post(
        url, {"name": "pathologist", "permissions": [permission.pk]}
    ).status_code in (
        302,
        403,
    )
    assert not group.permissions.exists()
    client.force_login(owner)
    assert (
        client.post(url, {"name": "pathologist", "permissions": [permission.pk]}).status_code == 302
    )
    event = AuditEvent.objects.get(action="group.updated")
    assert event.after["permissions"] == [f"accounts.{REVIEW_CAPABILITY}"] and event.actor == owner
    member = make_user("member", "pathologist")
    authorize(owner, member, test=done.test, action="review")
    review(member, done)
    assert OrderedTest.objects.get(pk=done.pk).status == OrderStatus.REVIEWED


# --- 5. The claim on the review page ----------------------------------------------------------


def test_a_completion_again_after_the_page_was_drawn_refuses_and_keeps_the_reason(
    authorize_review, client, done, reviewer, tech, make_user
):
    """Another reviewer returns the order and the entrant marks it complete again while the page
    is open: the decision is refused, the reason typed is kept, the page says the order changed."""
    client.force_login(reviewer)
    page = reverse("results:review", args=[done.pk])
    posted = drawn(done)
    other = authorize_review(make_user("qa-other", "supervisor"))
    review(other, done, "returned", "Synthetic: check the ratio.")
    complete(tech, done)
    response = client.post(page, {**posted, "decision": "returned", "reason": WHY})
    assert response.status_code == 200
    text = response.content.decode()
    assert reviews.ORDER_CHANGED.split(":")[0] in text
    assert WHY in text
    assert Review.objects.filter(reviewed_by=reviewer).count() == 0


def test_a_reader_who_becomes_an_author_after_drawing_is_refused_on_the_page(
    authorize_review, client, done, make_result_user
):
    sup = authorize_review(make_result_user("qa-sup", "supervisor"))
    client.force_login(sup)
    page = reverse("results:review", args=[done.pk])
    posted = drawn(done)
    enter(sup, done, {"ALB": "40.0"}, reason=CHANGE)
    response = client.post(page, {**posted, "decision": "returned", "reason": WHY})
    assert response.status_code == 200
    text = response.content.decode().replace("&#x27;", "'")
    assert "someone else reviews it" in text
    assert WHY in text
    assert not Review.objects.exists()
    # Drawn again with the current revision, it is still refused: the reader is an author.
    response = client.post(page, {**drawn(done), "decision": "accepted"})
    assert not Review.objects.exists()


def test_a_comment_written_after_drawing_refuses_and_shows_the_current_comment(
    client, done, reviewer, tech
):
    client.force_login(reviewer)
    page = reverse("results:review", args=[done.pk])
    posted = drawn(done)
    write_comment(tech, done, "Synthetic: haemolysed, values may read high.")
    response = client.post(page, {**posted, "decision": "accepted"})
    text = response.content.decode()
    assert response.status_code == 200
    assert "haemolysed" in text
    assert not Review.objects.exists()


@pytest.mark.parametrize("shown", ["", "garbage", "1.1.1", "1.1.1.1.1", "-1.1.1.1"])
def test_a_missing_or_malformed_claim_is_an_ordinary_refusal(client, done, reviewer, shown):
    client.force_login(reviewer)
    page = reverse("results:review", args=[done.pk])
    posted = {**drawn(done), "shown": shown, "decision": "returned", "reason": WHY}
    response = client.post(page, posted)
    assert response.status_code == 200
    assert WHY in response.content.decode()
    assert not Review.objects.exists()


# --- 7. The dashboard selectors: count, STAT part and oldest equal the list ---------------------


def test_figures_equal_the_lists_for_several_people(
    authorize_review, done, another, tech, make_result_user, reviewer
):
    from accessions.models import Priority

    sup = authorize_review(make_result_user("qa-sup", "supervisor"))
    second_tech = make_result_user("qa-tech2", "technologist")
    orders = [done] + [another() for _ in range(4)]
    OrderedTest.objects.filter(pk__in=[orders[1].pk, orders[3].pk]).update(priority=Priority.STAT)
    enter(sup, orders[2], {"ALB": "40.0"}, reason=CHANGE)  # sup an author of one
    review(reviewer, orders[3], "returned", WHY)  # STAT, returned to tech
    enter(second_tech, orders[3], {"GLU": "4.90"}, reason=CHANGE)
    review(sup, orders[4], "returned", WHY)  # returned to tech, sup reviewed it
    for person in (reviewer, sup, tech, second_tech):
        rows = list(review_queue(person, mine=True))
        figure = review_figures(person)
        assert figure.count == len(rows), person
        assert figure.part == sum(1 for row in rows if row.priority == Priority.STAT), person
        known = [row.completed_at for row in rows if row.completed_at is not None]
        assert figure.oldest == (min(known) if known else None), person
        back = list(returned_orders(entrant=person))
        returned = returned_figures(person)
        assert returned.count == len(back), person
        assert returned.part == sum(1 for row in back if row.priority == Priority.STAT), person
        assert returned.oldest == (min(r.returned_at for r in back) if back else None), person
    assert review_figures(sup).count == 2  # done and orders[1]; sup changed orders[2]
    assert returned_figures(tech) == (2, 1, returned_figures(tech).oldest)
    assert returned_figures(second_tech).count == 1


# --- Malformed addresses and the lists' query budget (rule 9; backend rules: list pages) -----


@pytest.mark.parametrize(
    "path",
    [
        "/results/orders/99999999999999999999/review/",
        "/results/orders/2147483648/review/",
        "/results/review/?page=99999999999999999999",
        "/results/review/?sort=-nothing",
        "/results/review/?reviewer=%00",
        "/results/review/?priority=x&q=%00",
        "/results/returned/?entrant=x&page=-1",
        "/results/returned/?q=%00",
    ],
)
def test_a_malformed_address_is_never_a_server_error(client, reviewer, done, path):
    client.force_login(reviewer)
    client.raise_request_exception = False
    assert client.get(path).status_code < 500
    assert client.post(path, {"decision": "accepted"}).status_code < 500


def test_the_queue_and_the_returned_list_keep_their_query_count(
    client, reviewer, done, another, tech
):
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    client.force_login(reviewer)

    def counts():
        found = []
        for path in ("/results/review/", "/results/review/?reviewer=any", "/results/returned/"):
            with CaptureQueriesContext(connection) as queries:
                assert client.get(path).status_code == 200
            found.append(len(queries))
        return found

    first = another()
    review(reviewer, first, "returned", WHY)  # one row on each list
    counts()  # warm the session and the per-request caches
    few = counts()
    made = [another() for _ in range(6)]
    for order in made[:3]:
        review(reviewer, order, "returned", WHY)
    assert counts() == few


def test_the_oldest_time_of_the_figure_is_the_list_s_oldest(
    add, tech, panel, value, another, reviewer
):
    """An order complete with no recorded completion (completed before completions were recorded
    and found in no history: the queue shows its time as not recorded and sorts it first, as the
    oldest) and one completed now. The figure's oldest must be the list's oldest, not skip the
    first row and name the later time."""
    from django.db import connection

    from results.tests.conftest import FULL_PANEL

    later = another()
    unknown = place(tech, add(decision="accepted"), panel)[0]
    enter(tech, unknown, dict(FULL_PANEL, HW=value("NEG").pk))
    with connection.cursor() as cursor:  # complete, its completion not recorded
        cursor.execute(
            "UPDATE accessions_orderedtest SET status = 'complete', revision = revision + 1 "
            "WHERE id = %s",
            [unknown.pk],
        )
    rows = list(review_queue(reviewer, mine=True))
    assert [row.pk for row in rows] == [unknown.pk, later.pk]
    assert rows[0].completed_at is None
    figure = review_figures(reviewer)
    assert figure.count == len(rows)
    assert figure.oldest == rows[0].completed_at, (figure.oldest, "list's oldest: not recorded")
