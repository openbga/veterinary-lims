"""Pages read one current scope. Saving reauthorizes under the account gate.

The client portal's pages (portal=True) are in the person's language (core.language), with their
own templates under submissions/portal/, and so are the staff list and a request's staff page;
Receive request is in English. Records stay as entered.
"""

from uuid import UUID

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import OperationalError, transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.translation import gettext, gettext_noop
from django.utils.translation import gettext_lazy as _
from django.views.decorators.http import require_GET, require_http_methods

from accessions.permissions import require_receiver
from accessions.specimens import is_conflict
from accounts import kept
from animals.services import DuplicateIdentifier
from attachments.downloads import file_response
from clients.portal import current_access
from core import access
from core.concurrency import one_reading, reading_account
from core.lists import list_response, return_list_params
from core.models import AccessKind
from reports.portal import portal_accessions

from .comparison import in_words
from .forms import SCHEME_NAMES, RequestForm
from .selectors import (
    PORTAL_LIST,
    STAFF_LIST,
    RequestFilter,
    portal_requests,
    require_portal,
    require_sender,
    staff_requests,
)
from .services import receive_request, submit_request


def _reader(request, portal):
    reader = reading_account(request)
    if portal:
        require_portal(reader)
    else:
        require_receiver(reader)
    return reader


def _context(portal):
    return {
        "portal": portal,
        "list_title": _("Requests") if portal else _("Submission requests"),
        "list_route": "portal_submissions:list" if portal else "submissions:list",
        "detail_route": "portal_submissions:detail" if portal else "submissions:detail",
        "pdf_route": "portal_submissions:pdf" if portal else "submissions:pdf",
    }


@transaction.non_atomic_requests
@login_required
def request_list(request, portal=False):
    with one_reading():
        reader = _reader(request, portal)
        query = PORTAL_LIST if portal else STAFF_LIST
        context = _context(portal)
        return list_response(
            request,
            **query.list_kwargs(reader),
            columns={
                "number": "number",
                "submitted": "submitted_at",
                "reference": "reference",
                "organization": "organization",
                "sender": "sender",
                "site": "site_name",
            },
            default_sort="-submitted",
            template="submissions/portal/list.html" if portal else "submissions/list.html",
            title=context["list_title"],
            inline=("status",),
            placeholder=_("Request number, reference, organization, site or sender"),
            extra={
                **context,
                "grid": "portal.requests" if portal else "submissions.requests",
                "active": not portal or reader.client.is_active,
                # New request needs access in force; without it the account reads what it sent.
                "sends": portal and current_access(reader) is not None,
            },
        )


def _named(copy):
    """A declaration, or the copy of what arrived, with each identifier scheme in the person's
    language."""
    return {
        **copy,
        "animals": [
            {**row, "scheme_label": str(SCHEME_NAMES.get(row["scheme"], row["scheme_label"]))}
            for row in copy["animals"]
        ],
    }


@transaction.non_atomic_requests
@login_required
def detail(request, pk, portal=False):
    with one_reading():
        reader = _reader(request, portal)
        scope = portal_requests if portal else staff_requests
        rows = scope(reader).select_related("receipt").defer("requisition")
        if portal:
            rows = rows.defer(
                "receipt__actual",
                "receipt__reason",
                "receipt__differences",
                "receipt__receiver",
                "receipt__received_by",
            )
        found = get_object_or_404(rows, pk=pk)
        receipt = getattr(found, "receipt", None)
        accession, received, changes = None, (), ()
        if receipt:
            # Authorship of a declaration grants nothing on its resulting accession.
            accession = (
                portal_accessions(reader).only("number").filter(pk=receipt.accession_id).first()
                if portal
                else receipt.accession
            )
        if receipt and not portal:  # what arrived, and how it differed, is the laboratory's
            received = _named(receipt.actual)["animals"]
            changes = in_words(receipt.differences, found.declaration, receipt.actual, _named)
        context = _context(portal)
        return render(
            request,
            "submissions/portal/detail.html" if portal else "submissions/detail.html",
            {
                **context,
                "page_title": found.number,
                "submission": found,
                "declared": _named(found.declaration)["animals"],
                "received": received,
                "changes": changes,
                "receipt": receipt,
                "accession": accession,
                "list_url": reverse(
                    context["list_route"], query=return_list_params(request, RequestFilter)
                ),
            },
        )


@transaction.non_atomic_requests
@login_required
@require_GET
def requisition(request, pk, portal=False):
    with one_reading():
        reader = _reader(request, portal)
        scope = portal_requests if portal else staff_requests
        found = get_object_or_404(scope(reader).only("number", "requisition"), pk=pk)
    access.note(request, AccessKind.FILE, target=found)
    return file_response(
        found.requisition,
        content_type="application/pdf",
        size=len(found.requisition),
        filename=f"{found.number}.pdf",
    )


def portal_errors(error):
    """`error` in the person's language, for the portal's request form: the services mark their
    messages (gettext_noop) and raise them in English, which staff pages keep."""
    if hasattr(error, "error_dict"):
        return ValidationError(
            {name: portal_errors(ValidationError(rows)) for name, rows in error.error_dict.items()}
        )
    return ValidationError(
        [
            ValidationError(gettext(str(row.message)), code=row.code, params=row.params)
            for row in error.error_list
        ]
    )


def _errors(form, error):
    if isinstance(error, DuplicateIdentifier):
        form.add_error(
            None,
            "An active record already has that identifier. Use Find animals to check the record.",
        )
    elif hasattr(error, "message_dict"):
        for name, problems in error.message_dict.items():
            form.add_error(name if name in form.fields else None, problems)
    else:
        form.add_error(None, error)


def _editor(request, pk, portal, error=None):
    """Return a page or a validated form. A refusal redraws from a fresh reading."""
    with one_reading():
        reader = _reader(request, portal)
        context = _context(portal)
        original = None
        if portal:
            require_sender(reader)
            key = f"submissions:new:{reader.client_id}"
            cancel = reverse(context["list_route"])
        else:
            original = get_object_or_404(staff_requests(reader).defer("requisition"), pk=pk)
            if hasattr(original, "receipt"):
                messages.info(request, gettext("This request has already been received."))
                return redirect("submissions:detail", pk=pk)
            key = f"submissions:receive:{pk}"
            cancel = reverse(context["detail_route"], args=[pk])
        taken = kept.take(request, key)
        data = request.POST if request.method == "POST" else None
        form = RequestForm(user=reader, original=original, data=data, taken=taken)
        if data is not None and not form.refresh:
            if form.is_valid() and not error:
                return form
            if error:
                _errors(form, portal_errors(error) if portal else error)
        kept_marker = kept.prepare(request, form, key, taken=taken)
        organization = reader.client if portal else original.client
        blocked = not (organization.is_active and form.choices.species and form.choices.types)
        return render(
            request,
            "submissions/portal/form.html" if portal else "submissions/form.html",
            {
                **context,
                # Receive request is in English, with its path back to the list.
                "list_title": context["list_title"] if portal else "Submission requests",
                "submission": original,
                "form": form,
                "kept": kept_marker,
                "page_title": _("New request") if portal else "Receive request",
                "submit_label": _("Submit request") if portal else "Receive request",
                "organization": organization,
                "blocked": blocked,
                "show_fields": not blocked or form.is_bound or bool(taken),
                "cancel_url": cancel,
            },
        )


@transaction.non_atomic_requests
@login_required
@require_http_methods(["GET", "POST"])
def edit(request, pk=None, portal=False):
    result = _editor(request, pk, portal)
    if not isinstance(result, RequestForm):
        return result
    try:
        data = result.declaration()
        if portal:
            record = submit_request(
                actor=request.user,
                client_id=result.choices.client_id,
                token=UUID(result.state["token"]),
                data=data,
            )
            messages.success(
                request, gettext("Request submitted. You can now print the requisition.")
            )
            return redirect("portal_submissions:detail", pk=record.pk)
        values = result.cleaned_data
        receipt = receive_request(
            actor=request.user,
            submission_id=pk,
            data=data,
            route=values["route"],
            purpose=values["purpose"],
            reason=values["reason"],
        )
        messages.success(request, "Request received. The specimens await a decision.")
        return redirect("accessions:detail", pk=receipt.accession_id)
    except ValidationError as error:
        return _editor(request, pk, portal, error)
    except OperationalError as error:
        if not is_conflict(error):
            raise
        return _editor(
            request,
            pk,
            portal,
            ValidationError(
                gettext_noop(
                    "A record changed while saving. Review the current choices and try again."
                )
            ),
        )
