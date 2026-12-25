"""Which language each part of a page is in, for screen readers (core.language).

While a person's language is not English, the frame is translated but most of a page's content is
not yet: the content says it is English, and each translated part inside it says it is in the
person's language. In English both say nothing, and the page's own lang attribute covers them.

  {% load interface_language %}
  <main{% content_lang %}>                 lang="en" while another language is active
  <div{% content_lang ltr=True %}>         also dir="ltr" while it is written right to left
  <p class="vr-form-note"{% frame_lang %}>   lang="<code>" of the active language, if not English
  {{ reference|in_order }}                 an identifier in a translated sentence
  <li>{% error_prefix %}{{ error }}</li>   "Error:" before a field's message, in the active language
"""

from django import template
from django.utils import translation
from django.utils.html import format_html

register = template.Library()


def frame_code():
    """The active language's code while it is not English, else None: for a translated part to
    name its language inside content that is still English (the components in core/templatetags/
    ui.py use it too)."""
    code = translation.get_language() or "en"
    return None if code.split("-")[0] == "en" else code


_active = frame_code


@register.filter
def in_order(value):
    """An identifier passed to a translated sentence, set apart so that right to left keeps its
    groups in order (.vr-id-text in app.css)."""
    return format_html('<span class="vr-id-text">{}</span>', value)


@register.simple_tag
def content_lang(ltr=False):
    """` lang="en"` on content that is not translated yet, while another language is active.

    With ltr, English text set apart from the mirrored layout (the Help panel's article) also reads
    left to right, so its punctuation stays at the end of each sentence in Arabic and Urdu.
    """
    if not _active():
        return ""
    if ltr and translation.get_language_bidi():
        return format_html(' lang="{}" dir="{}"', "en", "ltr")
    return format_html(' lang="{}"', "en")


@register.simple_tag
def frame_language():
    """The active language's code while it is not English, else "": for a component's lang
    parameter ({% frame_language as code %})."""
    return _active() or ""


@register.simple_tag
def frame_lang():
    """` lang="<code>"` on a translated part inside English content, while it is not English."""
    code = _active()
    return format_html(' lang="{}"', code) if code else ""


@register.simple_tag
def error_prefix():
    """The word "Error:" that app.css draws before each message under a field, so it is not told by
    its colour alone. The word is the frame's and the message may be the page's, in English, so the
    word names its own language. It is drawn from the attribute (generated content): the message's
    text stays the message."""
    return format_html(
        '<span class="vr-error-prefix" data-vr-label="{}"{}></span>',
        translation.gettext("Error:"),
        frame_lang(),
    )
