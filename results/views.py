"""Staff pages for results: an order's results with their history, entering them, marking the order
complete, the sections' entry worklists, and the Results panels on the accession's and the
order's pages (results.panels).

Every staff role reads; ENTRY_ROLES enter (results.services checks again, on the account as it
holds it). A client portal account is refused every page here.

Each page draws from one reading (core.concurrency.one_reading): the account and its roles, what
the page shows, the order's revision it carries and the claim of the units, values and comment it
shows come from the same snapshot. A refused save is drawn again from a new reading with
everything typed kept, the current revision and claim, the comment as it is now beside the one
typed, and a message on every line whose unit or value changed since the page was drawn and on the
comment if it changed (whatever else was refused), so an old label is never paired with a new
claim silently and a retry cannot restore a comment the person has not seen replaced.
"""

from dataclasses import replace

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import OperationalError, transaction
from django.db.models import Q
from django.shortcuts import redirect, render
from django.urls import reverse

from accessions.order_models import OrderStatus
from accessions.order_selectors import order_for_entry, section_worklist, worklist_sections
from accessions.specimens import is_conflict
from accounts.roles import require_staff
from catalog.models import ChoiceValue, ResultKind, Section, Unit
from catalog.selectors import offered_choice_values
from core.concurrency import one_reading, reading_account
from core.ids import whole_number
from core.lab_profile_views import menu_reading
from core.lists import list_response

from . import display
from .forms import CompleteForm, EntryForm, EntryWorklistFilter, claim_text, parse_claim
from .intervals import age_on
from .models import Flag
from .permissions import ENTRY_ROLES, require_entrant
from .selectors import (
    ResultLine,
    comment_of,
    comment_text_at,
    order_history,
    order_results,
    result_counts,
)
from .services import (
    CHOICE_CHANGED,
    COMMENT_CHANGED,
    CONFLICT,
    ORDER_CHANGED,
    UNIT_CHANGED,
    compare_claims,
    complete_order,
    save_results,
)


class Drawn(forms.HiddenInput):
    """A hidden value as the page's reading gives it, whatever was posted: a page drawn again
    after a refusal carries what it shows then."""

    def __init__(self, value, attrs=None):
        super().__init__(attrs)
        self.drawn = value

    def format_value(self, value):
        return str(self.drawn)


def _errors(form, exc):
    if hasattr(exc, "message_dict"):
        for name, errors in exc.message_dict.items():
            form.add_error(name if name in form.fields else None, errors)
    else:
        form.add_error(None, exc)


def takes_results(order):
    """Whether `order` (with its accession and specimen read along) takes results now: neither
    it nor its accession cancelled, not reviewed, on a specimen that may take tests. The service
    decides again under lock."""
    return (
        not order.accession.is_cancelled
        and order.status not in (OrderStatus.CANCELLED, OrderStatus.REVIEWED)
        and order.specimen.is_testable
    )


def _crumbs(order, *last):
    accession = order.accession
    crumbs = [
        ("Accessions", reverse("accessions:list")),
        (
            accession.number,
            reverse("accessions:detail", kwargs={"pk": accession.pk}) + "#results-heading",
        ),
        (order.test_code, reverse("accessions:order-detail", kwargs={"pk": order.pk})),
    ]
    if last:
        crumbs.append(("Results", reverse("results:order", kwargs={"pk": order.pk})))
        crumbs.append((last[0], None))
    else:
        crumbs.append(("Results", None))
    return crumbs


def _subject_facts(order):
    """The animal as the accession copied it, and its age on the specimen's collection day: the
    age a number is judged at (results.intervals), not the age on the day of receipt."""
    subject, specimen = order.specimen.subject, order.specimen
    collected_on = specimen.collection_date
    age = age_on(subject, collected_on)
    return {
        "subject": subject,
        "collected_on": collected_on,
        "age_days": None if age is None else age.days,
        "age_text": None if age is None else age.describe(),
    }


def _rows(lines):
    """Each line with what pages show of its result: value, flag, interval, note."""
    rows = []
    for line in lines:
        result = line.result
        rows.append(
            {
                "line": line.component,
                "result": result,
                "value": display.value_label(result),
                "limits": display.limits_label(result),
                "note": display.judgement_note(result),
                "flag": display.flag_label(result),
                "flag_tone": "warning" if result and result.flag in (Flag.LOW, Flag.HIGH) else "",
            }
        )
    return rows


def _history(order):
    """The order's results history for the history panel: a change shows the line's value before
    and after; the first entry shows the value."""
    previous, entries = {}, []
    for entry in order_history(order):
        changes, detail = [], entry.detail
        if entry.revision is not None:
            now = display.value_label(entry.revision)
            before = previous.get(entry.revision.result_id)
            if before is None:
                detail = f"{entry.line}: {now}"
            else:
                changes = [(entry.line, before, now)]
            previous[entry.revision.result_id] = now
            limits = display.limits_label(entry.revision)
            note = display.judgement_note(entry.revision)
            if entry.revision.flag:
                detail = f"{detail + ' · ' if detail else ''}{display.flag_label(entry.revision)}"
            if limits:
                detail = f"{detail + ' · ' if detail else ''}Interval {limits}"
            if note:  # no interval matched, or one in another unit, not compared: every revision
                detail = f"{detail + ' · ' if detail else ''}{note}"
        entries.append(
            {
                "title": entry.title,
                "at": entry.at,
                "actor": entry.actor,
                "reason": entry.reason,
                "changes": changes,
                "detail": detail or None,
            }
        )
    return entries


def _missing(lines):
    return [line.component.code for line in lines if line.result is None]


def _read(pk):
    """The order with its details and lines, or None."""
    entry = order_for_entry(pk)
    if entry is None:
        return None, []
    return entry.order, order_results(entry.order)


# --- An order's results -------------------------------------------------------------------------


@transaction.non_atomic_requests  # one_reading opens its own transaction
@login_required
def order_page(request, pk):
    with one_reading():
        reader = reading_account(request)
        require_staff(reader)
        roles = menu_reading(request, reader)
        order, lines = _read(pk)
        if order is None:
            return render(request, "404.html", status=404)
        open_ = takes_results(order)
        enters = open_ and bool(roles["user_roles"].intersection(ENTRY_ROLES))
        missing = _missing(lines)
        context = {
            "page_title": f"Results: {order.test_name} on {order.specimen.code}",
            "order": order,
            "accession": order.accession,
            "rows": _rows(lines),
            "comment": comment_of(order),
            "missing": missing,
            "takes_results": open_,
            "can_enter": enters,
            "can_complete": enters and order.status == OrderStatus.IN_PROGRESS and not missing,
            "history": _history(order),
            "crumbs": _crumbs(order),
            **_subject_facts(order),
            **roles,
        }
        return render(request, "results/order_results.html", context)


# --- Entering -----------------------------------------------------------------------------------


def _entry_reading(order, lines, posted=None):
    """What the entry form draws, read now: each choice line's offered values (active, the value
    that line holds, and on a post the value chosen for that line if it is of the list, so that a
    value retired meanwhile stays chosen on its own line, and the save says why it is refused),
    the units printed beside numbers, the comment, and the claim of those units, values and the
    comment."""
    offered, values = {}, []
    for line in lines:
        component = line.component
        if component.kind == ResultKind.CHOICE:
            current = line.result.choice_id if line.result else None
            found = list(offered_choice_values(component.choice_list_id, current))
            chosen = whole_number((posted or {}).get(f"line-{component.component_id}") or "")
            if chosen is not None and chosen not in {value.pk for value in found}:
                found += list(
                    ChoiceValue.objects.filter(pk=chosen, choice_list_id=component.choice_list_id)
                )
            offered[component.component_id] = found
            values.extend(found)
    unit_ids = {line.component.unit_id for line in lines if line.component.unit_id}
    units = list(Unit.objects.filter(pk__in=unit_ids).order_by("pk"))
    symbols = {unit.pk: unit.symbol for unit in units}
    comment = comment_of(order)
    return {
        "offered": offered,
        "comment": comment,
        "claim": claim_text(units, values, comment),
        "symbols": symbols,
        "units": {unit.pk: unit for unit in units},
        "values": {value.pk: value for value in values},
    }


def _entry_form(data, order, lines, reading):
    form = EntryForm(
        data,
        lines=_with_current_symbols(lines, reading["symbols"]),
        offered=reading["offered"],
        comment=reading["comment"],
        initial={"expected_revision": order.revision},
    )
    form.fields["expected_revision"].widget = Drawn(order.revision)
    form.fields["shown"].widget = Drawn(reading["claim"])
    return form


def _with_current_symbols(lines, symbols):
    """The lines with the unit symbol as it reads now (a correction applies to results entered
    after it), not the label frozen in the revision."""
    return [
        ResultLine(
            replace(line.component, unit_symbol=symbols[line.component.unit_id])
            if line.component.unit_id in symbols
            else line.component,
            line.result,
        )
        for line in lines
    ]


def _claim_changes(form, posted, reading):
    """Say on each line whose unit or offered value changed since the page was drawn, as this
    reading draws it (the comparison under lock is the service's; this covers a refusal that came
    before it, such as an order closed meanwhile). The comment is _comment_as_now's."""
    claim = parse_claim(posted)
    for row in form.rows:
        component = row["line"].component
        name = f"line-{component.component_id}"
        if component.unit_id and component.unit_id in reading["units"]:
            unit = reading["units"][component.unit_id]
            if claim.units.get(unit.pk) not in (None, unit.revision):
                message = UNIT_CHANGED.format(symbol=unit.symbol)
                if message not in form.errors.get(name, []):
                    form.add_error(name, message)
        if component.kind == ResultKind.CHOICE:
            for value in reading["offered"].get(component.component_id, []):
                if claim.values.get(value.pk) not in (None, value.revision):
                    message = CHOICE_CHANGED.format(label=value.label)
                    if message not in form.errors.get(name, []):
                        form.add_error(name, message)
                    break


def _comment_as_now(data, order):
    """A page drawn again after the comment changed since it was shown (its claimed revision is
    not the current one): the box holds the comment as it is now, so the claim that advances with
    it vouches for what the box shows and a resubmission cannot write the old text back; the
    text the person had typed is given beside it when they had changed the comment. Returns the
    data to draw from, the text typed (or None) and whether the comment changed."""
    claim = parse_claim(data.get("shown"))
    current = comment_of(order)
    if claim.comment is None or claim.comment == (current.revision if current else 0):
        return data, None, False
    typed = (data.get("comment") or "").strip()
    shown_text = comment_text_at(current, claim.comment) if current else ""
    data = data.copy()
    data["comment"] = current.text if current else ""
    return data, (typed if typed and typed != shown_text else None), True


def _stale_claims(request, order, form):
    """For a form that did not validate: what changed since the page was drawn, compared under
    the locks a save takes (results.services.compare_claims), as a ValidationError, or None."""
    try:
        errors = compare_claims(actor=request.user, order_id=order.pk, **form.raw_values())
    except ValidationError as exc:
        return exc
    except OperationalError as exc:
        if not is_conflict(exc):
            raise
        return ValidationError(CONFLICT)
    return ValidationError(errors) if errors else None


def _entry_context(order, lines, form, reading, comment_typed=None):
    return {
        "comment_typed": comment_typed,
        "page_title": f"Enter results: {order.test_name} on {order.specimen.code}",
        "submit_label": "Save results",
        "form": form,
        "order": order,
        "accession": order.accession,
        "rows": list(zip(form.rows, _rows(lines), strict=True)),
        "crumbs": _crumbs(order, "Enter"),
        "cancel_url": reverse("results:order", kwargs={"pk": order.pk}),
        **_subject_facts(order),
    }


@transaction.non_atomic_requests
@login_required
def enter(request, pk):
    order_url = reverse("results:order", kwargs={"pk": pk})
    refusal = None
    if request.method == "POST":
        with one_reading():
            require_entrant(reading_account(request))
            order, lines = _read(pk)
            if order is None:
                return render(request, "404.html", status=404)
            reading = _entry_reading(order, lines, request.POST)
            form = _entry_form(request.POST, order, lines, reading)
            valid = form.is_valid()
        if not valid:
            refusal = _stale_claims(request, order, form)
        else:
            try:
                save_results(actor=request.user, order_id=order.pk, **form.values())
            except ValidationError as exc:
                refusal = exc
            except OperationalError as exc:
                if not is_conflict(exc):
                    raise
                refusal = ValidationError(CONFLICT)
            else:
                messages.success(request, f"Results saved for {order.test_code}.")
                return redirect(order_url)
    with one_reading():
        require_entrant(reading_account(request))
        order, lines = _read(pk)
        if order is None:
            return render(request, "404.html", status=404)
        if request.method != "POST" and not takes_results(order):
            messages.error(request, "This order does not take results now.")
            return redirect(order_url)
        data, comment_typed, comment_changed = None, None, False
        if request.method == "POST":
            data, comment_typed, comment_changed = _comment_as_now(request.POST, order)
        reading = _entry_reading(order, lines, data)
        form = _entry_form(data, order, lines, reading)
        if form.is_bound:
            form.is_valid()
            if refusal is not None:
                _errors(form, refusal)
            if comment_changed and COMMENT_CHANGED not in form.errors.get("comment", []):
                form.add_error("comment", COMMENT_CHANGED)
            posted = whole_number(form.data.get("expected_revision"))
            if (
                posted is not None
                and posted != order.revision
                and ORDER_CHANGED not in (form.non_field_errors())
            ):
                form.add_error(None, ORDER_CHANGED)
            _claim_changes(form, form.data.get("shown"), reading)
        return render(
            request,
            "results/entry_form.html",
            _entry_context(order, lines, form, reading, comment_typed),
        )


@transaction.non_atomic_requests
@login_required
def complete(request, pk):
    order_url = reverse("results:order", kwargs={"pk": pk})
    refusal = None
    if request.method == "POST":
        with one_reading():
            require_entrant(reading_account(request))
        form = CompleteForm(request.POST)
        if form.is_valid():
            try:
                done = complete_order(
                    actor=request.user,
                    order_id=pk,
                    expected_revision=form.cleaned_data["expected_revision"],
                )
            except ValidationError as exc:
                refusal = exc
            except OperationalError as exc:
                if not is_conflict(exc):
                    raise
                refusal = ValidationError(CONFLICT)
            else:
                messages.success(request, f"{done.test_code} on {done.specimen.code} is complete.")
                return redirect(order_url)
    with one_reading():
        require_entrant(reading_account(request))
        order, lines = _read(pk)
        if order is None:
            return render(request, "404.html", status=404)
        if request.method != "POST" and not takes_results(order):
            messages.error(request, "This order does not take results now.")
            return redirect(order_url)
        form = CompleteForm(
            request.POST if request.method == "POST" else None,
            initial={"expected_revision": order.revision},
        )
        form.fields["expected_revision"].widget = Drawn(order.revision)
        if form.is_bound:
            form.is_valid()
            if refusal is not None:
                _errors(form, refusal)
        return render(
            request,
            "results/complete_form.html",
            {
                "page_title": f"Mark {order.test_code} on {order.specimen.code} complete",
                "submit_label": "Mark complete",
                "form": form,
                "order": order,
                "rows": _rows(lines),
                "missing": _missing(lines),
                "crumbs": _crumbs(order, "Mark complete"),
                **_subject_facts(order),
                "cancel_url": order_url,
            },
        )


# --- Worklists ----------------------------------------------------------------------------------


@transaction.non_atomic_requests
@login_required
def worklist_index(request):
    with one_reading():
        require_staff(reading_account(request))
        return render(
            request,
            "results/worklist_index.html",
            {"page_title": "Result entry", "sections": worklist_sections()},
        )


WORKLIST_COLUMNS = {
    "queue": "queue",
    "accession": "accession__number",
    "received": "accession__received_at",
    "specimen": "specimen__code",
    "test": "frozen_test",  # the name and code ordered, as the column shows them
    "priority": "priority",
}


def _refine_worklist(queryset, cleaned):
    text = (cleaned.get("q") or "").strip()
    if text:
        queryset = queryset.filter(
            Q(accession__number__icontains=text)
            | Q(specimen__code__icontains=text)
            | Q(specimen__subject__animal__number__icontains=text)
            | Q(specimen__subject__animal__name__icontains=text)
            | Q(frozen_code__icontains=text)
            | Q(frozen_name__icontains=text)
        )
    return queryset


@transaction.non_atomic_requests
@login_required
def worklist(request, pk):
    """The rows, their count and the account's roles from one reading: an order completed while
    the page is drawn is on it or not, never counted and missing."""
    with one_reading():
        require_staff(reading_account(request))
        section = Section.objects.filter(pk=pk).first()
        if section is None:
            return render(request, "404.html", status=404)
        return _worklist_page(request, section)


def _worklist_page(request, section):
    return list_response(
        request,
        # section_worklist carries the frozen name and code (accessions.order_selectors.
        # with_frozen_test) that the Test column, its sort and the search use.
        queryset=result_counts(section_worklist(section)),
        columns=WORKLIST_COLUMNS,
        default_sort="queue",
        form_class=EntryWorklistFilter,
        search_fields=(),  # _refine_worklist: accession, specimen, animal and test
        filter_fields={"priority": "priority"},
        template="results/worklist.html",
        title=f"{section.name}: result entry",
        placeholder="Accession, specimen, animal or test",
        inline=("priority",),
        extra={"section": section},
        refine=_refine_worklist,
    )
