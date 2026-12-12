"""The lists, figures, forms and records use the same boundary, including dialog requests."""

from datetime import timedelta

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from conditions.forms import NotificationTime
from conditions.models import Condition, Notification
from conditions.selectors import MATCHES, POLICIES
from conditions.services import document, retire
from core.models import AuditEvent
from jobs.models import Notice

pytestmark = pytest.mark.django_db


def url(name, pk=None):
    return reverse(f"conditions:{name}", args=[] if pk is None else [pk])


@pytest.mark.parametrize(
    "role",
    [
        "technologist",
        "client_services",
        "billing",
        "pathologist",
        "portal",
        "owner",
        "inactive",
        "none",
    ],
)
def test_no_other_account_can_view_or_write(
    role, match, clinic, make_user, client, details, policy
):
    user = {
        "portal": lambda: make_user("reader", client=clinic),
        "owner": lambda: make_user("reader", is_staff=True, is_superuser=True),
        "inactive": lambda: make_user("reader", "supervisor", is_active=False),
        "none": lambda: make_user("reader"),
    }.get(role, lambda: make_user("reader", role))()
    client.force_login(user)
    condition = match.condition
    for query in (MATCHES, POLICIES):
        with pytest.raises(PermissionDenied):
            query.filtered(user, {})
    with pytest.raises(PermissionDenied):
        document(actor=user, action="record", match_id=match.pk, expected_entry=0, **details)
    with pytest.raises(PermissionDenied):
        policy(actor=user, code="SECOND")
    with pytest.raises(PermissionDenied):
        retire(actor=user, code=condition.code, expected_revision=1, reason="Should not change")
    for name, pk in (
        ("match-list", None),
        ("condition-list", None),
        ("component-list", None),
        ("match-detail", match.pk),
        ("condition-detail", condition.pk),
        ("condition-create", condition.component_id),
        ("condition-revise", condition.pk),
        ("condition-retire", condition.pk),
        ("notification-record", match.pk),
        ("notification-correct", match.pk),
        ("notification-withdraw", match.pk),
    ):
        response = client.get(url(name, pk), HTTP_X_VR_FORM="1")
        assert response.status_code == (204 if role == "inactive" else 403)
        if role == "inactive":
            assert "login" in response["HX-Redirect"]
        if name not in (
            "match-list",
            "condition-list",
            "component-list",
            "match-detail",
            "condition-detail",
        ):
            assert client.post(url(name, pk), {}).status_code == (
                302 if role == "inactive" else 403
            )
    assert not Notification.objects.exists() and Condition.objects.count() == 1


@pytest.mark.parametrize("role", ["supervisor", "admin"])
def test_figures_count_same_rows_at_target_and_after_withdrawal(
    role, match, client, make_user, monkeypatch, details
):
    user = make_user("desk", role)
    client.force_login(user)

    def assert_counts(waiting, overdue):
        response = client.get(reverse("dashboard"))
        figure = next(
            row for row in response.context["figures"] if row["key"] == "conditions.pending"
        )
        assert not figure["failed"]
        assert figure["group"] == "risk"
        assert figure["count"] == waiting
        assert figure["oldest_at"] == (match.review.reviewed_at if waiting else None)
        (part,) = figure["parts"]
        assert part["count"] == overdue
        for link, count in ((figure["url"], waiting), (part["url"], overdue)):
            response = client.get(link)
            assert (
                response.status_code == 200
                and response.context["page_obj"].paginator.count == count
            )
            assert [c["count"] for c in response.context["count_chips"]] == [waiting, overdue]

    monkeypatch.setattr(timezone, "now", lambda: match.due_at)
    assert_counts(1, 0)
    monkeypatch.setattr(timezone, "now", lambda: match.due_at + timedelta(microseconds=1))
    assert_counts(1, 1)
    assert "15 min" in client.get(url("match-detail", match.pk)).content.decode()
    entry = document(actor=user, action="record", match_id=match.pk, expected_entry=0, **details)
    assert_counts(0, 0)
    document(
        actor=user,
        action="withdraw",
        match_id=match.pk,
        expected_entry=entry.pk,
        reason="Wrong record",
    )
    assert_counts(1, 1)


def test_policy_form_invalid_values_revision_stale_and_retirement(client, sup, panel):
    client.force_login(sup)
    component = panel.components.get(code="GLU")
    create = url("condition-create", component.pk)
    assert client.get(url("condition-list")).context["page_obj"].paginator.count == 0
    assert client.get(url("component-list"), {"q": "GLU"}).context["page_obj"].paginator.count == 1
    data = {
        **client.get(create).context["form"].initial,
        "code": "demo",
        "name": "Example record",
        "source": "Example register",
        "category": "Example",
        "authority": "Example office",
        "list_version": "List 1",
        "target_minutes": "20",
        "values": "5.20\n5.2",
    }
    refused = client.post(create, data)
    assert "values" in refused.context["form"].errors
    assert b"Example register" in refused.content
    assert not Condition.objects.exists()
    data["values"] = "5.20\n<5.20"
    added = client.post(create, data)
    policy = Condition.objects.get()
    assert added.url == url("condition-detail", policy.pk)
    assert policy.code == "DEMO" and policy.rules.count() == 2
    assert b"&lt;5.20" in client.get(added.url).content
    edit = url("condition-revise", policy.pk)
    data = client.get(edit).context["form"].initial
    assert "reason" in client.post(edit, data).context["form"].errors
    data.update(reason="Edition changed", list_version="List 2")
    assert client.post(edit, data).status_code == 302
    assert "changed" in client.post(edit, data).context["form"].non_field_errors()[0]
    current = Condition.objects.get(revision=2)
    assert client.get(url("condition-list")).context["page_obj"].paginator.count == 1
    retired = client.post(
        url("condition-retire", current.pk), {"expected_revision": 2, "reason": "Ended"}
    )
    assert b"Inactive" in client.get(retired.url).content
    assert b"Earlier revision" in client.get(added.url).content
    assert client.get(url("match-list"), {"status": "bad"}).context["filter_form"].errors


def test_prior_notification_privacy_stale_input_and_withdrawal(client, sup, match, details):
    client.force_login(sup)
    record = url("notification-record", match.pk)
    detail = url("match-detail", match.pk)
    correct = url("notification-correct", match.pk)
    withdraw = url("notification-withdraw", match.pk)
    assert client.get(correct).status_code == 404 and client.get(withdraw).status_code == 404
    before = Notice.objects.count()
    data = {**details, "expected_entry": 0, "notified_at": "2001-02-03T11:14"}
    missing = client.post(record, {**data, "case_class": ""}, HTTP_X_VR_FORM="1")
    assert (
        "case_class" in missing.context["form"].errors and b"Example recipient" in missing.content
    )
    assert client.post(record, data).url == detail
    assert client.get(record).status_code == 404
    first = Notification.objects.get()
    assert first.recorded_by == sup and first.notified_at < match.review.reviewed_at
    assert "changed" in client.post(record, data).context["form"].non_field_errors()[0]
    assert b"Example recipient" in client.get(detail).content
    assert b"Example recipient" not in client.get(url("match-list")).content
    assert b"Example recipient" not in client.get(reverse("dashboard")).content
    data.update(person="Changed recipient", reason="Reason kept privately", expected_entry=first.pk)
    assert client.post(correct, data).url == detail
    latest = Notification.objects.latest("pk")
    assert latest.previous == first
    stale = client.post(withdraw, {"expected_entry": first.pk, "reason": "Stale reason"})
    assert b"Stale reason" in stale.content and stale.context["form"].non_field_errors()
    assert (
        client.post(withdraw, {"expected_entry": latest.pk, "reason": "Wrong match"}).url == detail
    )
    page = client.get(detail).content
    assert b"Example recipient" in page and b"Changed recipient" in page and b"Withdrawn" in page
    audit = AuditEvent.objects.filter(object_type="conditions.notification")
    assert audit.count() == 3
    assert all(
        private not in str(list(audit.values("before", "after", "reason")))
        for private in ("Example recipient", "Changed recipient", "Reason kept privately")
    )
    assert Notice.objects.count() == before


@pytest.mark.parametrize("input_time", ["2026-03-08T02:30", "2026-11-01T01:30"])
@override_settings(TIME_ZONE="America/New_York")
def test_ambiguous_and_skipped_hours_require_an_unambiguous_time(input_time):
    with timezone.override(None), pytest.raises(ValidationError):
        NotificationTime().clean(input_time)


def test_match_and_private_history_reads_are_attributable(client, sup, match, details, tech):
    from core.models import AccessCapacity, AccessKind, AccessRecord

    client.force_login(tech)
    match_url = url("match-detail", match.pk)
    assert client.get(match_url).status_code == 403
    client.force_login(sup)
    assert client.get(url("match-list"), {"q": "Example"}).status_code == 200
    assert client.get(url("match-detail", match.pk + 1)).status_code == 404
    assert client.get(url("notification-correct", match.pk)).status_code == 404
    rows = AccessRecord.objects.filter(object_type__startswith="conditions.").order_by("pk")
    assert not rows.exists()
    assert client.get(match_url).status_code == 200
    first = rows.get()
    assert first.account == sup and first.capacity == AccessCapacity.LABORATORY
    assert (first.kind, first.object_type, first.object_id) == (
        AccessKind.RECORD,
        "conditions.match",
        str(match.pk),
    )
    entry = document(actor=sup, action="record", match_id=match.pk, expected_entry=0, **details)
    assert client.get(match_url).status_code == 200
    revised = client.get(url("notification-correct", match.pk), HTTP_X_VR_FORM="1")
    assert b"Example recipient" in revised.content
    assert list(rows.values_list("kind", "object_type", "object_id"))[1:] == [
        ("record", "conditions.match", str(match.pk)),
        ("history", "conditions.match", str(match.pk)),
        ("record", "conditions.notification", str(entry.pk)),
    ]
    assert "Example recipient" not in str(list(rows.values()))
    assert all(row.request_ref for row in rows)


def test_stale_revise_and_retire_reject_a_newer_revision_in_an_old_url(client, sup, policy):
    old = policy()
    client.force_login(sup)
    edit = url("condition-revise", old.pk)
    initial = client.get(edit).context["form"].initial
    new = policy(expected_revision=old.revision, reason="New source", list_version="New edition")
    for name in ("condition-revise", "condition-retire"):
        path = url(name, old.pk)
        assert client.get(path).status_code == 404
        for revision in (old.revision, new.revision):
            submitted = client.post(
                path, {**initial, "reason": "Original draft", "expected_revision": revision}
            )
            assert submitted.status_code == 200 and submitted.context["form"].errors
            assert b"Original draft" in submitted.content
    assert list(Condition.objects.order_by("pk")) == [old, new]


def test_time_keeps_actual_instant_and_refuses_future_input(client, sup, match, details):
    client.force_login(sup)
    entry = document(actor=sup, action="record", match_id=match.pk, expected_entry=0, **details)
    correct = url("notification-correct", match.pk)
    data = client.get(correct).context["form"].initial
    data.update(reason="Revised office name", authority="Other office")
    future = timezone.localtime() + timedelta(days=3)
    data["notified_at"] = future.strftime("%Y-%m-%dT%H:%M")
    assert "notified_at" in client.post(correct, data).context["form"].errors
    data["notified_at"] = timezone.localtime(entry.notified_at).strftime("%Y-%m-%dT%H:%M")
    assert client.post(correct, data).status_code == 302
    assert Notification.objects.latest("pk").notified_at == entry.notified_at


def test_published_symbol_follows_the_locked_unit_and_then_stays_frozen(
    client, sup, policy, mmol, order, complete_order_of, reviewer
):
    from catalog.services import update_unit
    from conditions.models import Match
    from results.tests.conftest import review

    client.force_login(sup)
    first = policy(values=("5.20",))
    edit = url("condition-revise", first.pk)
    initial = client.get(edit).context["form"].initial
    update_unit(
        actor=sup,
        unit_id=mmol.pk,
        expected_revision=mmol.revision,
        reason="Updated symbol",
        symbol="new-unit",
    )
    assert b"new-unit" in client.get(edit).content
    assert (
        "changed"
        in client.post(edit, {**initial, "reason": "Test"}).context["form"].non_field_errors()[0]
    )
    data = client.get(edit).context["form"].initial
    response = client.post(edit, {**data, "reason": "Use the new symbol"})
    assert response.status_code == 302
    review(reviewer, complete_order_of(order))
    match = Match.objects.get()
    assert match.result_revision.unit_symbol == match.condition.unit_symbol == "new-unit"
    assert first.unit_symbol == mmol.symbol
    assert b"5.20 new-unit" in client.get(response.url).content
    assert f"5.20 {mmol.symbol}" in client.get(url("condition-detail", first.pk)).content.decode()


def test_choice_alternatives_and_an_unavailable_line(
    client, sup, panel, value, order, reviewer, complete_order_of
):
    from catalog.lab_tests import update_component
    from conditions.models import Match
    from results.tests.conftest import review

    client.force_login(sup)
    line = panel.components.get(code="HW")
    path = url("condition-create", line.pk)
    form = client.get(path).context["form"]
    options = [str(pk) for pk, label in form.fields["choices"].choices]
    assert str(value("NEG").pk) in options and len(options) > 1
    data = {
        **form.initial,
        "code": "CHOICES",
        "name": "Example register",
        "category": "Example category",
        "list_version": "Edition A",
        "authority": "Example office",
        "target_minutes": 15,
        "source": "Local register",
    }
    for posted in ([], ["0"], [options[0], options[0]]):
        refused = client.post(path, {**data, "choices": posted})
        assert "choices" in refused.context["form"].errors
    added = client.post(path, {**data, "choices": options})
    condition = Condition.objects.get()
    assert condition.rules.count() == len(options)
    assert added.url == url("condition-detail", condition.pk)
    review(reviewer, complete_order_of(order))
    assert Match.objects.get().condition == condition
    update_component(
        actor=sup,
        component_id=line.pk,
        expected_revision=line.revision,
        reason="Line retired",
        is_active=False,
    )
    assert client.get(path).status_code == 404
    assert client.get(url("condition-revise", condition.pk)).status_code == 404
    assert b"Unavailable test line" in client.get(added.url).content
    assert not client.get(url("component-list"), {"q": "HW"}).context["page_obj"].paginator.count
    assert client.post(path, {**data, "choices": options}).context["form"].non_field_errors()


@pytest.mark.parametrize("role", ["supervisor", "admin"])
def test_cancelled_accession_leaves_the_queue_and_keeps_only_readable_history(
    role,
    client,
    make_user,
    match,
    cs,
    accession,
    details,
    monkeypatch,
    policy,
    order,
    complete_order_of,
    reviewer,
    receive,
    rex,
    add,
    tech,
):
    from accessions.order_models import OrderStatus
    from accessions.services import cancel_accession
    from accessions.tests.order_fixtures import place
    from conditions.models import Match
    from results.tests.conftest import review

    actor = make_user("reader", role)
    client.force_login(actor)
    other = receive(animals=[rex])
    specimen = add(accession_id=other.pk, subject=other.subjects.get().pk, decision="accepted")
    second = place(tech, specimen, order.test)[0]
    policy(code="SECOND")
    accepted = review(reviewer, complete_order_of(second)).review
    kept = Match.objects.get(review=accepted, code=match.code)
    recorded = Match.objects.get(review=accepted, code="SECOND")
    entry = document(
        actor=actor, action="record", match_id=recorded.pk, expected_entry=0, **details
    )
    monkeypatch.setattr(timezone, "now", lambda: kept.due_at + timedelta(seconds=1))

    def figures(waiting, oldest):
        response = client.get(reverse("dashboard"))
        figure = next(
            row for row in response.context["figures"] if row["key"] == "conditions.pending"
        )
        (overdue,) = figure["parts"]
        assert not figure["failed"]
        assert figure["oldest_at"] == oldest
        for item in (figure, overdue):
            assert item["count"] == len(waiting)
            listing = client.get(item["url"])
            assert set(listing.context["page_obj"]) == waiting
            assert [part["count"] for part in listing.context["count_chips"]] == [len(waiting)] * 2

    def cancel(target):
        target.refresh_from_db()
        cancelled = cancel_accession(
            actor=cs,
            accession_id=target.pk,
            expected_revision=target.revision,
            reason="Duplicate submission",
        )
        assert cancelled.is_cancelled

    figures({match, kept}, match.review.reviewed_at)
    cancel(accession)
    order.refresh_from_db()
    assert order.status == OrderStatus.REVIEWED
    figures({kept}, accepted.reviewed_at)
    cancel(other)
    figures(set(), None)
    assert not MATCHES.filtered(actor, {"status": "recorded"}).exists()
    assert set(MATCHES.filtered(actor, {"status": "earlier"})) == {match, kept, recorded}
    for row, action in ((match, "record"), (recorded, "correct"), (recorded, "withdraw")):
        path = url(f"notification-{action}", row.pk)
        assert client.get(path).status_code == 404
        data = {
            "expected_entry": entry.pk if row == recorded else 0,
            **({} if action == "withdraw" else {**details, "notified_at": "2001-02-03T11:14"}),
            **({} if action == "record" else {"reason": "Record changed"}),
        }
        refused = client.post(path, data)
        assert refused.status_code == 200 and refused.context["form"].non_field_errors()
        detail = client.get(url("match-detail", row.pk))
        assert detail.status_code == 200 and b"read-only" in detail.content
        assert path.encode() not in detail.content
        if row == recorded:
            assert entry.person.encode() in detail.content
    assert Notification.objects.get() == entry
