"""The catalog CSV overview, generated downloads and two-step import dialog."""

import base64
import binascii

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_GET, require_http_methods

from animals.permissions import require_species_keeper
from attachments.downloads import file_response
from core.forms import StyledForm

from . import importing
from .csv_format import FORMATS, MAX_BYTES, MAX_ROWS, export_warning
from .permissions import require_catalog_keeper

TITLE = "Catalog CSV files"
RESELECT = "Choose the file and preview it again."


class UploadForm(StyledForm, forms.Form):
    file = forms.FileField(
        label="CSV file",
        widget=forms.FileInput(attrs={"accept": ".csv,text/csv"}),
        help_text=f"UTF-8 with a header row. Up to {MAX_BYTES // 1024} KiB and {MAX_ROWS:,} rows.",
    )

    def clean_file(self):
        data = self.cleaned_data["file"].read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            raise ValidationError(f"Split the CSV into files of at most {MAX_BYTES // 1024} KiB.")
        return data


class ConfirmForm(StyledForm, forms.Form):
    payload = forms.CharField(widget=forms.HiddenInput, max_length=4 * ((MAX_BYTES + 2) // 3))
    token = forms.CharField(widget=forms.HiddenInput, max_length=1024)
    reason = forms.CharField(
        label="Reason for changes",
        required=False,
        max_length=500,
        help_text="Recorded in the history of each change.",
        widget=forms.Textarea(attrs={"rows": 2}),
    )

    def clean_payload(self):
        try:
            return base64.b64decode(self.cleaned_data["payload"], validate=True)
        except ValueError, binascii.Error:
            raise ValidationError(RESELECT) from None


def _format(request, kind):
    require_catalog_keeper(request.user)
    require_species_keeper(request.user)
    if kind not in FORMATS:
        raise Http404
    return FORMATS[kind]


@login_required
@require_GET
def overview(request):
    require_catalog_keeper(request.user)
    require_species_keeper(request.user)
    context = {"page_title": TITLE, "formats": FORMATS.values()}
    kind = request.GET.get("complete")
    if kind in FORMATS:
        context["complete_url"] = (
            reverse("catalog:csv-file", args=[kind, "export"]) + "?complete=yes"
        )
        context["label"] = FORMATS[kind].label
    return render(request, "catalog/csv_overview.html", context)


@login_required
@require_GET
def download(request, kind, action):
    fmt = _format(request, kind)
    if action not in ("export", "starter"):
        raise Http404
    data = importing.download(actor=request.user, kind=fmt.key, starter=action == "starter")
    if action == "export" and request.GET.get("complete") != "yes":
        if warning := export_warning(kind, data):
            messages.warning(request, warning)
            return redirect(f"{reverse('catalog:csv')}?complete={fmt.key}")
    return file_response(
        data,
        content_type="text/csv; charset=utf-8",
        size=len(data),
        filename=f"catalog-{fmt.key}-{action}.csv",
    )


def _render(request, fmt, form, *, preview=None, confirm=False):
    title = f"Import {fmt.label.lower()}"
    cancel = reverse("catalog:csv")
    return render(
        request,
        "catalog/csv_import.html",
        {
            "page_title": title,
            "fmt": fmt,
            "form": form,
            "preview": preview,
            "confirm": confirm,
            "not_required": "reason" not in form.fields,
            "cancel_url": cancel,
            "crumbs": [(TITLE, cancel), (title, None)],
        },
    )


def _preview(request, fmt, data, *, reason="", error=None):
    try:
        preview = importing.preview_file(actor=request.user, kind=fmt.key, data=data)
    except ValidationError as exc:
        messages.error(request, exc.messages[0])
        return _render(request, fmt, UploadForm())
    if preview.ready:
        initial = {
            "payload": base64.b64encode(data).decode("ascii"),
            "token": preview.token,
            "reason": reason,
        }
        form = ConfirmForm(initial=initial, data=initial if error else None)
        if preview.counts["updated"]:
            form.fields["reason"].required = True
        else:
            del form.fields["reason"]
    else:
        form = UploadForm()
    if error and error.messages != [importing.REASON_REQUIRED]:
        messages.error(request, error.messages[0])
    return _render(request, fmt, form, preview=preview, confirm=preview.ready)


@login_required
@require_http_methods(["GET", "POST"])
def import_file(request, kind):
    fmt = _format(request, kind)
    if request.method == "GET":
        return _render(request, fmt, UploadForm())
    if "payload" not in request.POST:
        form = UploadForm(request.POST, request.FILES)
        if not form.is_valid():
            return _render(request, fmt, form)
        return _preview(request, fmt, form.cleaned_data["file"])

    form = ConfirmForm(request.POST)
    if not form.is_valid():
        if set(form.errors) == {"reason"}:
            return _preview(
                request,
                fmt,
                form.cleaned_data["payload"],
                reason=request.POST.get("reason", ""),
                error=ValidationError(form.errors["reason"]),
            )
        messages.error(request, RESELECT)
        return _render(request, fmt, UploadForm())
    try:
        done = importing.commit_file(
            actor=request.user,
            kind=fmt.key,
            data=form.cleaned_data["payload"],
            token=form.cleaned_data["token"],
            reason=form.cleaned_data["reason"],
        )
    except ValidationError as exc:
        return _preview(
            request,
            fmt,
            form.cleaned_data["payload"],
            reason=form.cleaned_data["reason"],
            error=exc,
        )
    counts = done.counts
    messages.success(
        request,
        f"{fmt.label} imported. {counts['created']} added, "
        f"{counts['updated']} changed and {counts['unchanged']} unchanged.",
    )
    return redirect("catalog:csv")
