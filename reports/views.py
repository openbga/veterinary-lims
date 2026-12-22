"""Staff pages of released reports: releasing an accession's next version, opening and
withdrawing an amendment, reading a version, and downloading its PDF, JSON data or results CSV.

The release page is for holders of the capability Can review and release results with a staff
role (reports.permissions.require_releaser); every staff role reads and downloads a released
version. reports.services decides again, under lock, on the account as it holds it.

The release page draws, from one reading (core.concurrency.one_reading), the copy the next
version would hold, the refusals that apply to it now, and the claim of that very copy (rule 30):
what the page shows and what its claim vouches for cannot disagree. A refused release is drawn
again from a new reading, with the refusal said and the claim of what it shows now.
"""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import OperationalError, transaction
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_GET

from accessions.specimens import CONFLICT, is_conflict
from attachments.downloads import file_response
from core import access
from core.concurrency import one_reading, reading_account
from core.lab_profile_views import menu_reading
from core.models import AccessKind

from . import amendments, display, earlier, recipients, services
from .amendment_forms import AmendmentForm, WithdrawForm
from .content import content_sha256, read_accession
from .downloads import export_response, frozen_copy
from .forms import ReleaseForm, claim_text, parse_claim
from .models import CODE_SEPARATOR, Kind, ReportVersion
from .permissions import require_reader, require_releaser, require_supervisor
from .selectors import accession_versions, version_file, version_reading
from .services import ReleaseClaim


def _accession_url(pk):
    return reverse("accessions:detail", kwargs={"pk": pk}) + "#reports-heading"


def _crumbs(accession, last):
    return [
        ("Accessions", reverse("accessions:list")),
        (accession.number, _accession_url(accession.pk)),
        ("Reports", _accession_url(accession.pk)),
        (last, None),
    ]


def _put(form, exc):
    found = exc.message_dict if hasattr(exc, "message_dict") else {None: exc.messages}
    for errors in found.values():
        for error in errors:
            if error not in form.non_field_errors():
                form.add_error(None, error)


@transaction.non_atomic_requests
@login_required
def amend(request, pk):
    """Open an amendment on a signed reading of the latest version."""
    refusal = None
    cancel_url = _accession_url(pk)
    data = request.POST if request.method == "POST" else None
    if data is not None:
        with one_reading():
            require_supervisor(reading_account(request))
            page = amendments.proposal(pk)
            if not page:
                messages.error(request, amendments.NOT_AVAILABLE)
                return redirect("accessions:detail", pk=pk)
            form = AmendmentForm(data, page=page)
            arguments = form.arguments() if form.is_valid() else None
        if arguments:
            try:
                instruction = amendments.open_amendment(
                    actor=request.user, accession_id=pk, **arguments
                )
            except ValidationError as exc:
                refusal = exc
            except OperationalError as exc:
                if not is_conflict(exc):
                    raise
                refusal = ValidationError(CONFLICT)
            else:
                messages.success(request, f"Amendment to report {instruction.base.code} opened.")
                return redirect("accessions:detail", pk=pk)
    with one_reading():
        reader = reading_account(request)
        require_supervisor(reader)
        page = amendments.proposal(pk)
        if not page:
            if not ReportVersion.objects.filter(accession_id=pk).exists():
                raise Http404
            messages.error(request, amendments.NOT_AVAILABLE)
            return redirect("accessions:detail", pk=pk)
        form = AmendmentForm(data, page=page)
        if form.is_bound:
            form.is_valid()
            if refusal:
                errors = (
                    refusal.message_dict
                    if hasattr(refusal, "message_dict")
                    else {None: refusal.messages}
                )
                for name, notes in errors.items():
                    form.add_error(name if name in form.fields else None, notes)
        return render(
            request,
            "reports/amend.html",
            {
                "page_title": "Open amendment",
                "base": page.base,
                "accession": page.accession,
                "form": form,
                "cancel_url": cancel_url,
                "crumbs": _crumbs(page.accession, "Open amendment"),
                **menu_reading(request, reader),
            },
        )


@transaction.non_atomic_requests
@login_required
def amend_withdraw(request, pk):
    """Withdraw the open amendment, with a reason, while nothing is corrected under it."""
    data = request.POST if request.method == "POST" else None
    form = None
    if data is not None:
        with one_reading():
            require_supervisor(reading_account(request))
        form = WithdrawForm(data)
        if form.is_valid():
            try:
                done = amendments.withdraw_amendment(
                    actor=request.user,
                    accession_id=pk,
                    amendment_id=form.cleaned_data["amendment"],
                    reason=form.cleaned_data["reason"],
                )
            except ValidationError as exc:
                if set(exc.messages) & {amendments.NOT_OPEN, amendments.CORRECTED}:
                    messages.error(request, " ".join(exc.messages))
                    return redirect(_accession_url(pk))
                _put(form, exc)
            except OperationalError as exc:
                if not is_conflict(exc):
                    raise
                form.add_error(None, CONFLICT)
            else:
                code = done.amendment.base.code
                messages.success(request, f"Amendment to report {code} withdrawn.")
                return redirect(_accession_url(pk))
    with one_reading():
        reader = reading_account(request)
        require_supervisor(reader)
        instruction = amendments.open_instruction(pk)
        if instruction is None:
            if not ReportVersion.objects.filter(accession_id=pk).exists():
                raise Http404
            messages.error(request, amendments.NOT_OPEN)
            return redirect(_accession_url(pk))
        if refusal := amendments.withdrawal_refusal(instruction):
            messages.error(request, refusal)
            return redirect(_accession_url(pk))
        if form is None:
            form = WithdrawForm(initial={"amendment": instruction.pk})
        elif form.cleaned_data.get("amendment") != instruction.pk:
            messages.error(request, amendments.NOT_OPEN)
            return redirect(_accession_url(pk))
        accession = instruction.base.accession
        return render(
            request,
            "reports/withdraw.html",
            {
                "page_title": "Withdraw amendment",
                "instruction": instruction,
                "accession": accession,
                "orders": list(amendments.selected_orders(instruction)),
                "form": form,
                "cancel_url": _accession_url(pk),
                "crumbs": _crumbs(accession, "Withdraw amendment"),
                **menu_reading(request, reader),
            },
        )


@transaction.non_atomic_requests  # one_reading opens its own transaction
@login_required
def release(request, pk):
    """Release the accession's next version (reports.services.release_report)."""
    refusal = None
    preview = request.POST.get("preview_earlier")
    include_earlier = preview == "include"
    previous = None
    if request.method == "POST":
        posted = ReleaseForm(request.POST)
        posted.is_valid()
        previous = parse_claim(posted.cleaned_data.get("shown"), pk)
    if request.method == "POST" and preview is None:
        with one_reading():
            require_releaser(reading_account(request))
        try:
            if previous is None:
                raise ValidationError(services.SHOWN_MISSING)
            include_earlier = bool(previous.earlier_accessions)
            done = services.release_report(actor=request.user, accession_id=pk, shown=previous)
        except ValidationError as exc:
            refusal = exc
        except OperationalError as exc:
            if not is_conflict(exc):
                raise
            refusal = ValidationError(CONFLICT)
        else:
            version = done.version
            messages.success(
                request,
                f"{version.code} is released as the {version.kind_label.lower()} report.",
            )
            for label, why in done.skipped:
                messages.warning(request, f"No copy for {label}: {why}")
            return redirect(reverse("reports:version", kwargs={"pk": version.pk}))
    with one_reading():
        reader = reading_account(request)
        require_releaser(reader)
        roles = menu_reading(request, reader)
        reading = read_accession(pk)
        if reading is None:
            raise Http404
        accession = reading.accession
        versions = accession_versions(pk)
        # An intervening release ends the choice made for the previous version.
        if previous is not None and previous.versions != len(versions):
            include_earlier = False
            if preview == "include":
                refusal = ValidationError(services.RELEASED_SINCE)
        refusals = services.refusals(reading, versions)
        delivery = recipients.preview(pk)
        selected = {}
        if include_earlier and not refusals and not delivery.rows:
            selected = earlier.attach(reading)
            for version_id in selected.values():
                access.note(request, AccessKind.HISTORY, target=ReportVersion(pk=version_id))
        claim = ReleaseClaim(
            content_sha256(reading.content), len(versions), delivery.digest, tuple(sorted(selected))
        )
        form = ReleaseForm({"shown": claim_text(pk, claim)})
        form.is_valid()
        if refusal is not None:
            _put(form, refusal)
        number = len(versions) + 1
        replaced = [version.code for version in versions]
        return render(
            request,
            "reports/release.html",
            {
                "page_title": f"Release report: {accession.number}",
                "accession": accession,
                "form": form,
                "refusals": refusals,
                "recipients": delivery.rows,
                "earlier_blocked": earlier.RECIPIENTS if delivery.rows else "",
                "earlier_available": not (include_earlier or delivery.rows or refusals)
                and earlier.available(reading),
                "earlier_included": bool(selected),
                "kind": reading.kind,
                "kind_title": display.KIND_TITLES.get(reading.kind, ""),
                "is_final": reading.kind == Kind.FINAL,
                "code": f"{accession.number}{CODE_SEPARATOR}{number}",
                "replaced": replaced,
                "replaces_text": display.replaces_text(
                    reading.kind, replaced, [version.kind for version in versions]
                ),
                "report": display.shown(reading.content),
                "crumbs": _crumbs(accession, "Release"),
                "cancel_url": _accession_url(pk),
                **roles,
            },
        )


@transaction.non_atomic_requests
@login_required
def version(request, pk):
    """A released version: whom it reports on and what was found, its frozen copy as it reads,
    the accession's other versions, and its release record with the PDF's checksum. Everything
    it says of the report comes from the copy and the release record, never the live records, so
    the page reads the same forever. Its links go to the accession's page, which every reader
    of a version opens too (require_reader, as accessions.views.accession_detail asks). An
    amended version pairs each item under What changed with what the version it corrects printed
    (reports.amendments.printed_changes), from that version's copy alone."""
    with one_reading():
        reader = reading_account(request)
        require_reader(reader)
        roles = menu_reading(request, reader)
        reading = version_reading(pk)
        if reading is None:
            raise Http404
        found = reading.version
        release = reading.release
        report = display.shown(reading.content)
        accession_url = reverse("accessions:detail", kwargs={"pk": found.accession_id})
        if any(test["earlier"] for specimen in report["specimens"] for test in specimen["tests"]):
            access.note(request, AccessKind.HISTORY, target=found)
        # An amendment pairs each change with the corrected version's copy, which the same
        # reader opens as that version's page (require_reader, same accession).
        base = amendments.amended_copy(found)
        changes = None if base is None else amendments.printed_changes(base, reading.content)
        return render(
            request,
            "reports/version.html",
            {
                "page_title": f"Report {found.code}",
                "version": found,
                "release": {**release, "released": display.moment(release["released_at"])},
                "kind_title": display.KIND_TITLES[found.kind],
                "replaces_text": display.replaces_text(
                    found.kind, release["replaces"], release.get("replaced_kinds")
                ),
                "replaced_by": reading.replaced_by,
                "report": report,
                "amendment_changes": changes,
                "headline": display.headline(reading.content),
                "glance": display.glance(reading.content),
                "accession_url": accession_url,
                "versions": list(reversed(accession_versions(found.accession_id))),
                "crumbs": _crumbs(found.accession, found.code),
                **roles,
            },
        )


@transaction.non_atomic_requests
@require_GET  # a HEAD sends no file: it is not a download, and records none
@login_required
def version_pdf(request, pk):
    """The version's PDF, exactly the bytes released, served as every download is
    (attachments.downloads.file_response); each download an access record (core.access, kind File,
    the version as the record), written with the answer, never for a refusal."""
    with one_reading():
        require_reader(reading_account(request))
        found = version_file(pk)
    if found is None:
        raise Http404
    filename, data, _digest = found
    access.note(request, AccessKind.FILE, target=ReportVersion(pk=pk))
    return file_response(data, content_type="application/pdf", size=len(data), filename=filename)


@transaction.non_atomic_requests
@require_GET
@login_required
def version_export(request, pk, file_format):
    """An authorized download of a released version's data or results."""
    with one_reading():
        require_reader(reading_account(request))
        snapshot = frozen_copy(ReportVersion.objects.all(), pk)
    return export_response(request, pk, snapshot, file_format)
