"""Client portal accessions, released report versions, and PDF, JSON and CSV downloads.

Each view requires a client account. In one database reading, reports.portal limits accessions
and versions to the submitting organization, with any site limits in the active grant, and to
versions delivered to it as an additional recipient. A request outside that scope returns 404.

Reports and the submission offer direct PDF downloads. A version's Actions menu offers its
JSON copy and results CSV. Each successful download records one File access event on the
version through core.access.
"""

from django import forms
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Exists, OuterRef, Q, Subquery
from django.http import Http404
from django.shortcuts import render
from django.utils.translation import gettext_lazy as _
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

from accessions.models import Status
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
    STATUS_NAMES,
    has_access,
    only_at_laboratory,
    only_new,
    only_preliminary,
    portal_scope,
    portal_versions,
    public_details,
    public_subjects,
)
from .selectors import accession_versions

COLUMNS = {
    "number": "number",
    "received": "public_received",
    "reference": "public_reference",
    "status": "public_status",
}


# The list's words are in the person's language (core.language); records stay as entered.
SHOW = (
    ("", _("All submissions")),
    ("new", _("New reports")),
    ("laboratory", _("At the laboratory")),
    ("preliminary", _("At the laboratory, with a preliminary report")),
)


class PortalAccessionFilter(SearchFilter):
    status = forms.ChoiceField(
        required=False,
        choices=[("", _("Any status")), *((value, STATUS_NAMES[value]) for value in Status)],
        label=_("Status"),
    )
    show = forms.ChoiceField(
        required=False,
        choices=SHOW,
        label=_("Show"),
        help_text=_(
            "New reports: the current report, released in the last 30 days and not "
            "downloaded by this account. At the laboratory excludes cancelled and finished "
            "submissions."
        ),
    )


def _reader(request):
    """The portal account as it stands in the page's reading, still a portal account."""
    reader = reading_account(request)
    if reader.client_id is None or not reader.is_active:
        raise PermissionDenied("The client portal is for client accounts.")
    return reader


def _latest(versions, field):
    return Subquery(
        versions.filter(accession_id=OuterRef("pk")).order_by("-number").values(field)[:1]
    )


def _refine(user, scope):
    """The list's filters that are not a plain match: Show (the portal home's counts open these,
    reports.portal.home_figures counts with the same functions) and the search."""

    def refine(queryset, cleaned):
        show = cleaned.get("show")
        if show == "new":
            queryset = only_new(queryset, user, scope.versions)
        elif show == "laboratory":
            queryset = only_at_laboratory(queryset)
        elif show == "preliminary":
            queryset = only_preliminary(queryset)
        return _search(queryset, cleaned, scope)

    return refine


def _search(queryset, cleaned, scope):
    text = (cleaned.get("q") or "").strip()
    if text:
        animals = (
            public_subjects(scope)
            .filter(accession_id=OuterRef("pk"))
            .filter(
                Q(public_name__icontains=text)
                | Q(public_number__icontains=text)
                | Q(group_snapshot__name__icontains=text)
                | Q(group_snapshot__number__icontains=text)
            )
        )
        queryset = queryset.filter(
            Q(number__icontains=text) | Q(public_reference__icontains=text) | Exists(animals)
        )
    return queryset


@transaction.non_atomic_requests  # one_reading opens its own transaction
@client_required
def accession_list(request):
    """The accessions the account may see, newest received first, each with its current
    report version to open in one tap."""
    with one_reading():
        reader = _reader(request)
        scope = portal_scope(reader)
        rows = public_details(scope).annotate(
            report_pk=_latest(scope.versions, "pk"),
            report_code=_latest(scope.versions, "code"),
            report_kind=_latest(scope.versions, "kind"),
            report_amendment=_latest(scope.versions, "amendment_id"),
        )
        return list_response(
            request,
            queryset=rows,
            columns=COLUMNS,
            default_sort="-received",
            form_class=PortalAccessionFilter,
            search_fields=(),  # _search: number, reference and animal
            filter_fields={"status": "public_status"},
            template="reports/portal/accession_list.html",
            title=_("Reports"),
            placeholder=_("Number, client reference, animal or group"),
            inline=("show", "status"),
            extra={"has_access": has_access(reader)},
            refine=_refine(reader, scope),
        )


@transaction.non_atomic_requests
@client_required
def accession(request, pk):
    """One accession the account may see: its details and its released report versions, the
    current one marked and the others marked as replaced."""
    with one_reading():
        reader = _reader(request)
        scope = portal_scope(reader)
        found = public_details(scope).filter(pk=pk).first()
        if found is None:
            raise Http404
        versions = list(reversed(accession_versions(found, versions=scope.versions)))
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
    response = file_response(
        data, content_type="application/pdf", size=size, filename=f"{code}.pdf"
    )
    access.note(request, AccessKind.FILE, target=ReportVersion(pk=pk))
    return response


@transaction.non_atomic_requests
@never_cache
@client_required
@require_GET
def version_export(request, pk, file_format):
    """The requested version, scoped exactly as its PDF."""
    with one_reading():
        snapshot = frozen_copy(portal_versions(_reader(request)), pk)
    return export_response(request, pk, snapshot, file_format)
