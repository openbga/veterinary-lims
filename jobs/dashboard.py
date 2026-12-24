"""The Administrator dashboard's view of scheduled jobs and email (core.dashboards): whether the
jobs and the email the laboratory relies on are running. Each figure opens the Scheduled jobs
page and is counted with that page's own reads (jobs.selectors), so its numbers are the page's:

- Scheduled jobs that failed: registered jobs whose last run failed, with the oldest last
  success among them;
- Email notices that failed: notices with status Failed, with the part waiting to be retried
  (notices waiting after a failed attempt, the page's "to retry"), shown beside it;
- the scheduler's state as the page works it out (running, not started since a time, never run),
  in words with its time.

Only administrators open the Scheduled jobs page (jobs.views.require_admin).
"""

from django.utils.translation import gettext, pgettext, pgettext_lazy
from django.utils.translation import gettext_lazy as _

from core.dashboards import Figure, Part, Readers, Statement, register

from . import selectors

ADMINISTRATORS = Readers(roles=("admin",))


def _failed_jobs(user, today):
    failed = [row for row in selectors.job_rows() if row.failed]
    successes = [row.state.last_succeeded_at for row in failed if row.state.last_succeeded_at]
    return {"count": len(failed), "oldest": min(successes) if successes else None, "parts": {}}


def _listed_failed_jobs(response, part):
    return sum(job["outcome"] == "Failed" for job in response.context["jobs"])


def _failed_notices(user, today):
    counts = selectors.notice_counts()
    return {"count": counts["failed"], "parts": {"retrying": counts["retrying"]}}


def _listed_notices(response, part):
    return response.context["counts"]["retrying" if part == "retrying" else "failed"]


register(
    Figure(
        key="jobs.failed",
        label=_("Scheduled jobs that failed"),
        definition=_(
            "Scheduled jobs whose last run failed; the date is the oldest last success among them."
        ),
        group="now",
        roles=("admin",),
        url="jobs:overview",
        query=ADMINISTRATORS,
        measure=_failed_jobs,
        listed=_listed_failed_jobs,
        icon="arrow-counterclockwise",
        unit="job",
        tone="danger",
        status=pgettext_lazy("dashboard status", "Failed"),
        oldest_label=pgettext_lazy("dashboard date", "Oldest last success"),
        order=100,
    )
)

register(
    Figure(
        key="jobs.notices_failed",
        label=_("Email notices that failed"),
        definition=_(
            "Email notices with status Failed: every attempt to send them failed. Waiting "
            "to be retried counts the notices that failed an attempt and will be tried again."
        ),
        group="now",
        roles=("admin",),
        url="jobs:overview",
        query=ADMINISTRATORS,
        measure=_failed_notices,
        listed=_listed_notices,
        parts=(Part("retrying", _("Waiting to be retried"), {}),),
        icon="envelope",
        unit="notice",
        tone="danger",
        status=pgettext_lazy("dashboard status", "Failed"),
        order=200,
    )
)


def _scheduler(user, today):
    from django.urls import reverse

    state, latest = selectors.scheduler_status(selectors.job_rows())
    if state == "never":
        text, at = gettext("Never run on this deployment"), None
    elif state == "stale":
        text, at = pgettext("before a time", "Not started since"), latest
    else:
        text, at = pgettext("before a time", "Running; last started"), latest
    return {"text": text, "at": at, "alert": state != "running", "url": reverse("jobs:overview")}


register(
    Statement(
        key="jobs.scheduler",
        label=_("Scheduler"),
        definition=_(
            "Whether the scheduled jobs run, as the Scheduled jobs page works it out: "
            "running (a job started in the last 30 minutes), not started since a given time, or "
            "never run."
        ),
        group="risk",
        roles=("admin",),
        query=ADMINISTRATORS,
        measure=_scheduler,
        order=100,
    )
)
