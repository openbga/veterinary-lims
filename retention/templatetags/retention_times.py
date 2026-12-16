"""Retention records show the laboratory clock and its offset at the stored instant."""

from django import template

from accessions.days import laboratory_zone

register = template.Library()


@register.inclusion_tag("retention/_time.html")
def retention_time(value):
    # A zone abbreviation may be the same on both sides of a repeated hour.
    local = value.astimezone(laboratory_zone())
    return {"instant": local.isoformat(), "label": local.isoformat(sep=" ", timespec="seconds")}
