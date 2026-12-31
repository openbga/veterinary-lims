"""Sentences about animals that hold links, for templates shown in two languages (core.language):
the notice over a form that names who holds an identifier is translated on the animal's own forms
and in English on Receive accession.

  {% load animal_words %}
  {% held_by holder %}   the active language's sentence; set it with {% language %} on the page
"""

from django import template

from animals import wording

register = template.Library()


@register.simple_tag
def held_by(holder):
    return wording.held_by(holder)
