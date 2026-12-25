"""Staff pages for accessions: the Accessions list, an accession's page with its animals and
history, receiving one (choose the organizations, then the details and animals), correcting its
details, cancelling it, and the number prefix. Every staff role reads; RECEIVE_ROLES receive,
correct and cancel, and the admin role sets the prefix (accessions.services checks again, on the
account as it holds it). A client portal account is refused every page here."""

from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import OperationalError, transaction
from django.db.models import Exists, OuterRef, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.dateparse import parse_date, parse_datetime
from django.utils.translation import gettext as _

from accessions.bulk_models import has_bulk_register
from accounts import kept
from accounts.models import User
from accounts.roles import require_staff
from animals.models import IdentifierScheme
from clients.models import Client, ClientContact, ClientSite
from core import access
from core.concurrency import one_reading, reading_account
from core.history import changes_basis
from core.ids import whole_number
from core.lab_profile_views import menu_reading
from core.lists import ListQuery, list_response, return_list_params
from core.models import AccessKind, AuditEvent
from core.panels import page_panels
from external_ids.views import identifier_panel

from .animal_records import DuplicateIdentifier
from .days import laboratory_today, laboratory_zone, within_days
from .forms import (
    LIST_FILTERS,
    NEW_ANIMALS_PREFIX,
    SCOPED_LIST_FILTERS,
    AccessionFilter,
    CancelForm,
    CorrectForm,
    NewAnimalForm,
    NewAnimals,
    NumberingForm,
    ReceiveForm,
    ReceiveStartForm,
    quiet_formset,
)
from .group_subjects import COUNT_LABELS
from .models import COLLECTION_BASIS_FIELDS, Accession, Priority, Purpose, Route, Status
from .official import OfficialFormError
from .official_forms import change_rows, receipt_rows, receipt_values
from .official_views import official_panel
from .order_views import order_panel, status_followed
from .orders import CONFLICT
from .permissions import (
    NUMBERING_ROLES,
    RECEIVE_ROLES,
    can_receive,
    can_set_numbering,
    require_numbering_admin,
    require_receiver,
)
from .selectors import (
    accession_subjects,
    collection_premises,
    search_accessions,
    with_parties,
    with_subjects,
)
from .services import (
    ACCESSION_CHANGED,
    CANCELLED,
    REPORT_RELEASED,
    NewAnimalError,
    cancel_accession,
    correct_accession,
    numbering_settings,
    receive_accession,
    update_numbering,
)
from .specimen_models import Specimen
from .specimen_selectors import received_specimens
from .specimen_views import specimen_panel
from .specimens import is_conflict
from .wording import worded

ACCESSION_COLUMNS = {
    "number": "number",
    "received": "received_at",
    "submitter": "submitter__name",
    "reference": "client_reference",
    "priority": "priority",
    "purpose": "purpose",
    "status": "status",
}
CANCELLED_NOTICE = (
    "This accession is cancelled. It keeps its number, which is never given again, and every "
    "detail as it was."
)
MAX_NEW_ANIMALS = 20


def _errors(form, exc):
    if hasattr(exc, "message_dict"):
        for name, errors in exc.message_dict.items():
            form.add_error(name if name in form.fields else None, errors)
    else:
        form.add_error(None, exc)


def _posted_revision(form):
    field = form.fields["expected_revision"]
    try:
        return field.clean(
            field.widget.value_from_datadict(form.data, form.files, "expected_revision")
        )
    except ValidationError:
        return None


def _stale(form, pk):
    """A form refused by its own checks, on a page drawn before another change to the record:
    say so first (read now, after the form's checks)."""
    current = Accession.objects.filter(pk=pk).values_list("revision", flat=True).first()
    if _posted_revision(form) not in (None, current):
        form.add_error(None, ACCESSION_CHANGED)


# --- History ------------------------------------------------------------------------------------

FIELD_LABELS = {
    "submitter_site": "Site",
    "veterinarian": "Submitting veterinarian",
    "owner": "Owner or producer organization",
    "bill_to": "Bill to",
    "collection_premises": "Collection premises",
    "client_reference": "Client's reference",
    "purpose": "Purpose of testing",
    "collected_on": "Collection date",
    "received_at": "Received",
    "received_by": "Received by",
    "route": "How it came",
    "priority": "Priority",
    "history": "Clinical history",
}
PERSONAL_LABELS = {
    "veterinarian_licence": "Licence or accreditation number",
    "owner_name": "Owner's name",
}
CHOICES = {"purpose": Purpose, "route": Route, "priority": Priority}


def _names(events):
    """Names of the organizations, sites, contacts and accounts the events name by id."""
    ids = {"client": set(), "site": set(), "contact": set(), "user": set()}
    kinds = {
        "owner": "client",
        "bill_to": "client",
        "submitter_site": "site",
        "collection_premises": "site",
        "veterinarian": "contact",
        "received_by": "user",
    }
    for event in events:
        for state in (event.before or {}, event.after or {}):
            for name, kind in kinds.items():
                if state.get(name) is not None:
                    ids[kind].add(state[name])
    users = User.objects.filter(pk__in=ids["user"])
    sites = dict(ClientSite.objects.filter(pk__in=ids["site"]).values_list("pk", "name"))
    return {
        "owner": dict(Client.objects.filter(pk__in=ids["client"]).values_list("pk", "name")),
        "bill_to": dict(Client.objects.filter(pk__in=ids["client"]).values_list("pk", "name")),
        "submitter_site": sites,
        "collection_premises": sites,
        "veterinarian": dict(
            ClientContact.objects.filter(pk__in=ids["contact"]).values_list("pk", "name")
        ),
        "received_by": {user.pk: user.get_full_name() or user.username for user in users},
    }


def _shown(name, value, names, *, zone=False):
    if value is None or value == "":
        return "—"
    if name in names:
        return names[name].get(value, value)
    if name in CHOICES:
        return CHOICES[name](value).label if value in CHOICES[name].values else value
    if name == "received_at":
        moment = parse_datetime(value)
        if moment is None:
            return value
        local = moment.astimezone(laboratory_zone())
        if not zone:
            return local.strftime("%Y-%m-%d %H:%M")
        # Two different instants that would read the same (the repeated hour when clocks turn
        # back, or the same minute): the seconds and the numeric offset, which an abbreviation
        # does not always tell apart; the microseconds too when only they differ.
        offset = local.strftime("%z")
        offset = f"{offset[:3]}:{offset[3:]}"
        text = local.strftime("%Y-%m-%d %H:%M:%S")
        if zone == "exact":
            text = f"{text}.{local:%f}"
        return f"{text} {offset}"
    if name == "collected_on":
        day = parse_date(value)
        return day.isoformat() if day else value
    return value


def _premises(state, names):
    """A collection premises in the history: the site's and its organization's names as the event
    recorded them, else (an event written without them) the site's name now."""
    site_id = state.get("collection_premises")
    if site_id is None:
        return "—"
    named = state.get("collection_premises_named")
    if named and len(named) == 3:
        site, organization, account = named
        return f"{site} — {organization} ({account})"
    # Older events lack the account code. Their own site ID distinguishes them after renames.
    label = " — ".join(named) if named else _shown("collection_premises", site_id, names)
    return f"{label} (site #{site_id})"


def _count(value):
    return "Unknown" if value is None else str(value)


def _entry(event, names, marked=()):
    before, after = event.before or {}, event.after or {}
    title = {
        "accession.received": "Accession received",
        "accession.animals_imported": "Animal rows received",
        "accession.corrected": "Details corrected",
        "accession.amended": "Report details corrected",
        "accession.cancelled": "Accession cancelled",
        "accession.status_followed": "Status followed its orders",  # the order tests item
    }.get(event.action, event.action)
    changes = []
    detail = None
    if event.action == "accession.corrected":
        changes = []
        for field, label in FIELD_LABELS.items():
            if field not in after or before.get(field) == after.get(field):
                continue
            if field == "collection_premises":
                changes.append((label, _premises(before, names), _premises(after, names)))
                continue
            pair = (_shown(field, before.get(field), names), _shown(field, after.get(field), names))
            for zone in (True, "exact"):
                if pair[0] != pair[1]:
                    break
                pair = tuple(
                    _shown(field, state.get(field), names, zone=zone) for state in (before, after)
                )
            changes.append((label, *pair))
        for field, label in PERSONAL_LABELS.items():
            if after.get(f"{field}_changed"):
                changes.append((label, "Not shown", "Changed"))
        if "group" in after:
            for field, label in COUNT_LABELS.items():
                old, new = before["group"][field], after["group"][field]
                if old != new:
                    changes.append((label, _count(old), _count(new)))
        if after.get("ages_moved_by_days"):
            days = after["ages_moved_by_days"]
            detail = f"Each animal's age at collection moved by {days} day{'s' * (abs(days) != 1)}."
    elif event.action == "accession.animals_imported":
        detail = f"{after['rows']} animal rows and {len(after['orders'])} test orders."
    elif event.action == "accession.amended":
        detail = "See Reports for the amendment and its reason."
    elif event.action == "accession.received":
        parts = []
        if after.get("animals"):
            parts.append(f"Animals: {', '.join(after['animals'])}.")
        if group := after.get("group"):
            parts.append(f"Group {group['number']} {group['name']}.")
            parts.extend(f"{label}: {_count(group[key])}." for key, label in COUNT_LABELS.items())
        detail = " ".join(parts)
    elif event.action == "accession.status_followed":  # the order tests item
        changes, detail = status_followed(before, after, marked)
    if event.action == "accession.amended":  # names the fields an amendment changed
        basis = not COLLECTION_BASIS_FIELDS.isdisjoint(after.get("fields") or ())
    else:
        basis = event.action == "accession.corrected" and changes_basis(
            before, after, COLLECTION_BASIS_FIELDS
        )
    return {
        "title": title,
        "action": event.action,
        "at": event.occurred_at,
        "actor": event.actor,
        "reason": event.reason,
        "changes": changes,
        "detail": detail,
        "interval_basis": basis,
    }


def _history(accession):
    events = list(
        AuditEvent.objects.filter(object_type="accessions.accession", object_id=str(accession.pk))
        .select_related("actor")
        .order_by("occurred_at", "pk")
    )
    names = _names(events)
    # The accession's demonstration specimens, whose identifiers its history shows labelled.
    marked = set(
        Specimen.objects.filter(accession_id=accession.pk, is_demonstration=True).values_list(
            "code", flat=True
        )
    )
    return [_entry(event, names, marked) for event in events]


# --- Pages --------------------------------------------------------------------------------------


def _refine(queryset, cleaned, *, actor):
    if cleaned.get("client"):
        client = cleaned["client"]
        queryset = queryset.filter(Q(submitter=client) | Q(owner=client))
    if cleaned.get("cancelled") == "yes":
        queryset = queryset.filter(status=Status.CANCELLED)
    elif cleaned.get("cancelled") == "no":
        queryset = queryset.exclude(status=Status.CANCELLED)
    if cleaned.get("specimens") == "none":
        # Received specimens: a derived one always has a received parent on the accession.
        queryset = queryset.exclude(
            Exists(received_specimens().filter(accession_id=OuterRef("pk")))
        )
    # Received from and to are the laboratory's days, whatever zone the request has active.
    queryset = within_days(
        queryset, "received_at", cleaned.get("received_from"), cleaned.get("received_to")
    )
    for name, (_field, apply) in LIST_FILTERS.items():  # filters later apps add, while installed
        if cleaned.get(name):
            queryset = apply(queryset, cleaned[name])
    return search_accessions(SCOPED_LIST_FILTERS.refine(queryset, cleaned, actor), cleaned.get("q"))


# The Accessions list's rows and filters, which its dashboard figures count
# (accessions.dashboard). Every staff role reads it.
ACCESSION_LIST = ListQuery(
    rows=lambda user: with_subjects(with_parties(Accession.objects.all())),
    form_class=AccessionFilter,
    search_fields=(),  # search_accessions, in refine: numbers, references and animals
    filter_fields={"status": "status", "priority": "priority"},
    date_fields=(),  # the laboratory's days, in _refine
    refine=_refine,
    actor_form=True,
)


@login_required
def accession_list(request):
    require_staff(request.user)
    ACCESSION_LIST.require_reader(request.user)
    return list_response(
        request,
        **ACCESSION_LIST.list_kwargs(request.user),
        columns=ACCESSION_COLUMNS,
        default_sort="-received",
        template="accessions/accession_list.html",
        title=_("Accessions"),
        placeholder=_("Number, client's reference, animal, group or pool"),
        inline=("status", "priority"),
        more=("client", "cancelled", "specimens", "received_from", "received_to")
        + tuple(LIST_FILTERS.keys()),
        optional_more=SCOPED_LIST_FILTERS.keys(),
        page_rows=worded,
        extra={
            "can_receive": can_receive(request.user),
            "can_set_numbering": can_set_numbering(request.user),
        },
    )


@transaction.non_atomic_requests  # one_reading opens its own transaction
@login_required
def accession_detail(request, pk):
    # One reading for the access check and the whole page: details, animals and history agree.
    with one_reading():
        reader = reading_account(request)
        require_staff(reader)
        roles = menu_reading(request, reader)
        accession = get_object_or_404(
            with_parties(Accession.objects.select_related("cancelled_by", "created_by")), pk=pk
        )
        registered = has_bulk_register()
        chosen = accession_subjects(accession)
        subjects = list(chosen.select_related("bulk_row__specimen") if registered else chosen)
        paperwork = official_panel(
            accession, receiver=bool(roles["user_roles"].intersection(RECEIVE_ROLES))
        )
        if paperwork["declarations"]:
            access.note(request, AccessKind.RECORD, target=accession)
        context = {
            "page_title": accession.number,
            "list_url": reverse(
                "accessions:list", query=return_list_params(request, AccessionFilter)
            ),
            "accession": accession,
            "subjects": subjects,
            **paperwork,
            "animals": [subject for subject in subjects if subject.animal_id is not None],
            "group": next((subject for subject in subjects if subject.is_group), None),
            "bulk_rows": registered and any(hasattr(subject, "bulk_row") for subject in subjects),
            "premises": collection_premises(accession, subjects=subjects),
            "can_receive": bool(roles["user_roles"].intersection(RECEIVE_ROLES)),
            "cancelled_notice": CANCELLED_NOTICE,
            "history": _history(accession),
            **specimen_panel(accession, roles),  # the specimens item's panel
            **order_panel(accession, roles),  # the order tests item's panel
            **identifier_panel(accession, roles),  # external_ids: identifiers of other systems
            **page_panels("accessions.accession", accession, {**roles, "reader": reader}),
            **roles,
        }
    return render(request, "accessions/accession_detail.html", context)


def _row_fields(organizations):
    return list(NewAnimalForm(organizations=organizations, prefix="x").fields)


def _rows_changed(data, organizations):
    """The posted data with a new-animal row added (Add new animal) or one removed (Remove),
    the rows after it moving up."""
    data = data.copy()
    total_key = f"{NEW_ANIMALS_PREFIX}-TOTAL_FORMS"
    total = min(whole_number(data.get(total_key)) or 0, MAX_NEW_ANIMALS)
    fields = _row_fields(organizations)
    removed = whole_number(data.get("remove_animal"))
    if removed is not None and removed < total:
        for index in range(removed, total - 1):
            for name in fields:
                data.setlist(
                    f"{NEW_ANIMALS_PREFIX}-{index}-{name}",
                    data.getlist(f"{NEW_ANIMALS_PREFIX}-{index + 1}-{name}"),
                )
        for name in fields:
            data.pop(f"{NEW_ANIMALS_PREFIX}-{total - 1}-{name}", None)
        total -= 1
    if "add_animal" in data:
        total = min(total + 1, MAX_NEW_ANIMALS)
    data[total_key] = str(total)
    data[f"{NEW_ANIMALS_PREFIX}-INITIAL_FORMS"] = "0"
    for name in ("add_animal", "remove_animal"):
        data.pop(name, None)
    return data


def _offered(data, exc, formset):
    """The posted data, drawn again with the "save anyway" box: the new animal the notice is about
    carries the token the service signed over what the notice shows (its row's hidden
    confirmation), and the box is cleared, so the person confirms what this page shows."""
    data = data.copy()
    changed = [index for index, row in enumerate(formset.forms) if row.has_changed()]
    data[f"{NEW_ANIMALS_PREFIX}-{changed[exc.index]}-confirmation"] = exc.confirmation
    data["confirm_duplicates_offered"] = "1"
    data.pop("confirm_duplicates", None)
    return data


def _holders(exc):
    return [
        {"scheme": IdentifierScheme(scheme).label, "value": value, "animals": animals}
        for (scheme, value), animals in exc.holders.items()
    ]


def _receive_start(request, start):
    return render(
        request,
        "accessions/receive_start.html",
        {
            "page_title": "Receive accession",
            "form": start,
            "crumbs": [("Accessions", reverse("accessions:list")), ("Receive accession", None)],
            "cancel_url": reverse("accessions:list"),
        },
    )


@login_required
def accession_receive(request):
    require_receiver(request.user)
    chosen = request.GET.get("submitter")
    # A post of the details reads the organizations whatever their status: one deactivated since
    # the page was drawn is refused on the details, with what was typed kept.
    start = ReceiveStartForm(request.GET if chosen else None, any_status=request.method == "POST")
    if not chosen or "change" in request.GET or not start.is_valid():
        return _receive_start(request, start)
    submitter, owner = start.cleaned_data["submitter"], start.cleaned_data["owner"]
    organizations = [client for client in (submitter, owner) if client is not None]
    query = {"submitter": submitter.pk, **({"owner": owner.pk} if owner else {})}
    action = f"{reverse('accessions:receive')}?{urlencode(query)}"
    kwargs = {"submitter": submitter, "owner": owner}
    rows = {"prefix": NEW_ANIMALS_PREFIX, "organizations": organizations}
    holders = []
    if request.method == "POST":
        data = request.POST
        duplicates = bool(data.get("confirm_duplicates_offered"))
        if any(
            key in data
            for key in ("add_animal", "remove_animal", "add_official", "remove_official")
        ):
            data = _rows_changed(change_rows(data), organizations)
            form = ReceiveForm(data, duplicates=duplicates, **kwargs).redraw()
            formset = quiet_formset(NewAnimals(data, **rows))
            official = receipt_rows(form, formset, changing=True)
        else:
            form = ReceiveForm(data, duplicates=duplicates, **kwargs)
            formset = NewAnimals(data, **rows)
            official = receipt_rows(form, formset)
            valid = form.is_valid() and formset.is_valid()
            paperwork = receipt_values(official, formset) if official.is_valid() and valid else []
            if valid and official.is_valid():
                try:
                    accession = receive_accession(
                        actor=request.user,
                        submitter_id=submitter.pk,
                        animals=[animal.pk for animal in form.cleaned_data["animals"]],
                        new_animals=[row.row() for row in formset.forms if row.has_changed()],
                        official_forms=paperwork,
                        confirm_duplicates=bool(form.cleaned_data.get("confirm_duplicates")),
                        **form.details(),
                    )
                except DuplicateIdentifier as exc:
                    holders = _holders(exc)
                    data = _offered(data, exc, formset)
                    form = ReceiveForm(data, duplicates=True, **kwargs)
                    formset = NewAnimals(data, **rows)
                    form.is_valid()  # cleaned again; the notice above the form says why it waits
                    formset.is_valid()
                except OfficialFormError as exc:
                    target = official.forms[exc.index]
                    if hasattr(exc.error, "message_dict"):
                        for name, errors in exc.error.message_dict.items():
                            field = "owner_name" if name == "owner" else name
                            if field in form.fields:
                                form.add_error(field, errors)
                            else:
                                target.add_error(field if field in target.fields else None, errors)
                    else:
                        _errors(target, exc.error)
                except NewAnimalError as exc:
                    changed = [row for row in formset.forms if row.has_changed()]
                    _errors(changed[exc.index], exc.error)
                except ValidationError as exc:
                    _errors(form, exc)
                except OperationalError as exc:
                    if not is_conflict(exc):
                        raise
                    form.add_error(None, CONFLICT)
                else:
                    count = accession.subjects.count()
                    group = form.cleaned_data.get("group")
                    animals = count - int(group is not None)
                    parts = [f"{animals} animal{'s' * (animals != 1)}"] if animals else []
                    if group:
                        parts.append(f"group {group.number}")
                    messages.success(
                        request,
                        f"Accession {accession.number} received with {' and '.join(parts)}.",
                    )
                    return redirect("accessions:detail", pk=accession.pk)
    else:
        now = timezone.localtime(timezone.now(), laboratory_zone()).replace(second=0, microsecond=0)
        form = ReceiveForm(
            initial={
                "received_at": now,
                "received_default": now.isoformat(),
                "received_by": request.user.pk,
                "bill_to": submitter.pk,
            },
            **kwargs,
        )
        offered = "group" in form.fields or form.fields["animals"].queryset.exists()
        formset = NewAnimals(initial=None, **rows)
        if not offered:
            formset = NewAnimals(
                **rows,
                data={
                    f"{NEW_ANIMALS_PREFIX}-TOTAL_FORMS": "1",
                    f"{NEW_ANIMALS_PREFIX}-INITIAL_FORMS": "0",
                },
            )
            quiet_formset(formset)
        official = receipt_rows(form, formset)
    if official.is_bound and official.total_error_count():
        form.add_error(None, "Check the official forms below. Nothing was saved.")
    return render(
        request,
        "accessions/receive_form.html",
        {
            "page_title": "Receive accession",
            "submit_label": "Receive accession",
            "form": form,
            "formset": formset,
            "official": official,
            "submitter": submitter,
            "owner": owner,
            "action": action,
            "can_add_row": formset.total_form_count() < MAX_NEW_ANIMALS,
            "bulk_url": reverse("accessions:bulk-receive", query=query)
            if has_bulk_register()
            else None,
            "start_url": f"{reverse('accessions:receive')}?{urlencode(query)}&change=1",
            "restart_url": reverse("accessions:receive"),
            "holders": holders,
            "keep": "accession-receive",
            "crumbs": [("Accessions", reverse("accessions:list")), ("Receive accession", None)],
            "cancel_url": reverse("accessions:list"),
        },
    )


@login_required
def accession_correct(request, pk):
    require_receiver(request.user)
    accession = get_object_or_404(Accession.objects.select_related("submitter"), pk=pk)
    record_url = reverse("accessions:detail", kwargs={"pk": accession.pk})
    if accession.is_cancelled:
        messages.error(request, CANCELLED)
        return redirect(record_url)
    number, submitter = accession.number, accession.submitter
    data = request.POST if request.method == "POST" else None
    initial = {"expected_revision": accession.revision}
    form = CorrectForm(data, instance=accession, initial=initial)
    if request.method == "POST" and form.is_valid():
        try:
            correct_accession(
                actor=request.user,
                accession_id=accession.pk,
                expected_revision=form.cleaned_data["expected_revision"],
                reason=form.cleaned_data["reason"],
                **form.changes(),
            )
        except ValidationError as exc:
            _errors(form, exc)
        else:
            messages.success(request, "Corrections recorded with their reason.")
            return redirect(record_url)
    elif form.is_bound:
        _stale(form, accession.pk)
    # What was typed is kept when a session limit signs the person out (accounts.kept), with the
    # revision it was typed against (CorrectForm.kept_revision); a copy given back is taken and
    # the page drawn in one transaction.
    # A savepoint also rolls the take back when this request already has a transaction.
    with one_reading(), transaction.atomic():
        marker = kept.prepare(request, form, f"accession-correct-{accession.pk}")
        if marker and marker.get("restored"):
            form.ask_for_premises_again()
        elif (
            form.is_bound and "collection_premises" not in form.data and not form.reselect_premises
        ):
            # Redisplay the stored choice on an invalid form from the previous release.
            form.data = form.data.copy()
            form.data["collection_premises"] = form.initial["collection_premises"]
        return render(
            request,
            "accessions/correct_form.html",
            {
                "page_title": f"Correct {number}",
                "submit_label": "Save corrections",
                "form": form,
                "number": number,
                "submitter": submitter,
                "kept": marker,
                "crumbs": [
                    ("Accessions", reverse("accessions:list")),
                    (number, record_url),
                    ("Correct details", None),
                ],
                "cancel_url": record_url,
            },
        )


@login_required
def accession_cancel(request, pk):
    require_receiver(request.user)
    accession = get_object_or_404(Accession, pk=pk)
    record_url = reverse("accessions:detail", kwargs={"pk": accession.pk})
    if accession.is_cancelled:
        messages.error(request, CANCELLED)
        return redirect(record_url)
    if accession.is_reported and request.method != "POST":
        messages.error(request, REPORT_RELEASED)
        return redirect(record_url)
    data = request.POST if request.method == "POST" else None
    form = CancelForm(data, initial={"expected_revision": accession.revision})
    if request.method == "POST" and form.is_valid():
        try:
            cancel_accession(
                actor=request.user,
                accession_id=accession.pk,
                expected_revision=form.cleaned_data["expected_revision"],
                reason=form.cleaned_data["reason"],
            )
        except ValidationError as exc:
            _errors(form, exc)
        else:
            messages.success(request, f"Accession {accession.number} cancelled.")
            return redirect(record_url)
    elif form.is_bound:
        _stale(form, accession.pk)
    return render(
        request,
        "accessions/cancel_form.html",
        {
            "page_title": f"Cancel {accession.number}",
            "submit_label": "Cancel accession",
            "form": form,
            "accession": accession,
            "crumbs": [
                ("Accessions", reverse("accessions:list")),
                (accession.number, record_url),
                ("Cancel accession", None),
            ],
            "cancel_url": record_url,
        },
    )


@login_required
def numbering_edit(request):
    require_numbering_admin(request.user)
    row = numbering_settings()
    data = request.POST if request.method == "POST" else None
    form = NumberingForm(data, instance=row, initial={"expected_revision": row.revision})
    if request.method == "POST" and form.is_valid():
        try:
            update_numbering(
                actor=request.user,
                expected_revision=form.cleaned_data["expected_revision"],
                number_prefix=form.cleaned_data["number_prefix"],
                reason=form.cleaned_data["reason"],
            )
        except ValidationError as exc:
            _errors(form, exc)
        else:
            # Read on the Accessions list, which is in the person's language.
            messages.success(request, _("Accession numbering saved. New numbers use it."))
            return redirect("accessions:list")
    year = laboratory_today().year
    return render(
        request,
        "accessions/numbering_form.html",
        {
            "page_title": "Accession numbers",
            "submit_label": "Save numbering",
            "form": form,
            "example_year": year % 100,
            "roles": NUMBERING_ROLES,
            "crumbs": [("Accessions", reverse("accessions:list")), ("Accession numbers", None)],
            "cancel_url": reverse("accessions:list"),
        },
    )
