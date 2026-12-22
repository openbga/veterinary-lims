"""Staff pages for specimens and the laboratory's rejection reasons: the Specimens panel on an
accession's page, recording a specimen, a specimen's page with its history, deciding one on
receipt, correcting one, and the list, page and forms of the rejection reasons.

Every staff role reads; RECORD_ROLES record and decide specimens on an open accession,
CORRECT_ROLES correct them, and REASON_ROLES keep the rejection reasons (accessions.specimens
checks again, on the account as it holds it). A client portal account is refused every page here.
"""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import OperationalError, transaction
from django.db.models import prefetch_related_objects
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.dateparse import parse_date

from accounts.roles import require_staff
from catalog.models import SpecimenType
from core.concurrency import one_reading, reading_account
from core.history import changes_basis
from core.ids import whole_number
from core.lab_profile_views import menu_reading
from core.lists import list_response, return_list_params
from core.models import AuditEvent
from external_ids.views import identifier_panel

from .models import COLLECTION_BASIS_FIELDS, Accession
from .order_views import specimen_order_panel
from .pool_rules import RELEASED, pools_open
from .pool_selectors import membership_open, revision_history
from .specimen_forms import (
    AddSpecimenForm,
    BenchAddForm,
    BenchDecideForm,
    CorrectSpecimenForm,
    DecideForm,
    ReasonFilter,
    RejectionReasonEditForm,
    RejectionReasonForm,
    SpecimenForm,
)
from .specimen_models import (
    ContainerProblem,
    CoolantState,
    Decision,
    DerivedKind,
    RejectionReason,
    Specimen,
)
from .specimen_permissions import (
    CORRECT_ROLES,
    REASON_ROLES,
    RECORD_ROLES,
    can_correct_specimens,
    can_keep_reasons,
    require_reason_keeper,
    require_specimen_corrector,
    require_specimen_recorder,
)
from .specimen_selectors import specimens_with_lineage
from .specimens import (
    CANCELLED,
    CONFLICT,
    REASON_CHANGED,
    SPECIMEN_CHANGED,
    add_specimen,
    correct_specimen,
    create_rejection_reason,
    decide_specimen,
    is_conflict,
    update_rejection_reason,
)

DECIDED = "This specimen is already decided. Correct it with a reason instead."
RETIRED_REASON = (
    "This rejection reason is retired. Specimens rejected with it keep it; it is not offered for "
    "new rejections."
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
        form = context["form"]
        if isinstance(form, SpecimenForm) and form.is_bound:
            form.draw_offer()
        return render(request, template, context)


def _posted_revision(form):
    return whole_number(form.data.get("expected_revision"))


def _stale(form, model, pk, message):
    """A form refused by its own checks, on a page drawn before another change to the record:
    say so first (read now, after the form's checks)."""
    current = model.objects.filter(pk=pk).values_list("revision", flat=True).first()
    posted = _posted_revision(form)
    if posted is not None and posted != current:
        form.add_error(None, message)


# --- The panel on the accession's page ----------------------------------------------------------


def specimen_panel(accession, roles):
    """The accession page's Specimens panel, read in the page's reading (accessions.views calls
    this inside its one_reading): the specimens in their order, and whether the reader may
    record one."""
    held = roles["user_roles"]
    specimens = specimens_with_lineage(accession)
    eligible = {}
    pool_subjects = []
    for row in specimens:
        source = row.specimen
        if source.subject.is_pool:
            pool_subjects.append(source.subject)
        elif source.is_testable and source.subject.animal_id is not None:
            eligible.setdefault(source.subject.species_id, set()).add(source.subject_id)
    # Historical pages have no such subjects and can be read before the pool table exists.
    prefetch_related_objects(pool_subjects, "pool")
    return {
        "specimens": specimens,
        "can_record_pool": bool(held.intersection(RECORD_ROLES))
        and pools_open(accession)
        and any(len(subjects) > 1 for subjects in eligible.values()),
        "can_record_specimens": bool(held.intersection(RECORD_ROLES))
        and not accession.is_cancelled,
        # The labels item (labels.permissions.PRINT_ROLES is RECORD_ROLES).
        "can_print_labels": bool(held.intersection(RECORD_ROLES))
        and not accession.is_cancelled
        and bool(specimens),
    }


# --- History ------------------------------------------------------------------------------------

LABELS = {
    "kind": "Kind",
    "made_on": "Date made",
    "animal": "Animal",
    "group": "Group",
    "specimen_type_code": "Specimen type",
    "containers": "Containers",
    "collected_on": "Collection date",
    "coolant_state": "Coolant on arrival",
    "container_problems": "Container problems",
    "decision": "Decision",
    "deviation": "Deviation",
    "client_consulted": "Client consulted",
    "client_asked": "Client asked for testing to go ahead",
    "report_statement": "Statement for the report",
    "rejection_reason_label": "Reason for rejecting",
    "rejection_note": "Note on the rejection",
}
TITLES = {
    "specimen.derived": "Derived specimen recorded",
    "specimen.derived_corrected": "Derived specimen corrected",
    "specimen.added": "Specimen recorded",
    "specimen.pool_recorded": "Pool membership recorded",
    "specimen.pool_corrected": "Pool membership corrected",
    "specimen.decided": "Decision recorded",
    "specimen.corrected": "Specimen corrected",
}


def _value(name, value):
    if value is None or value == "" or value == []:
        return "—"
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if name == "kind":
        return dict(DerivedKind.choices).get(value, value)
    if name == "coolant_state":
        return CoolantState(value).label if value in CoolantState.values else value
    if name == "decision":
        return Decision(value).label if value in Decision.values else value
    if name == "container_problems":
        labels = dict(ContainerProblem.choices)
        return ", ".join(labels.get(item, item) for item in value)
    if name == "collected_on":
        day = parse_date(value) if isinstance(value, str) else None
        return day.isoformat() if day else value
    return value


def _type_name(state, names):
    """A specimen type as an event names it: by the name it had then, which the event keeps; an
    event written before names were kept shows the type's current name (`names`, by code)."""
    code = state.get("specimen_type_code")
    if code is None:
        return "—"
    return state.get("specimen_type_name") or names.get(code, code)


def _specimen_history(specimen, parent):
    events = list(
        AuditEvent.objects.filter(object_type="accessions.specimen", object_id=str(specimen.pk))
        .select_related("actor")
        .order_by("occurred_at", "pk")
    )
    names = dict(SpecimenType.objects.values_list("code", "name"))
    entries = []
    for event in events:
        before, after = event.before or {}, event.after or {}
        changes = []
        if event.action in ("specimen.corrected", "specimen.decided", "specimen.derived_corrected"):
            for name, label in LABELS.items():
                if name not in after or before.get(name) == after.get(name):
                    continue
                if name in ("animal", "group") and name not in before:
                    previous = before.get("group") or before.get("animal")
                    if previous:
                        changes.append(("Animal or group", previous, after[name]))
                        continue
                pair = [_value(name, before.get(name)), _value(name, after.get(name))]
                if name == "specimen_type_code":
                    pair = [_type_name(state, names) for state in (before, after)]
                changes.append((label, *pair))
        detail = None
        if event.action == "specimen.added":
            decision = _value("decision", after.get("decision"))
            detail = f"{specimen.display_code}: {decision}."
        elif event.action in ("specimen.pool_recorded", "specimen.pool_corrected"):
            detail = f"Membership {after['number']} · {len(after['members'])} member specimens."
        elif event.action == "specimen.derived":
            detail = (
                f"{_value('kind', after.get('kind'))} of {parent.display_code}, made "
                f"{after.get('made_on')}. Specimen type: {_type_name(after, names)}."
            )
        entries.append(
            {
                "title": TITLES.get(event.action, event.action),
                "action": event.action,
                "at": event.occurred_at,
                "actor": event.actor,
                "reason": event.reason,
                "changes": changes,
                "detail": detail,
                "interval_basis": event.action
                in ("specimen.corrected", "specimen.derived_corrected")
                and changes_basis(before, after, COLLECTION_BASIS_FIELDS),
            }
        )
    return entries


# --- Specimen pages -----------------------------------------------------------------------------


def _accession_url(accession):
    return reverse("accessions:detail", kwargs={"pk": accession.pk}) + "#specimens-heading"


@login_required
def specimen_add(request, pk):
    require_specimen_recorder(request.user)
    accession = get_object_or_404(Accession, pk=pk)
    record_url = _accession_url(accession)
    if accession.is_cancelled:
        messages.error(request, CANCELLED)
        return redirect(record_url)
    form = AddSpecimenForm(request.POST if request.method == "POST" else None, accession=accession)
    if request.method == "POST" and form.is_valid():
        specimen = _call(
            form,
            add_specimen,
            actor=request.user,
            accession_id=accession.pk,
            **form.values(),
        )
        if specimen is not None:
            messages.success(
                request,
                f"Specimen {specimen.display_code} recorded: {specimen.get_decision_display()}.",
            )
            # The accession's page itself, not its panel's fragment: the dialog opened from that
            # page reloads it only for another address.
            return redirect("accessions:detail", pk=accession.pk)
    return _render_kept(
        request,
        "accessions/specimen_form.html",
        {
            "page_title": f"Add specimen to {accession.number}",
            "submit_label": "Record specimen",
            "form": form,
            "accession": accession,
            "keep": "specimen-add",
            "keep_id": accession.pk,
            "crumbs": [
                ("Accessions", reverse("accessions:list")),
                (accession.number, record_url),
                ("Add specimen", None),
            ],
            "cancel_url": record_url,
        },
    )


@transaction.non_atomic_requests  # one_reading opens its own transaction
@login_required
def specimen_detail(request, pk):
    # One reading for the access check and the whole page: the facts and the history agree.
    with one_reading():
        reader = reading_account(request)
        require_staff(reader)
        roles = menu_reading(request, reader)
        accession_id = get_object_or_404(Specimen.objects.only("accession_id"), pk=pk).accession_id
        lineage = next(
            entry for entry in specimens_with_lineage(accession_id) if entry.specimen.pk == pk
        )
        specimen = lineage.specimen
        accession = specimen.accession
        held = roles["user_roles"]
        open_ = not accession.is_cancelled
        context = {
            "page_title": specimen.display_code,
            "specimen": specimen,
            "accession": accession,
            "accession_url": _accession_url(accession),
            "crumbs": [
                ("Accessions", reverse("accessions:list")),
                (accession.number, _accession_url(accession)),
                (specimen.display_code, None),
            ],
            "can_decide": open_ and specimen.is_pending and bool(held.intersection(RECORD_ROLES)),
            "can_derive": open_
            and specimen.is_testable
            and not specimen.subject.is_pool
            and bool(held.intersection(RECORD_ROLES)),
            "can_correct": open_
            and bool(held.intersection(CORRECT_ROLES))
            and not (specimen.subject.is_pool and accession.is_reported),
            "pool_history": list(revision_history(specimen.subject.pool))
            if specimen.subject.is_pool
            else [],
            "can_correct_pool": specimen.subject.is_pool
            and bool(held.intersection(CORRECT_ROLES))
            and membership_open(specimen),
            # The labels item: a rejected specimen takes no label (labels.services).
            "can_print_labels": open_
            and specimen.decision != Decision.REJECTED
            and bool(held.intersection(RECORD_ROLES)),
            "lineage": lineage,
            "cancelled_notice": CANCELLED,
            "history": _specimen_history(specimen, lineage.parent),
            **specimen_order_panel(specimen, roles),  # the order tests item's panel
            **identifier_panel(specimen, roles),  # external_ids: identifiers of other systems
            **roles,
        }
    return render(request, "accessions/specimen_detail.html", context)


def _specimen_for_change(pk):
    specimen = get_object_or_404(
        Specimen.objects.select_related(
            "accession", "subject__animal", "specimen_type", "rejection_reason"
        ),
        pk=pk,
        parent__isnull=True,
    )
    return specimen, specimen.accession


@login_required
def specimen_decide(request, pk):
    require_specimen_recorder(request.user)
    specimen, accession = _specimen_for_change(pk)
    record_url = reverse("accessions:specimen-detail", kwargs={"pk": specimen.pk})
    if accession.is_cancelled:
        messages.error(request, CANCELLED)
        return redirect(record_url)
    if not specimen.is_pending and request.method != "POST":
        messages.error(request, DECIDED)
        return redirect(record_url)
    code = specimen.display_code
    form = DecideForm(
        request.POST if request.method == "POST" else None, accession=accession, specimen=specimen
    )
    if request.method == "POST" and form.is_valid():
        values = form.values()
        done = _call(
            form,
            decide_specimen,
            actor=request.user,
            specimen_id=specimen.pk,
            expected_revision=form.cleaned_data["expected_revision"],
            **values,
        )
        if done is not None:
            messages.success(request, f"{code}: {done.get_decision_display()}.")
            return redirect(record_url)
    elif form.is_bound:
        _stale(form, Specimen, specimen.pk, SPECIMEN_CHANGED)
    return _render_kept(
        request,
        "accessions/specimen_form.html",
        {
            "page_title": f"Decide {code}",
            "submit_label": "Record decision",
            "form": form,
            "accession": accession,
            "specimen": specimen,
            "keep": "specimen-decide",
            "keep_id": specimen.pk,
            "crumbs": [
                ("Accessions", reverse("accessions:list")),
                (accession.number, _accession_url(accession)),
                (code, record_url),
                ("Decide", None),
            ],
            "cancel_url": record_url,
        },
    )


@login_required
def specimen_correct(request, pk):
    require_specimen_corrector(request.user)
    specimen, accession = _specimen_for_change(pk)
    record_url = reverse("accessions:specimen-detail", kwargs={"pk": specimen.pk})
    if accession.is_cancelled:
        messages.error(request, CANCELLED)
        return redirect(record_url)
    if specimen.subject.is_pool and accession.is_reported:
        messages.error(request, RELEASED)
        return redirect(record_url)
    code = specimen.display_code
    form = CorrectSpecimenForm(
        request.POST if request.method == "POST" else None, accession=accession, specimen=specimen
    )
    if request.method == "POST" and form.is_valid():
        done = _call(
            form,
            correct_specimen,
            actor=request.user,
            specimen_id=specimen.pk,
            expected_revision=form.cleaned_data["expected_revision"],
            reason=form.cleaned_data["reason"],
            **form.values(),
        )
        if done is not None:
            messages.success(request, "Corrections recorded with their reason.")
            return redirect(record_url)
    elif form.is_bound:
        _stale(form, Specimen, specimen.pk, SPECIMEN_CHANGED)
    return _render_kept(
        request,
        "accessions/specimen_form.html",
        {
            "page_title": f"Correct {code}",
            "submit_label": "Save corrections",
            "form": form,
            "accession": accession,
            "specimen": specimen,
            "keep": "specimen-correct",
            "keep_id": specimen.pk,
            "crumbs": [
                ("Accessions", reverse("accessions:list")),
                (accession.number, _accession_url(accession)),
                (code, record_url),
                ("Correct", None),
            ],
            "cancel_url": record_url,
        },
    )


# --- Receipt decisions at the bench -------------------------------------------------------------


def _receipt_url(accession, anchor=None, **query):
    url = reverse("accessions:specimen-receipt", kwargs={"pk": accession.pk}, query=query or None)
    return f"{url}#{anchor}" if anchor else url


@login_required
def specimen_receipt(request, pk):
    """Every received specimen of one accession on one page, for deciding them at the bench: a
    card each, the ones not decided yet with the decision as buttons, and an Add a specimen card.
    Deciding and adding use the decide and add services as their own pages do; only RECORD_ROLES
    open the page (accessions.specimens checks again under lock)."""
    require_specimen_recorder(request.user)
    accession = get_object_or_404(Accession, pk=pk)
    if accession.is_cancelled:
        messages.error(request, CANCELLED)
        return redirect(_accession_url(accession))
    rows = [row for row in specimens_with_lineage(accession) if row.specimen.parent_id is None]
    posted = request.POST if request.method == "POST" else None
    action = posted.get("action") if posted else None
    chosen = whole_number(posted.get("specimen")) if action == "decide" else None
    if posted is not None and action not in ("decide", "add"):
        return redirect(_receipt_url(accession))
    if action == "decide" and chosen not in {row.specimen.pk for row in rows}:
        messages.error(request, SPECIMEN_CHANGED)
        return redirect(_receipt_url(accession))

    may_correct = can_correct_specimens(request.user)
    cards = []
    for row in rows:
        specimen = row.specimen
        mine = specimen.pk == chosen
        form = None
        # A card decided by someone else since the page was drawn still takes its post: the
        # decide service refuses it as changed, and the card is drawn again with the typing kept.
        if specimen.is_pending or mine:
            form = BenchDecideForm(posted if mine else None, accession=accession, specimen=specimen)
        cards.append(
            {
                "specimen": specimen,
                "form": form,
                "anchor": f"specimen-{specimen.pk}",
                # As the specimen's own page: a pool on a reported accession is not corrected.
                "can_correct": may_correct
                and not (specimen.subject.is_pool and accession.is_reported),
            }
        )

    if action == "decide":
        form = next(card["form"] for card in cards if card["specimen"].pk == chosen)
        specimen = form.specimen
        if form.is_valid():
            done = _call(
                form,
                decide_specimen,
                actor=request.user,
                specimen_id=specimen.pk,
                expected_revision=form.cleaned_data["expected_revision"],
                **form.values(),
            )
            if done is not None:
                messages.success(
                    request, f"{specimen.display_code}: {done.get_decision_display()}."
                )
                # The next card not decided yet, in the page's order, from this one round.
                order = [card["specimen"] for card in cards]
                at = next(i for i, row in enumerate(order) if row.pk == chosen)
                waiting = [row for row in order[at + 1 :] + order[:at] if row.is_pending]
                anchor = f"specimen-{waiting[0].pk}" if waiting else "add-specimen"
                return redirect(_receipt_url(accession, anchor))
        else:
            _stale(form, Specimen, specimen.pk, SPECIMEN_CHANGED)

    keep = {
        "subject": request.GET.get("animal"),
        "coolant_state": request.GET.get("coolant"),
    }
    add_form = BenchAddForm(posted if action == "add" else None, accession=accession, keep=keep)
    if action == "add" and add_form.is_valid():
        values = add_form.values()
        added = _call(
            add_form, add_specimen, actor=request.user, accession_id=accession.pk, **values
        )
        if added is not None:
            messages.success(
                request,
                f"Specimen {added.display_code} recorded: {added.get_decision_display()}.",
            )
            if posted.get("then") == "another":
                return redirect(
                    _receipt_url(
                        accession,
                        "add-specimen",
                        animal=values["subject"],
                        coolant=values["coolant_state"],
                    )
                )
            return redirect(_receipt_url(accession, f"specimen-{added.pk}"))

    with transaction.atomic():
        for card in cards:
            if card["form"] is not None and card["form"].is_bound:
                card["form"].draw_offer()
        if add_form.is_bound:
            add_form.draw_offer()
        decided = sum(1 for card in cards if not card["specimen"].is_pending)
        # One primary button on the page: the first card still waiting, else Record specimen.
        waiting = [card for card in cards if card["form"] is not None]
        for card in waiting:
            card["secondary"] = card is not waiting[0]
        return render(
            request,
            "accessions/specimen_receipt.html",
            {
                "page_title": f"Receipt decisions for {accession.number}",
                "accession": accession,
                "cards": cards,
                "decided": decided,
                "add_form": add_form,
                "add_secondary": bool(waiting),
                "crumbs": [
                    ("Accessions", reverse("accessions:list")),
                    (accession.number, _accession_url(accession)),
                    ("Receipt decisions", None),
                ],
                "accession_url": _accession_url(accession),
            },
        )


# --- Rejection reasons --------------------------------------------------------------------------

REASON_COLUMNS = {"label": "label", "code": "code", "is_active": "is_active"}


@login_required
def reason_list(request):
    require_staff(request.user)
    return list_response(
        request,
        queryset=RejectionReason.objects.all(),
        columns=REASON_COLUMNS,
        default_sort="label",
        form_class=ReasonFilter,
        search_fields=("label", "code"),
        filter_fields={},
        template="accessions/rejection_reason_list.html",
        title="Rejection reasons",
        placeholder="Wording or code",
        inline=("active",),
        extra={"can_keep_reasons": can_keep_reasons(request.user)},
    )


def _reason_history(row):
    events = list(
        AuditEvent.objects.filter(object_type="accessions.rejectionreason", object_id=str(row.pk))
        .select_related("actor")
        .order_by("occurred_at", "pk")
    )
    labels = {"label": "Wording", "is_active": "Active"}
    entries = []
    for event in events:
        before, after = event.before or {}, event.after or {}
        changes = [
            (label, _value(name, before.get(name)), _value(name, after.get(name)))
            for name, label in labels.items()
            if event.action.endswith(".updated") and before.get(name) != after.get(name)
        ]
        verb = "added" if event.action.endswith(".created") else "changed"
        entries.append(
            {
                "title": f"Rejection reason {verb}",
                "action": event.action,
                "at": event.occurred_at,
                "actor": event.actor,
                "reason": event.reason,
                "changes": changes,
            }
        )
    return entries


@transaction.non_atomic_requests  # one_reading opens its own transaction
@login_required
def reason_detail(request, pk):
    with one_reading():
        reader = reading_account(request)
        require_staff(reader)
        roles = menu_reading(request, reader)
        row = get_object_or_404(RejectionReason, pk=pk)
        context = {
            "page_title": row.label,
            "list_url": reverse(
                "accessions:rejection-reason-list", query=return_list_params(request, ReasonFilter)
            ),
            "object": row,
            "used": Specimen.objects.filter(rejection_reason=row).count(),
            "can_keep_reasons": bool(roles["user_roles"].intersection(REASON_ROLES)),
            "retired_notice": RETIRED_REASON,
            "history": _reason_history(row),
            **roles,
        }
    return render(request, "accessions/rejection_reason_detail.html", context)


@login_required
def reason_create(request):
    require_reason_keeper(request.user)
    form = RejectionReasonForm(request.POST if request.method == "POST" else None)
    list_url = reverse("accessions:rejection-reason-list")
    if request.method == "POST" and form.is_valid():
        row = _call(
            form,
            create_rejection_reason,
            actor=request.user,
            code=form.cleaned_data["code"],
            label=form.cleaned_data["label"],
        )
        if row is not None:
            messages.success(request, f"{row.label} added.")
            return redirect("accessions:rejection-reason-detail", pk=row.pk)
    return _render_kept(
        request,
        "accessions/rejection_reason_form.html",
        {
            "page_title": "New rejection reason",
            "submit_label": "Create rejection reason",
            "form": form,
            "keep": "rejection-reason-new",
            "crumbs": [("Rejection reasons", list_url), ("New rejection reason", None)],
            "cancel_url": list_url,
        },
    )


@login_required
def reason_edit(request, pk):
    require_reason_keeper(request.user)
    row = get_object_or_404(RejectionReason, pk=pk)
    label, code = row.label, row.code  # read before validation copies the input onto the row
    record_url = reverse("accessions:rejection-reason-detail", kwargs={"pk": row.pk})
    form = RejectionReasonEditForm(
        request.POST if request.method == "POST" else None,
        instance=row,
        initial={"expected_revision": row.revision},
    )
    if request.method == "POST" and form.is_valid():
        done = _call(
            form,
            update_rejection_reason,
            actor=request.user,
            reason_id=row.pk,
            expected_revision=form.cleaned_data["expected_revision"],
            reason=form.cleaned_data["reason"],
            label=form.cleaned_data["label"],
            is_active=form.cleaned_data["is_active"],
        )
        if done is not None:
            messages.success(request, "Changes recorded with their reason.")
            return redirect(record_url)
    elif form.is_bound:
        _stale(form, RejectionReason, row.pk, REASON_CHANGED)
    return _render_kept(
        request,
        "accessions/rejection_reason_form.html",
        {
            "page_title": f"Edit {label}",
            "submit_label": "Save changes",
            "form": form,
            "object": row,
            "code": code,
            "inactive_notice": RETIRED_REASON,
            "keep": "rejection-reason-edit",
            "keep_id": row.pk,
            "crumbs": [
                ("Rejection reasons", reverse("accessions:rejection-reason-list")),
                (label, record_url),
                ("Edit", None),
            ],
            "cancel_url": record_url,
        },
    )
