"""A portal account's own report email preference."""

from django import forms
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import transaction
from django.shortcuts import redirect, render
from django.utils.translation import gettext
from django.utils.translation import gettext_lazy as _
from django.views.decorators.http import require_http_methods

from clients.portal import client_required
from core.concurrency import one_reading, protect_form, reading_account
from core.forms import StyledForm

from . import notice_preferences, notices


class NoticePreferenceForm(StyledForm, forms.Form):
    enabled = forms.BooleanField(
        label=_("Email me when a report is ready"),
        required=False,
        help_text=_(
            "Get a portal link when a report you can read is released or amended. "
            "For shared reports, the email leaves out the client reference."
        ),
    )


@transaction.non_atomic_requests
@client_required
@require_http_methods(["GET", "POST"])
def preferences(request):
    """The signed-in portal account's report notices. No account id is accepted from the form."""
    with one_reading():
        choice = notice_preferences.preference(reading_account(request))
        form = NoticePreferenceForm(
            request.POST if request.method == "POST" else None,
            initial={"enabled": choice.enabled},
        )
        protect_form(form, choice)
    if request.method == "POST" and form.is_valid():
        try:
            choice = notice_preferences.save(
                actor=request.user,
                enabled=form.cleaned_data["enabled"],
                expected_state=form.cleaned_data["original_state"],
            )
        except ValidationError as exc:
            form.add_error(None, exc)
        else:
            messages.success(
                request,
                gettext("Report emails turned on for this account.")
                if choice.enabled
                else gettext("Report emails turned off for this account."),
            )
            return redirect("portal:home")
    return render(
        request,
        "reports/portal/preferences.html",
        {
            "page_title": gettext("Preferences"),
            "form": form,
            "mail_enabled": notices.mail_enabled(),
        },
    )
