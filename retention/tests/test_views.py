import re
from datetime import timedelta

import pytest
from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils import timezone

from accessions.days import day_start, laboratory_today
from accessions.tests.order_fixtures import place
from reports.tests.conftest import finish, release
from retention import selectors
from retention.models import Event, Kind, RetentionClass, Schedule
from retention.selectors import REFUSALS
from retention.tests.conftest import confirm, event, facts, policy
from retention.tests.test_cancelled_records import cancel


def route(name, row):
    return reverse(f"retention:{name}", args=[row.pk])


def claim(client, url):
    response = client.get(url)
    assert response.status_code == 200
    return response.context["form"].initial["claim"]


def test_supervisor_sets_a_version_and_reviews_positive_order(client, sup, specimen, first, final):
    client.force_login(sup)
    url = route("set-class", first.test)
    data = {
        "name": "Example A",
        "days": "3",
        "positive_days": "3",
        "reason": "First version",
        "claim": claim(client, url),
    }
    failed = client.post(url, data)
    assert "positive_days" in failed.context["form"].errors
    assert failed.context["form"]["name"].value() == "Example A"
    data["positive_days"] = "7"
    response = client.post(url, data, follow=True)
    assert response.status_code == 200
    assert "Example A (v1)" in response.content.decode()
    assert RetentionClass.objects.count() == 1
    stale = client.post(url, dict(data, days="2"))
    assert "record changed" in stale.content.decode()
    assert RetentionClass.objects.count() == 1
    review = route("review", specimen)
    data = {"claim": claim(client, review), "reason": "Confirmed"}
    refusal = client.post(review, data)
    assert f"classification_{first.pk}" in refusal.context["form"].errors
    data[f"classification_{first.pk}"] = "positive"
    accepted = client.post(review, data, follow=True)
    assert accepted.status_code == 200
    body = accepted.content.decode()
    assert "positive · 7 days" in body
    assert "Review retention" in body and "Record disposal" in body
    assert Schedule.objects.get().bindings.get().positive is True
    assert (
        client.get(reverse("retention:classes"), {"q": "example A"})
        .context["page_obj"]
        .paginator.count
        == 1
    )


def test_dashboard_and_list_agree_at_midnight_across_orders(
    client, sup, tech, first, specimen, accession, releaser, example_test, add, monkeypatch
):
    beta = example_test("BETA")
    other = add(decision="accepted")
    for row in (specimen, other):
        order = place(tech, row, beta)[0]
        finish(order, tech, releaser, {"RESULT": "Example"})
    release(releaser, accession)
    policy(sup, first.test, 4)
    policy(sup, beta, 2)
    later = confirm(sup, specimen)
    earlier = confirm(sup, other)
    now = day_start(later.due_on)
    monkeypatch.setattr(timezone, "now", lambda: now)
    client.force_login(tech)

    def check(count):
        page = client.get(reverse("dashboard"))
        figure = next(item for item in page.context["figures"] if item["key"] == "retention.due")
        assert not figure["failed"]
        assert figure["count"] == count
        assert figure["url"] == reverse("retention:queue") + "?state=due"
        listed = client.get(figure["url"])
        assert listed.context["page_obj"].paginator.count == count
        if count:
            day = figure["oldest_at"].isoformat()
            assert f'Oldest due <time datetime="{day}">{day}</time>' in page.content.decode()
        return figure["oldest_at"]

    assert check(2) == earlier.due_on
    now -= timedelta(seconds=1)
    assert check(1) == earlier.due_on
    now += timedelta(hours=1)
    event(tech, other, Kind.DISPOSAL, occurred_at=now)
    assert check(1) == later.due_on
    event(tech, specimen, Kind.DISPOSAL, occurred_at=now)
    assert check(0) is None


def visible_actions(response):
    # The shared Help drawer documents all roles, including controls absent for this reader.
    return re.sub(
        r"<template data-vr-documentation-source>.*?</template>",
        "",
        response.content.decode(),
        flags=re.S,
    )


def test_technologist_sees_reference_and_refused_stale_data(
    client, tech, specimen, scheduled, monkeypatch
):
    now = day_start(scheduled.due_on) + timedelta(hours=3)
    monkeypatch.setattr(timezone, "now", lambda: now)
    client.force_login(tech)
    disposal = route("disposal", specimen)
    token = claim(client, disposal)
    location = route("location", specimen)
    data = {
        "location": "Example–A",
        "occurred_at": now.strftime("%Y-%m-%dT%H:%M"),
        "claim": claim(client, location),
    }
    page = client.post(location, data, follow=True)
    assert page.status_code == 200
    assert "Example–A" in page.content.decode()
    for name, label in [("review", "Review retention"), ("correct-location", "Correct location")]:
        assert label in page.content.decode()
        assert label not in visible_actions(page)
        assert route(name, specimen) not in page.content.decode()
        assert client.get(route(name, specimen)).status_code == 403
        assert client.post(route(name, specimen), {}).status_code == 403
    failed = client.post(disposal, {"claim": token, "occurred_at": data["occurred_at"]})
    assert "record changed" in failed.content.decode()
    assert failed.context["form"]["occurred_at"].value() == data["occurred_at"]
    assert Event.objects.count() == 1
    assert (
        client.get(reverse("retention:queue"), {"q": "Example–A"})
        .context["page_obj"]
        .paginator.count
        == 1
    )
    response = client.post(
        disposal,
        {"occurred_at": data["occurred_at"], "claim": claim(client, disposal)},
        follow=True,
    )
    assert response.status_code == 200
    assert "Disposal recorded" in response.content.decode()
    assert "Withdraw disposal entry" in response.content.decode()
    assert "Withdraw disposal entry" not in visible_actions(response)
    assert route("withdraw", specimen) not in response.content.decode()
    assert client.get(route("withdraw", specimen)).status_code == 403
    assert client.post(route("withdraw", specimen), {}).status_code == 403
    assert facts(specimen).specimen.recorded


@pytest.mark.parametrize("role", ["pathologist", "client_services", "billing", "portal", "owner"])
def test_restricted_pages_are_absent_and_refuse_get_and_post(
    client, make_user, clinic, role, specimen, first
):
    extra = {"client": clinic} if role == "portal" else {}
    if role == "owner":
        extra = {"is_superuser": True, "is_staff": True}
    actor = make_user("no-retention", *(() if extra else (role,)), **extra)
    client.force_login(actor)
    dashboard = client.get(reverse("dashboard"), follow=True).content.decode()
    # The shared form dialog lists URL patterns for every app. No retention link or action
    # is offered to an account without the role, including on the bench dashboard.
    assert not re.search(r'(href|action)="/retention/', dashboard)
    assert 'data-figure="retention.due"' not in dashboard
    # The shared Help article explains the full role matrix to every signed-in user.
    visible = re.sub(
        r"<template data-vr-documentation-source>.*?</template>", "", dashboard, flags=re.S
    )
    assert "Specimen retention" not in visible
    urls = [
        reverse("retention:queue"),
        reverse("retention:classes"),
        route("detail", specimen),
        route("class-detail", first.test),
    ]
    forms = [
        route(name, specimen)
        for name in ("location", "correct-location", "disposal", "withdraw", "review")
    ]
    forms.append(route("set-class", first.test))
    for url in urls + forms:
        assert client.get(url).status_code == 403
    for url in forms:
        assert client.post(url, {}).status_code == 403
    assert not Event.objects.exists()


def test_unconfigured_and_invalid_filters_have_no_due_dates(client, tech, specimen, first, final):
    client.force_login(tech)
    queue = reverse("retention:queue")
    # A test without a class leaves nothing a supervisor can review yet.
    unresolved = client.get(queue, {"state": "review"})
    assert unresolved.context["page_obj"].paginator.count == 0
    assert REFUSALS["no_class"].status in visible_actions(client.get(queue))
    assert client.get(queue, {"state": "due"}).context["page_obj"].paginator.count == 0
    invalid = client.get(queue, {"state": "other"})
    assert invalid.context["filter_form"].errors and not invalid.context["page_obj"]
    detail = client.get(route("detail", specimen)).content.decode()
    assert "needs to set a retention class" in detail
    for name, record in [
        ("review", specimen),
        ("correct-location", specimen),
        ("withdraw", specimen),
        ("set-class", first.test),
    ]:
        url = route(name, record)
        assert client.get(url).status_code == 403
        assert client.post(url, {}).status_code == 403


def test_needs_review_lists_only_records_a_supervisor_can_review_now(
    client,
    sup,
    tech,
    specimen,
    first,
    accession,
    add,
    leaked,
    receive,
    rex,
    releaser,
    example_test,
    monkeypatch,
):
    rejected = add(decision="rejected", rejection_reason=leaked.pk, rejection_note="Empty")
    bare = add(decision="accepted")
    release(releaser, accession)
    policy(sup, first.test)
    closed = receive(animals=[rex])
    dropped = add(accession_id=closed.pk, subject=closed.subjects.get().pk, decision="accepted")
    cancel(sup, closed)
    pending = receive(animals=[rex])
    waiting = add(accession_id=pending.pk, subject=pending.subjects.get().pk, decision="accepted")
    place(tech, waiting, example_test("BETA"))
    expected = {
        specimen: "",
        rejected: "no_orders",
        bare: "no_orders",
        dropped: "cancelled",
        waiting: "not_final",
    }
    rows = selectors.specimens()
    assert dict(rows.values_list("pk", "refusal")) == {
        row.pk: code for row, code in expected.items()
    }
    assert list(selectors.filter_state(rows, "review", laboratory_today())) == [specimen]

    client.force_login(tech)
    queue = reverse("retention:queue")
    listed = client.get(queue, {"state": "review"})
    assert [row.pk for row in listed.context["page_obj"]] == [specimen.pk]
    chips = {chip["label"]: chip["count"] for chip in listed.context["count_chips"]}
    assert chips["Needs review"] == 1
    whole = visible_actions(client.get(queue))
    for code in ("no_orders", "cancelled", "not_final"):
        assert REFUSALS[code].status in whole

    # The review service refuses exactly the rows the list leaves out, with the record's reason.
    for row, code in expected.items():
        if code:
            with pytest.raises(ValidationError) as refused:
                confirm(sup, row)
            assert refused.value.messages == [REFUSALS[code].message]
            assert REFUSALS[code].message in client.get(route("detail", row)).content.decode()
    assert not Schedule.objects.exists()
    scheduled = confirm(sup, specimen)

    # Once due, the dashboard figure, the due list and the counts read the same rows.
    now = day_start(scheduled.due_on)
    monkeypatch.setattr(timezone, "now", lambda: now)
    client.force_login(tech)
    board = client.get(reverse("dashboard"))
    figure = next(item for item in board.context["figures"] if item["key"] == "retention.due")
    due = client.get(figure["url"])
    assert figure["count"] == due.context["page_obj"].paginator.count == 1
    assert [row.pk for row in due.context["page_obj"]] == [specimen.pk]
    chips = {chip["label"]: chip["count"] for chip in due.context["count_chips"]}
    assert chips == {"Due for disposal": 1, "Needs review": 0}


def test_reads_name_authorized_record_and_history_only(
    client, tech, cs, first, scheduled, specimen, monkeypatch
):
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    from core.models import AccessKind, AccessRecord

    now = timezone.now() + timedelta(hours=1)
    monkeypatch.setattr(timezone, "now", lambda: now)
    detail = route("detail", specimen)
    client.force_login(cs)
    assert client.get(detail).status_code == 403
    client.force_login(tech)
    assert client.get(reverse("retention:queue")).status_code == 200
    reads = AccessRecord.objects.filter(
        object_type="accessions.specimen", object_id=str(specimen.pk)
    )
    assert not reads.exists()
    with CaptureQueriesContext(connection) as captured:
        response = client.get(detail)
    assert response.status_code == 200
    sql = " ".join(item["sql"] for item in captured.captured_queries)
    assert all(
        name not in sql
        for name in [
            '"reports_reportversion"."pdf"',
            '"reports_reportversion"."content"',
            '"accessions_accession"."history"',
            '"accessions_accession"."owner_name"',
        ]
    )
    assert set(reads.values_list("account_id", "kind")) == {
        (tech.pk, AccessKind.RECORD),
        (tech.pk, AccessKind.HISTORY),
    }
    form = route("location", specimen)
    token = claim(client, form)
    assert reads.count() == 3
    assert client.post(form, {"claim": token}).status_code == 200
    assert reads.count() == 4
    when = timezone.localtime().strftime("%Y-%m-%dT%H:%M")
    response = client.post(form, {"claim": token, "location": "Example K", "occurred_at": when})
    assert response.status_code == 302
    assert reads.count() == 4
    assert client.get(route("class-detail", first.test)).status_code == 200
    assert (
        AccessRecord.objects.filter(
            account=tech, object_type="catalog.test", object_id=str(first.test_id)
        ).count()
        == 2
    )


def test_private_reason_and_location_stay_in_authorized_history(
    client, cs, sup, tech, first, specimen, scheduled
):
    from core.models import AuditEvent

    reason = "Example reason for reference change"
    event(tech, specimen, Kind.LOCATION, occurred_at=timezone.now(), location="PREVIOUS-7")
    correction = event(
        sup,
        specimen,
        Kind.CORRECTION,
        occurred_at=timezone.now(),
        location="REVISED-9",
        reason=reason,
    )
    audit = AuditEvent.objects.get(action="retention.correction")
    assert (audit.object_type, audit.object_id, audit.actor) == (
        "retention.event",
        str(correction.pk),
        sup,
    )
    assert not audit.reason
    private = [reason, "PREVIOUS-7", "REVISED-9"]
    assert all(value not in str([audit.before, audit.after]) for value in private)
    client.force_login(cs)
    for url in (
        route("detail", specimen),
        route("class-detail", first.test),
        reverse("accessions:specimen-detail", args=[specimen.pk]),
        reverse("accessions:detail", args=[specimen.accession_id]),
    ):
        page = client.get(url)
        assert page.status_code == (403 if url.startswith(reverse("retention:queue")) else 200)
        assert all(value not in page.content.decode() for value in private)
    client.force_login(tech)
    body = client.get(route("detail", specimen)).content.decode()
    assert all(value in body for value in private)
