"""Staff pages for result file mappings and the files imported onto runs. Every staff role reads
them; the catalog keepers save a mapping and the roles that enter results import a file. The
services decide again under lock."""

import base64

from django import forms as django_forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import OperationalError, transaction
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.templatetags.tz import do_timezone
from django.urls import reverse
from django.utils.translation import gettext
from django.views.decorators.http import require_GET, require_http_methods, require_safe

from accessions.days import laboratory_zone
from accessions.specimens import CONFLICT, is_conflict
from accounts.roles import require_staff
from attachments.downloads import file_response
from catalog.models import Test
from catalog.permissions import KEEPER_ROLES, require_catalog_keeper
from core import access
from core.concurrency import one_reading, reading_account
from core.forms import StyledForm
from core.lab_profile_views import menu_reading
from core.lists import list_response
from core.models import AccessKind, AuditEvent
from results.permissions import require_entrant
from runs.models import Layout, Run
from runs.services import DECIDED

from . import selectors, services
from .forms import ConfirmForm, MappingForm, UploadForm
from .models import FileKind, Identifies, Mapping, ResultFile, Shape

COLUMNS = {
    "test": "name",
    "code": "code",
    "version": "mapping_version",
    "saved": "mapping_saved_at",
}


def _id(pk):
    if not 0 < pk < 2**63:
        raise Http404
    return pk


def _errors(form, exc):
    if hasattr(exc, "message_dict"):
        for name, problems in exc.message_dict.items():
            form.add_error(name if name in form.fields else None, problems)
    else:
        form.add_error(None, exc)


@transaction.non_atomic_requests
@login_required
@require_GET
def mapping_list(request):
    with one_reading():
        reader = reading_account(request)
        require_staff(reader)
        roles = menu_reading(request, reader)
        return list_response(
            request,
            **selectors.MAPPINGS.list_kwargs(reader),
            columns=COLUMNS,
            default_sort="test",
            template="imports/mapping_list.html",
            title="Result file mappings",
            placeholder="Test name or code",
            noun="mappings",
            extra={
                "can_keep": bool(roles["user_roles"].intersection(KEEPER_ROLES)),
                **roles,
            },
        )


class TestChoiceForm(StyledForm, django_forms.Form):
    test = django_forms.ModelChoiceField(
        queryset=Test.objects.filter(is_active=True, current_revision__isnull=False).order_by(
            "name", "pk"
        ),
        empty_label="Choose a test",
        help_text="The mapping reads this test's result files.",
    )


@login_required
@require_http_methods(["GET", "POST"])
def mapping_new(request):
    require_catalog_keeper(request.user)
    form = TestChoiceForm(request.POST if request.method == "POST" else None)
    if form.is_valid():
        return redirect("imports:mapping-edit", pk=form.cleaned_data["test"].pk)
    title = "New mapping"
    back = reverse("imports:mappings")
    return render(
        request,
        "imports/form.html",
        {
            "page_title": title,
            "form": form,
            "cancel_url": back,
            "submit_label": "Continue",
            "keep": "mapping-new",
            "crumbs": [("Result file mappings", back), (title, None)],
        },
    )


def _history(test, versions):
    events = (
        AuditEvent.objects.filter(
            object_type=Mapping._meta.label_lower,
            object_id__in=[str(version.pk) for version in versions],
        )
        .select_related("actor")
        .order_by("occurred_at", "pk")
    )
    return [
        {
            "title": f"Version {event.after.get('version')} saved",
            "action": event.action,
            "at": do_timezone(event.occurred_at, laboratory_zone()),
            "actor": event.actor,
            "reason": event.reason,
        }
        for event in events
    ]


@transaction.non_atomic_requests
@login_required
@require_GET
def mapping_detail(request, pk):
    with one_reading():
        reader = reading_account(request)
        require_staff(reader)
        roles = menu_reading(request, reader)
        test = get_object_or_404(Test, pk=_id(pk))
        versions = selectors.versions(test)
        if not versions and not roles["user_roles"].intersection(KEEPER_ROLES):
            raise Http404
        current = versions[0] if versions else None
        back = reverse("imports:mappings")
        return render(
            request,
            "imports/mapping_detail.html",
            {
                "page_title": f"Result file mapping: {test.name}",
                "test": test,
                "mapping": current,
                "lines": list(current.lines.all()) if current else [],
                "earlier": versions[1:],
                "can_keep": bool(roles["user_roles"].intersection(KEEPER_ROLES)),
                "history": _history(test, versions),
                "is_long": current is not None and current.shape == Shape.LONG,
                "is_place": current is not None and current.identifies == Identifies.PLACE,
                "crumbs": [("Result file mappings", back), (test.name, None)],
                **roles,
            },
        )


@login_required
@require_http_methods(["GET", "POST"])
def mapping_edit(request, pk):
    require_catalog_keeper(request.user)
    test = get_object_or_404(
        Test.objects.select_related("current_revision"),
        pk=_id(pk),
        current_revision__isnull=False,
    )
    mapping = services.mapping_of(test.pk)
    components = services.mappable_components(test)
    form = MappingForm(
        request.POST if request.method == "POST" else None,
        components=components,
        mapping=mapping,
    )
    if form.is_valid():
        try:
            services.save_mapping(actor=request.user, test_id=test.pk, **form.values())
        except ValidationError as exc:
            _errors(form, exc)
        except OperationalError as exc:
            if not is_conflict(exc):
                raise
            form.add_error(None, CONFLICT)
        else:
            messages.success(request, f"Mapping for {test.name} saved.")
            return redirect("imports:mapping", pk=test.pk)
    back = reverse("imports:mapping", args=[test.pk]) if mapping else reverse("imports:mappings")
    title = "Edit mapping" if mapping else "New mapping"
    return render(
        request,
        "imports/mapping_form.html",
        {
            "page_title": title,
            "form": form,
            "test": test,
            "mapping": mapping,
            "cancel_url": back,
            "keep": "mapping-edit",
            "keep_id": test.pk,
            "crumbs": [
                ("Result file mappings", reverse("imports:mappings")),
                (test.name, back if mapping else None),
                (title, None),
            ],
        },
    )


def _import_page(request, run, form, *, outcome=None, confirm=False, status=200):
    back = reverse("runs:detail", args=[run.pk])
    title = "Import result file"
    mapping = services.mapping_of(run.test_id)
    return render(
        request,
        "imports/import.html",
        {
            "page_title": title,
            "run": run,
            "form": form,
            "outcome": outcome,
            "confirm": confirm,
            "mapping": mapping,
            "layout": Layout(run.layout).label,
            "can_keep": bool(set(KEEPER_ROLES).intersection(_roles(request.user))),
            "cancel_url": back,
            "crumbs": [("Runs", reverse("runs:list")), (run.number, back), (title, None)],
        },
        status=status,
    )


def _roles(user):
    from accounts.roles import effective_roles

    return effective_roles(user)


def _report(request, exc):
    for message in exc.messages:
        messages.error(request, message)


def _decided(request, run):
    """The run was decided before the page was asked for or while it was open: its page says so, in
    the person's language."""
    messages.error(request, gettext(DECIDED))
    return redirect("runs:detail", pk=run.pk)


def _preview(request, run, name, data, *, error=None):
    if error is not None:
        if DECIDED in error.messages:
            return _decided(request, run)
        _report(request, error)
    try:
        outcome = services.preview(actor=request.user, run_id=run.pk, data=data, name=name)
    except ValidationError as exc:
        if DECIDED in exc.messages:
            return _decided(request, run)
        _report(request, exc)
        return _import_page(request, run, UploadForm())
    except OperationalError as exc:
        if not is_conflict(exc):
            raise
        messages.error(request, CONFLICT)
        return _import_page(request, run, UploadForm())
    if outcome.token:
        form = ConfirmForm(
            initial={
                "payload": base64.b64encode(data).decode("ascii"),
                "name": name,
                "token": outcome.token,
            }
        )
    else:
        form = UploadForm()
    return _import_page(request, run, form, outcome=outcome, confirm=bool(outcome.token))


@transaction.non_atomic_requests
@login_required
@require_http_methods(["GET", "POST"])
def import_file(request, pk):
    require_entrant(request.user)
    run = get_object_or_404(Run.objects.select_related("test"), pk=_id(pk))
    if run.decision:  # the services refuse it again under the run's lock
        return _decided(request, run)
    if request.method == "GET":
        return _import_page(request, run, UploadForm())
    if "payload" not in request.POST:
        form = UploadForm(request.POST, request.FILES)
        if not form.is_valid():
            return _import_page(request, run, form)
        name, data = form.cleaned_data["file"]
        return _preview(request, run, name, data)
    form = ConfirmForm(request.POST)
    if not form.is_valid():
        messages.error(request, services.STALE)
        return _import_page(request, run, UploadForm())
    data, name = form.cleaned_data["payload"], form.cleaned_data["name"]
    try:
        result_file = services.import_file(
            actor=request.user,
            run_id=run.pk,
            data=data,
            name=name,
            token=form.cleaned_data["token"],
        )
    except ValidationError as exc:
        return _preview(request, run, name, data, error=exc)
    except OperationalError as exc:
        if not is_conflict(exc):
            raise
        return _preview(request, run, name, data, error=ValidationError(CONFLICT))
    count = result_file.values.count()
    messages.success(request, f"Imported {count} result{'s' if count != 1 else ''}.")
    return redirect("imports:file", pk=result_file.pk)


def _readable_file(request, pk):
    reader = reading_account(request)
    require_staff(reader)
    return reader, get_object_or_404(
        ResultFile.objects.select_related("run__test", "mapping", "imported_by"), pk=_id(pk)
    )


@transaction.non_atomic_requests
@login_required
@require_GET
def file_detail(request, pk):
    with one_reading():
        reader, result_file = _readable_file(request, pk)
        roles = menu_reading(request, reader)
        run = result_file.run
        back = reverse("runs:detail", args=[run.pk])
        return render(
            request,
            "imports/file_detail.html",
            {
                "page_title": result_file.original_name,
                "file": result_file,
                "run": run,
                "kind": FileKind(result_file.kind).label,
                "values": selectors.imported_values(result_file),
                "is_place": result_file.mapping.identifies == Identifies.PLACE,
                "crumbs": [
                    ("Runs", reverse("runs:list")),
                    (run.number, back),
                    (result_file.original_name, None),
                ],
                **roles,
            },
        )


@transaction.non_atomic_requests
@login_required
@require_safe
def file_download(request, pk):
    with one_reading():
        _reader, result_file = _readable_file(request, pk)
        data = bytes(result_file.blob.data)
        access.note(request, AccessKind.FILE, target=result_file)
        xlsx = result_file.kind == FileKind.XLSX
        return file_response(
            data,
            content_type=(
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
                if xlsx
                else "text/plain; charset=utf-8"
            ),
            size=len(data),
            filename=f"result-file-{result_file.pk}.{'xlsx' if xlsx else 'txt'}",
        )
