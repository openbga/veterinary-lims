"""The Administrator dashboard: scheduled jobs that failed, email notices that failed (with the part
waiting to be retried), announcements showing now, and the scheduler's state in words with its
time. Each opens a page whose own counts are the same."""

import re
from datetime import timedelta

import pytest
from django.urls import reverse
from django.utils import timezone

from core.announcements import save_announcement
from core.models import Announcement
from jobs.models import JobOutcome, JobState, Notice, NoticeStatus
from jobs.registry import JOBS

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def plain_static_storage(settings):
    settings.STORAGES = {
        **settings.STORAGES,
        "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
    }


def shown(response):
    return {figure["key"]: figure for figure in response.context["figures"]}


@pytest.fixture
def admin(client, staff):
    client.force_login(staff("dash-admin-page", "admin"))
    return client


def notice(recipient, status, attempts=0):
    now = timezone.now()
    return Notice.objects.create(
        recipient=recipient,
        topic="accounts.security",
        object_id=recipient.pk,
        reference="Account",
        events=["recovery_codes_replaced"],
        next_attempt_at=now,
        status=status,
        attempts=attempts,
        last_attempt_at=now if attempts else None,
        last_error="ExampleError" if attempts else "",
    )


def test_an_administrator_lands_on_the_administrator_dashboard(admin):
    response = admin.get(reverse("dashboard"))
    assert response.context["dashboard"].key == "admin"
    figures = shown(response)
    assert list(figures) == [
        "jobs.failed",
        "jobs.notices_failed",
        "core.announcements_showing",
        "jobs.scheduler",
        "conditions.pending",
    ]
    assert [group["title"] for group in response.context["figure_groups"]] == [
        "Needs you now",
        "At risk",
    ]
    assert response.context["recent_clients"] is None
    # The other roles' dashboards are chosen like any person's with several roles.
    assert len(response.context["dashboard_choices"]) == 6


def test_failed_jobs_count_as_the_scheduled_jobs_page(admin):
    now = timezone.now()
    first, second = JOBS[0].name, JOBS[1].name if len(JOBS) > 1 else None
    JobState.objects.create(
        name=first,
        last_started_at=now,
        last_outcome=JobOutcome.FAILED,
        last_succeeded_at=now - timedelta(days=3),
        consecutive_failures=2,
        last_error="ExampleError",
    )
    if second:
        JobState.objects.create(
            name=second,
            last_started_at=now,
            last_outcome=JobOutcome.SUCCEEDED,
            last_succeeded_at=now,
        )
    JobState.objects.create(name="no-longer-registered", last_outcome=JobOutcome.FAILED)
    figure = shown(admin.get(reverse("dashboard")))["jobs.failed"]
    assert figure["count"] == 1
    assert figure["oldest_at"] == now - timedelta(days=3)
    assert figure["oldest_label"] == "Oldest last success"
    page = admin.get(figure["url"])
    assert figure["url"] == reverse("jobs:overview")
    assert sum(job["outcome"] == "Failed" for job in page.context["jobs"]) == figure["count"]


def test_failed_notices_with_the_part_waiting_to_be_retried(admin, staff):
    person = staff("dash-notice-person", "technologist")
    notice(person, NoticeStatus.FAILED, attempts=5)
    notice(person, NoticeStatus.WAITING, attempts=1)
    notice(person, NoticeStatus.WAITING, attempts=2)
    notice(person, NoticeStatus.WAITING)  # never tried: not retrying
    response = admin.get(reverse("dashboard"))
    figure = shown(response)["jobs.notices_failed"]
    assert figure["count"] == 1
    (retrying,) = figure["parts"]
    assert retrying["label"] == "Waiting to be retried" and retrying["count"] == 2
    page = admin.get(figure["url"])
    assert page.context["counts"]["failed"] == figure["count"]
    assert page.context["counts"]["retrying"] == retrying["count"]
    assert b'aria-label="Email notices that failed, Waiting to be retried: 2"' in response.content


def test_announcements_showing_now_count_as_the_filtered_list(admin, staff):
    actor = staff("dash-announcer", "admin")
    now = timezone.now()
    for title, starts, ends in (
        ("Example showing", now - timedelta(hours=1), None),
        ("Example later", now + timedelta(days=1), None),
        ("Example ended", now - timedelta(days=3), now - timedelta(days=1)),
    ):
        save_announcement(
            actor=actor,
            instance=Announcement(
                title=title,
                body="Example text.",
                starts_at=starts,
                ends_at=ends,
                show_to_staff=True,
            ),
        )
    figure = shown(admin.get(reverse("dashboard")))["core.announcements_showing"]
    assert figure["count"] == 1
    assert figure["url"] == f"{reverse('announcement-list')}?state=showing"
    target = admin.get(figure["url"])
    assert target.context["page_obj"].paginator.count == 1


@pytest.mark.parametrize(
    "started, text, alert",
    [
        (None, "Never run on this deployment", True),
        (timedelta(hours=2), "Not started since", True),
        (timedelta(minutes=5), "Running; last started", False),
    ],
)
def test_the_scheduler_in_words_with_its_time(admin, started, text, alert):
    now = timezone.now()
    if started is not None:
        JobState.objects.create(
            name=JOBS[0].name,
            last_started_at=now - started,
            last_outcome=JobOutcome.SUCCEEDED,
            last_succeeded_at=now - started,
        )
    response = admin.get(reverse("dashboard"))
    scheduler = shown(response)["jobs.scheduler"]
    assert scheduler["text"] == text and scheduler["alert"] is alert
    assert (scheduler["at"] is None) == (started is None)
    risk = next(g for g in response.context["figure_groups"] if g["key"] == "risk")
    assert risk["clear"] is (not alert)
    said = re.search(
        r'class="vr-form-note vr-dashboard-clear"[^>]*>(?:(?!</p>).)*Nothing at risk',
        response.content.decode(),
        re.DOTALL,
    )
    assert bool(said) is (not alert)
    assert scheduler["url"] == reverse("jobs:overview")
    page = admin.get(scheduler["url"])
    assert (
        page.context["scheduler"]
        == {
            "Never run on this deployment": "never",
            "Not started since": "stale",
            "Running; last started": "running",
        }[text]
    )


@pytest.mark.parametrize(
    "role", ["supervisor", "technologist", "pathologist", "client_services", "billing"]
)
def test_only_administrators_see_these_figures(client, staff, role):
    client.force_login(staff(f"dash-not-admin-{role}", role))
    for view in (None, "admin"):
        response = client.get(reverse("dashboard"), {"view": view} if view else {})
        assert response.status_code == 200
        assert not {
            "jobs.failed",
            "jobs.notices_failed",
            "jobs.scheduler",
            "core.announcements_showing",
        } & set(shown(response)), role
