"""The first day represents a calendar month in the laboratory's zone."""

from datetime import date, timedelta

WHOLE_MONTHS = 12


def following(first):
    return (first + timedelta(days=32)).replace(day=1)


def previous(first):
    return (first - timedelta(days=1)).replace(day=1)


def window(today):
    months = [today.replace(day=1)]
    for _ in range(WHOLE_MONTHS):
        months.append(previous(months[-1]))
    return months[::-1]


def month_key(first):
    return first.isoformat()[:7]


def parse_month(value):
    first = date.fromisoformat(f"{value}-01")
    if value != month_key(first):
        raise ValueError("Use the month shown on the indicators page.")
    return first
