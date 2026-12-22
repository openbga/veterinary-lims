"""Supervisor pages for personal authorizations, certification and advance notice."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods, require_safe

from accounts.grant_ends import database_today
from core import access
from core.concurrency import one_reading, reading_account
from core.lists import list_response, return_list_params
from core.lookups import staff_label
from core.models import AccessKind

from . import services
from .forms import GrantForm, NoticeForm, RegisterFilter, WithdrawForm
from .lookups import scope_label
from .permissions import require_manager
from .selectors import REGISTER, records

COLUMNS = {
    "person": "user__username",
    "scope": "scope_code",
    "starts": "starts_on",
    "ends": "ends_on",
    "status": "state",
    "work": "action",
}


def _reader(request):
    reader = reading_account(request)
    require_manager(reader)
    return reader


@transaction.non_atomic_requests
@login_required
@require_safe
def register(request):
    with one_reading():
        reader = _reader(request)
        days, _ = services.notice_period()
        return list_response(
            request,
            **REGISTER.list_kwargs(reader),
            columns=COLUMNS,
            default_sort="ends",
            template="authorizations/register.html",
            title="Staff authorizations",
            inline=("status", "action"),
            placeholder="Person, section, test or reference",
            extra={"notice_days": days},
        )


@transaction.non_atomic_requests
@login_required
@require_safe
def detail(request, pk):
    with one_reading():
        reader = _reader(request)
        record = get_object_or_404(records(reader), pk=pk)
        history = [
            {"title": "Recorded", "event": record, "action": "authorization.granted"},
        ]
        if hasattr(record, "withdrawal"):
            history.append(
                {
                    "title": "Withdrawn",
                    "event": record.withdrawal,
                    "action": "authorization.withdrawn",
                }
            )
        access.note(request, AccessKind.RECORD, target=record)
        return render(
            request,
            "authorizations/detail.html",
            {
                "record": record,
                "page_title": f"Authorization {record.pk}",
                "person": staff_label(record.user),
                "scope": scope_label(record.test or record.section),
                "history": history,
                "list_url": reverse(
                    "authorizations:register", query=return_list_params(request, RegisterFilter)
                ),
            },
        )


def _form(request, form, title, submit, *, record=None, note=""):
    if record is not None:
        access.note(request, AccessKind.RECORD, target=record)
    return render(
        request,
        "authorizations/form.html",
        {
            "page_title": title,
            "form": form,
            "submit_label": submit,
            "record": record,
            "note": note,
            "cancel_url": reverse("authorizations:detail", args=[record.pk])
            if record
            else reverse("authorizations:register"),
        },
    )


@login_required
@require_http_methods(["GET", "POST"])
def grant(request):
    reader = _reader(request)
    form = GrantForm(
        request.POST if request.method == "POST" else None, initial={"starts_on": database_today()}
    )
    if form.is_valid():
        values = form.cleaned_data
        try:
            record = services.grant(
                actor=reader,
                user=values["user"],
                action=values["action"],
                section=values["section"],
                test=values["test"],
                starts_on=values["starts_on"],
                ends_on=values["ends_on"],
                reference=values["reference"],
            )
        except ValidationError as exc:
            form.add_error(None, exc)
        else:
            messages.success(request, "Authorization recorded.")
            return redirect("authorizations:detail", pk=record.pk)
    return _form(request, form, "New authorization", "Save authorization")


@login_required
@require_http_methods(["GET", "POST"])
def withdraw(request, pk):
    reader = _reader(request)
    record = get_object_or_404(records(reader), pk=pk)
    form = WithdrawForm(request.POST if request.method == "POST" else None)
    if form.is_valid():
        try:
            services.withdraw(
                actor=reader, authorization=record, reason=form.cleaned_data["reason"]
            )
        except ValidationError as exc:
            form.add_error(None, exc)
        else:
            messages.success(request, "Authorization withdrawn.")
            return redirect("authorizations:detail", pk=record.pk)
    elif not form.is_bound and hasattr(record, "withdrawal"):
        messages.error(request, "This record has already been withdrawn.")
        return redirect("authorizations:detail", pk=record.pk)
    return _form(
        request,
        form,
        "Withdraw authorization",
        "Withdraw authorization",
        record=record,
        note=f"{staff_label(record.user)} · {record.get_action_display()} · "
        f"{scope_label(record.test or record.section)}. Withdrawal takes effect immediately.",
    )


@login_required
@require_http_methods(["GET", "POST"])
def notice(request):
    reader = _reader(request)
    days, revision = services.notice_period()
    form = NoticeForm(
        request.POST if request.method == "POST" else None,
        initial={"days": days, "expected_revision": revision},
    )
    if form.is_valid():
        try:
            services.set_notice(actor=reader, **form.cleaned_data)
        except ValidationError as exc:
            form.add_error(None, exc)
        else:
            messages.success(request, "Notice period saved.")
            return redirect("authorizations:register")
    return _form(
        request,
        form,
        "Edit notice period",
        "Save notice period",
        note="This changes the Ending soon filter and the Laboratory supervisor dashboard.",
    )
