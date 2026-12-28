"""Staff pages for results: an order's results with their history, entering them, writing the
order's comment, marking the order complete, the sections' entry worklists, and the Results
panels on the accession's and the order's pages (results.panels). Result entry and a section's
list are in the person's language (core.language); an order's pages are in English.

Every staff role reads; ENTRY_ROLES enter (results.services checks again, on the account as it
holds it). A client portal account is refused every page here.

Each page draws from one reading (core.concurrency.one_reading): the account and its roles, what
the page shows, the revision it carries and the claim of the units and values it shows come from
the same snapshot. A refused save is drawn again from a new reading with everything typed kept and
the current revision and claim. What changed since the page was drawn (the order closed or saved
by another person, a unit or a value corrected or retired, the comment changed) is said from that
final reading only, whatever else was refused: the refusal's own account of other records, read a
moment earlier, is left out (results.services.from_reading), so an old label is never paired with
a new claim. The entry page shows the comment and links to the comment's own page; only that page
writes it (results.services.save_comment).
"""

from dataclasses import replace

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import OperationalError, transaction
from django.db.models import Q
from django.shortcuts import redirect, render
from django.template.defaultfilters import linebreaksbr
from django.urls import reverse
from django.utils.translation import gettext, pgettext_lazy
from django.utils.translation import gettext_lazy as _

from accessions.days import laboratory_today
from accessions.order_models import OrderStatus
from accessions.order_selectors import order_for_entry, worklist_sections
from accessions.specimens import is_conflict
from accessions.wording import worded_subject
from accounts.roles import require_staff
from authorizations.permissions import covered, evidence, require_evidence
from catalog.intervals import limits_label as interval_limits
from catalog.intervals import subject_label as interval_subject
from catalog.models import ChoiceValue, ResultKind, Section, Unit
from catalog.selectors import offered_choice_values
from core.concurrency import one_reading, reading_account
from core.ids import whole_number
from core.lab_profile_views import menu_reading
from core.lists import CountChip, list_response
from core.panels import page_panels
from turnaround.selectors import filter_deadline, scheduled_orders

from . import corrections, display, findings, narrative, order_images, sources, susceptibility
from .clinical_history import clinical_history
from .forms import (
    PROGRESS_NAMES,
    CommentForm,
    CompleteForm,
    EntryForm,
    EntryWorklistFilter,
    claim_text,
    far_text,
    parse_claim,
)
from .intervals import age_on, entry_intervals, far_limits
from .models import Flag
from .narrative_forms import InsertSnippetForm
from .narrative_snippets import personal_snippets
from .origins import origins_of
from .permissions import ENTRY_ROLES, can_review, require_entrant
from .review_selectors import latest_review, returned_figures, returned_orders, returned_url
from .reviews import ALREADY_REVIEWED, AUTHOR, ON_HOLD, on_hold, refusal_of
from .selectors import (
    ResultLine,
    comment_of,
    comment_text_at,
    entry_progress,
    filter_progress,
    order_history,
    order_results,
    value_authors,
)
from .services import (
    CHOICE_CHANGED,
    CHOICE_NOT_OFFERED,
    COMMENT_CHANGED,
    CONFLICT,
    ORDER_CHANGED,
    UNIT_CHANGED,
    closure,
    comment_text,
    compare_claims,
    complete_order,
    from_reading,
    from_saved,
    save_comment,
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


def _errors(form, exc, *, read_again=False, moved=()):
    """Put a refusal on `form`. `read_again`: leave out what the refusal says from reading other
    records (results.services.from_reading); the page says that from its own reading. `moved`:
    the saved states ("order", "comment") the page's own reading finds at another revision than
    the page posted; what the refusal decided from them (results.services.from_saved) is left
    out too, since it may not hold for what the page now shows."""
    found = exc.message_dict if hasattr(exc, "message_dict") else {None: exc.messages}
    for name, errors in found.items():
        kept = [
            error
            for error in errors
            if not (read_again and (from_reading(error) or from_saved(error) in moved))
        ]
        if kept:
            form.add_error(name if name in form.fields else None, kept)


def _order_moved(data, order):
    """("order",) when the order read now is at another revision than the page posted."""
    posted = whole_number((data or {}).get("expected_revision") or "")
    return ("order",) if posted is not None and posted != order.revision else ()


def _add_once(form, name, message):
    if message not in (form.errors.get(name or "__all__", [])):
        form.add_error(name, message)


def takes_results(order):
    """Whether `order` (with its accession and specimen read along) takes results now: neither
    it nor its accession cancelled, not reviewed, on a specimen that may take tests
    (results.services.closure). The service decides again under lock."""
    return closure(order) is None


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


def _subject_facts(order, lines):
    """The animal as the accession copied it, and its age on the specimen's collection day: the
    age a number is judged at (results.intervals), not the age on the day of receipt."""
    subject, specimen = order.specimen.subject, order.specimen
    collected_on = specimen.collection_date
    age = age_on(subject, collected_on)
    if subject.is_pool:
        from accessions.pool_selectors import membership

        pool_revision = membership(subject.pool)
    else:
        pool_revision = None
    kinds = {line.component.kind for line in lines}
    return {
        "has_numeric": ResultKind.NUMERIC in kinds,
        "titre_hint": (
            "Titres use the laboratory's cutoffs saved with the order for the species "
            "recorded on this accession."
            if ResultKind.TITRE in kinds
            else ""
        ),
        "subject": subject,
        "pool_revision": pool_revision,
        "collected_on": collected_on,
        "age_days": None if age is None else age.days,
        "age_text": None if age is None else age.describe(),
    }


def _rows(lines, subject, origin_of=None):
    """Each line with what pages show of its result: value, flag, interval, note (naming the
    accession's animal or group, `subject`, when no interval matched) and, for an individual
    animal, the age its number was judged at, which a correction of the collection day after it
    was saved does not change; and where its current value came from (`origin_of`,
    results.origins), when an installed app brought it in."""
    rows = []
    origin_of = origin_of or {}
    by_id = {line.component.component_id: line for line in lines}
    for line in lines:
        result = line.result
        origin = origin_of.get(line.component.component_id) if result else None
        rows.append(
            {
                **display.value_row(line, by_id, subject),
                "result": result,
                "origin": origin,
                "flag_tone": "warning" if result and result.flag in (Flag.LOW, Flag.HIGH) else "",
                "age": display.judged_age(result, subject),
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
            if entry.revision.narrative:
                now = narrative.staff_label(entry.revision.narrative)
                if entry.revision.is_demo:
                    now += f" ({display.VALUE_DEMO_MARK})"
            if entry.revision.findings:
                now = " · ".join(
                    [now, *(findings.describe(row) for row in entry.revision.findings)]
                )
            before = previous.get(entry.revision.result_id)
            if before is None:
                detail = f"{entry.line}: {now}"
            else:
                changes = [(entry.line, before, now)]
            previous[entry.revision.result_id] = now
            limits = display.limits_label(entry.revision)
            note = (
                ""
                if entry.revision.findings
                else display.judgement_note(entry.revision, order.specimen.subject)
            )
            if entry.revision.flag:
                detail = f"{detail + ' · ' if detail else ''}{display.flag_label(entry.revision)}"
            if limits:
                detail = f"{detail + ' · ' if detail else ''}Interval {limits}"
            if critical := display.critical_label(entry.revision):
                detail = f"{detail} · {critical}"
            if thresholds := display.critical_limits(entry.revision):
                detail = f"{detail} · {thresholds}"
            if note:  # no interval matched, or one in another unit, not compared: every revision
                detail = f"{detail + ' · ' if detail else ''}{note}"
            if entry.revision.calculation:
                working = display.working(entry.revision.calculation)
                detail = f"{detail + ' · ' if detail else ''}{working}"
            if entry.revision.kind == ResultKind.NARRATIVE:
                detail = linebreaksbr(detail)
                changes = [
                    (label, linebreaksbr(old), linebreaksbr(new)) for label, old, new in changes
                ]
        entries.append(
            {
                "title": entry.title,
                "action": entry.action,
                "at": entry.at,
                "actor": entry.actor,
                "reason": entry.reason,
                "changes": changes,
                "detail": detail or None,
            }
        )
    return entries


def _missing(lines):
    return [
        line.component.code
        for line in lines
        if line.result is None and not line.component.calculation
    ]


def _read(pk):
    """The order with its details and lines, or None."""
    entry = order_for_entry(pk)
    if entry is None:
        return None, []
    return entry.order, order_results(entry.order)


def _order(pk):
    """The order with its details, or None."""
    entry = order_for_entry(pk)
    return None if entry is None else entry.order


# --- An order's results -------------------------------------------------------------------------


@transaction.non_atomic_requests  # one_reading opens its own transaction
@login_required
def order_page(request, pk):
    from .case_selectors import can_open
    from .pathology_views import assignment_context

    with one_reading():
        reader = reading_account(request)
        require_staff(reader)
        roles = menu_reading(request, reader)
        order, lines = _read(pk)
        if order is None:
            return render(request, "404.html", status=404)
        source = sources.source_of(order)
        open_ = closure(order, source=source) is None
        entry_role = open_ and bool(roles["user_roles"].intersection(ENTRY_ROLES))
        enters = entry_role and evidence(reader, order, "entry") is not None
        missing = _missing(lines)
        comment = comment_of(order)
        latest = latest_review(order)
        correction = corrections.correction_of(order)
        reviewer = can_review(reader, roles["user_roles"], roles["user_capabilities"])
        refusal = (
            refusal_of(order, reviewer_id=reader.pk, authors=value_authors(order))
            if reviewer
            else None
        )
        eligible = reviewer and refusal is None
        reviews = eligible and evidence(reader, order, "review") is not None
        assignment = assignment_context(reader, order, [line.component for line in lines])
        history = _history(order)
        if assignment.get("assignment_history"):
            history = sorted(
                [*history, *assignment["assignment_history"]], key=lambda entry: entry["at"]
            )
        context = {
            "source": source,
            "case_open": enters and can_open(order),
            "latest_review": latest,
            "returned": latest is not None
            and not latest.is_accepted
            and order.status != OrderStatus.CANCELLED,
            "can_review": reviews,
            "needs_review_grant": eligible and not reviews,
            "needs_entry_grant": entry_role and not enters,
            # Reviewers can also see a hold on their own entries and on accepted
            # results. Neither has a review action, even without a hold.
            "on_hold": refusal == ON_HOLD
            or (refusal in (AUTHOR, ALREADY_REVIEWED) and on_hold([order.pk])),
            "page_title": f"Results: {order.test_name} on {order.specimen.display_code}",
            "order": order,
            "accession": order.accession,
            "clinical_history": clinical_history(order.accession_id),
            "rows": _rows(lines, order.specimen.subject, origins_of(order)),
            "comment": comment,
            "comment_label": _comment_label(comment),
            "order_files": order_images.staff_files(order),
            "supervisor": "supervisor" in roles["user_roles"],
            "missing": missing,
            "takes_results": open_,
            "can_enter": enters,
            "correction": correction,
            "can_complete": enters
            and order.status == OrderStatus.IN_PROGRESS
            and not missing
            and not source.recheck
            and (not correction or correction.changed),
            "history": history,
            "crumbs": _crumbs(order),
            **assignment,
            **_subject_facts(order, lines),
            **roles,
        }
        return render(request, "results/order_results.html", context)


# --- Entering -----------------------------------------------------------------------------------


def _comment_label(comment):
    """The link to the comment's page: a name nothing else on the order's pages has."""
    return "Change the comment" if comment is not None else "Write a comment"


def _entry_reading(order, lines, posted=None):
    """What the entry form draws, read now: each choice line's offered values (active, the value
    that line holds, and on a post the value chosen for that line if it is of the list, so that a
    value retired meanwhile stays chosen on its own line, and the page says why it is refused),
    the units printed beside numbers, the claim of those units and values, and the comment the
    page shows (not part of the form)."""
    correction = corrections.correction_of(order)
    if correction:
        lines = [line for line in lines if line.component.component_id in correction.components]
    offered, values, drift = {}, [], {}
    references = ()
    if any(line.component.kind == ResultKind.CULTURE for line in lines):
        references = list(findings.references(order))
    for line in lines:
        component = line.component
        if component.kind == ResultKind.CULTURE:
            lists = {}
            saved = findings.saved_rows(line.result)
            for field in findings.FIELDS:
                current = {findings.selected(row, field) for row in saved.values()}
                if posted:
                    current.update(
                        whole_number(
                            posted.get(f"line-{component.component_id}-{record.pk}-{field}")
                        )
                        for record in references
                    )
                lists[field] = list(
                    ChoiceValue.objects.filter(
                        Q(is_active=True) | Q(pk__in=current),
                        choice_list_id=component.culture[field]["id"],
                    ).order_by("order", "code", "pk")
                )
                values.extend(lists[field])
            offered[component.component_id] = lists
        if susceptibility.is_susceptibility(component.kind):
            found = susceptibility.offered_drugs(component, line.result, posted)
            offered[component.component_id] = found
            values.extend(found)
            drift[component.component_id] = susceptibility.drift(
                order, component, line.result, found
            )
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
    return {
        "correction": correction,
        "lines": lines,
        "offered": offered,
        "drift": drift,
        "references": references,
        "comment": comment_of(order),
        "claim": claim_text(units, values),
        "symbols": symbols,
        "units": {unit.pk: unit for unit in units},
        "values": {value.pk: value for value in values},
    }


def _entry_form(data, order, reading):
    form = EntryForm(
        data,
        lines=_with_current_symbols(reading["lines"], reading["symbols"]),
        offered=reading["offered"],
        references=reading["references"],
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


def _read_now(form, order, reading):
    """What changed since a refused entry page was drawn, said from this page's final reading
    only: the order closed, or saved by another person (its revision), and on each line the unit
    or offered value corrected, or the value chosen retired, since. The refusal's own account of
    these, read a moment earlier, is left out (_errors with read_again)."""
    closed = closure(order)
    if closed is not None:
        _add_once(form, None, closed)
    posted = whole_number(form.data.get("expected_revision"))
    if posted is not None and posted != order.revision:
        _add_once(form, None, ORDER_CHANGED)
    claim = parse_claim(form.data.get("shown"))
    for row in form.rows:
        line = row["line"]
        component = line.component
        name = f"line-{component.component_id}"
        if component.unit_id and component.unit_id in reading["units"]:
            unit = reading["units"][component.unit_id]
            if claim.units.get(unit.pk) not in (None, unit.revision):
                message = UNIT_CHANGED.format(symbol=unit.symbol)
                if component.calculation:
                    _add_once(form, None, f"{component.code}. {message}")
                else:
                    _add_once(form, name, message)
        if component.kind == ResultKind.CULTURE:
            items = form.references_for(component, form.data)
            for key, error in findings.choice_errors(
                component, items, reading["values"], line.result, claim
            ):
                _add_once(form, key, error)
        if susceptibility.is_susceptibility(component.kind):
            kept = susceptibility.saved_values(line.result)
            for value in reading["offered"].get(component.component_id, []):
                key = susceptibility.field_name(component.component_id, value.pk)
                if not (form.data.get(key) or "").strip():
                    continue
                if not value.is_active and value.pk not in kept:
                    _add_once(form, key, susceptibility.NOT_OFFERED)
                if claim.values.get(value.pk) not in (None, value.revision):
                    _add_once(form, key, susceptibility.CHANGED)
        if component.kind != ResultKind.CHOICE:
            continue
        chosen = reading["values"].get(whole_number(form.data.get(name) or ""))
        saved = line.result.choice_id if line.result else None
        if chosen is not None and not chosen.is_active and chosen.pk != saved:
            _add_once(form, name, CHOICE_NOT_OFFERED)
        for value in reading["offered"].get(component.component_id, []):
            if claim.values.get(value.pk) not in (None, value.revision):
                _add_once(form, name, CHOICE_CHANGED.format(label=value.label))
                break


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


FAR_CONFIRM = (
    "A value lies far outside its reference interval. Check it, then confirm it is correct as "
    "typed, or change it."
)


FAR_CHANGED = (
    "The values or reference intervals changed while you saved. Nothing was saved: check the "
    "values and save again."
)


def _unconfirmed_far(form, order, reading):
    """Whether a valid entry post holds a value far outside its interval that the person has not
    confirmed, for exactly these values (results.intervals.is_far_outside, EntryForm.
    far_confirmed): it is then drawn again, not saved. An interface check, not a record: an
    interval added between this reading and the save is not asked about, and the save judges
    every number again in its own transaction."""
    far = form.far_lines(entry_intervals(order, reading["lines"]))
    return bool(far) and not form.far_confirmed(far)


def _interval_preview(component, interval, subject, result=None):
    """What a numeric line shows of the interval a save would judge it against, for the page and
    its as-typed preview (static/js/interval-preview.js): the limits and whom they are for, or a
    note that none matches; the limits the preview compares when the units agree. None for a pool
    or a line without a number to judge."""
    if subject.is_pool or component.kind != ResultKind.NUMERIC or component.calculation:
        return None
    if interval is None:
        who = "this group" if subject.is_group else "this animal"
        return {"limits": "", "note": f"No reference interval matches {who}."}
    limits = interval_limits(interval)
    if interval.is_demo:
        limits += f" ({display.DEMO_MARK})"
    preview = {"limits": limits, "match": interval_subject(interval)}
    if interval.unit_id != component.unit_id:
        preview["other_unit"] = True
        return preview
    far_low, far_high = far_limits(interval)
    saved = result.value_text if result is not None and not result.not_done_reason else ""
    preview["compare"] = {
        "saved": saved.replace(" ", ""),
        "low": display.number_text(interval.low),
        "high": display.number_text(interval.high),
        "far-low": display.number_text(far_low),
        "far-high": display.number_text(far_high),
    }
    return preview


def _entry_context(order, form, reading, reader, intervals=None, far=()):
    snippets = []
    if any(row.get("narrative") for row in form.rows):
        from accounts.roles import has_role

        if has_role(reader, "pathologist"):
            snippets = list(personal_snippets(reader).filter(retired=False))
            if snippets:
                for row in form.rows:
                    if row.get("narrative"):
                        row["snippets"] = InsertSnippetForm(row["value"].name, snippets)
    subject = order.specimen.subject
    for row in form.rows:
        if "drugs" in row:
            row["drift"] = reading["drift"].get(row["line"].component.component_id) or []
        component = row["line"].component
        if intervals is not None and component.component_id in intervals:
            row["interval"] = _interval_preview(
                component, intervals[component.component_id], subject, row["line"].result
            )
    comment = reading["comment"]
    lines = reading["lines"]
    return {
        "comment": comment,
        "comment_label": _comment_label(comment),
        "page_title": f"Enter results: {order.test_name} on {order.specimen.display_code}",
        "submit_label": "Save results",
        "form": form,
        "order": order,
        "accession": order.accession,
        "clinical_history": clinical_history(order.accession_id),
        "source": sources.source_of(order),
        "correction": reading["correction"],
        "rows": list(zip(form.rows, _rows(lines, order.specimen.subject), strict=True)),
        "snippets": snippets,
        "far_lines": far,
        "crumbs": _crumbs(order, "Enter"),
        "cancel_url": reverse("results:order", kwargs={"pk": order.pk}),
        **_subject_facts(order, lines),
    }


@transaction.non_atomic_requests
@login_required
def enter(request, pk):
    order_url = reverse("results:order", kwargs={"pk": pk})
    refusal = None
    unconfirmed = False
    if request.method == "POST":
        with one_reading():
            require_entrant(reading_account(request))
            order, lines = _read(pk)
            if order is None:
                return render(request, "404.html", status=404)
            require_evidence(request.user, order, "entry")
            reading = _entry_reading(order, lines, request.POST)
            form = _entry_form(request.POST, order, reading)
            valid = form.is_valid()
            unconfirmed = valid and _unconfirmed_far(form, order, reading)
        if not valid:
            refusal = _stale_claims(request, order, form)
        elif unconfirmed:
            pass  # drawn again below, asking to confirm the values far outside their interval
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
        reader = reading_account(request)
        require_entrant(reader)
        order, lines = _read(pk)
        if order is None:
            return render(request, "404.html", status=404)
        require_evidence(request.user, order, "entry")
        open_for_entry = takes_results(order)
        if request.method != "POST" and not open_for_entry:
            messages.error(request, "This order does not take results now.")
            return redirect(order_url)
        data = request.POST if request.method == "POST" else None
        reading = _entry_reading(order, lines, data)
        form = _entry_form(data, order, reading)
        intervals = entry_intervals(order, reading["lines"])
        far = []
        if form.is_bound:
            form.is_valid()
            if refusal is not None:
                _errors(form, refusal, read_again=True, moved=_order_moved(form.data, order))
            if hasattr(form, "cleaned_data"):
                far = form.far_lines(intervals)
                confirmed = far and form.far_confirmed(far)
                if far and not confirmed:
                    form.add_error("confirm_far", FAR_CONFIRM)
                elif unconfirmed and not far:
                    form.add_error(None, FAR_CHANGED)
                # The page asks about the far values it finds now; a tick stays only for them.
                form.data = form.data.copy()
                form.data["far_shown"] = far_text(far)
                if not confirmed:
                    form.data.pop("confirm_far", None)
            _read_now(form, order, reading)
        context = _entry_context(order, form, reading, request.user, intervals, far)
        roles = menu_reading(request, reader)
        if open_for_entry:
            # Entry compares the units offered now, even for a previously saved
            # value. Review and release compare the saved units instead.
            targets = [
                ResultLine(line.component, None)
                for line in _with_current_symbols(reading["lines"], reading["symbols"])
                if not line.result or not line.result.is_not_done
            ]
            record = (request, order, targets, context["source"])
            context.update(page_panels("results.comparison", record, roles))
        return render(
            request,
            "results/entry_form.html",
            {**context, **roles},
        )


# --- The order's comment ------------------------------------------------------------------------


def _comment_as_typed(data, current):
    """A comment page posted against another revision of the comment than the one it reads now:
    refused as changed (said from this reading). The box keeps what the person typed when they
    changed the text they were shown; when they had not (compared after the service's
    normalization, results.services.comment_text: a line break posted as CR LF is the LF shown)
    nothing of theirs is lost and it holds the comment as it reads now. Either way the page now
    carries the current revision, as it shows the current comment above the box. Returns the data
    to draw from and whether the comment changed since it was shown."""
    now = current.revision if current is not None else 0
    posted = whole_number(data.get("expected_revision") or "")
    if posted is None or posted == now:
        return data, False
    shown = comment_text_at(current, posted) if current is not None else None
    data = data.copy()
    if shown is not None and comment_text(data.get("text") or "") == comment_text(shown):
        data["text"] = current.text
    data["expected_revision"] = str(now)
    return data, True


@transaction.non_atomic_requests
@login_required
def comment(request, pk):
    """Write the order's comment, or change it with a reason (results.services.save_comment)."""
    order_url = reverse("results:order", kwargs={"pk": pk})
    refusal = None
    if request.method == "POST":
        with one_reading():
            require_entrant(reading_account(request))
            order = _order(pk)
            if order is None:
                return render(request, "404.html", status=404)
            require_evidence(request.user, order, "entry")
            form = CommentForm(request.POST, comment=comment_of(order))
            valid = form.is_valid()
        if valid:
            try:
                save_comment(
                    actor=request.user,
                    order_id=order.pk,
                    expected_revision=form.cleaned_data["expected_revision"],
                    text=form.cleaned_data["text"],
                    reason=form.cleaned_data.get("reason") or "",
                )
            except ValidationError as exc:
                refusal = exc
            except OperationalError as exc:
                if not is_conflict(exc):
                    raise
                refusal = ValidationError(CONFLICT)
            else:
                messages.success(request, f"Comment saved for {order.test_code}.")
                return redirect(order_url)  # no fragment: a dialog over the page reloads it
    with one_reading():
        require_entrant(reading_account(request))
        order = _order(pk)
        if order is None:
            return render(request, "404.html", status=404)
        require_evidence(request.user, order, "entry")
        if request.method != "POST" and not takes_results(order):
            messages.error(request, "This order does not take results now.")
            return redirect(order_url)
        if request.method != "POST" and corrections.correction_of(order):
            messages.error(request, corrections.LOCKED)
            return redirect(order_url)
        current = comment_of(order)
        data, changed = None, False
        if request.method == "POST":
            data, changed = _comment_as_typed(request.POST, current)
        form = CommentForm(data, comment=current)
        if form.is_bound:
            form.is_valid()
            if refusal is not None:
                _errors(form, refusal, read_again=True, moved=("comment",) if changed else ())
            closed = closure(order)
            if closed is not None:
                _add_once(form, None, closed)
            if changed:
                _add_once(form, None, COMMENT_CHANGED)
        label = _comment_label(current)
        return render(
            request,
            "results/comment_form.html",
            {
                "page_title": f"{label}: {order.test_name} on {order.specimen.display_code}",
                "submit_label": "Save comment",
                "form": form,
                "order": order,
                "comment": current,
                "changed": changed,
                "crumbs": _crumbs(order, "Comment"),
                "cancel_url": order_url,
                "keep": "results-comment",
                "keep_id": order.pk,
            },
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
                messages.success(
                    request, f"{done.test_code} on {done.specimen.display_code} is complete."
                )
                return redirect(order_url)
    with one_reading():
        require_entrant(reading_account(request))
        order, lines = _read(pk)
        if order is None:
            return render(request, "404.html", status=404)
        require_evidence(request.user, order, "entry")
        if request.method != "POST" and not takes_results(order):
            messages.error(request, "This order does not take results now.")
            return redirect(order_url)
        correction = corrections.correction_of(order)
        source = sources.source_of(order)
        if request.method != "POST" and source.recheck:
            messages.error(request, source.recheck_message)
            return redirect(order_url)
        if request.method != "POST" and correction and not correction.changed:
            messages.error(request, corrections.UNCHANGED)
            return redirect(order_url)
        form = CompleteForm(
            request.POST if request.method == "POST" else None,
            initial={"expected_revision": order.revision},
        )
        form.fields["expected_revision"].widget = Drawn(order.revision)
        if form.is_bound:
            form.is_valid()
            moved = _order_moved(request.POST, order)
            if refusal is not None:
                _errors(form, refusal, read_again=True, moved=moved)
            # Said from this reading only (rule 30): the order closed, or changed since drawn.
            closed = closure(order)
            if closed is not None:
                _add_once(form, None, closed)
            if moved:
                _add_once(form, None, ORDER_CHANGED)
        return render(
            request,
            "results/complete_form.html",
            {
                "page_title": f"Mark {order.test_code} on {order.specimen.display_code} complete",
                "submit_label": "Mark complete",
                "source": source,
                "form": form,
                "order": order,
                "rows": _rows(lines, order.specimen.subject),
                "missing": _missing(lines),
                "crumbs": _crumbs(order, "Mark complete"),
                **_subject_facts(order, lines),
                "cancel_url": order_url,
            },
        )


# --- Worklists ----------------------------------------------------------------------------------


@transaction.non_atomic_requests
@login_required
def worklist_index(request):
    with one_reading():
        reader = reading_account(request)
        require_staff(reader)
        returned = returned_figures(reader)
        return render(
            request,
            "results/worklist_index.html",
            {
                "page_title": gettext("Result entry"),
                "sections": worklist_sections(),
                "returned_count": returned_orders().count(),
                "returned_to_you": returned.count,
                "returned_url": returned_url(),
                "returned_mine_url": returned_url(mine=True),
            },
        )


WORKLIST_COLUMNS = {
    "queue": "queue",
    "accession": "accession__number",
    "received": "accession__received_at",
    "specimen": "specimen_order",  # print order (accessions.order_selectors.open_orders)
    "test": "frozen_test",  # the name and code ordered, as the column shows them
    "priority": "priority",
    "due": "due_day",  # turnaround.selectors: the same due day as the Turnaround page
}


def _refine_worklist(queryset, cleaned):
    text = (cleaned.get("q") or "").strip()
    if text:
        queryset = queryset.filter(
            Q(accession__number__icontains=text)
            | Q(specimen__code__icontains=text)
            | Q(specimen__subject__animal__number__icontains=text)
            | Q(specimen__subject__animal__name__icontains=text)
            | Q(specimen__subject__amended_name__icontains=text)
            | Q(specimen__subject__group_snapshot__name__icontains=text)
            | Q(specimen__subject__group_snapshot__number__icontains=text)
            | Q(specimen__subject__pool__reference__icontains=text)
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
        reader = reading_account(request)
        require_staff(reader)
        roles = menu_reading(request, reader)
        section = Section.objects.filter(pk=pk).first()
        if section is None:
            return render(request, "404.html", status=404)
        return _worklist_page(request, reader, roles, section)


# The counts above the worklist, each the list with that one filter (docs/ui-standards.md
# section 5, rule 10).
WORKLIST_COUNTS = (
    CountChip("deadline", "overdue", _("Overdue"), "danger"),
    CountChip("deadline", "today", _("Due today"), "warning"),
    CountChip("progress", "ready", PROGRESS_NAMES["ready"], "success"),
)


def _worded_rows(rows):
    """The page's orders, each with its subject's signalment tags named in the person's language."""
    for row in rows:
        worded_subject(row.specimen.subject)
    return rows


def _worklist_page(request, reader, roles, section):
    today = laboratory_today()
    return list_response(
        request,
        # scheduled_orders is the section's open orders (accessions.order_selectors.open_orders,
        # STAT first then the oldest received) with the due day the Turnaround page shows, and the
        # frozen name and code that the Test column, its sort and the search use; entry_progress
        # adds the lines entered, the lines there are and whether the order is ready to complete.
        # The subject's breed is read along for the Subject column's signalment.
        queryset=entry_progress(scheduled_orders(reader, section=section, today=today))
        .annotate(authorized=covered(reader, "entry"))
        .select_related("specimen__subject__breed"),
        columns=WORKLIST_COLUMNS,
        default_sort="queue",
        form_class=EntryWorklistFilter,
        search_fields=(),  # _refine_worklist: accession, specimen, animal and test
        filter_fields={"priority": "priority"},
        template="results/worklist.html",
        title=gettext("%(section)s: result entry") % {"section": section.name},
        placeholder=gettext("Accession, specimen, animal, group, pool or test"),
        inline=("priority", "deadline", "progress"),
        count_chips=WORKLIST_COUNTS,
        noun=pgettext_lazy("list noun", "orders"),
        page_rows=_worded_rows,
        extra={
            "section": section,
            "today": today,
            # The row's Enter results or Mark complete; the entry and completion pages and the
            # service decide again.
            "can_enter": bool(roles["user_roles"].intersection(ENTRY_ROLES)),
            **roles,
        },
        refine=lambda queryset, cleaned: filter_progress(
            filter_deadline(
                _refine_worklist(queryset, cleaned), cleaned.get("deadline", ""), today
            ),
            cleaned.get("progress", ""),
        ),
    )
