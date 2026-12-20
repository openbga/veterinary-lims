"""The Language page: each signed-in person chooses the language of their own interface
(core.language). Staff and client portal accounts alike reach it from the user menu; it changes
nothing but their own presentation, so it asks for no role."""

from django import forms
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import DatabaseError
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import translation
from django.utils.html import format_html
from django.utils.translation import gettext, gettext_lazy

from . import language


def _choices():
    """Each language named in its own words, marked as that language for screen readers."""
    return [
        (code, format_html('<span lang="{}">{}</span>', code, name))
        for code, name in settings.LANGUAGES
    ]


class LanguageForm(forms.Form):
    language = forms.ChoiceField(
        choices=_choices,
        widget=forms.RadioSelect(attrs={"class": "form-check-input"}),
        label=gettext_lazy("Language"),
        help_text=gettext_lazy(
            "Menus and the parts of the application translated so far are shown in this language. "
            "Text not yet translated stays in English."
        ),
        error_messages={"invalid_choice": gettext_lazy("Choose one of the listed languages.")},
    )


@login_required
def language_page(request):
    """GET: the person's language, English when they have not chosen. POST: save the choice and
    return to the dashboard (staff) or the portal's home (client accounts), in that language."""
    current = language.chosen(request) or language.DEFAULT
    form = LanguageForm(request.POST or None, initial={"language": current})
    if request.method == "POST" and form.is_valid():
        code = form.cleaned_data["language"]
        try:
            language.save(request, code)
        except ValueError, DatabaseError:
            form.add_error(None, gettext("The language could not be saved. Try again."))
        else:
            # The message is read on the next page, which is already in the new language.
            with translation.override(code):
                messages.success(request, gettext("Language saved."))
            return redirect(_home(request))
    return render(
        request,
        "core/language_form.html",
        {"page_title": gettext("Language"), "form": form, "cancel_url": _home(request)},
    )


def _home(request):
    return reverse("portal:home" if request.user.client_id else "dashboard")
