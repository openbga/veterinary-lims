"""The client portal's reports: the accessions a portal account may see, each accession's released
report versions, and the PDF of a version.

Every page is for client portal accounts (clients.portal.client_required: staff are refused, 403)
and reads from the account's access as it stands in the page's one reading (core.concurrency.
one_reading): reports.portal decides which accessions and versions it may see. Another
organization's accession or version, or one outside the account's sites, answers 404, as does
everything once the account's access has ended. Nothing unreleased is shown: only released
versions exist, and no result is shown on a page.

Each PDF served is an access record (core.access, kind File, the version as the record): written
with the answer, never for a refusal or a HEAD request, never with the file's name or content. The
PDF is sent as every download is (attachments.downloads.file_response): an attachment, which a
phone opens in its viewer in one tap.
"""

from django import forms
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import OuterRef, Q, Subquery
from django.http import Http404
from django.shortcuts import render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

from accessions.models import Status
from accessions.selectors import with_subjects
from attachments.downloads import file_response
from clients.portal import client_required
from core import access
from core.concurrency import one_reading, reading_account
from core.forms import SearchFilter
from core.lists import list_response
from core.models import AccessKind

from .downloads import export_response, frozen_copy
from .models import ReportVersion
from .portal import (
    has_access,
    only_at_laboratory,
    only_new,
    only_preliminary,
    portal_accessions,
    portal_versions,
)
from .selectors import accession_versions

COLUMNS = {
    "number": "number",
    "received": "received_at",
    "reference": "client_reference",
    "status": "status",
}


SHOW = (
    ("", "All submissions"),
    ("new", "New reports"),
    ("laboratory", "At the laboratory"),
    ("preliminary", "At the laboratory, with a preliminary report"),
)


class PortalAccessionFilter(SearchFilter):
    status = forms.ChoiceField(
        required=False, choices=[("", "Any status"), *Status.choices], label="Status"
    )
    show = forms.ChoiceField(
        required=False,
        choices=SHOW,
        label="Show",
        help_text="New reports: the current report, released in the last 30 days and not "
        "downloaded by this account. At the laboratory: neither cancelled nor final.",
    )


def _reader(request):
    """The portal account as it stands in the page's reading, still a portal account."""
    reader = reading_account(request)
    if reader.client_id is None or not reader.is_active:
        raise PermissionDenied("The client portal is for client accounts.")
    return reader


def _latest(field):
    return Subquery(
        ReportVersion.objects.filter(accession_id=OuterRef("pk"))
        .order_by("-number")
        .values(field)[:1]
    )


def _refine(user):
    """The list's filters that are not a plain match: Show (the portal home's counts open these,
    reports.portal.home_figures counts with the same functions) and the search."""

    def refine(queryset, cleaned):
        show = cleaned.get("show")
        if show == "new":
            queryset = only_new(queryset, user)
        elif show == "laboratory":
            queryset = only_at_laboratory(queryset)
        elif show == "preliminary":
            queryset = only_preliminary(queryset)
        return _search(queryset, cleaned)

    return refine


def _search(queryset, cleaned):
    text = (cleaned.get("q") or "").strip()
    if text:
        queryset = queryset.filter(
            Q(number__icontains=text)
            | Q(client_reference__icontains=text)
            | Q(subjects__animal__name__icontains=text)
            | Q(subjects__animal__number__icontains=text)
        ).distinct()
    return queryset


@transaction.non_atomic_requests  # one_reading opens its own transaction
@client_required
def accession_list(request):
    """The accessions the account may see, newest received first, each with its current
    report version to open in one tap."""
    with one_reading():
        reader = _reader(request)
        rows = with_subjects(portal_accessions(reader)).annotate(
            report_pk=_latest("pk"), report_code=_latest("code"), report_kind=_latest("kind")
        )
        return list_response(
            request,
            queryset=rows,
            columns=COLUMNS,
            default_sort="-received",
            form_class=PortalAccessionFilter,
            search_fields=(),  # _search: number, reference and animal
            filter_fields={"status": "status"},
            template="reports/portal/accession_list.html",
            title="Reports",
            placeholder="Number, your reference or animal",
            inline=("show", "status"),
            extra={"has_access": has_access(reader)},
            refine=_refine(reader),
        )


@transaction.non_atomic_requests
@client_required
def accession(request, pk):
    """One accession the account may see: its details and its released report versions, the
    current one marked and the others marked as replaced."""
    with one_reading():
        reader = _reader(request)
        found = (
            with_subjects(portal_accessions(reader))
            .select_related("submitter_site")
            .filter(pk=pk)
            .first()
        )
        if found is None:
            raise Http404
        versions = list(reversed(accession_versions(found)))
        return render(
            request,
            "reports/portal/accession.html",
            {
                "page_title": found.number,
                "accession": found,
                "versions": versions,
                "current": versions[0] if versions else None,
            },
        )


@never_cache
@client_required
@require_GET  # a HEAD sends no file: it is not a download, and records none
def version_pdf(request, pk):
    """The version's PDF, exactly the bytes released; an access record of the download."""
    with one_reading():
        reader = _reader(request)
        found = portal_versions(reader).filter(pk=pk).values_list("code", "pdf", "pdf_size").first()
    if found is None:
        raise Http404
    code, data, size = found
    access.note(request, AccessKind.FILE, target=ReportVersion(pk=pk))
    return file_response(data, content_type="application/pdf", size=size, filename=f"{code}.pdf")


@transaction.non_atomic_requests
@never_cache
@client_required
@require_GET
def version_export(request, pk, file_format):
    """The requested version, scoped exactly as its PDF."""
    with one_reading():
        snapshot = frozen_copy(portal_versions(_reader(request)), pk)
    return export_response(request, pk, snapshot, file_format)
