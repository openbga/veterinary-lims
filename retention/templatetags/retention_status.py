"""The status a specimen shows when it has no current date and cannot be reviewed now."""

from django import template

from retention.selectors import REFUSALS

register = template.Library()


@register.filter
def refusal_status(refusal):
    return REFUSALS[refusal].status
