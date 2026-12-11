"""The laboratory's day: every date an accession decides by (the numbering year, a collection not
after the day of receipt, a day that has not come yet) is read in the laboratory's time zone
(settings.TIME_ZONE), named explicitly, never in whatever zone the thread has active."""

import datetime
from zoneinfo import ZoneInfo

from django.conf import settings
from django.utils import timezone


def laboratory_zone():
    return ZoneInfo(settings.TIME_ZONE)


def laboratory_date(moment):
    """The laboratory's date at `moment` (an aware datetime)."""
    return moment.astimezone(laboratory_zone()).date()


def laboratory_today():
    return laboratory_date(timezone.now())


def day_start(day):
    """The instant the laboratory's day `day` (a date) begins."""
    return datetime.datetime.combine(day, datetime.time(), tzinfo=laboratory_zone())


def within_days(queryset, path, first=None, last=None):
    """`queryset` narrowed to rows whose instant at `path` falls on the laboratory's days from
    `first` to `last` (dates, either None), whatever zone the request has active."""
    if first:
        queryset = queryset.filter(**{f"{path}__gte": day_start(first)})
    if last and last < datetime.date.max:
        # The last representable day has no next day: every instant is on or before it.
        queryset = queryset.filter(**{f"{path}__lt": day_start(last + datetime.timedelta(days=1))})
    return queryset
