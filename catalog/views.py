"""Staff pages for the laboratory's sections, specimen types and units: a list, a record page with
its history, and the forms that add and change each. Every staff role reads; KEEPER_ROLES change
(catalog.services checks again, on the account as it holds it). The three kinds share these
views through a Kind, which names each one's model, forms, services, columns and wording."""

from dataclasses import dataclass, field

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import DatabaseError, transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse

from accounts.roles import require_staff
from core.concurrency import one_reading, reading_account
from core.lab_profile_views import menu_reading
from core.lists import list_response, return_list_params
from core.models import AuditEvent

from . import services
from .contention import answer_contention
from .forms import (
    SectionEditForm,
    SectionForm,
    SpecimenTypeEditForm,
    SpecimenTypeFilter,
    SpecimenTypeForm,
    StatusFilter,
    UnitEditForm,
    UnitForm,
)
from .models import Coolant, Section, SpecimenType, Unit
from .permissions import KEEPER_ROLES, can_keep_catalog, require_catalog_keeper


@dataclass(frozen=True)
class Kind:
    model: type
    noun: str  # "specimen type"
    title: str  # the list's title and the sidebar item: "Specimen types"
    route: str  # URL name prefix: "catalog:specimen-type"
    template: str  # template name prefix: "catalog/specimen_type"
    form: type
    edit_form: type
    filter: type
    create: object
    update: object
    id_name: str  # the update service's keyword for the record's id
    changed: str  # the stale-edit message
    columns: dict
    default_sort: str
    search_fields: tuple
    placeholder: str
    labels: dict  # field: label, for the history's changes, in the order shown
    filter_fields: dict = field(default_factory=dict)
    inline: tuple = ("active",)

    @property
    def object_type(self):
        return self.model._meta.label_lower

    def name_of(self, obj):
        return obj.symbol if self.model is Unit else obj.name

    @property
    def retired(self):
        return (
            f"This {self.noun} is retired. It stays on the records that use it and is not "
            "offered for new ones."
        )


SECTIONS = Kind(
    model=Section,
    noun="section",
    title="Sections",
    route="catalog:section",
    template="catalog/section",
    form=SectionForm,
    edit_form=SectionEditForm,
    filter=StatusFilter,
    create=services.create_section,
    update=services.update_section,
    id_name="section_id",
    changed=services.SECTION_CHANGED,
    columns={
        "name": "name",
        "code": "code",
        "lead": "lead__first_name",
        "is_active": "is_active",
    },
    default_sort="name",
    search_fields=("name", "code", "lead__first_name", "lead__last_name", "lead__username"),
    placeholder="Name, code or lead",
    labels={"name": "Name", "lead": "Lead supervisor", "is_active": "Active"},
)
SPECIMEN_TYPES = Kind(
    model=SpecimenType,
    noun="specimen type",
    title="Specimen types",
    route="catalog:specimen-type",
    template="catalog/specimen_type",
    form=SpecimenTypeForm,
    edit_form=SpecimenTypeEditForm,
    filter=SpecimenTypeFilter,
    create=services.create_specimen_type,
    update=services.update_specimen_type,
    id_name="specimen_type_id",
    changed=services.SPECIMEN_TYPE_CHANGED,
    columns={
        "name": "name",
        "code": "code",
        "container": "container",
        "coolant": "coolant",
        "divisible": "divisible",
        "is_active": "is_active",
    },
    default_sort="name",
    search_fields=("name", "code", "container"),
    placeholder="Name, code or container",
    labels={
        "name": "Name",
        "container": "Container or tube",
        "coolant": "Coolant",
        "divisible": "Can be divided",
        "is_active": "Active",
    },
    filter_fields={"coolant": "coolant"},
    inline=("active", "coolant"),
)
UNITS = Kind(
    model=Unit,
    noun="unit",
    title="Units",
    route="catalog:unit",
    template="catalog/unit",
    form=UnitForm,
    edit_form=UnitEditForm,
    filter=StatusFilter,
    create=services.create_unit,
    update=services.update_unit,
    id_name="unit_id",
    changed=services.UNIT_CHANGED,
    columns={
        "symbol": "symbol",
        "code": "code",
        "ucum_code": "ucum_code",
        "description": "description",
        "is_active": "is_active",
    },
    default_sort="symbol",
    search_fields=("symbol", "code", "ucum_code", "description"),
    placeholder="Symbol, code, UCUM code or description",
    labels={
        "symbol": "Symbol",
        "ucum_code": "UCUM code",
        "description": "Description",
        "is_active": "Active",
    },
)


def _errors(form, exc):
    if hasattr(exc, "message_dict"):
        for name, errors in exc.message_dict.items():
            form.add_error(name if name in form.fields else None, errors)
    else:
        form.add_error(None, exc)


def _shown(name, value, accounts):
    """A recorded value as the history shows it."""
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if name == "coolant":
        return Coolant(value).label if value in Coolant.values else value
    if name == "lead":
        if value is None:
            return "No lead"
        account = accounts.get(value)
        return (account.get_full_name() or account.username) if account else "An account removed"
    return value


def _history(kind, obj):
    """The record's recorded changes, oldest first, as history entries: what happened, who, why,
    and each field's value before and after, as the audit events recorded them."""
    from django.contrib.auth import get_user_model

    events = list(
        AuditEvent.objects.filter(object_type=kind.object_type, object_id=str(obj.pk))
        .select_related("actor")
        .order_by("occurred_at", "pk")
    )
    leads = {
        value
        for event in events
        for state in (event.before or {}, event.after or {})
        if (value := state.get("lead")) is not None
    }
    accounts = get_user_model().objects.in_bulk(leads) if leads else {}
    entries = []
    for event in events:
        before, after = event.before or {}, event.after or {}
        changes = []
        if event.action.endswith(".updated"):
            changes = [
                (
                    label,
                    _shown(name, before.get(name), accounts),
                    _shown(name, after.get(name), accounts),
                )
                for name, label in kind.labels.items()
                if name in after and before.get(name) != after.get(name)
            ]
        verb = "added" if event.action.endswith(".created") else "changed"
        entries.append(
            {
                "title": f"{kind.noun.capitalize()} {verb}",
                "action": event.action,
                "at": event.occurred_at,
                "actor": event.actor,
                "reason": event.reason,
                "changes": changes,
            }
        )
    return entries


def _posted_revision(form):
    """The revision a posted form was drawn with, read as the form's own field reads it; None
    when it is missing or unreadable."""
    field_ = form.fields["expected_revision"]
    try:
        return field_.clean(
            field_.widget.value_from_datadict(form.data, form.files, "expected_revision")
        )
    except ValidationError:
        return None


def _stale(form, kind, pk):
    """A form refused by its own checks, on a page drawn before another change to the record:
    say so first, read now, after the form's checks."""
    current = kind.model.objects.filter(pk=pk).values_list("revision", flat=True).first()
    if _posted_revision(form) not in (None, current):
        form.add_error(None, kind.changed)


def _list(request, kind, queryset):
    require_staff(request.user)
    return list_response(
        request,
        queryset=queryset,
        columns=kind.columns,
        default_sort=kind.default_sort,
        form_class=kind.filter,
        search_fields=kind.search_fields,
        filter_fields=kind.filter_fields,
        template=f"{kind.template}_list.html",
        title=kind.title,
        placeholder=kind.placeholder,
        inline=kind.inline,
        extra={"can_keep_catalog": can_keep_catalog(request.user)},
    )


def _detail(request, kind, pk):
    # One reading for the access check and the whole page: the facts and the history agree.
    with one_reading():
        reader = reading_account(request)
        require_staff(reader)
        roles = menu_reading(request, reader)
        queryset = kind.model.objects.all()
        if kind.model is Section:
            queryset = queryset.select_related("lead")
        obj = get_object_or_404(queryset, pk=pk)
        context = {
            "page_title": kind.name_of(obj),
            "list_url": reverse(
                f"{kind.route}-list", query=return_list_params(request, kind.filter)
            ),
            "object": obj,
            "can_keep_catalog": bool(roles["user_roles"].intersection(KEEPER_ROLES)),
            "retired_notice": kind.retired,
            "history": _history(kind, obj),
            **roles,
        }
    return render(request, f"{kind.template}_detail.html", context)


def _create(request, kind):
    require_catalog_keeper(request.user)
    form = kind.form(request.POST if request.method == "POST" else None)
    list_url = reverse(f"{kind.route}-list")
    if request.method == "POST" and form.is_valid():
        try:
            obj = kind.create(actor=request.user, **form.cleaned_data)
        except ValidationError as exc:
            _errors(form, exc)
        except DatabaseError as exc:
            answer_contention(form, exc)  # a deadlock is a stale form, never a server error
        else:
            messages.success(request, f"{kind.name_of(obj)} added.")
            return redirect(f"{kind.route}-detail", pk=obj.pk)
    title = f"New {kind.noun}"
    return render(
        request,
        "catalog/record_form.html",
        {
            "page_title": title,
            "submit_label": f"Create {kind.noun}",
            "form": form,
            "keep": f"{kind.route.split(':')[1]}-new",
            "crumbs": [(kind.title, list_url), (title, None)],
            "cancel_url": list_url,
        },
    )


def _edit(request, kind, pk):
    require_catalog_keeper(request.user)
    obj = get_object_or_404(kind.model, pk=pk)
    # Read before validation, which copies the input onto the instance.
    name, code = kind.name_of(obj), obj.code
    record_url = reverse(f"{kind.route}-detail", kwargs={"pk": obj.pk})
    form = kind.edit_form(
        request.POST if request.method == "POST" else None,
        instance=obj,
        initial={"expected_revision": obj.revision},
    )
    if request.method == "POST" and form.is_valid():
        try:
            kind.update(actor=request.user, **{kind.id_name: obj.pk}, **form.cleaned_data)
        except ValidationError as exc:
            _errors(form, exc)
        except DatabaseError as exc:
            answer_contention(form, exc)  # a deadlock is a stale form, never a server error
        else:
            messages.success(request, "Changes recorded with their reason.")
            return redirect(record_url)
    elif form.is_bound:
        _stale(form, kind, obj.pk)
    return render(
        request,
        "catalog/record_form.html",
        {
            "page_title": f"Edit {name}",
            "submit_label": "Save changes",
            "form": form,
            "object": obj,
            "code": code,
            "noun": kind.noun,
            "inactive_notice": kind.retired,
            "crumbs": [
                (kind.title, reverse(f"{kind.route}-list")),
                (name, record_url),
                ("Edit", None),
            ],
            "cancel_url": record_url,
        },
    )


@login_required
def section_list(request):
    return _list(request, SECTIONS, Section.objects.select_related("lead"))


@transaction.non_atomic_requests  # one_reading opens its own transaction
@login_required
def section_detail(request, pk):
    return _detail(request, SECTIONS, pk)


@login_required
def section_create(request):
    return _create(request, SECTIONS)


@login_required
def section_edit(request, pk):
    return _edit(request, SECTIONS, pk)


@login_required
def specimen_type_list(request):
    return _list(request, SPECIMEN_TYPES, SpecimenType.objects.all())


@transaction.non_atomic_requests
@login_required
def specimen_type_detail(request, pk):
    return _detail(request, SPECIMEN_TYPES, pk)


@login_required
def specimen_type_create(request):
    return _create(request, SPECIMEN_TYPES)


@login_required
def specimen_type_edit(request, pk):
    return _edit(request, SPECIMEN_TYPES, pk)


@login_required
def unit_list(request):
    return _list(request, UNITS, Unit.objects.all())


@transaction.non_atomic_requests
@login_required
def unit_detail(request, pk):
    return _detail(request, UNITS, pk)


@login_required
def unit_create(request):
    return _create(request, UNITS)


@login_required
def unit_edit(request, pk):
    return _edit(request, UNITS, pk)
