"""Independent checks of administrator figures, their destinations, and role panels."""

import re
from datetime import timedelta

import pytest
from django.urls import reverse
from django.utils import timezone

from core.models import Announcement
from jobs.models import JobOutcome, JobState, Notice, NoticeStatus, NotSentReason
from jobs.registry import JOBS
from jobs.selectors import ATTENTION_LIMIT, STALE_AFTER

pytestmark = pytest.mark.django_db

ADMIN_FIGURES = {
    "jobs.failed",
    "jobs.notices_failed",
    "core.announcements_showing",
    "jobs.scheduler",
}


@pytest.fixture
def clock(monkeypatch):
    now = timezone.now().replace(second=0, microsecond=0)
    monkeypatch.setattr(timezone, "now", lambda: now)
    return now


@pytest.fixture
def administrator(client, staff):
    user = staff("review-admin-figures", "admin")
    client.force_login(user)
    return user


def figures(response):
    assert response.status_code == 200
    return {figure["key"]: figure for figure in response.context["figures"]}


def dashboard_clear_messages(response):
    return re.findall(
        rb'<p class="vr-form-note vr-dashboard-clear"[^>]*>.*?</svg>\s*([^<]+)</p>',
        response.content,
        re.DOTALL,
    )


def notice(recipient, now, status, attempts):
    return Notice(
        recipient=recipient,
        topic="accounts.security",
        object_id=recipient.pk,
        reference="Account",
        events=["recovery_codes_replaced"],
        status=status,
        attempts=attempts,
        next_attempt_at=now + timedelta(hours=1),
        last_attempt_at=now if attempts else None,
        sent_at=now if status == NoticeStatus.SENT else None,
        not_sent_reason=NotSentReason.MAIL_OFF if status == NoticeStatus.NOT_SENT else "",
    )


@pytest.mark.parametrize("has_prior_success", [False, True])
def test_failed_jobs_oldest_success_is_from_counted_jobs(
    client, administrator, clock, has_prior_success
):
    oldest = clock - timedelta(days=5) if has_prior_success else None
    JobState.objects.bulk_create(
        [
            JobState(
                name=JOBS[0].name,
                last_outcome=JobOutcome.FAILED,
                last_started_at=clock - timedelta(hours=2),
                last_succeeded_at=oldest,
            ),
            JobState(
                name=JOBS[1].name,
                last_outcome=JobOutcome.FAILED,
                last_started_at=clock - timedelta(hours=1),
                last_succeeded_at=clock - timedelta(days=2) if has_prior_success else None,
            ),
            JobState(
                name="example-unregistered-job",
                last_outcome=JobOutcome.FAILED,
                last_started_at=clock,
                last_succeeded_at=clock - timedelta(days=20),
            ),
        ]
    )

    dashboard = client.get(reverse("dashboard"))
    figure = figures(dashboard)["jobs.failed"]
    jobs_page = client.get(figure["url"])
    assert jobs_page.status_code == 200
    assert (
        figure["count"] == sum(job["outcome"] == "Failed" for job in jobs_page.context["jobs"]) == 2
    )
    assert figure["oldest_at"] == oldest
    assert (b"Oldest last success <time" in dashboard.content) is has_prior_success


def test_notice_counts_include_all_attention_rows_across_the_table_limit(
    client, administrator, clock
):
    Notice.objects.bulk_create(
        [notice(administrator, clock, NoticeStatus.FAILED, 5) for _ in range(ATTENTION_LIMIT + 1)]
        + [
            notice(administrator, clock, NoticeStatus.WAITING, 1),
            notice(administrator, clock, NoticeStatus.WAITING, 3),
            notice(administrator, clock, NoticeStatus.WAITING, 0),
            notice(administrator, clock, NoticeStatus.SENT, 2),
            notice(administrator, clock, NoticeStatus.NOT_SENT, 1),
        ]
    )

    figure = figures(client.get(reverse("dashboard")))["jobs.notices_failed"]
    (retrying,) = figure["parts"]
    assert figure["url"] == retrying["url"] == reverse("jobs:overview")
    jobs_page = client.get(figure["url"])
    assert jobs_page.status_code == 200
    assert len(jobs_page.context["notices"]) == ATTENTION_LIMIT
    assert figure["count"] == jobs_page.context["counts"]["failed"] == ATTENTION_LIMIT + 1
    assert retrying["count"] == jobs_page.context["counts"]["retrying"] == 2
    assert jobs_page.context["counts"]["waiting"] == 3


def test_retrying_notice_alone_keeps_needs_you_now_from_saying_nothing_waiting(
    client, administrator, clock
):
    notice(administrator, clock, NoticeStatus.WAITING, 1).save()

    dashboard = client.get(reverse("dashboard"))
    notices = figures(dashboard)["jobs.notices_failed"]
    assert notices["count"] == 0
    (retrying,) = notices["parts"]
    assert retrying["count"] == 1
    assert client.get(retrying["url"]).context["counts"]["retrying"] == 1
    assert b"Nothing waiting" not in dashboard_clear_messages(dashboard)


def test_announcement_count_matches_the_showing_list_at_exact_boundaries(
    client, administrator, clock
):
    earlier, later = clock - timedelta(minutes=1), clock + timedelta(minutes=1)

    def announcement(title, starts_at, **fields):
        return Announcement(title=title, body="Example notice.", starts_at=starts_at, **fields)

    Announcement.objects.bulk_create(
        [
            announcement("Example staff starts now", clock, show_to_staff=True),
            announcement("Example portal", earlier, show_to_clients=True),
            announcement("Example sign-in", earlier, show_on_sign_in=True),
            announcement("Example ends now", earlier, ends_at=clock, show_to_staff=True),
            announcement("Example starts later", later, show_to_staff=True),
            announcement("Example withdrawn", earlier, withdrawn_at=clock, show_to_staff=True),
        ]
    )

    figure = figures(client.get(reverse("dashboard")))["core.announcements_showing"]
    assert figure["url"] == f"{reverse('announcement-list')}?state=showing"
    announcements = client.get(figure["url"])
    assert announcements.status_code == 200
    assert figure["count"] == announcements.context["page_obj"].paginator.count == 3
    assert {row.title for row in announcements.context["page_obj"]} == {
        "Example staff starts now",
        "Example portal",
        "Example sign-in",
    }


@pytest.mark.parametrize(
    ("seconds_past_threshold", "state", "text"),
    [(0, "running", "Running; last started"), (1, "stale", "Not started since")],
    ids=["at-threshold", "past-threshold"],
)
def test_scheduler_uses_latest_registered_start_at_the_staleness_boundary(
    client, administrator, clock, seconds_past_threshold, state, text
):
    latest = clock - STALE_AFTER - timedelta(seconds=seconds_past_threshold)
    JobState.objects.bulk_create(
        [
            JobState(
                name=JOBS[0].name,
                last_started_at=latest - timedelta(hours=1),
                last_outcome=JobOutcome.RUNNING,
            ),
            JobState(name=JOBS[1].name, last_started_at=latest, last_outcome=JobOutcome.RUNNING),
            JobState(
                name="example-unregistered-job",
                last_started_at=clock,
                last_outcome=JobOutcome.RUNNING,
            ),
        ]
    )

    dashboard = client.get(reverse("dashboard"))
    scheduler = figures(dashboard)["jobs.scheduler"]
    overview = client.get(scheduler["url"])
    assert overview.status_code == 200
    assert scheduler["at"] == overview.context["latest_start"] == latest
    assert overview.context["scheduler"] == state
    assert scheduler["text"] == text
    assert f'{text} <time datetime="{timezone.localtime(latest).isoformat()}"'.encode() in (
        dashboard.content
    )
    messages = dashboard_clear_messages(dashboard)
    assert b"Nothing waiting" in messages
    assert (b"Nothing at risk" in messages) is (state == "running")


def test_a_supervisor_does_not_get_admin_figures_or_their_destinations(
    client, staff, administrator, clock
):
    notice(administrator, clock, NoticeStatus.FAILED, 5).save()
    admin_figures = figures(client.get(reverse("dashboard")))
    assert admin_figures.keys() == ADMIN_FIGURES | {"conditions.pending"}
    assert admin_figures["jobs.notices_failed"]["count"] == 1
    assert admin_figures["jobs.scheduler"]["text"] == "Never run on this deployment"
    assert admin_figures["jobs.scheduler"]["at"] is None

    client.force_login(staff("review-admin-supervisor", "supervisor"))
    supervisor_page = client.get(reverse("dashboard"))
    assert supervisor_page.context["dashboard"].key == "supervisor"
    assert not (ADMIN_FIGURES & figures(supervisor_page).keys())
    shared = admin_figures["conditions.pending"]["url"]
    assert figures(supervisor_page)["conditions.pending"]["url"] == shared
    assert client.get(shared).status_code == 200
    for url in {admin_figures[key]["url"] for key in ADMIN_FIGURES}:
        assert client.get(url).status_code == 403


@pytest.mark.parametrize(
    ("role", "recent", "turnaround"),
    [
        ("admin", False, True),  # Ruled (Q2): no Administrator item moves turnaround's panel
        # Laboratory supervisor dashboard item (rule 26): its section rows and receipt outcomes
        # move Recently added organizations and turnaround's panel off the supervisor's page.
        ("supervisor", False, False),
        ("pathologist", False, False),
        ("technologist", False, False),
        ("client_services", True, True),
        ("billing", False, False),
    ],
    ids=["admin", "supervisor", "pathologist", "technologist", "client-services", "billing"],
)
def test_panels_move_with_the_selected_dashboard_for_an_administrator(
    client, administrator, client_org, role, recent, turnaround
):
    response = client.get(reverse("dashboard"), {"view": role})
    shown = figures(response)
    assert response.context["dashboard"].key == role
    assert ADMIN_FIGURES & shown.keys() == (ADMIN_FIGURES if role == "admin" else set())
    assert ("conditions.pending" in shown) is (role in {"admin", "supervisor"})
    assert ("accessions.sections" in shown) is (role == "technologist")
    assert ("results.your_cases" in shown) is (role == "pathologist")
    assert ("results.cases_waiting_on_sections" in shown) is (role == "pathologist")
    assert (b'id="recent-heading"' in response.content) is recent
    assert (b'aria-label="Overdue orders, all sections:' in response.content) is turnaround
