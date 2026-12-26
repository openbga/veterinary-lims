"""When a dated obligation falls due: the one rule behind every due pill ({% due_pill %}).

Use it for every dated obligation a page shows (a follow-up date, a response or resolution
target). Dates are compared in the laboratory's time zone (settings.TIME_ZONE).
"""

from datetime import date, datetime, timedelta

from django.utils import timezone
from django.utils.translation import pgettext

TONES = {"overdue": "danger", "soon": "warning", "ok": "success", "none": "neutral"}


def due_state(due, today=None, soon_days=30, now=None):
    """('overdue'|'soon'|'ok'|'none', label), the label in the active language for the two states a
    pill shows ({% due_pill %} asks for English on a page that is not translated).

    A date is due through that day and overdue after it. A date and time (a response target) is
    overdue once that moment has passed; its days are counted in laboratory dates."""
    now = now or timezone.now()
    today = today or timezone.localdate(now)
    if due is None:
        return "none", "Not scheduled"
    if isinstance(due, datetime):
        if due < now:
            days = (today - timezone.localdate(due)).days
            return "overdue", _overdue(days) if days else pgettext("due pill", "Overdue")
        due = timezone.localdate(due)
    elif not isinstance(due, date):
        raise TypeError(f"due_state needs a date or datetime, not {type(due).__name__}")
    if due < today:
        return "overdue", _overdue((today - due).days)
    if due <= today + timedelta(days=soon_days):
        if due == today:
            return "soon", pgettext("due pill", "Due today")
        return "soon", pgettext("due pill", "Due in %(days)d d") % {"days": (due - today).days}
    return "ok", "Scheduled"


def _overdue(days):
    return pgettext("due pill", "Overdue %(days)d d") % {"days": days}


def urgency(due, today=None, now=None):
    """'overdue', 'today' or '': the urgency edge of a queue row (docs/ui-standards.md section 5,
    rule 11), by the same rule as the row's due pill ({% due_pill soon_days=0 %})."""
    kind, _label = due_state(due, today=today, soon_days=0, now=now)
    return {"overdue": "overdue", "soon": "today"}.get(kind, "")
