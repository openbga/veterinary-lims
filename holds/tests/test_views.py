"""Access boundaries, filtered counts and historical versions through the staff pages."""

from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import pytest
from django.core.exceptions import ValidationError
from django.db import connection
from django.urls import reverse
from django.utils import timezone

from accessions.days import day_start, laboratory_date
from accessions.tests.language_fixtures import shown as words
from accessions.tests.order_fixtures import cancel
from catalog.lab_tests import update_test
from clients.models import Client
from core.models import AccessKind, AccessRecord
from holds import rules, services
from holds.models import Hold, Lift
from holds.tests.examples import place
from reports import services as reports
from reports.tests.conftest import finish
from reports.tests.delivery_examples import grant, publish, revoke
from reports.tests.test_amendments import amend
from reports.tests.test_portal import portal_account
from reports.tests.test_report_deliveries import MAIL, dispatch
from results import reviews
from results.models import Review
from results.tests.conftest import grant_review
from results.tests.test_review_forms import Controls

pytestmark = pytest.mark.django_db


def period(**fields):
    today = laboratory_date(rules.clock()).isoformat()
    return {"starts_on": today, "ends_on": today, "reason": "Check the order.", **fields}


def urls(hold, version):
    yield reverse("holds:register")
    yield reverse("holds:place")
    yield reverse("holds:place-orders")
    yield reverse("holds:place-run")
    yield reverse("holds:detail", args=[hold.pk])
    yield reverse("holds:lift", args=[hold.pk])
    yield reverse("holds:affected")
    yield reverse("holds:recipients", args=[version.pk])
    yield reverse("lookup", args=["hold-tests"])
    yield reverse("lookup", args=["affected-tests"])
    yield reverse("lookup", args=["hold-orders"])
    yield reverse("lookup", args=["hold-runs"])


def assert_private(response, hold):
    assert hold.reason.encode() not in response.content
    assert hold.reference.encode() not in response.content


def main(response):
    """Exclude Help, which describes statuses even when they are not in force."""
    assert response.status_code == 200
    return response.content.split(b"<main ", 1)[1].split(b"</main>", 1)[0]


def test_only_supervisors_read_pages_and_choices_or_make_changes(
    client, make_user, clinic, accession, reviewed_order, releaser, tech, cs, sup
):
    version = publish(releaser, accession)
    hold = place(sup, reviewed_order, reference="EXTERNAL-34")
    portal = portal_account(make_user, "reader", clinic, whole=True)
    for actor in (tech, releaser, cs, portal):
        client.force_login(actor)
        for url in urls(hold, version):
            denied = client.get(url)
            assert denied.status_code == 403, url
            assert_private(denied, hold)
        for route, args in [
            ("place", []),
            ("place-orders", []),
            ("place-run", []),
            ("lift", [hold.pk]),
        ]:
            denied = client.post(
                reverse(f"holds:{route}", args=args),
                period(orders=[reviewed_order.pk], test=reviewed_order.test_id),
            )
            assert denied.status_code == 403
            assert_private(denied, hold)
    assert Hold.objects.count() == 1 and not Lift.objects.exists()
    # Earlier copies remain visible to the submitting organization's authorized readers.
    detail = client.get(reverse("portal_reports:accession", args=[accession.pk]))
    assert detail.status_code == 200
    assert_private(detail, hold)
    assert client.get(reverse("portal_reports:pdf", args=[version.pk])).status_code == 200
    for actor in (sup, make_user("administrator", "admin")):
        client.force_login(actor)
        for url in urls(hold, version):
            assert client.get(url).status_code == 200, url


def test_actionable_queue_and_dashboard_agree_and_any_reviewer_sees_status_only(
    client, sup, order, complete_order_of, reviewer, tech
):
    complete_order_of(order)
    hold = place(sup, order, reference="EXTERNAL-19")
    client.force_login(reviewer)
    home = client.get(reverse("dashboard"))
    figures = {item["key"]: item for item in home.context["figures"]}
    assert "holds.active" not in figures
    waiting = figures["results.waiting_for_review"]
    assert waiting["count"] == 0
    assert not list(client.get(waiting["url"]).context["page_obj"])
    queue = client.get(reverse("results:review-queue"), {"reviewer": "any"})
    assert list(queue.context["page_obj"]) == [order]
    assert b"On hold" in main(queue)
    review = client.get(reverse("results:review", args=[order.pk]), follow=True)
    assert review.redirect_chain == [(reverse("results:order", args=[order.pk]), 302)]
    assert reviews.ON_HOLD.encode() in review.content
    for response in (home, queue, review):
        assert_private(response, hold)
    result_url = reverse("results:order", args=[order.pk])
    client.force_login(tech)
    entry = client.get(result_url)
    assert not entry.context["on_hold"]
    assert_private(entry, hold)
    for actor in (reviewer, grant_review(tech)):
        client.force_login(actor)
        result = client.get(result_url)
        assert b"On hold" in main(result) and b"the order waits for review" not in main(result)
        assert not result.context["can_review"]
        assert_private(result, hold)


@pytest.mark.parametrize("lift_before_redraw", [False, True], ids=["active", "lifted"])
def test_refused_review_explains_the_hold_and_keeps_the_return_reason(
    client, sup, order, complete_order_of, reviewer, monkeypatch, lift_before_redraw
):
    complete_order_of(order)
    url = reverse("results:review", args=[order.pk])
    client.force_login(reviewer)
    reason = "Check the accession reference."
    data = {**Controls(client.get(url)).claim(), "decision": "returned", "reason": reason}
    hold = place(sup, order, reference="EXTERNAL-26")
    decide = reviews.review_order

    def lift_after_refusal(**kwargs):
        try:
            return decide(**kwargs)
        except ValidationError as exc:
            assert reviews.ON_HOLD in exc.messages
            services.lift_hold(actor=sup, hold_id=hold.pk, reason="The number matches.")
            raise

    if lift_before_redraw:
        monkeypatch.setattr(reviews, "review_order", lift_after_refusal)
    response = client.post(url, data)
    assert response.status_code == 200
    assert not Review.objects.filter(order=order).exists()
    form = response.context["form"]
    assert form["decision"].value() == "returned"
    assert form["reason"].value() == reason
    assert response.context["refusal"] == (None if lift_before_redraw else reviews.ON_HOLD)
    expected = (
        "The decision was not saved. Check the current results and try again."
        if lift_before_redraw
        else reviews.ON_HOLD
    )
    assert list(form.non_field_errors()) == [expected]
    assert expected.encode() in main(response)
    assert (b">Save review</button>" in main(response)) == lift_before_redraw
    assert_private(response, hold)


def test_release_preview_shows_only_the_blocker(client, sup, reviewed_order, releaser):
    hold = place(sup, reviewed_order, reference="EXTERNAL-45")
    client.force_login(releaser)
    preview = client.get(reverse("reports:release", args=[reviewed_order.accession_id]))
    assert reports.ON_HOLD.encode() in main(preview)
    assert_private(preview, hold)


def test_only_a_reviewer_sees_release_paused_on_the_order_and_accession(
    client, sup, accession, reviewed_order, second, tech, releaser
):
    detail = reverse("accessions:detail", args=[accession.pk])
    result = reverse("results:order", args=[reviewed_order.pk])
    release = reverse("reports:release", args=[accession.pk])
    client.force_login(releaser)
    pending = place(sup, second, reference="EXTERNAL-111")
    eligible = client.get(detail)
    assert eligible.context["report_release_url"] == release
    assert b"Release paused" not in main(eligible)
    assert b"Release paused" not in main(client.get(result))
    reviewed = place(sup, reviewed_order, reference="EXTERNAL-112")
    for actor in (releaser, tech):
        client.force_login(actor)
        panel, order = client.get(detail), client.get(result)
        assert panel.context["report_release_url"] == ""
        assert b"a preliminary report can be released" not in main(panel)
        assert b"Reviewed by" in main(order)
        for response in (panel, order):
            assert (b"Release paused" in main(response)) == (actor == releaser)
            assert_private(response, pending)
            assert_private(response, reviewed)


def test_active_register_and_both_dashboard_counts_use_one_instant(client, order, sup):
    now = rules.clock()
    after_midnight = day_start(laboratory_date(now) + timedelta(days=1))
    hold = place(sup, order)
    client.force_login(sup)
    seen = False

    def midnight(execute, sql, params, many, context):
        # Move the statement clock past local midnight after the first hold query.
        # The transaction clock stays put for the whole reading.
        nonlocal seen
        if '"holds_hold"' in sql:
            at = after_midnight if seen else now
            seen = True
            sql = sql.replace("STATEMENT_TIMESTAMP()", f"TIMESTAMPTZ '{at.isoformat()}'")
        return execute(sql, params, many, context)

    with connection.execute_wrapper(midnight):
        home = client.get(reverse("dashboard"), {"view": "supervisor"})
        card = next(item for item in home.context["figures"] if item["key"] == "holds.active")
        assert seen and card["count"] == card["parts"][0]["count"] == 1
        seen = False
        register = client.get(reverse("holds:register"), {"q": "  ", "state": "active"})
        assert seen and register.context["q"] == ""
        assert register.context["orders_on_hold"] == 1
        assert list(register.context["page_obj"]) == [hold]


def test_register_filters_active_holds_and_distinct_live_orders(client, order, second, sup):
    today = laboratory_date(rules.clock())
    tomorrow = today + timedelta(days=1)
    future = place(sup, second, starts_on=tomorrow, ends_on=tomorrow)
    first = place(sup, order, second, reference="EXTERNAL-12")
    second_hold = place(sup, test_id=order.test_id)
    client.force_login(sup)
    home = client.get(reverse("dashboard"), {"view": "supervisor"})
    card = next(item for item in home.context["figures"] if item["key"] == "holds.active")
    response = client.get(card["url"])
    assert list(response.context["page_obj"]) == [second_hold, first]
    assert card["count"] == 2
    (part,) = card["parts"]
    assert part["count"] == response.context["orders_on_hold"] == 2
    assert client.get(part["url"]).context["orders_on_hold"] == 2
    assert first.reason.encode() not in response.content
    for params, rows in [
        ({"state": "scheduled"}, [future]),
        ({"q": "external-12"}, [first]),
        ({"q": order.accession.number}, [first, future]),
        ({"q": order.test.code}, [second_hold]),
        ({"q": "external", "state": "active"}, [first]),
        ({"state": "bad-status"}, []),
        ({"state": "lifted"}, []),
    ]:
        result = client.get(reverse("holds:register"), params)
        assert result.context["orders_on_hold"] is None
        assert list(result.context["page_obj"]) == rows


def test_order_choices_keep_a_cancelled_selection_until_removed(client, order, second, sup, cs):
    client.force_login(sup)
    lookup_url = reverse("lookup", args=["hold-orders"])
    url = reverse("holds:place-orders")
    choices = client.get(lookup_url, {"q": order.accession.number}).json()["results"]
    assert {int(choice["value"]) for choice in choices} == {order.pk, second.pk}
    cancel(cs, second)
    choices = client.get(lookup_url, {"q": order.accession.number}).json()["results"]
    assert [int(choice["value"]) for choice in choices] == [order.pk]
    stale = client.post(url, period(orders=[order.pk, second.pk]))
    assert services.ORDERS.encode() in stale.content
    assert b"Cancelled" in stale.content and not Hold.objects.exists()
    assert len(stale.context["form"]["orders"].value()) == 2
    response = client.post(url, period(orders=[order.pk]), follow=True)
    assert response.context["hold"].selection.get().order_id == order.pk
    assert order.specimen.code.encode() in response.content


def test_supervisor_records_a_reason_for_each_action_and_cannot_lift_twice(client, order, sup):
    client.force_login(sup)
    url = reverse("holds:place")
    invalid = client.post(url, period(test=order.test_id, reason="  "))
    assert invalid.context["form"].errors["reason"] and not Hold.objects.exists()
    created = client.post(url, period(test=order.test_id, reference="EXTERNAL-25"), follow=True)
    hold = created.context["hold"]
    assert hold.test == order.test and hold.placed_by == sup
    assert hold.reason.encode() in created.content and hold.reference.encode() in created.content
    assert AccessRecord.objects.filter(
        kind=AccessKind.HISTORY, account=sup, object_type="holds.hold", object_id=str(hold.pk)
    ).exists()
    lift = reverse("holds:lift", args=[hold.pk])
    invalid = client.post(lift, {"reason": " "})
    assert invalid.context["form"].errors["reason"] and not Lift.objects.exists()
    ended = client.post(lift, {"reason": "Issue resolved."}, follow=True)
    assert ended.context["hold"].state == "lifted"
    assert b"Issue resolved." in ended.content and hold.reason.encode() in ended.content
    stale = client.post(lift, {"reason": "A different reason."})
    assert services.CLOSED.encode() in stale.content
    assert Lift.objects.get().reason == "Issue resolved."


def test_earlier_repeated_and_amended_results_and_frozen_recipients(
    client, accession, reviewed_order, second, sup, releaser, tech, cs, other, clinic
):
    route = grant(cs, accession, other, "mail", destination=MAIL)
    first = publish(releaser, accession)
    dispatch(cs, first.deliveries.get())
    finish(second, tech, releaser)
    final = publish(releaser, accession)
    revoke(cs, accession, route)
    amend(sup, accession, details={"client_reference": "CORR-53"})
    corrected = publish(releaser, accession)
    # The current directory and sharing settings no longer name the same recipients.
    Client.objects.filter(pk=other.pk).update(name="New directory name")
    Client.objects.filter(pk=clinic.pk).update(name="Renamed submitter")
    client.force_login(sup)
    day = laboratory_date(first.released_at)

    def lookup(**params):
        response = client.get(reverse("holds:affected"), params)
        assert response.status_code == 200
        return list(response.context["page_obj"])

    all_versions = [corrected, final, first]
    versions = lookup(test=reviewed_order.test_id, released_from=day, released_to=day)
    assert versions == all_versions
    assert [v.additional for v in versions] == [0, 1, 1]
    assert all(v.submitter_name == clinic.name for v in versions)
    assert all({"content", "release", "pdf"} <= v.get_deferred_fields() for v in versions)
    assert lookup(test=second.test_id) == [corrected, final]  # first only showed this as pending
    assert lookup(q=clinic.name) == all_versions
    assert lookup(q=accession.number) == all_versions
    assert lookup(q=first.code) == [first]
    assert not lookup(released_to=day - timedelta(days=1))
    assert not lookup(released_from=day + timedelta(days=1))
    assert not lookup(released_from=day, released_to=day - timedelta(days=1))
    assert not lookup(test="invalid")
    for version in all_versions:
        detail = client.get(reverse("holds:recipients", args=[version.pk]))
        assert detail.status_code == 200
        content = detail.content.decode()
        assert clinic.name in content and "Renamed submitter" not in content
        assert "New directory name" not in content
        if version == corrected:
            assert "No additional recipients recorded" in content and other.name not in content
        else:
            assert other.name in content and MAIL.splitlines()[0] in content
            assert "Revoked later" in content
            assert ("Sent by" if version == first else "Not recorded") in content
        assert AccessRecord.objects.filter(
            kind=AccessKind.HISTORY,
            account=sup,
            object_type="reports.reportversion",
            object_id=str(version.pk),
        ).exists()


def test_release_day_uses_the_laboratory_midnight_and_retired_test(
    client, accession, reviewed_order, second, sup, releaser, tech, settings
):
    settings.TIME_ZONE = "America/New_York"
    # Midnight after the 23-hour spring day. Both releases have the same UTC date.
    midnight = datetime(2032, 3, 15, 4, tzinfo=UTC)
    with patch.object(reports, "timezone") as clock:
        clock.now.return_value = midnight - timedelta(microseconds=1)
        first = publish(releaser, accession)
        finish(second, tech, releaser)
        clock.now.return_value = midnight
        last = publish(releaser, accession)
    test = reviewed_order.test
    update_test(
        actor=sup,
        test_id=test.pk,
        expected_revision=test.revision,
        is_active=False,
        reason="Retire the old catalog entry.",
    )
    client.force_login(sup)
    choices = client.get(reverse("lookup", args=["hold-tests"]), {"q": test.code}).json()
    assert any(row["text"] == f"{test.code} · {test.name} · Retired" for row in choices["results"])
    with timezone.override("Asia/Tokyo"):
        for day, expected in [("2032-03-14", first), ("2032-03-15", last)]:
            shown = client.get(
                reverse("holds:affected"),
                {"test": test.pk, "released_from": day, "released_to": day},
            )
            assert list(shown.context["page_obj"]) == [expected]
            stamp = f"{day} {'23:59' if expected == first else '00:00'}"
            assert stamp in words(main(shown).decode())
            detail = client.get(reverse("holds:recipients", args=[expected.pk]))
            assert stamp in words(main(detail).decode())
