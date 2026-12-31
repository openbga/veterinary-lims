"""What a referral's page and forms call its order, in the person's language (core.language). Names,
codes and numbers stay as recorded, each set apart so that it keeps its order right to left."""

from django.utils.html import format_html
from django.utils.translation import gettext

from core.templatetags.interface_language import in_order
from runs.wording import apart, isolated, specimen_name, specimen_text


def order_name(order):
    """The order's test and its specimen."""
    text = gettext("{test} on {specimen}")
    return format_html(text, test=apart(order.test_name), specimen=specimen_name(order.specimen))


def order_code(order):
    """The same with the test's code."""
    text = gettext("{test} on {specimen}")
    return format_html(text, test=in_order(order.test_code), specimen=specimen_name(order.specimen))


def order_text(order):
    """order_name as plain text, for a tab's title."""
    text = gettext("{test} on {specimen}")
    return text.format(test=isolated(order.test_name), specimen=specimen_text(order.specimen))
