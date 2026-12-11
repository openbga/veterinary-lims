"""Receipt outcomes for the Laboratory supervisor dashboard (core.dashboards.Panel): how receipt is
going, month by month, in the laboratory's calendar months (accessions.days).

For the current month to date and the previous whole month: specimens decided (the workload), and
specimens rejected and accepted with a deviation, each as a count and as a share of those decided
to one decimal place, with the five rejection reasons most used and their counts. Under it the
last twelve whole months as a table, whose rejected shares the panel also draws as a line.

A specimen counts in the month of its current decision (`decided_at`, which a correction moves only
when it changes the decision), so a corrected decision counts once, in the month of the
correction. Specimens of cancelled accessions count; derived specimens have no receipt decision
and never count (specimen_selectors.received_specimens). A month with none decided shows no
share. Counted on request from the indexed decision times (migration 0040), in two queries.

Every count opens the Specimens list (accessions.specimen_list) filtered to those decision dates,
that decision and, for a reason, that reason: the list shows the same number.

What these records support: ASVCP Guidelines (version 3.0, 2019) Section 2, Table 2 (workload and
suboptimal samples counted at least monthly); AAVLD Requirements (2018-07) §4.12.2 g (changes in
the volume and type of work as an input to management review); ISO/IEC 17025:2017 §8.9.2 h. The
figures show what is recorded; they do not make a laboratory meet these texts. The laboratory sets
its own targets for the shares; none is shown.
"""

import datetime
from decimal import ROUND_HALF_UP, Decimal
from urllib.parse import urlencode

from django.db.models import Count, Q
from django.db.models.functions import TruncMonth
from django.urls import reverse

from ..days import day_start, laboratory_zone
from ..specimen_models import Decision
from ..specimen_selectors import received_specimens

MONTHS = 12  # whole months in the table
TOP_REASONS = 5


def _month_start(day):
    return day.replace(day=1)


def _previous_month(first):
    return _month_start(first - datetime.timedelta(days=1))


def _month_end(first):
    following = _month_start(first + datetime.timedelta(days=32))
    return following - datetime.timedelta(days=1)


def _share(part, whole):
    if not whole:
        return None
    return (Decimal(part) * 100 / Decimal(whole)).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)


def _link(first, last, **params):
    query = {"decided_from": first.isoformat(), "decided_to": last.isoformat(), **params}
    return f"{reverse('accessions:specimen-list')}?{urlencode(query)}"


def _month(first, last, counts, reasons):
    decided = counts.get("decided", 0)
    rejected = counts.get("rejected", 0)
    deviation = counts.get("deviation", 0)
    return {
        "first": first,
        "last": last,
        "decided": decided,
        "decided_url": _link(first, last),
        "rejected": rejected,
        "rejected_share": _share(rejected, decided),
        "rejected_url": _link(first, last, decision=Decision.REJECTED),
        "deviation": deviation,
        "deviation_share": _share(deviation, decided),
        "deviation_url": _link(first, last, decision=Decision.DEVIATION),
        "reasons": [
            {
                "label": label,
                "count": count,
                "url": _link(first, last, decision=Decision.REJECTED, reason=pk),
            }
            for pk, label, count in reasons
        ],
    }


def receipt_outcomes(user, today):
    """The panel's data (core.dashboards.Panel): {"count", "current", "previous", "months",
    "chart"}; `count` is the specimens decided this month and last."""
    current_first = _month_start(today)
    previous_first = _previous_month(current_first)
    oldest_first = current_first
    for _ in range(MONTHS):
        oldest_first = _previous_month(oldest_first)
    decided = received_specimens().exclude(decision=Decision.PENDING)
    since = decided.filter(decided_at__gte=day_start(oldest_first))
    by_month = {
        row["month"].date() if hasattr(row["month"], "date") else row["month"]: row
        for row in since.annotate(month=TruncMonth("decided_at", tzinfo=laboratory_zone()))
        .order_by()
        .values("month")
        .annotate(
            decided=Count("pk"),
            rejected=Count("pk", filter=Q(decision=Decision.REJECTED)),
            deviation=Count("pk", filter=Q(decision=Decision.DEVIATION)),
        )
    }
    reasons = {current_first: [], previous_first: []}
    for row in (
        decided.filter(decision=Decision.REJECTED, decided_at__gte=day_start(previous_first))
        .annotate(month=TruncMonth("decided_at", tzinfo=laboratory_zone()))
        .order_by()
        .values("month", "rejection_reason_id", "rejection_reason__label")
        .annotate(count=Count("pk"))
    ):
        month = row["month"].date() if hasattr(row["month"], "date") else row["month"]
        if month in reasons:
            reasons[month].append(
                (row["rejection_reason_id"], row["rejection_reason__label"], row["count"])
            )
    for month, rows in reasons.items():
        rows.sort(key=lambda reason: (-reason[2], reason[1], reason[0]))
        reasons[month] = rows[:TOP_REASONS]

    current = _month(current_first, today, by_month.get(current_first, {}), reasons[current_first])
    previous = _month(
        previous_first,
        _month_end(previous_first),
        by_month.get(previous_first, {}),
        reasons[previous_first],
    )
    months = []
    first = previous_first
    for _ in range(MONTHS):
        months.append(_month(first, _month_end(first), by_month.get(first, {}), []))
        first = _previous_month(first)
    months.reverse()  # oldest first, as the line reads
    return {
        "count": current["decided"] + previous["decided"],
        "current": current,
        "previous": previous,
        "months": months,
        "chart": _chart(months),
    }


# The rejected share drawn as a line from the table's own values (no second reading).
WIDTH, HEIGHT, PAD = 600, 160, 24


def _chart(months):
    shares = [month["rejected_share"] for month in months]
    known = [share for share in shares if share is not None]
    if not known:
        return None
    top = max(Decimal(10), max(known))
    step = (WIDTH - 2 * PAD) / (len(months) - 1)
    segments, current, points = [], [], []
    for index, (month, share) in enumerate(zip(months, shares, strict=True)):
        if share is None:  # a month with none decided: a gap in the line
            if current:
                segments.append(current)
            current = []
            continue
        x = PAD + index * step
        y = HEIGHT - PAD - float(share / top) * (HEIGHT - 2 * PAD)
        point = {"x": round(x, 1), "y": round(y, 1), "share": share, "month": month["first"]}
        current.append(point)
        points.append(point)
    if current:
        segments.append(current)
    return {
        "width": WIDTH,
        "height": HEIGHT,
        "baseline": HEIGHT - PAD,
        "right": WIDTH - PAD,
        "top": top,
        "pad": PAD,
        "lines": [" ".join(f"{p['x']},{p['y']}" for p in segment) for segment in segments],
        "points": points,
    }


def outcome_links(data):
    """Every (url, count) the panel shows, for the count = list check."""
    links = []
    for month in (data["current"], data["previous"], *data["months"]):
        links += [
            (month["decided_url"], month["decided"]),
            (month["rejected_url"], month["rejected"]),
            (month["deviation_url"], month["deviation"]),
        ]
        links += [(reason["url"], reason["count"]) for reason in month["reasons"]]
    return links
