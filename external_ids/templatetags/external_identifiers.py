"""Template filters of the identifier pages."""

from django import template
from django.templatetags.tz import do_timezone

from accessions.days import laboratory_zone

register = template.Library()


@register.filter
def lab_zone(moment):
    """`moment` (an aware datetime) in the laboratory's zone from the settings, whatever zone is
    active on the thread, and kept in it by the date filter that follows (rules-from-reviews 13)."""
    if moment in (None, ""):
        return moment
    return do_timezone(moment, laboratory_zone())
