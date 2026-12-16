"""Assistant activity for administrators: every approval, refusal, renewal, ended connection and
call, newest first, filtered by person, assistant and date, and its export as CSV. The records
carry no content of a request or of an answer, so neither does the page or the file."""

import csv
import io
import unicodedata
from datetime import datetime, time, timedelta

from django import forms
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.http import HttpResponseBadRequest
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.http import require_GET

from accounts.roles import require_role
from attachments.downloads import file_response
from core.concurrency import one_reading, reading_account
from core.forms import SearchFilter
from core.grids import GridRequest, active_filters, shown

from .models import Activity, Disclosure

EXPORT_LIMIT = 50_000
CSV_COLUMNS = (
    "Time",
    "Account",
    "Account kind",
    "Assistant",
    "Connection",
    "Event",
    "Asked for",
    "Record opened",
    "Rows returned",
    "Classes returned",
    "Outcome",
    "Ended by",
    "Request ID",
)


class ActivityFilter(SearchFilter):
    person = forms.CharField(required=False, max_length=150, label="Person (username)")
    assistant = forms.CharField(required=False, max_length=120, label="Assistant")
    action = forms.ChoiceField(
        required=False, choices=[("", "Any event"), *Activity.Action.choices], label="Event"
    )
    outcome = forms.ChoiceField(
        required=False, choices=[("", "Any outcome"), *Activity.Outcome.choices], label="Outcome"
    )
    date_from = forms.DateField(
        required=False, label="From", widget=forms.DateInput(attrs={"type": "date"})
    )
    date_to = forms.DateField(
        required=False, label="To", widget=forms.DateInput(attrs={"type": "date"})
    )
    date_ranges = ("date",)


def _day_start(day):
    return timezone.make_aware(datetime.combine(day, time.min))


def _rows(cleaned):
    rows = Activity.objects.select_related("account", "actor")
    if person := cleaned.get("person", "").strip():
        rows = rows.filter(account__username__iexact=person)
    if assistant := cleaned.get("assistant", "").strip():
        rows = rows.filter(client_name__icontains=assistant)
    if action := cleaned.get("action"):
        rows = rows.filter(action=action)
    if outcome := cleaned.get("outcome"):
        rows = rows.filter(outcome=outcome)
    if start := cleaned.get("date_from"):
        rows = rows.filter(occurred_at__gte=_day_start(start))
    if end := cleaned.get("date_to"):
        rows = rows.filter(occurred_at__lt=_day_start(end) + timedelta(days=1))
    return rows


def _spreadsheet_cell(value):
    """Text a spreadsheet would read as a formula starts with an apostrophe."""
    if not isinstance(value, str) or not value:
        return value
    visible = value.lstrip()
    leading = value[: len(value) - len(visible) + 1]
    if (
        value.startswith("'")
        or visible.startswith(("=", "+", "-", "@", "＝", "＋", "－", "＠"))
        or any(unicodedata.category(character) in {"Cc", "Cf"} for character in leading)
    ):
        return "'" + value
    return value


def _record(row):
    """The record a look-up opened, by its kind and id: never what was searched for."""
    return f"{row.object_type} {row.object_id}" if row.object_type else ""


def _classes(row):
    return ", ".join(
        Disclosure(key).label if key in Disclosure.values else key for key in row.classes
    )


def _ended_by(row):
    if row.action != Activity.Action.ENDED:
        return ""
    return row.actor.get_username() if row.actor_id else "Limits or the server"


def _export(rows):
    output = io.StringIO(newline="")
    writer = csv.writer(output, lineterminator="\r\n")
    writer.writerow(CSV_COLUMNS)
    for row in rows[:EXPORT_LIMIT]:
        account = row.account
        writer.writerow(
            map(
                _spreadsheet_cell,
                (
                    timezone.localtime(row.occurred_at).isoformat(),
                    account.get_username() if account else "",
                    ("Portal" if account.client_id else "Staff") if account else "",
                    row.client_name,
                    row.connection_id or "",
                    row.get_action_display(),
                    row.operation,
                    _record(row),
                    "" if row.row_count is None else row.row_count,
                    _classes(row),
                    row.get_outcome_display(),
                    _ended_by(row),
                    row.request_ref,
                ),
            )
        )
    payload = output.getvalue().encode("utf-8-sig")
    stamp = timezone.localtime().strftime("%Y%m%d-%H%M")
    return file_response(
        payload,
        content_type="text/csv; charset=utf-8",
        size=len(payload),
        filename=f"assistant-activity-{stamp}.csv",
    )


@transaction.non_atomic_requests
@login_required
@require_GET
def activity(request):
    columns = {"time": "occurred_at"}
    try:
        grid = GridRequest.parse(request.GET, columns, "-time")
    except ValueError:
        return HttpResponseBadRequest("Choose a valid sort order and page size.")
    form = ActivityFilter(request.GET)
    exporting = request.GET.get("format") == "csv"
    with one_reading():
        require_role(reading_account(request), "admin")
        if form.is_valid():
            rows = _rows(form.cleaned_data)
            shown(request, grid)
        else:
            rows = Activity.objects.none()
        if exporting:
            if not form.is_valid():
                return HttpResponseBadRequest("Correct the filters before exporting.")
            return _export(rows.order_by("-occurred_at", "-pk"))
        page = grid.page(rows, columns)
        for row in page:
            row.ended_by = _ended_by(row)
            row.record = _record(row)
            row.class_names = _classes(row)
    query = request.GET.copy()
    query.pop("page", None)
    query["format"] = "csv"
    return render(
        request,
        "assistants/activity.html",
        {
            "page_title": "Assistant activity",
            "page_obj": page,
            "filter_form": form,
            "q": grid.query,
            "sort": grid.sort,
            "per_page": grid.per_page,
            "active_filters": active_filters(request, form),
            "inline": [form["person"], form["assistant"], form["action"]],
            "more": [form["outcome"], form["date_from"], form["date_to"]],
            "more_open": any(form.data.get(name) for name in ("outcome", "date_from", "date_to")),
            "export_query": query.urlencode(),
            "export_limit": EXPORT_LIMIT,
        },
    )
