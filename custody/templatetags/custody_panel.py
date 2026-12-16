"""An accession discloses a legal-case designation only when its panel is actually shown."""

from django import template
from django.urls import reverse

from core import access
from core.models import AccessKind
from custody.chain import local_time

register = template.Library()
register.filter("custody_time", local_time)


@register.simple_tag(takes_context=True)
def custody_link(context, case):
    access.note(context["request"], AccessKind.RECORD, target=case)
    return reverse("custody:detail", args=[case.pk])
