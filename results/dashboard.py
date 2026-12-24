"""Independent review's figures on the staff dashboards (core.dashboards). Each counts its list
(results.review_views: REVIEW_QUEUE, RETURNED) for the filters its link carries.

- Waiting for your review: complete orders whose values the person neither entered nor changed,
  not on hold and not on a run waiting for acceptance, with the STAT part and the oldest time
  marked complete, opening the review queue (whose default filter is exactly those); needing the
  person now on every dashboard of a holder of the capability Can review and release results,
  whatever the role.
- Returned to you: orders returned to the person who entered or changed their values and not
  complete again, with the oldest return, opening Returned results filtered to them. Shown on
  the Technologist and Pathologist dashboards.

Waiting for your review counts through `measure`, from the same rows and filters, so that its
oldest time is waited_since's least, as the queue orders them (ruling RI-02): an order whose
completion is not recorded is the longest waiting and the figure then gives no oldest time,
where the frame's Min would skip it and name a later one.
"""

from django.db.models import Count, Min, Q
from django.utils.translation import gettext_lazy as _
from django.utils.translation import pgettext_lazy

from core.dashboards import Figure, Part, register

from . import pathology_dashboard  # noqa: F401
from .call_views import CRITICAL_RESULTS, CRITICAL_TITLE
from .permissions import REVIEW_CAPABILITY
from .review_selectors import UNRECORDED
from .review_views import RETURNED, REVIEW_QUEUE

STAT = Part("stat", _("STAT"), {"priority": "stat"})


def _waiting(user, today):
    """Count, STAT part and oldest time marked complete of the review queue as the person opens
    it (its default filter), in one aggregate query."""
    rows = REVIEW_QUEUE.filtered(user, {})
    stat = REVIEW_QUEUE.filtered(user, STAT.params)
    totals = rows.order_by().aggregate(
        count=Count("pk", distinct=True),
        stat=Count("pk", distinct=True, filter=Q(pk__in=stat.order_by().values("pk"))),
        oldest=Min("waited_since"),
    )
    oldest = None if totals["oldest"] == UNRECORDED else totals["oldest"]
    return {"count": totals["count"], "oldest": oldest, "parts": {"stat": totals["stat"]}}


register(
    Figure(
        key="results.waiting_for_review",
        label=_("Waiting for your review"),
        definition=_(
            "Complete orders with no hold, not waiting for a run's acceptance, that "
            "you are authorized to review and whose values you neither entered nor changed. "
            "STAT orders come first, then the longest waiting since completion."
        ),
        group="now",
        capability=REVIEW_CAPABILITY,
        url="results:review-queue",
        query=REVIEW_QUEUE,
        parts=(STAT,),
        measure=_waiting,
        oldest_label=pgettext_lazy("dashboard date", "Oldest marked complete"),
        icon="check2",
        unit="order",
        tone="hold",
        status=pgettext_lazy("dashboard status", "Waiting for review"),
        order=120,
    )
)

register(
    Figure(
        key="results.returned_to_you",
        label=_("Returned to you"),
        definition=_(
            "Orders a reviewer returned to you, the person who entered or changed their "
            "values, and not marked complete again."
        ),
        group="now",
        roles=("technologist", "pathologist"),
        url="results:returned",
        query=RETURNED,
        params={"entrant": "me"},
        oldest="returned_at",
        oldest_label=pgettext_lazy("dashboard date", "Oldest return"),
        icon="reply",
        unit="order",
        tone="warning",
        status=pgettext_lazy("dashboard status", "Returned"),
        order=130,
    )
)


register(
    Figure(
        key="results.critical_without_call",
        label=_(CRITICAL_TITLE),  # marked where it is declared
        definition=_("Current critical result revisions with no call recorded, oldest mark first."),
        group="risk",
        roles=("technologist", "pathologist", "supervisor"),
        url="results:critical-results",
        query=CRITICAL_RESULTS,
        oldest="changed_at",
        oldest_label=pgettext_lazy("dashboard date", "Oldest marked critical"),
        icon="telephone",
        unit="result",
        tone="danger",
        status=pgettext_lazy("dashboard status", "No call recorded"),
        order=100,
    )
)
