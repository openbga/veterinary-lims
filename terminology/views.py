"""Staff pages of the code maps: the list, a map's page with its history, the forms that add,
correct and end a map, the CSV import with its preview, and the list of what is not yet mapped.
Every staff role reads; KEEPER_ROLES change (terminology.services and terminology.importing check
again, on the account as they hold it). Client portal accounts hold no role and get nothing."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import DatabaseError, transaction
from django.db.models import F, Q
from django.db.models.functions import Lower
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse

from catalog.contention import CONTENTION
from core.concurrency import one_reading, reading_account
from core.lab_profile_views import menu_reading
from core.lists import list_response, return_list_params
from core.models import AuditEvent

from . import importing, services
from .forms import CommitForm, MapEditForm, MapFilter, MapForm, UnmappedFilter, UploadForm
from .local_codes import find_local
from .models import CodeMap, LocalKind
from .permissions import (
    KEEPER_ROLES,
    can_keep_maps,
    require_map_keeper,
    require_map_reader,
)
from .selectors import unmapped

COLUMNS = {
    "kind": "local_kind",
    "local_code": "local_code",
    "system": "system_key",
    "code": "code",
    "display": "display",
    "release": "system_release",
    "valid_from": "valid_from",
    "valid_to": "valid_to",
}
LABELS = {
    "code": "Code",
    "display": "Display text",
    "system_release": "Release",
    "valid_to": "Ends on",
    "note": "Note",
}
CHANGED_MEANWHILE = (
    "Another change was saved at the same moment. Nothing was saved; your input is kept. Review "
    "and save again."
)
LICENCE_NOTE = (
    "The product ships no codes of any external terminology. The laboratory enters the codes it "
    "uses under its own licences for each code system."
)


def _errors(form, exc):
    if hasattr(exc, "message_dict"):
        for name, errors in exc.message_dict.items():
            form.add_error(name if name in form.fields else None, errors)
    else:
        form.add_error(None, exc)


def _contention(form, exc):
    """A deadlock or serialization failure is a stale form, never a server error."""
    if getattr(exc.__cause__, "sqlstate", None) not in CONTENTION:
        raise exc
    form.add_error(None, CHANGED_MEANWHILE)


def _refine(queryset, cleaned):
    if cleaned.get("kind"):
        queryset = queryset.filter(local_kind=cleaned["kind"])
    if cleaned.get("system"):
        queryset = services.same_system(queryset, services.system_name(cleaned["system"]))
    status = cleaned.get("status")
    if status:
        day = services.today()
        if status == "in_use":
            queryset = queryset.filter(
                Q(valid_to__isnull=True) | Q(valid_to__gt=day), valid_from__lte=day
            )
        # As services.status: a map whose end is its first day was withdrawn before it applied
        # and is ended ("Never in use"), whatever the day.
        withdrawn = Q(valid_to__lte=F("valid_from"))
        if status == "scheduled":
            queryset = queryset.filter(valid_from__gt=day).exclude(withdrawn)
        elif status == "ended":
            queryset = queryset.filter(Q(valid_to__lte=day) | withdrawn)
    return queryset


@login_required
def map_list(request):
    require_map_reader(request.user)
    queryset = CodeMap.objects.alias(system_key=Lower("system"))
    return list_response(
        request,
        queryset=queryset,
        columns=COLUMNS,
        default_sort="local_code",
        form_class=MapFilter,
        search_fields=("local_code", "code", "display", "system", "system_release"),
        filter_fields={},
        refine=_refine,
        template="terminology/map_list.html",
        title="Code maps",
        inline=("kind", "status"),
        more=("system",),
        placeholder="Local code, code, display text or system",
        extra={
            "can_keep_maps": can_keep_maps(request.user),
            "today": services.today(),
            "licence_note": LICENCE_NOTE,
            "demo_mark": services.DEMO_MARK,
        },
    )


def _shown(name, value):
    if value is None or value == "":
        return ""
    return value


def _history(code_map):
    events = list(
        AuditEvent.objects.filter(object_type="terminology.codemap", object_id=str(code_map.pk))
        .select_related("actor")
        .order_by("occurred_at", "pk")
    )
    entries = []
    for event in events:
        before, after = event.before or {}, event.after or {}
        changes = []
        if event.action == "codemap.updated":
            changes = [
                (label, _shown(name, before.get(name)), _shown(name, after.get(name)))
                for name, label in LABELS.items()
                if before.get(name) != after.get(name)
            ]
        entries.append(
            {
                "title": "Map added" if event.action == "codemap.created" else "Map changed",
                "action": event.action,
                "at": event.occurred_at,
                "actor": event.actor,
                "reason": event.reason,
                "changes": changes,
            }
        )
    return entries


def _decorate(code_map, day):
    code_map.state, code_map.state_label = services.status(code_map, day)
    code_map.kind_label = LocalKind(code_map.local_kind).label
    return code_map


@transaction.non_atomic_requests  # one_reading opens its own transaction
@login_required
def map_detail(request, pk):
    # One reading for the access check and the whole page: the facts and the history agree.
    with one_reading():
        reader = reading_account(request)
        require_map_reader(reader)
        roles = menu_reading(request, reader)
        code_map = get_object_or_404(CodeMap.objects.select_related("created_by"), pk=pk)
        day = services.today()
        _decorate(code_map, day)
        others = [
            _decorate(other, day)
            for other in services.key_maps(
                code_map.local_kind, code_map.local_code, code_map.system
            ).exclude(pk=code_map.pk)
        ]
        context = {
            "page_title": f"{code_map.local_code} in {code_map.system}",
            "list_url": reverse(
                "terminology:map-list", query=return_list_params(request, MapFilter)
            ),
            "object": code_map,
            "local": find_local(code_map.local_kind, code_map.local_code),
            "others": others,
            "can_keep_maps": bool(roles["user_roles"].intersection(KEEPER_ROLES)),
            "history": _history(code_map),
            "demo_mark": services.DEMO_MARK,
            "licence_note": LICENCE_NOTE,
            **roles,
        }
    return render(request, "terminology/map_detail.html", context)


def _prefill(request):
    """What the "Map" links of the list of unmapped records carry: only plain text as initial
    values, which the form checks again when posted."""
    initial = {"valid_from": services.today()}
    kind = request.GET.get("kind", "")
    if kind in LocalKind.values:
        initial["local_kind"] = kind
    for name, limit in (("local_code", 41), ("system", 120)):
        value = request.GET.get(name, "")
        if value and len(value) <= limit and value.isprintable():
            initial[name] = value
    return initial


@login_required
def map_create(request):
    require_map_keeper(request.user)
    list_url = reverse("terminology:map-list")
    if request.method == "POST":
        form = MapForm(request.POST)
        if form.is_valid():
            try:
                code_map = services.create_map(actor=request.user, **form.cleaned_data)
            except ValidationError as exc:
                _errors(form, exc)
            except DatabaseError as exc:
                _contention(form, exc)
            else:
                messages.success(
                    request,
                    f"{code_map.local_code} mapped to {code_map.code} in {code_map.system}.",
                )
                return redirect("terminology:map-detail", pk=code_map.pk)
    else:
        form = MapForm(initial=_prefill(request))
    # The typing a session limit kept is taken and the page drawn in one transaction.
    with transaction.atomic():
        return render(
            request,
            "terminology/map_form.html",
            {
                "page_title": "New code map",
                "submit_label": "Add map",
                "form": form,
                "keep": "codemap-new",
                "licence_note": LICENCE_NOTE,
                "crumbs": [("Code maps", list_url), ("New code map", None)],
                "cancel_url": list_url,
            },
        )


def _posted_revision(form):
    field = form.fields["expected_revision"]
    try:
        return field.clean(
            field.widget.value_from_datadict(form.data, form.files, "expected_revision")
        )
    except ValidationError:
        return None


@login_required
def map_edit(request, pk):
    require_map_keeper(request.user)
    code_map = get_object_or_404(CodeMap, pk=pk)
    record_url = reverse("terminology:map-detail", kwargs={"pk": code_map.pk})
    initial = {
        "code": code_map.code,
        "display": code_map.display,
        "system_release": code_map.system_release,
        "valid_to": code_map.valid_to,
        "note": code_map.note,
        "expected_revision": code_map.revision,
    }
    form = MapEditForm(request.POST if request.method == "POST" else None, initial=initial)
    if request.method == "POST":
        if form.is_valid():
            data = dict(form.cleaned_data)
            expected = data.pop("expected_revision")
            reason = data.pop("reason")
            try:
                services.update_map(
                    actor=request.user,
                    map_id=code_map.pk,
                    expected_revision=expected,
                    reason=reason,
                    **data,
                )
            except ValidationError as exc:
                _errors(form, exc)
            except DatabaseError as exc:
                _contention(form, exc)
            else:
                messages.success(request, "Changes recorded with their reason.")
                return redirect(record_url)
        else:
            current = CodeMap.objects.filter(pk=pk).values_list("revision", flat=True).first()
            if _posted_revision(form) not in (None, current):
                form.add_error(None, services.MAP_CHANGED)
    _decorate(code_map, services.today())
    title = f"Edit {code_map.local_code} in {code_map.system}"
    with transaction.atomic():
        return render(
            request,
            "terminology/map_form.html",
            {
                "page_title": title,
                "submit_label": "Save changes",
                "form": form,
                "object": code_map,
                "keep": "codemap-edit",
                "keep_id": code_map.pk,
                "demo_mark": services.DEMO_MARK,
                "crumbs": [
                    ("Code maps", reverse("terminology:map-list")),
                    (f"{code_map.local_code} in {code_map.system}", record_url),
                    ("Edit", None),
                ],
                "cancel_url": record_url,
            },
        )


def _read_upload(upload):
    """The uploaded file's bytes, at most MAX_BYTES; a ValidationError for a larger one. Its
    name and path are not read."""
    data = upload.read(importing.MAX_BYTES + 1)
    if len(data) > importing.MAX_BYTES:
        raise ValidationError(
            f"The file is larger than {importing.MAX_BYTES // 1024} KiB. Split it."
        )
    return data


def _import_page(request, *, form, preview=None, commit_form=None, status=200):
    return render(
        request,
        "terminology/map_import.html",
        {
            "page_title": "Import code maps",
            "form": form,
            "preview": preview,
            "commit_form": commit_form,
            "columns": importing.COLUMNS,
            "max_kib": importing.MAX_BYTES // 1024,
            "max_rows": importing.MAX_ROWS,
            "licence_note": LICENCE_NOTE,
            "crumbs": [("Code maps", reverse("terminology:map-list")), ("Import", None)],
            "cancel_url": reverse("terminology:map-list"),
        },
        status=status,
    )


def _previewed(request, data, form):
    try:
        preview = importing.preview_file(actor=request.user, data=data)
    except DatabaseError as exc:
        # importing turns every other database error into a message; contention arrives here.
        if getattr(exc.__cause__, "sqlstate", None) not in CONTENTION:
            raise
        messages.error(request, CHANGED_MEANWHILE)
        return _import_page(request, form=form)
    commit_form = None
    if preview.ok and preview.counts["created"]:
        commit_form = CommitForm(
            initial={"payload": importing.encode_payload(data), "token": preview.token}
        )
    return _import_page(request, form=form, preview=preview, commit_form=commit_form)


@login_required
def map_import(request):
    require_map_keeper(request.user)
    if request.method != "POST":
        return _import_page(request, form=UploadForm())
    if request.POST.get("step") == "commit":
        commit = CommitForm(request.POST)
        if not commit.is_valid():
            messages.error(
                request, "The file could not be read again. Choose it and preview it again."
            )
            return _import_page(request, form=UploadForm())
        try:
            data = importing.decode_payload(commit.cleaned_data["payload"])
            done = importing.commit_file(
                actor=request.user, data=data, token=commit.cleaned_data["token"]
            )
        except ValidationError as exc:
            for message in exc.messages:
                messages.error(request, message)
            try:
                data = importing.decode_payload(commit.cleaned_data["payload"])
            except ValidationError:
                return _import_page(request, form=UploadForm())
            return _previewed(request, data, UploadForm())
        except DatabaseError as exc:
            if getattr(exc.__cause__, "sqlstate", None) not in CONTENTION:
                raise
            messages.error(request, CHANGED_MEANWHILE)
            return _previewed(request, data, UploadForm())
        counts = done.counts
        added = counts["created"]
        note = f" {counts['unchanged']} row(s) were already mapped." if counts["unchanged"] else ""
        messages.success(request, f"{added} code map{'s' * (added != 1)} imported.{note}")
        return redirect("terminology:map-list")
    form = UploadForm(request.POST, request.FILES)
    if not form.is_valid():
        return _import_page(request, form=form)
    try:
        data = _read_upload(form.cleaned_data["file"])
    except ValidationError as exc:
        form.add_error("file", exc)
        return _import_page(request, form=form)
    return _previewed(request, data, UploadForm())


@login_required
def map_import_template(request):
    require_map_keeper(request.user)
    response = HttpResponse(importing.template_bytes(), content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = 'attachment; filename="code-maps-template.csv"'
    response["X-Content-Type-Options"] = "nosniff"
    return response


@login_required
def unmapped_list(request):
    require_map_reader(request.user)
    form = UnmappedFilter(request.GET or None)
    rows = None
    chosen = {}
    if form.is_bound and form.is_valid():
        chosen = form.cleaned_data
        system = services.system_name(chosen["system"])
        chosen = {**chosen, "system": system, "kind_label": LocalKind(chosen["kind"]).label}
        rows = unmapped(chosen["kind"], system=system, include_retired=chosen["retired"])
    return render(
        request,
        "terminology/unmapped_list.html",
        {
            "page_title": "Not yet mapped",
            "form": form,
            "rows": rows,
            "chosen": chosen,
            "can_keep_maps": can_keep_maps(request.user),
            "crumbs": [("Code maps", reverse("terminology:map-list")), ("Not yet mapped", None)],
        },
    )
