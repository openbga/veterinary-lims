"""Serve a data download once the caller has established a report version's scope."""

import json

from django.http import Http404

from attachments.downloads import file_response
from core import access
from core.models import AccessKind

from . import report_data
from .models import ReportVersion

EXPORTS = {
    "json": (report_data.json_bytes, "application/json", ".json"),
    "csv": (report_data.csv_bytes, "text/csv; charset=utf-8", "-results.csv"),
}


def frozen_copy(versions, pk):
    """Read only the export's inputs from the caller's authorized version queryset."""
    try:
        return versions.values_list("content", "release").get(pk=pk)
    except ReportVersion.DoesNotExist:
        raise Http404 from None


def export_response(request, pk, snapshot, file_format):
    encode, content_type, extension = EXPORTS[file_format]
    data = report_data.project(*(json.loads(part) for part in snapshot))
    payload = encode(data)
    filename = f"{data['report']['code']}{extension}"
    response = file_response(
        payload, content_type=content_type, size=len(payload), filename=filename
    )
    access.note(request, AccessKind.FILE, target=ReportVersion(pk=pk))
    return response
