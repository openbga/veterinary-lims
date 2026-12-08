"""The laboratory's day: every date an accession decides by (the numbering year, a collection not
after the day of receipt, a day that has not come yet) is read in the laboratory's time zone
(settings.TIME_ZONE), named explicitly, never in whatever zone the thread has active."""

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
