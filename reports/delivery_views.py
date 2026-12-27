"""Staff-only recipient directions, released copies and records of manual dispatch.

Report deliveries is in the person's language (core.language); the pages it opens are in English.
"""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import OperationalError, transaction
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.translation import gettext_lazy as _
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_http_methods

from accessions.models import Accession
from accessions.specimens import CONFLICT, is_conflict
from accounts import kept
from clients.permissions import require_client_manager
from core.concurrency import one_reading, reading_account
from core.lab_profile_views import menu_reading
from core.lists import list_response

from . import recipients
from .deliveries import DELIVERIES, as_released, copies, history
from .delivery_forms import DispatchForm, RecipientForm, RevocationForm
from .models import DeliveryMethod, ReportRecipient

TITLES = {"add": "Add recipient", "replace": "Replace recipient", "revoke": "Revoke recipient"}


def _reader(request):
    reader = reading_account(request)
    require_client_manager(reader)
    return reader


def _id(pk):
    if not 0 < pk < 2**63:
        raise Http404
    return pk


def _crumbs(accession):
    return [
        ("Accessions", reverse("accessions:list")),
        (accession.number, reverse("accessions:detail", args=[accession.pk]) + "#reports-heading"),
    ]


def _save(form, service, **arguments):
    try:
        return service(**arguments)
    except ValidationError as exc:
        if hasattr(exc, "message_dict"):
            for name, errors in exc.message_dict.items():
                form.add_error(name if name in form.fields else None, errors)
        else:
            form.add_error(None, exc)
    except OperationalError as exc:
        if not is_conflict(exc):
            raise
        form.add_error(None, CONFLICT)
    return None


@transaction.non_atomic_requests
@never_cache
@login_required
@require_GET
def recipient_list(request, pk):
    with one_reading():
        reader = _reader(request)
        accession = get_object_or_404(Accession.objects.select_related("submitter"), pk=_id(pk))
        return render(
            request,
            "reports/recipients.html",
            {
                "page_title": "Report recipients",
                "accession": accession,
                "recipients": recipients.preview(pk).rows,
                "copies": list(copies().filter(version__accession=accession)),
                "history": history(accession),
                "crumbs": [*_crumbs(accession), ("Report recipients", None)],
                **menu_reading(request, reader),
            },
        )


def _target(accession_id, recipient_id):
    if recipient_id is None:
        return None
    # A revoked target still identifies the draft someone typed before it was revoked.
    return get_object_or_404(
        ReportRecipient.objects.select_related("organization", "contact", "site", "revocation"),
        pk=_id(recipient_id),
        accession_id=_id(accession_id),
    )


def _recipient_form(operation, target, data=None, shown=""):
    if operation == "revoke":
        return RevocationForm(data, initial={"shown": shown})
    return RecipientForm(data, replacing=target, initial={"shown": shown})


@transaction.non_atomic_requests
@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def recipient_form(request, pk, operation, recipient_id=None):
    cancel = reverse("reports:recipients", args=[pk])
    form = None
    if request.method == "POST":
        with one_reading():
            reader = _reader(request)
            form = _recipient_form(operation, _target(pk, recipient_id), request.POST)
            valid = form.is_valid()
        if valid:
            if operation == "revoke":
                saved = _save(
                    form,
                    recipients.revoke_recipient,
                    actor=reader,
                    accession_id=pk,
                    recipient_id=recipient_id,
                    **form.cleaned_data,
                )
            else:
                saved = _save(
                    form,
                    recipients.add_recipient,
                    actor=reader,
                    accession_id=pk,
                    replaces_id=recipient_id,
                    **form.arguments(),
                )
            if saved:
                messages.success(
                    request,
                    {
                        "revoke": "Recipient revoked.",
                        "replace": "Recipient replaced for future releases.",
                        "add": "Recipient added for future releases.",
                    }[operation],
                )
                return redirect(cancel)
    with one_reading():
        reader = _reader(request)
        accession = get_object_or_404(Accession.objects.select_related("submitter"), pk=_id(pk))
        target = _target(pk, recipient_id)
        expected = recipients.edit_token(reader, accession, operation, recipient_id)
        if form is None:
            form = _recipient_form(operation, target, shown=expected)
        recovery = kept.prepare(request, form, f"report-recipient-{operation}:{recipient_id or pk}")
        draft = form.is_bound or (recovery and recovery.get("restored"))
        blocked = ""
        if accession.is_cancelled:
            if not draft:
                messages.error(request, recipients.CANCELLED)
                return redirect(cancel)
            blocked = recipients.CANCELLED
        elif target and hasattr(target, "revocation"):
            if not draft:
                raise Http404
            blocked = "This recipient has been revoked. Your changes cannot be saved."
        elif not recipients.matches(form["shown"].value(), expected):
            blocked = recipients.STALE
        title = TITLES[operation]
        return render(
            request,
            "reports/recipient_form.html",
            {
                "page_title": title,
                "form": form,
                "accession": accession,
                "target": target,
                "destructive": operation == "revoke",
                "kept": recovery,
                "blocked": blocked,
                "cancel_url": cancel,
                "crumbs": [*_crumbs(accession), ("Report recipients", cancel), (title, None)],
                **menu_reading(request, reader),
            },
        )


@transaction.non_atomic_requests
@never_cache
@login_required
@require_GET
def delivery_list(request):
    with one_reading():
        reader = _reader(request)
        return list_response(
            request,
            **DELIVERIES.list_kwargs(reader),
            columns={
                "code": "code",
                "released": "released_at",
                "copies": "copies",
                "pending": "pending",
            },
            default_sort="released",
            template="reports/deliveries.html",
            title=_("Report deliveries"),
            placeholder=_("Report or accession number, submitter or animal"),
            inline=("show",),
            extra=menu_reading(request, reader),
            page_rows=as_released,
        )


@transaction.non_atomic_requests
@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def record_delivery(request, pk):
    form = None
    if request.method == "POST":
        with one_reading():
            reader = _reader(request)
            delivery = get_object_or_404(
                copies().exclude(recipient__method=DeliveryMethod.PORTAL),
                pk=_id(pk),
            )
            cancel = reverse("reports:recipients", args=[delivery.version.accession_id])
            form = DispatchForm(request.POST)
        if form.is_valid() and _save(
            form,
            recipients.record_dispatch,
            actor=reader,
            delivery_id=pk,
            sent_at=form.cleaned_data["sent_at"],
            shown=form.cleaned_data["shown"],
        ):
            messages.success(request, f"Delivery of {delivery.version.code} recorded.")
            # A fragment-only change leaves the dialog and old status on the underlying
            # recipient page. Navigate to the record itself so it is read again.
            return redirect(cancel)
    with one_reading():
        reader = _reader(request)
        delivery = get_object_or_404(
            copies().exclude(recipient__method=DeliveryMethod.PORTAL), pk=_id(pk)
        )
        cancel = reverse("reports:recipients", args=[delivery.version.accession_id])
        expected = recipients.dispatch_token(reader, delivery)
        if form is None:
            form = DispatchForm(initial={"shown": expected})
        recovery = kept.prepare(request, form, f"report-delivery:{pk}")
        blocked = ""
        revoked = (
            recipients.stopped(delivery.recipient.revocation)
            if hasattr(delivery.recipient, "revocation")
            else ""
        )
        if hasattr(delivery, "dispatch"):
            blocked = recipients.ALREADY_RECORDED
        elif not delivery.available:
            blocked = recipients.INACTIVE
        elif not recipients.matches(form["shown"].value(), expected):
            blocked = "This copy could not be verified. Reopen the delivery record and check it."
        return render(
            request,
            "reports/record_delivery.html",
            {
                "page_title": "Record delivery",
                "delivery": delivery,
                "form": form,
                "kept": recovery,
                "cancel_url": cancel + "#delivery-heading",
                "blocked": blocked,
                "revoked": revoked,
                "crumbs": [
                    ("Report deliveries", reverse("reports:deliveries")),
                    (delivery.version.code, cancel),
                    ("Record delivery", None),
                ],
                **menu_reading(request, reader),
            },
        )
