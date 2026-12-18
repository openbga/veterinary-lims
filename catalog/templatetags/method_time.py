"""{% load method_time %}: instants of the method register as staff read them.

{{ evidence.recorded_at|instant }}   "2025-11-02 01:30:15 -04:00"

In the laboratory's zone (settings.TIME_ZONE), with the seconds and the numeric offset, so two
instants that read alike on the clock (the repeated hour when clocks turn back) are told apart.
Django's "O" format writes nothing for a time in a repeated hour; Python's conversion
resolves it.
"""

from zoneinfo import ZoneInfo

from django import template
from django.conf import settings

register = template.Library()


@register.filter
def instant(moment):
    if not moment:
        return ""
    local = moment.astimezone(ZoneInfo(settings.TIME_ZONE))
    offset = local.strftime("%z")
    return f"{local:%Y-%m-%d %H:%M:%S} {offset[:3]}:{offset[3:]}"
