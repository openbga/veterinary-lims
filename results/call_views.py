"""The staff queue and accession call log. Each page and its permissions share one reading."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import OperationalError, transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext, gettext_noop, pgettext_lazy
from django.views.decorators.cache import never_cache

from accessions.days import laboratory_zone
from accessions.models import Accession
from accessions.specimens import is_conflict
from accounts.roles import require_staff
from core.concurrency import one_reading, reading_account
from core.forms import SearchFilter
from core.lab_profile_views import menu_reading
from core.lists import ListQuery, list_response

from . import calls, display
from .call_forms import CallForm
from .call_selectors import call_history, component_of, offered_revisions, uncalled_results
from .models import Flag, ResultCall
from .permissions import can_enter, require_entrant
from .services import CONFLICT

# Worded in the reader's language by the page and by the dashboard (results.dashboard).
CRITICAL_TITLE = gettext_noop("Critical results without a call")
# Which critical limit a result crossed, as the translated page names it (core.language). The call
# log, still in English, shows the model's own labels.
CRITICAL_NAMES = {
    Flag.LOW: pgettext_lazy("critical result", "Low"),
    Flag.HIGH: pgettext_lazy("critical result", "High"),
}
CRITICAL_RESULTS = ListQuery(
    rows=uncalled_results,
    form_class=SearchFilter,
    search_fields=(
        "order__accession__number",
        "order__specimen__code",
        "order__test_revision__content__test__code",
        "order__test_revision__content__test__name",
        "component__code",
    ),
)


def _worded(rows):
    """The critical results `rows`, each with critical_name."""
    for row in rows:
        row.critical_name = CRITICAL_NAMES[row.critical_flag]
    return rows


@transaction.non_atomic_requests
@login_required
@never_cache
def critical_results(request):
    with one_reading(), timezone.override(laboratory_zone()):
        reader = reading_account(request)
        CRITICAL_RESULTS.require_reader(reader)
        return list_response(
            request,
            **CRITICAL_RESULTS.list_kwargs(reader),
            columns={
                "accession": "order__accession__number",
                "specimen": "order__specimen__code",
                "marked": "changed_at",
            },
            default_sort="marked",
            template="results/critical_results.html",
            title=gettext(CRITICAL_TITLE),
            placeholder=gettext("Accession, specimen, test or component code"),
            page_rows=_worded,
            extra={"can_enter": can_enter(reader), **menu_reading(request, reader)},
        )


def _crumbs(accession, action=None):
    crumbs = [
        ("Accessions", reverse("accessions:list")),
        (accession.number, reverse("accessions:detail", args=[accession.pk])),
        ("Call log", reverse("results:call-log", args=[accession.pk]) if action else None),
    ]
    if action:
        crumbs.append((action, None))
    return crumbs


def _row(revision):
    return {
        "revision": revision,
        "component": component_of(revision.result),
        "order": revision.result.order,
        "critical": display.critical_label(revision),
        "value": display.value_label(revision),
        "note": display.judgement_note(revision),
    }


@transaction.non_atomic_requests
@login_required
@never_cache
def call_log(request, pk):
    with one_reading(), timezone.override(laboratory_zone()):
        reader = reading_account(request)
        require_staff(reader)
        accession = get_object_or_404(Accession, pk=pk)
        enters = can_enter(reader)
        menu = menu_reading(request, reader)
        history = []
        for call in call_history(accession):
            current = not call.withdrawn and not hasattr(call, "replacement")
            history.append(
                {
                    "call": call,
                    "lines": [_row(line.revision) for line in call.lines.all()],
                    "can_correct": enters
                    and current
                    and not accession.is_cancelled
                    and calls.can_correct(reader, call, roles=menu["user_roles"]),
                }
            )
        return render(
            request,
            "results/call_log.html",
            {
                "page_title": "Call log",
                "crumbs": _crumbs(accession),
                "accession": accession,
                "history": history,
                "can_enter": enters,
                "available": offered_revisions(accession).exists(),
                "pending": uncalled_results(reader).filter(order__accession=accession),
                **menu,
            },
        )


def _form_reading(request, pk, call_id):
    reader = reading_account(request)
    require_entrant(reader)
    accession = get_object_or_404(Accession, pk=pk)
    previous = None
    blocked = calls.CANCELLED if accession.is_cancelled else ""
    if call_id is not None:
        previous = get_object_or_404(
            ResultCall.objects.select_related("replacement", "caller"),
            pk=call_id,
            accession=accession,
        )
        if not calls.can_correct(reader, previous):
            raise PermissionDenied
        if previous.withdrawn or hasattr(previous, "replacement"):
            blocked = calls.CORRECTED
    revisions = offered_revisions(accession, previous)
    if not blocked and not revisions:
        blocked = "There are no results to record a call about."
    form = CallForm(
        request.POST if request.method == "POST" else None,
        reader=reader,
        accession=accession,
        revisions=revisions,
        previous=previous,
    )
    return reader, accession, previous, form, blocked


@transaction.non_atomic_requests
@login_required
@never_cache
def call_form(request, pk, call_id=None):
    url = reverse("results:call-log", args=[pk])
    refused = None
    if request.method == "POST":
        with one_reading(), timezone.override(laboratory_zone()):
            reader, accession, previous, form, blocked = _form_reading(request, pk, call_id)
            valid = not blocked and form.is_valid()
        if valid:
            try:
                saved = calls.record_call(
                    actor=reader, accession_id=pk, replaces_id=call_id, **form.values()
                )
            except ValidationError as error:
                refused = error
            except OperationalError as error:
                if not is_conflict(error):
                    raise
                refused = ValidationError(CONFLICT)
            else:
                if saved.withdrawn:
                    messages.success(request, "Call withdrawn.")
                else:
                    messages.success(request, "Call corrected." if previous else "Call recorded.")
                return redirect(url)
    with one_reading(), timezone.override(laboratory_zone()):
        reader, accession, previous, form, blocked = _form_reading(request, pk, call_id)
        if blocked:
            messages.error(request, blocked)
            return redirect(url)
        if form.is_bound:
            form.is_valid()
            if refused:
                for field, errors in getattr(
                    refused, "message_dict", {None: refused.messages}
                ).items():
                    if field not in form.errors:
                        form.add_error(field if field in form.fields else None, errors)
        title = "Correct call" if previous else "Record call"
        return render(
            request,
            "results/call_form.html",
            {
                "page_title": title,
                "submit_label": "Save correction" if previous else title,
                "form": form,
                "accession": accession,
                "caller": previous.caller if previous else reader,
                "previous": previous,
                "crumbs": _crumbs(accession, title),
                "cancel_url": url,
                "keep": "results-correct-call" if previous else "results-record-call",
                "keep_id": call_id or pk,
                **menu_reading(request, reader),
            },
        )
