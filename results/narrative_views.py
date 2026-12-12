"""A pathologist can only read, create and retire their own reusable wording."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import OperationalError, transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.template.defaultfilters import linebreaksbr
from django.urls import reverse
from django.views.decorators.cache import never_cache

from accessions.specimens import is_conflict
from accounts.roles import require_role
from core.concurrency import one_reading, reading_account
from core.forms import SearchFilter
from core.lab_profile_views import menu_reading
from core.lists import ListQuery, list_response

from .narrative_forms import SnippetForm
from .narrative_snippets import STALE, personal_snippets, save_snippet, versions
from .services import CONFLICT

TITLE = "My snippets"
SNIPPETS = ListQuery(
    roles=("pathologist",),
    rows=personal_snippets,
    form_class=SearchFilter,
    search_fields=("title", "text"),
)


@transaction.non_atomic_requests
@login_required
@never_cache
def snippet_list(request):
    with one_reading():
        reader = reading_account(request)
        SNIPPETS.require_reader(reader)
        return list_response(
            request,
            **SNIPPETS.list_kwargs(reader),
            columns={"title": "title", "changed": "recorded_at"},
            default_sort="title",
            template="results/snippet_list.html",
            title=TITLE,
            placeholder="Title or snippet text",
            extra=menu_reading(request, reader),
        )


def _crumbs(title):
    return [(TITLE, reverse("results:snippets")), (title, None)]


@transaction.non_atomic_requests
@login_required
@never_cache
def snippet_detail(request, pk):
    with one_reading():
        reader = reading_account(request)
        original = get_object_or_404(versions(reader), pk=pk)
        history = list(versions(reader).filter(series=original.series).order_by("number"))
        latest = history[-1]
        history[0].detail = linebreaksbr(history[0].text)
        for before, after in zip(history, history[1:], strict=False):
            after.changes = [
                (label, linebreaksbr(getattr(before, key)), linebreaksbr(getattr(after, key)))
                for key, label in (("title", "Title"), ("text", "Snippet text"))
                if getattr(before, key) != getattr(after, key)
            ]
        return render(
            request,
            "results/snippet_detail.html",
            {
                "page_title": latest.title,
                "snippet": latest,
                "history": history,
                "crumbs": _crumbs(latest.title),
                **menu_reading(request, reader),
            },
        )


def _reading(request, pk, retire):
    reader = reading_account(request)
    require_role(reader, "pathologist")
    previous = get_object_or_404(versions(reader), pk=pk) if pk is not None else None
    form = SnippetForm(
        request.POST if request.method == "POST" else None, previous=previous, retire=retire
    )
    return reader, previous, form


@transaction.non_atomic_requests
@login_required
@never_cache
def snippet_form(request, pk=None, retire=False):
    back = reverse("results:snippet", args=[pk]) if pk is not None else reverse("results:snippets")
    refused = None
    if request.method == "POST":
        with one_reading():
            reader, previous, form = _reading(request, pk, retire)
            valid = form.is_valid()
        if valid:
            try:
                saved = save_snippet(
                    actor=reader, previous_id=pk, retire=retire, **form.cleaned_data
                )
            except ValidationError as exc:
                refused = exc
            except OperationalError as exc:
                if not is_conflict(exc):
                    raise
                refused = ValidationError(CONFLICT)
            else:
                messages.success(request, "Snippet retired." if retire else "Snippet saved.")
                return redirect("results:snippet", pk=saved.pk)
    with one_reading():
        reader, previous, form = _reading(request, pk, retire)
        current_url = ""
        if previous:
            latest = personal_snippets(reader).get(series=previous.series)
            if latest.retired or latest.pk != previous.pk:
                current_url = reverse("results:snippet", args=[latest.pk])
                if not form.is_bound:
                    messages.error(request, STALE)
                    return redirect(current_url)
                refused = ValidationError(STALE)
        if refused:
            form.is_valid()
            form.add_error(None, refused)
        title = (
            "Retire snippet" if retire else f"Edit {previous.title}" if previous else "New snippet"
        )
        return render(
            request,
            "results/snippet_form.html",
            {
                "page_title": title,
                "form": form,
                "previous": previous,
                "current_url": current_url,
                "retire": retire,
                "submit_label": "Retire snippet"
                if retire
                else "Save changes"
                if pk
                else "Create snippet",
                "crumbs": _crumbs(title),
                "cancel_url": back,
                **menu_reading(request, reader),
            },
        )
