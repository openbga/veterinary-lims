"""The order of the History panels (core.history): each signed-in person chooses Newest first or
Oldest first for every record page they open. It changes nothing but their own presentation, so
it asks for no role, and it never names an account: it is always the requesting person's own.

The panel's Order select posts here. With JavaScript the page has already reordered itself and
posts in the background (X-Requested-With: fetch), answered 204; without it the form's Show button
posts and the person returns to the page they came from, at its History panel.
"""

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import DatabaseError
from django.http import HttpResponse, HttpResponseBadRequest
from django.shortcuts import redirect
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import pgettext_lazy
from django.views.decorators.http import require_POST

from core import history, preferences

NOT_SAVED = "The order of the history could not be saved. Try again."


class HistoryOrderForm(forms.Form):
    order = forms.ChoiceField(
        label=pgettext_lazy("history", "Order"),
        choices=history.ORDERS_SHOWN,
        error_messages={"invalid_choice": "Choose Newest first or Oldest first."},
    )
    next = forms.CharField(required=False, widget=forms.HiddenInput)


def _back(request, address):
    """The page the form was posted from (this site only), else the person's home."""
    if address and url_has_allowed_host_and_scheme(
        address, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    ):
        return address
    return reverse("portal:home" if getattr(request.user, "client_id", None) else "dashboard")


@login_required
@require_POST
def history_order(request):
    """POST order=newest|oldest: save the requesting person's order of the History panels."""
    form = HistoryOrderForm(request.POST)
    background = request.headers.get("X-Requested-With") == "fetch"
    if not form.is_valid():
        if background:
            return HttpResponseBadRequest("Choose Newest first or Oldest first.")
        messages.error(request, "Choose Newest first or Oldest first.")
        return redirect(_back(request, request.POST.get("next")))
    oldest = form.cleaned_data["order"] == history.OLDEST
    try:
        preferences.save(request, history.ORDER_KEY, history.OLDEST if oldest else None)
    except ValueError, DatabaseError:
        if background:
            return HttpResponseBadRequest(NOT_SAVED)
        messages.error(request, NOT_SAVED)
    if background:
        return HttpResponse(status=204)
    return redirect(_back(request, form.cleaned_data["next"]))
