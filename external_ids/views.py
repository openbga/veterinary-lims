"""Staff pages for identifiers of other systems: finding records by one, the panel on an
accession's, an animal's and a specimen's page, adding, correcting and ending one, an identifier's
page with its history, and the list, page and forms of the laboratory's systems.

Every staff role reads; the roles that change a record change its identifiers
(external_ids.permissions.CHANGE_ROLES) and SYSTEM_ROLES keep the systems. external_ids.services
checks again, on the account as it holds it. A client portal account is refused every page here.
"""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import OperationalError, transaction
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import translation
from django.utils.html import format_html
from django.utils.translation import gettext, gettext_noop

from accessions.models import Accession
from accessions.specimen_models import Specimen
from accounts.roles import require_staff
from animals.models import Animal
from core.concurrency import one_reading, reading_account
from core.ids import whole_number
from core.lab_profile_views import menu_reading
from core.lists import list_response, return_list_params
from core.models import AuditEvent
from core.templatetags.interface_language import in_order

from .forms import (
    AddIdentifierForm,
    CorrectIdentifierForm,
    EndIdentifierForm,
    IdentifierFilter,
    SystemEditForm,
    SystemFilter,
    SystemForm,
)
from .models import ExternalIdentifier, ExternalSystem, RecordKind
from .permissions import (
    CHANGE_ROLES,
    SYSTEM_ROLES,
    can_keep_systems,
    require_any_identifier_changer,
    require_identifier_changer,
    require_system_keeper,
)
from .selectors import kind_of, record_identifiers, search_identifiers, with_records
from .services import (
    ANIMAL_INACTIVE,
    CANCELLED,
    CONFLICT,
    ENDED,
    IDENTIFIER_CHANGED,
    SYSTEM_CHANGED,
    add_identifier,
    correct_identifier,
    create_system,
    end_identifier,
    is_conflict,
    record_label,
    update_system,
)
from .templatetags.external_identifiers import lab_zone

# PostgreSQL's bigint: an id above it names no record (an int path converter takes any length).
MAX_ID = 2**63 - 1

RETIRED_SYSTEM = (
    "This system is retired. Identifiers it gave stay on their records; it is not offered for new "
    "ones."
)
ENDED_NOTICE = (
    "This identifier has ended. It stays on the record as it was, and its value may be given to "
    "another record."
)
NOT_ANIMAL_OWN = gettext_noop(
    "Numbers other systems give this animal, such as a practice's patient number. The animal's "
    "own ear tags, microchips and tattoos are under Identifiers above."
)


def _errors(form, exc):
    if hasattr(exc, "message_dict"):
        for name, errors in exc.message_dict.items():
            form.add_error(name if name in form.fields else None, errors)
    else:
        form.add_error(None, exc)


def _call(form, service, **kwargs):
    """Run `service`; a refusal goes on `form` with what was typed kept, and so does a deadlock
    or serialization failure PostgreSQL raised (nothing was saved). Returns the result or
    None."""
    try:
        return service(**kwargs)
    except ValidationError as exc:
        _errors(form, exc)
    except OperationalError as exc:
        if not is_conflict(exc):
            raise
        form.add_error(None, CONFLICT)
    return None


def _render_kept(request, template, context):
    """Render a form page that gives back recovered typing (accounts.kept, `keep`) in one
    transaction with taking the copy."""
    with transaction.atomic():
        return render(request, template, context)


def _stale(form, model, pk, message):
    """A form refused by its own checks, on a page drawn before another change to the record:
    say so first (read now, after the form's checks)."""
    current = model.objects.filter(pk=pk).values_list("revision", flat=True).first()
    posted = whole_number(form.data.get("expected_revision"))
    if posted is not None and posted != current:
        form.add_error(None, message)


def _stale_identifier(form, pk):
    """As _stale, for an identifier: its shown revision (its own and its system's) read now."""
    current = ExternalIdentifier.objects.select_related("system").filter(pk=pk).first()
    posted = whole_number(form.data.get("expected_revision"))
    if current is not None and posted is not None and posted != current.shown_revision:
        form.add_error(None, IDENTIFIER_CHANGED)


def _id(pk):
    """`pk` from an int path converter, or not found when no bigint holds it."""
    if pk > MAX_ID:
        raise Http404
    return pk


# --- Records ------------------------------------------------------------------------------------

RECORD_MODELS = {
    RecordKind.ACCESSION: Accession,
    RecordKind.ANIMAL: Animal,
    RecordKind.SPECIMEN: Specimen,
}
RECORD_ROUTES = {
    RecordKind.ACCESSION: "accessions:detail",
    RecordKind.ANIMAL: "animal:detail",
    RecordKind.SPECIMEN: "accessions:specimen-detail",
}
RECORD_LISTS = {
    RecordKind.ACCESSION: ("Accessions", "accessions:list"),
    RecordKind.ANIMAL: ("Animals", "animal:list"),
    RecordKind.SPECIMEN: ("Accessions", "accessions:list"),
}


def _kind(value):
    if value not in RecordKind.values:
        raise Http404
    return RecordKind(value)


def record_url(kind, record_id):
    """The record's own page: an accession's, an animal's or a specimen's."""
    return reverse(RECORD_ROUTES[RecordKind(kind)], kwargs={"pk": record_id})


def _is_open(kind, record):
    """Whether the record takes new and corrected identifiers: not a cancelled accession, a
    specimen of one, or an inactive animal (external_ids.services decides again under lock)."""
    if kind == RecordKind.ACCESSION:
        return not record.is_cancelled
    if kind == RecordKind.SPECIMEN:
        return not record.accession.is_cancelled
    return record.is_active


def _closed_message(kind):
    return ANIMAL_INACTIVE if kind == RecordKind.ANIMAL else CANCELLED


def _record(kind, pk):
    queryset = RECORD_MODELS[kind].objects.all()
    if kind == RecordKind.SPECIMEN:
        queryset = queryset.select_related("accession")
    return get_object_or_404(queryset, pk=_id(pk))


def _record_crumbs(kind, record):
    section, list_name = RECORD_LISTS[kind]
    crumbs = [(section, reverse(list_name))]
    if kind == RecordKind.SPECIMEN:
        crumbs.append(
            (record.accession.number, record_url(RecordKind.ACCESSION, record.accession_id))
        )
    crumbs.append((record_label(kind, record, shown=True), record_url(kind, record.pk)))
    return crumbs


# --- The panel on a record's page ---------------------------------------------------------------

ADDED_TO_ANIMAL = gettext_noop("Identifier of {system} added to Animal {number}.")
CORRECTED = gettext_noop("Identifier corrected; the history keeps the earlier one.")
ENDED_NOW = gettext_noop("Identifier ended; it stays on the record as ended.")


def _on_record(kind, text, **records):
    """What a record's own page confirms or refuses: in the person's language on an animal's page,
    which is translated (core.language), and in English on an accession's or a specimen's, which
    are not. The `records` named stay as entered."""
    with translation.override(translation.get_language() if kind == RecordKind.ANIMAL else "en"):
        text = gettext(text)
        if not records:  # format_html takes no text without values
            return text
        return format_html(text, **{name: in_order(value) for name, value in records.items()})


def identifier_panel(record, roles):
    """The "External identifiers" panel of an accession's, animal's or specimen's page,
    read in the page's reading (its view calls this inside its one_reading): the identifiers the
    record carries, current ones first, and whether the reader may add or change them."""
    kind = kind_of(record)
    may_change = bool(roles["user_roles"].intersection(CHANGE_ROLES[kind]))
    open_ = _is_open(kind, record)
    return {
        "external_identifiers": list(record_identifiers(record, include_ended=True)),
        "external_identifier_kind": kind.value,
        "external_identifiers_open": open_,
        "can_add_identifiers": may_change and open_,
        "can_change_identifiers": may_change,
        "add_identifier_url": reverse(
            "external_ids:add", kwargs={"kind": kind.value, "pk": record.pk}
        ),
        "not_animal_own": NOT_ANIMAL_OWN,
    }


# --- Find by identifier -------------------------------------------------------------------------

FIND_COLUMNS = {"value": "key", "system": "system__name", "kind": "kind"}


@login_required
def find(request):
    require_staff(request.user)
    # The grid trims its search text. Only a genuinely empty input opens a system's inventory.
    query = request.GET.get("q", "")

    def found(queryset, cleaned):
        return search_identifiers(query, system=cleaned["system"], kind=cleaned["kind"] or None)

    return list_response(
        request,
        queryset=ExternalIdentifier.objects.none(),
        columns=FIND_COLUMNS,
        default_sort="value",
        form_class=IdentifierFilter,
        search_fields=(),
        filter_fields={},
        template="external_ids/find.html",
        title="Find by identifier",
        placeholder="Identifier as another system writes it",
        inline=("system", "kind"),
        refine=found,
        extra={"q": query, "searched": bool(query or request.GET.get("system"))},
    )


# --- History ------------------------------------------------------------------------------------

IDENTIFIER_TITLES = {
    "external_identifier.added": "Identifier added",
    "external_identifier.corrected": "Identifier corrected",
    "external_identifier.ended": "Identifier ended",
}


def _identifier_history(identifier, kind, record):
    events = AuditEvent.objects.filter(
        object_type="external_ids.externalidentifier", object_id=str(identifier.pk)
    ).select_related("actor")
    entries = []
    for event in events.order_by("occurred_at", "pk"):
        before, after = event.before or {}, event.after or {}
        changes = []
        if event.action == "external_identifier.corrected":
            changes.append(("Identifier", before.get("value") or "—", after.get("value") or "—"))
        detail = None
        if event.action == "external_identifier.added":
            # The record as the page shows it (a demonstration specimen with its label); the
            # stored payload names it plainly. An identifier never moves to another record.
            detail = f"{after.get('value')} on {record_label(kind, record, shown=True)}."
        entries.append(
            {
                "title": IDENTIFIER_TITLES.get(event.action, event.action),
                "action": event.action,
                "at": lab_zone(event.occurred_at),  # the laboratory's day and time
                "actor": event.actor,
                "reason": event.reason,
                "changes": changes,
                "detail": detail,
            }
        )
    return entries


def _system_history(row):
    events = AuditEvent.objects.filter(
        object_type="external_ids.externalsystem", object_id=str(row.pk)
    ).select_related("actor")
    labels = {"name": "Name", "scheme": "Scheme", "is_active": "Active"}
    entries = []
    for event in events.order_by("occurred_at", "pk"):
        before, after = event.before or {}, event.after or {}
        changes = [
            (label, _shown(before.get(name)), _shown(after.get(name)))
            for name, label in labels.items()
            if event.action.endswith(".updated") and before.get(name) != after.get(name)
        ]
        verb = "added" if event.action.endswith(".created") else "changed"
        entries.append(
            {
                "title": f"System {verb}",
                "action": event.action,
                "at": lab_zone(event.occurred_at),  # the laboratory's day and time
                "actor": event.actor,
                "reason": event.reason,
                "changes": changes,
            }
        )
    return entries


def _shown(value):
    if value is None or value == "":
        return "—"
    if isinstance(value, bool):
        return "Yes" if value else "No"
    return value


# --- Identifier pages ---------------------------------------------------------------------------


@login_required
def identifier_add(request, kind, pk):
    kind = _kind(kind)
    require_identifier_changer(request.user, kind)
    record = _record(kind, pk)
    back = record_url(kind, record.pk)
    label = record_label(kind, record, shown=True)
    if not _is_open(kind, record) and request.method != "POST":
        messages.error(request, _on_record(kind, _closed_message(kind)))
        return redirect(back)
    form = AddIdentifierForm(
        request.POST if request.method == "POST" else None, kind=kind, record=record
    )
    if request.method == "POST" and form.is_valid():
        added = _call(
            form,
            add_identifier,
            actor=request.user,
            kind=kind.value,
            record_id=record.pk,
            system=form.cleaned_data["system"].pk,
            value=form.cleaned_data["value"],
            system_shown=form.system_shown,
        )
        if added is not None:
            said = f"Identifier of {form.system_shown} added to {label}."
            if kind == RecordKind.ANIMAL:
                said = _on_record(
                    kind, ADDED_TO_ANIMAL, system=form.system_shown, number=record.number
                )
            messages.success(request, said)
            # The record's page itself, not its panel's fragment: the dialog opened from that
            # page reloads it only for another address.
            return redirect(back)
    return _render_kept(
        request,
        "external_ids/identifier_form.html",
        {
            "page_title": f"Add external identifier to {label}",
            "submit_label": "Add external identifier",
            "form": form,
            "record_label": label,
            "keep": f"external-identifier-add-{kind.value}",
            "keep_id": record.pk,
            "crumbs": [*_record_crumbs(kind, record), ("Add external identifier", None)],
            "cancel_url": back,
        },
    )


@transaction.non_atomic_requests  # one_reading opens its own transaction
@login_required
def identifier_detail(request, pk):
    # One reading for the access check and the whole page: the facts and the history agree.
    with one_reading():
        reader = reading_account(request)
        require_staff(reader)
        roles = menu_reading(request, reader)
        identifier = get_object_or_404(with_records(ExternalIdentifier.objects), pk=_id(pk))
        kind = RecordKind(identifier.kind)
        record = identifier.record
        may_change = bool(roles["user_roles"].intersection(CHANGE_ROLES[kind]))
        open_ = _is_open(kind, record)
        current = not identifier.is_ended
        context = {
            # Never the value in a title (ExternalIdentifier.__str__): it is in the facts.
            "page_title": f"{identifier.system.scheme} on {record_label(kind, record, shown=True)}",
            "identifier": identifier,
            "system": identifier.system,
            "record": record,
            "record_label": record_label(kind, record, shown=True),
            "record_url": record_url(kind, record.pk),
            "crumbs": [*_record_crumbs(kind, record), (identifier.system.scheme, None)],
            "can_correct": may_change and current and open_,
            "can_end": may_change and current,
            "closed_notice": None if open_ else _closed_message(kind),
            "ended_notice": ENDED_NOTICE,
            "history": _identifier_history(identifier, kind, record),
            **roles,
        }
    return render(request, "external_ids/identifier_detail.html", context)


def _for_change(request, pk):
    """The identifier and its record for a correct or end page: a role that changes identifiers
    on some kind of record is checked before the identifier is read, then the role for its own
    kind."""
    require_any_identifier_changer(request.user)
    identifier = get_object_or_404(with_records(ExternalIdentifier.objects), pk=_id(pk))
    kind = RecordKind(identifier.kind)
    require_identifier_changer(request.user, kind)
    return identifier, kind, identifier.record


def _change_page(request, identifier, kind, record, form, *, title, submit, keep):
    page_url = reverse("external_ids:detail", kwargs={"pk": identifier.pk})
    return _render_kept(
        request,
        "external_ids/identifier_form.html",
        {
            "page_title": title,
            "submit_label": submit,
            "form": form,
            "identifier": identifier,
            "record_label": record_label(kind, record, shown=True),
            "keep": keep,
            "keep_id": identifier.pk,
            "crumbs": [
                *_record_crumbs(kind, record),
                (identifier.system.scheme, page_url),
                (submit, None),
            ],
            "cancel_url": page_url,
        },
    )


@login_required
def identifier_correct(request, pk):
    identifier, kind, record = _for_change(request, pk)
    page_url = reverse("external_ids:detail", kwargs={"pk": identifier.pk})
    if request.method != "POST":
        if identifier.is_ended:
            messages.error(request, ENDED)
            return redirect(page_url)
        if not _is_open(kind, record):
            messages.error(request, _closed_message(kind))
            return redirect(page_url)
    form = CorrectIdentifierForm(
        request.POST if request.method == "POST" else None, identifier=identifier
    )
    if request.method == "POST" and form.is_valid():
        done = _call(
            form,
            correct_identifier,
            actor=request.user,
            identifier_id=identifier.pk,
            expected_revision=form.cleaned_data["expected_revision"],
            value=form.cleaned_data["value"],
            reason=form.cleaned_data["reason"],
        )
        if done is not None:
            messages.success(request, _on_record(kind, CORRECTED))
            return redirect(record_url(kind, record.pk))
    elif form.is_bound:
        _stale_identifier(form, identifier.pk)
    return _change_page(
        request,
        identifier,
        kind,
        record,
        form,
        title="Correct external identifier",
        submit="Correct external identifier",
        keep="external-identifier-correct",
    )


@login_required
def identifier_end(request, pk):
    identifier, kind, record = _for_change(request, pk)
    if identifier.is_ended and request.method != "POST":
        messages.error(request, ENDED)
        return redirect("external_ids:detail", pk=identifier.pk)
    form = EndIdentifierForm(
        request.POST if request.method == "POST" else None, identifier=identifier
    )
    if request.method == "POST" and form.is_valid():
        done = _call(
            form,
            end_identifier,
            actor=request.user,
            identifier_id=identifier.pk,
            expected_revision=form.cleaned_data["expected_revision"],
            reason=form.cleaned_data["reason"],
        )
        if done is not None:
            messages.success(request, _on_record(kind, ENDED_NOW))
            return redirect(record_url(kind, record.pk))
    elif form.is_bound:
        _stale_identifier(form, identifier.pk)
    return _change_page(
        request,
        identifier,
        kind,
        record,
        form,
        title="End external identifier",
        submit="End external identifier",
        keep="external-identifier-end",
    )


# --- Systems ------------------------------------------------------------------------------------

SYSTEM_COLUMNS = {"name": "name", "scheme": "scheme", "code": "code", "is_active": "is_active"}


@login_required
def system_list(request):
    require_staff(request.user)
    return list_response(
        request,
        queryset=ExternalSystem.objects.all(),
        columns=SYSTEM_COLUMNS,
        default_sort="name",
        form_class=SystemFilter,
        search_fields=("name", "scheme", "code"),
        filter_fields={},
        template="external_ids/system_list.html",
        title="External systems",
        placeholder="Name, scheme or code",
        inline=("active",),
        extra={"can_keep_systems": can_keep_systems(request.user)},
    )


@transaction.non_atomic_requests  # one_reading opens its own transaction
@login_required
def system_detail(request, pk):
    with one_reading():
        reader = reading_account(request)
        require_staff(reader)
        roles = menu_reading(request, reader)
        row = get_object_or_404(ExternalSystem, pk=_id(pk))
        context = {
            "page_title": str(row),
            "list_url": reverse(
                "external_ids:system-list", query=return_list_params(request, SystemFilter)
            ),
            "object": row,
            "current": row.identifiers.filter(ended_at__isnull=True).count(),
            "find_url": reverse("external_ids:find", query={"system": row.pk}),
            "can_keep_systems": bool(roles["user_roles"].intersection(SYSTEM_ROLES)),
            "retired_notice": RETIRED_SYSTEM,
            "history": _system_history(row),
            **roles,
        }
    return render(request, "external_ids/system_detail.html", context)


@login_required
def system_create(request):
    require_system_keeper(request.user)
    form = SystemForm(request.POST if request.method == "POST" else None)
    list_url = reverse("external_ids:system-list")
    if request.method == "POST" and form.is_valid():
        row = _call(
            form,
            create_system,
            actor=request.user,
            code=form.cleaned_data["code"],
            name=form.cleaned_data["name"],
            scheme=form.cleaned_data["scheme"],
        )
        if row is not None:
            messages.success(request, f"{row} added.")
            return redirect("external_ids:system-detail", pk=row.pk)
    return _render_kept(
        request,
        "external_ids/system_form.html",
        {
            "page_title": "New system",
            "submit_label": "Create system",
            "form": form,
            "keep": "external-system-new",
            "crumbs": [("External systems", list_url), ("New system", None)],
            "cancel_url": list_url,
        },
    )


@login_required
def system_edit(request, pk):
    require_system_keeper(request.user)
    row = get_object_or_404(ExternalSystem, pk=_id(pk))
    label, code = str(row), row.code  # read before validation copies the input onto the row
    page_url = reverse("external_ids:system-detail", kwargs={"pk": row.pk})
    form = SystemEditForm(
        request.POST if request.method == "POST" else None,
        instance=row,
        initial={"expected_revision": row.revision},
    )
    if request.method == "POST" and form.is_valid():
        done = _call(
            form,
            update_system,
            actor=request.user,
            system_id=row.pk,
            expected_revision=form.cleaned_data["expected_revision"],
            reason=form.cleaned_data["reason"],
            name=form.cleaned_data["name"],
            scheme=form.cleaned_data["scheme"],
            is_active=form.cleaned_data["is_active"],
        )
        if done is not None:
            messages.success(request, "Changes recorded with their reason.")
            return redirect(page_url)
    elif form.is_bound:
        _stale(form, ExternalSystem, row.pk, SYSTEM_CHANGED)
    return _render_kept(
        request,
        "external_ids/system_form.html",
        {
            "page_title": f"Edit {label}",
            "submit_label": "Save changes",
            "form": form,
            "object": row,
            "code": code,
            "inactive_notice": RETIRED_SYSTEM,
            "keep": "external-system-edit",
            "keep_id": row.pk,
            "crumbs": [
                ("External systems", reverse("external_ids:system-list")),
                (label, page_url),
                ("Edit", None),
            ],
            "cancel_url": page_url,
        },
    )
