"""Staff reads, signatures and private PDF downloads for legal cases."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import OperationalError, transaction
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.debug import sensitive_post_parameters, sensitive_variables
from django.views.decorators.http import require_GET, require_http_methods, require_safe

from accessions.days import laboratory_zone
from accessions.models import Accession
from accessions.permissions import require_receiver
from accessions.specimen_models import Specimen
from accessions.specimen_permissions import (
    can_correct_specimens,
    require_specimen_corrector,
    require_specimen_recorder,
)
from accessions.specimens import CONFLICT, is_conflict
from attachments.downloads import file_response
from core import access
from core.concurrency import one_reading, reading_account
from core.lab_profile_views import menu_reading
from core.models import AccessKind

from . import services
from .chain import INVALID, STALE, Unverified, read_chains
from .forms import HandoverForm, MarkForm, TransferForm
from .models import LegalCase


def _context(request, accession, title):
    return {
        "page_title": title,
        "accession": accession,
        "crumbs": [
            ("Accessions", reverse("accessions:list")),
            (
                accession.number,
                reverse("accessions:detail", args=[accession.pk]) + "#custody-heading",
            ),
            (title, None),
        ],
        **menu_reading(request, request.user),
    }


def _case(request, pk):
    require_specimen_recorder(reading_account(request))
    return get_object_or_404(LegalCase.objects.select_related("accession"), pk=pk)


def _blocked(request, accession, message=INVALID):
    return render(
        request,
        "custody/blocked.html",
        {**_context(request, accession, "Custody record unavailable"), "message": message},
        status=409,
    )


@transaction.non_atomic_requests
@login_required
@require_safe
def detail(request, pk):
    with one_reading(), timezone.override(laboratory_zone()):
        case = _case(request, pk)
        accession = case.accession
        try:
            chains = list(read_chains(accession).values())
        except Unverified:
            return _blocked(request, accession)
        history = sorted(
            ((chain, entry) for chain in chains for entry in chain.entries),
            key=lambda row: (row[1].signature.signed_at, row[1].pk),
        )
        for _chain, entry in history:  # the audit action of the entry (core.history)
            entry.audit_action = "custody.corrected" if entry.corrects_id else "custody.recorded"
        access.note(request, AccessKind.RECORD, target=case)
        if history:
            access.note(request, AccessKind.HISTORY, target=case)
        return render(
            request,
            "custody/detail.html",
            {
                **_context(request, accession, f"Custody record for {accession.number}"),
                "case": case,
                "chains": chains,
                "history": history,
                "can_correct": can_correct_specimens(request.user),
            },
        )


@transaction.non_atomic_requests
@login_required
@require_GET
def pdf(request, pk):
    from . import pdf as document

    with one_reading():
        case = _case(request, pk)
        try:
            chains = read_chains(case.accession)
        except Unverified:
            return _blocked(request, case.accession)
        try:
            data = document.render(case, chains.values())
        except document.Unavailable:
            return _blocked(request, case.accession, document.FAILED)
    access.note(request, AccessKind.FILE, target=case)
    return file_response(
        data,
        content_type="application/pdf",
        size=len(data),
        filename=f"custody-{case.accession.number}.pdf",
    )


def _add_errors(form, exc):
    if hasattr(exc, "message_dict"):
        for field, errors in exc.message_dict.items():
            form.add_error(field if field in form.fields else None, errors)
    else:
        form.add_error(None, exc)


@transaction.non_atomic_requests
@login_required
@require_http_methods(["GET", "HEAD", "POST"])
def mark(request, pk):
    form = None
    if request.method == "POST":
        with one_reading():
            require_receiver(reading_account(request))
            get_object_or_404(Accession, pk=pk)
        form = MarkForm(request.POST)
        if form.is_valid():
            try:
                services.mark_case(
                    actor=request.user, accession_id=pk, shown=form.cleaned_data["shown"]
                )
            except ValidationError as exc:
                _add_errors(form, exc)
            except OperationalError as exc:
                if not is_conflict(exc):
                    raise
                form.add_error(None, CONFLICT)
            else:
                messages.success(request, "Accession marked as a legal case.")
                return redirect("custody:detail", pk=pk)
    with one_reading():
        require_receiver(reading_account(request))
        accession = get_object_or_404(Accession, pk=pk)
        marked = LegalCase.objects.filter(pk=pk).exists()
        blocked = (
            services.MARKED if marked else services.CANCELLED if accession.is_cancelled else ""
        )
        if form is None:
            form = MarkForm(initial={"shown": services.claim(request.user, accession)})
        if marked:
            access.note(request, AccessKind.RECORD, target=LegalCase(pk=pk))
        return render(
            request,
            "custody/mark.html",
            {
                **_context(request, accession, "Mark as legal case"),
                "form": form,
                "blocked": blocked,
                "cancel_url": reverse("accessions:detail", args=[pk]) + "#custody-heading",
            },
        )


CORRECTED = "This entry has already been corrected. Open the current entry."


def _blocking(request, case, chain, event_id, data, shown):
    """Why a signature form for this case cannot be sent, or ""."""
    if case.accession.is_cancelled:
        return services.CANCELLED
    if event_id in chain.corrected:
        return CORRECTED
    if not request.user.has_usable_password():
        return services.NO_PASSWORD
    if data is not None and data.get("shown") != shown:
        return STALE
    return ""


def _transfer_form(request, pk, specimen_id, event_id, data):
    """Read only a specimen and correction target belonging to this legal case."""
    case = _case(request, pk)
    if event_id is not None:
        require_specimen_corrector(request.user)
    specimen = get_object_or_404(Specimen, accession=case.accession, pk=specimen_id)
    chain = read_chains(case.accession, specimen)[specimen.pk]
    target = None
    if event_id is not None:
        target = next((e for e in chain.entries if e.pk == event_id), None)
        if not target:
            raise Http404
    shown = services.claim(request.user, case.accession, chain, event_id)
    form = TransferForm(data, chain=chain, target=target, initial={"shown": shown})
    return {
        "case": case,
        "specimen": specimen,
        "target": target,
        "form": form,
        "blocked": _blocking(request, case, chain, event_id, data, shown),
        "template": "custody/transfer.html",
        "title": "Correct transfer" if target else "Record transfer",
        "submit_label": "Sign correction" if target else "Sign transfer",
    }


def _handover_form(request, pk, specimen_id, event_id, data):
    """Read only a current entry of this legal case and the transfer that follows it."""
    case = _case(request, pk)
    require_specimen_corrector(request.user)
    specimen = get_object_or_404(Specimen, accession=case.accession, pk=specimen_id)
    chain = read_chains(case.accession, specimen)[specimen.pk]
    target = next((e for e in chain.entries if e.pk == event_id), None)
    if not target:
        raise Http404
    following = chain.transfers.get(target.transfer + 1)
    shown = services.claim(request.user, case.accession, chain, event_id, handover=True)
    form = HandoverForm(data, target=target, initial={"shown": shown})
    blocked = _blocking(request, case, chain, event_id, data, shown)
    if following is None and blocked in ("", STALE):
        blocked = services.LAST_TRANSFER
    return {
        "case": case,
        "specimen": specimen,
        "target": target,
        "following": following,
        "form": form,
        "blocked": blocked,
        "template": "custody/handover.html",
        "title": "Correct handover",
        "submit_label": "Sign both corrections",
    }


@transaction.non_atomic_requests
@login_required
@sensitive_post_parameters()
@require_http_methods(["GET", "HEAD", "POST"])
def record(request, pk, specimen_id):
    return _transfer(request, pk, specimen_id)


@transaction.non_atomic_requests
@login_required
@sensitive_post_parameters()
@require_http_methods(["GET", "HEAD", "POST"])
def correct(request, pk, specimen_id, event_id):
    return _transfer(request, pk, specimen_id, event_id)


@sensitive_variables()
def _transfer(request, pk, specimen_id, event_id=None):
    @sensitive_variables()
    def sign(data):
        services.sign_transfer(
            request=request,
            accession_id=pk,
            specimen_id=specimen_id,
            corrects_id=event_id,
            **data,
        )

    return _signing(
        request,
        pk,
        lambda data: _transfer_form(request, pk, specimen_id, event_id, data),
        sign,
        "Correction signed." if event_id else "Transfer signed.",
    )


@transaction.non_atomic_requests
@login_required
@sensitive_post_parameters()
@require_http_methods(["GET", "HEAD", "POST"])
def handover(request, pk, specimen_id, event_id):
    @sensitive_variables()
    def sign(data):
        services.correct_handover(
            request=request,
            accession_id=pk,
            specimen_id=specimen_id,
            entry_id=event_id,
            **data,
        )

    return _signing(
        request,
        pk,
        lambda data: _handover_form(request, pk, specimen_id, event_id, data),
        sign,
        "Handover correction signed.",
    )


@sensitive_variables()
def _signing(request, pk, prepare, sign, done):
    """A signature form: read it in one reading, sign a POST in the service's own transaction,
    and after a refusal draw it again from a new reading with what was typed."""
    data = request.POST if request.method == "POST" else None
    refusal = None
    if data is not None:
        with one_reading():
            try:
                page = prepare(data)
            except Unverified:
                return _blocked(request, _case(request, pk).accession)
        if not page["blocked"] and page["form"].is_valid():
            try:
                sign(page["form"].cleaned_data)
            except ValidationError as exc:
                refusal = exc
            except Unverified:
                refusal = ValidationError(INVALID)
            except OperationalError as exc:
                if not is_conflict(exc):
                    raise
                refusal = ValidationError(CONFLICT)
            else:
                messages.success(request, done)
                return redirect("custody:detail", pk=pk)
    with one_reading():
        try:
            page = prepare(data)
        except Unverified:
            return _blocked(request, _case(request, pk).accession)
        if refusal and not page["blocked"]:
            _add_errors(page["form"], refusal)
        case, target = page["case"], page["target"]
        access.note(request, AccessKind.RECORD, target=case)
        if target:
            access.note(request, AccessKind.HISTORY, target=target)
        template, title = page.pop("template"), page.pop("title")
        return render(
            request,
            template,
            {
                **_context(request, case.accession, title),
                **page,
                "cancel_url": reverse("custody:detail", args=[pk]),
            },
        )
