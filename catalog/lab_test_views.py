"""Staff pages of the test catalog: the Tests list, a test's page with its components, revisions and
history, a revision as it was frozen, the forms that add and change a test and its components, and
the laboratory's choice lists with their values. Every staff role reads; KEEPER_ROLES change
(catalog.lab_tests and catalog.choice_lists check again, on the account as they hold it)."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import DatabaseError, transaction
from django.db.models import Count, IntegerField, OuterRef, Q, Subquery
from django.db.models.functions import Coalesce
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse

from accounts.roles import require_staff
from animals.models import Species
from core.concurrency import one_reading, reading_account
from core.lab_profile_views import menu_reading
from core.lists import list_response, return_list_params
from core.models import AuditEvent

from . import calculations, choice_lists, intervals, lab_tests, titres
from .contention import answer_contention
from .forms import StatusFilter
from .interval_views import DEMO_NOTICE
from .lab_test_forms import (
    ChoiceListEditForm,
    ChoiceListForm,
    ChoiceValueEditForm,
    ChoiceValueForm,
    ComponentEditForm,
    ComponentForm,
    TestEditForm,
    TestFilter,
    TestForm,
)
from .method_views import DEMO as METHOD_DEMO
from .method_views import test_method_context
from .models import (
    ChoiceList,
    ChoiceValue,
    Component,
    ResultKind,
    Section,
    SpecimenType,
    Test,
    Unit,
)
from .official_forms import requirements
from .permissions import KEEPER_ROLES, can_keep_catalog, require_catalog_keeper
from .selectors import for_species

RETIRED_TEST = (
    "This test is retired. It stays on the orders and results that use it and is not offered for "
    "new orders."
)
RETIRED_COMPONENT = (
    "This component is retired. Results entered against it keep it; orders made from now on do "
    "not report it."
)
RETIRED_LIST = (
    "This choice list is retired. It stays on the components that read from it and is not offered "
    "for new ones."
)
RETIRED_VALUE = (
    "This value is retired. Results that chose it keep it; it is not offered for new results."
)
TEST_COLUMNS = {
    "name": "name",
    "code": "code",
    "section": "section__name",
    "components": "active_components",
    "turnaround": "turnaround",
    "is_active": "is_active",
}
LIST_COLUMNS = {
    "name": "name",
    "code": "code",
    "values": "active_values",
    "is_active": "is_active",
}
# How the history names a recorded field, in the order shown.
TEST_LABELS = {
    "name": "Name",
    "section": "Section",
    "turnaround": "Turnaround target",
    "pool_member_limit": "Pool member limit",
    "submitter_note": "Note for submitters",
    "official_form": "Official paperwork",
    "species": "Offered for species",
    "specimen_types": "Specimen types accepted",
    "is_active": "Active",
}
COMPONENT_LABELS = {
    "name": "Name",
    "unit": "Unit",
    "decimals": "Decimal places",
    "titre": "Titre settings",
    "calculation": "Calculation",
    "order": "Print order",
    "is_active": "Active",
}
LIST_LABELS = {"name": "Name", "is_active": "Active"}
VALUE_LABELS = {
    "label": "Label",
    "order": "Order",
    "abnormal": "Abnormal finding",
    "is_active": "Active",
}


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


def _stale(form, model, pk, message):
    """A form refused by its own checks, on a page drawn before another change to the record:
    say so first, read now, after the form's checks."""
    current = model.objects.filter(pk=pk).values_list("revision", flat=True).first()
    if _posted_revision(form) not in (None, current):
        form.add_error(None, message)


def _count(model, parent):
    """The number of a record's active children, counted apart from the list's own joins."""
    count = (
        model.objects.filter(**{parent: OuterRef("pk")}, is_active=True)
        .order_by()
        .values(parent)
        .annotate(total=Count("pk"))
        .values("total")
    )
    return Coalesce(Subquery(count, output_field=IntegerField()), 0)


class _Names:
    """What the history shows for a recorded id: a section's, species', specimen type's or
    unit's name, read once for every id the history names."""

    def __init__(self, events, components=()):
        self.codes = {component.pk: component.code for component in components}
        wanted = {"section": set(), "species": set(), "specimen_types": set(), "unit": set()}
        for event in events:
            for state in (event.before or {}, event.after or {}):
                for name, ids in wanted.items():
                    value = state.get(name)
                    if isinstance(value, list):
                        ids.update(value)
                    elif value is not None:
                        ids.add(value)
        self.records = {
            "section": Section.objects.in_bulk(wanted["section"]),
            "species": Species.objects.in_bulk(wanted["species"]),
            "specimen_types": SpecimenType.objects.in_bulk(wanted["specimen_types"]),
            "unit": Unit.objects.in_bulk(wanted["unit"]),
        }

    def shown(self, name, value):
        if name == "official_form":
            return requirements(value)
        if isinstance(value, bool):
            return "Yes" if value else "No"
        if name == "titre":
            return titres.describe(value)
        if name == "calculation":
            return calculations.describe(value, self.codes) or "Manual entry"
        if name in self.records:
            records = self.records[name]
            if isinstance(value, list):
                return ", ".join(str(records.get(pk, "a removed record")) for pk in value) or (
                    "Every species" if name == "species" else "None"
                )
            if value is None:
                return "No unit" if name == "unit" else "None"
            return str(records.get(value, "a removed record"))
        if value in (None, ""):
            return "Not recorded"
        return value


def _entries(events, labels_for, title_for, names_for=_Names):
    names = names_for(events)
    entries = []
    for event in events:
        before, after = event.before or {}, event.after or {}
        changes = []
        if event.action.endswith(".updated"):
            changes = [
                (label, names.shown(name, before.get(name)), names.shown(name, after.get(name)))
                for name, label in labels_for(event).items()
                if name in after and before.get(name) != after.get(name)
            ]
        entries.append(
            {
                "title": title_for(event),
                "action": event.action,
                "at": event.occurred_at,
                "actor": event.actor,
                "reason": event.reason,
                "changes": changes,
            }
        )
    return entries


def _test_history(test, components):
    """The test's recorded changes and its components', oldest first: a component has no page of
    its own, so its changes are read here."""
    events = list(
        AuditEvent.objects.filter(
            Q(object_type="catalog.test", object_id=str(test.pk))
            | Q(
                object_type="catalog.component",
                object_id__in=[str(component.pk) for component in components],
            )
        )
        .select_related("actor")
        .order_by("occurred_at", "pk")
    )

    def title(event):
        after = event.after or {}
        made = after.get("test_revision")
        suffix = f" (revision {made})" if made else ""
        return {
            "test.created": "Test added",
            "test.updated": "Test changed",
            "component.created": f"Component added: {after.get('name', '')}",
            "component.updated": f"Component changed: {after.get('name', '')}",
        }.get(event.action, event.action) + suffix

    def labels(event):
        return COMPONENT_LABELS if event.object_type == "catalog.component" else TEST_LABELS

    return _entries(events, labels, title, names_for=lambda rows: _Names(rows, components))


def _list_history(choice_list, values):
    events = list(
        AuditEvent.objects.filter(
            Q(object_type="catalog.choicelist", object_id=str(choice_list.pk))
            | Q(object_type="catalog.choicevalue", object_id__in=[str(v.pk) for v in values])
        )
        .select_related("actor")
        .order_by("occurred_at", "pk")
    )

    def title(event):
        label = (event.after or {}).get("label", "")
        return {
            "choicelist.created": "Choice list added",
            "choicelist.updated": "Choice list changed",
            "choicevalue.created": f"Value added: {label}",
            "choicevalue.updated": f"Value changed: {label}",
        }.get(event.action, event.action)

    def labels(event):
        return VALUE_LABELS if event.object_type == "catalog.choicevalue" else LIST_LABELS

    return _entries(events, labels, title)


def _record_history(model_label, pk):
    """A child record's own changes, newest first, for its edit form."""
    return list(
        AuditEvent.objects.filter(object_type=model_label, object_id=str(pk))
        .select_related("actor")
        .order_by("-occurred_at")
    )


def _render_kept(request, template, context):
    """Render a form page that gives back recovered typing (accounts.kept, `keep`) in one
    transaction with taking the copy: the take is a savepoint of it, so a page that fails to render
    rolls the take back and the copy is given back on the next attempt."""
    with transaction.atomic():
        return render(request, template, context)


# Tests

# A test offered for more species than this shows a column only for those with an interval in use
# (docs/ui-standards.md section 5, rule 2); the rest are named on one line under the table.
COVERAGE_COLUMNS = 6
# A cell whose intervals each narrow the species (a sex, an age range or a breed): an animal outside
# them, or whose sex, age or breed is unknown, has no interval.
NOT_EVERY_ANIMAL = "Not every animal"


def _cover_words(cover):
    """A coverage cell's words: the link's text, a note when no interval applies to every animal
    of the species (what they are all for, "Spayed female only", "Beagle only"; else, when the
    state is taken by an end, "Not every animal"), and the state with its tone: Set (success) only
    when an interval applies to every animal; amber for None, for Not every animal and for an end
    within catalog.intervals.ENDS_SOON_DAYS, never red."""
    if cover is None:
        return {"text": "", "note": "", "state": "None", "tone": "warning"}
    if cover.interval is not None:
        text = intervals.limits_label(cover.interval)
    else:
        text = f"{len(cover.intervals)} intervals, {cover.split}".rstrip(", ")
    every = cover.for_every_animal
    shared = "" if every else " · ".join(cover.shared)
    note = f"{shared} only" if shared else ""
    if cover.ends_on is not None:
        if not every and not note:
            note = NOT_EVERY_ANIMAL
        state = f"Ends on {cover.ends_on:%Y-%m-%d}"
        return {"text": text, "note": note, "state": state, "tone": "warning"}
    if not every:
        return {"text": text, "note": note, "state": NOT_EVERY_ANIMAL, "tone": "warning"}
    return {"text": text, "note": note, "state": "Set", "tone": "success"}


def _interval_coverage(test, components, offered, day):
    """The Reference intervals by species panel: a row for each active numeric component in print
    order, a column for each species (those offered, or, past COVERAGE_COLUMNS or for a test
    offered for every species, those with an interval in use), and each cell's intervals in use on
    `day` with where it leads. The intervals are read in one query (catalog.intervals.coverage)."""
    lines = [c for c in components if c.is_active and c.kind == ResultKind.NUMERIC]
    covers = intervals.coverage(test, day)
    covered = {}
    for cover in covers.values():
        covered.setdefault(cover.intervals[0].species_id, cover.intervals[0].species)
    if offered and len(offered) <= COVERAGE_COLUMNS:
        columns, others = list(offered), []
    elif offered:
        columns = [item for item in offered if item.pk in covered]
        others = [item for item in offered if item.pk not in covered]
    else:
        columns = sorted(covered.values(), key=lambda item: (item.common_name, item.pk))
        others = []
    rows = []
    for component in lines:
        cells = []
        for item in columns:
            cover = covers.get((component.pk, item.pk))
            query = {"test": test.pk, "species": item.pk, "component": component.pk}
            if cover is not None and cover.interval is not None:
                url = reverse("catalog:interval-detail", args=[cover.interval.pk])
            else:
                url = reverse(
                    "catalog:interval-list",
                    query=query | ({"status": "in_use"} if cover is not None else {}),
                )
            cells.append({"species": item, "cover": cover, "url": url, **_cover_words(cover)})
        rows.append({"component": component, "cells": cells})
    shown = [cell["cover"] for row in rows for cell in row["cells"] if cell["cover"]]
    return {
        "rows": rows,
        "columns": columns,
        "others": others,
        "every_species": not offered,
        "any": bool(shown),
        "demo": any(cover.is_demo for cover in shown),
    }


def _refine_tests(queryset, cleaned):
    if cleaned.get("species"):
        queryset = for_species(queryset, cleaned["species"])
    # A search that matches several components of one test lists the test once.
    return queryset.distinct()


@login_required
def test_list(request):
    require_staff(request.user)
    queryset = (
        Test.objects.select_related("section")
        .prefetch_related("species", "specimen_types")
        .annotate(active_components=_count(Component, "test"))
    )
    return list_response(
        request,
        queryset=queryset,
        columns=TEST_COLUMNS,
        default_sort="name",
        form_class=TestFilter,
        search_fields=("name", "code", "components__name", "components__code"),
        filter_fields={"section": "section", "specimen_type": "specimen_types"},
        template="catalog/test_list.html",
        title="Tests",
        placeholder="Name, code or component",
        inline=("section", "species", "active"),
        more=("specimen_type",),
        extra={"can_keep_catalog": can_keep_catalog(request.user)},
        refine=_refine_tests,
    )


@transaction.non_atomic_requests  # one_reading opens its own transaction
@login_required
def test_detail(request, pk):
    # One reading for the access check and the whole page: the facts, the components, the
    # revisions and the history agree.
    with one_reading():
        reader = reading_account(request)
        require_staff(reader)
        roles = menu_reading(request, reader)
        test = get_object_or_404(Test.objects.select_related("section", "current_revision"), pk=pk)
        components = list(
            test.components.select_related(
                "unit", "choice_list", "amount_list", "identification_list"
            ).order_by("-is_active", "order", "code", "pk")
        )
        codes = {component.pk: component.code for component in components}
        for component in components:
            component.titre_label = titres.describe(component.titre)
            component.calculation_label = calculations.describe(component.calculation, codes)
        revisions = list(test.revisions.select_related("created_by").order_by("-number"))
        species = list(test.species.order_by("common_name", "pk"))
        context = {
            "page_title": test.name,
            "list_url": reverse("catalog:test-list", query=return_list_params(request, TestFilter)),
            "test": test,
            "official": requirements(test.official_form),
            "species": species,
            "specimen_types": list(test.specimen_types.order_by("name")),
            "components": components,
            "coverage": _interval_coverage(test, components, species, intervals.today()),
            "demo_notice": DEMO_NOTICE,
            "active_components": sum(1 for component in components if component.is_active),
            "revisions": revisions,
            "can_keep_catalog": bool(roles["user_roles"].intersection(KEEPER_ROLES)),
            "retired_notice": RETIRED_TEST,
            "history": _test_history(test, components),
            **test_method_context(test, roles),
            **roles,
        }
    return render(request, "catalog/test_detail.html", context)


@transaction.non_atomic_requests
@login_required
def test_revision(request, pk, number):
    with one_reading():
        reader = reading_account(request)
        require_staff(reader)
        roles = menu_reading(request, reader)
        test = get_object_or_404(Test, pk=pk)
        revision = (
            test.revisions.select_related("created_by", "method").filter(number=number).first()
        )
        if revision is None:
            raise Http404("No such revision.")
        frozen = revision.content["test"]
        codes = {line["id"]: line["code"] for line in revision.content["components"]}
        kinds = dict(ResultKind.choices)
        lines = [
            {
                **line,
                "kind_label": kinds.get(line["kind"], line["kind"]),
                "titre_label": titres.describe(line.get("titre")),
                "calculation_label": calculations.describe(line.get("calculation"), codes),
            }
            for line in revision.content["components"]
        ]
        context = {
            "page_title": f"{test.name}, revision {revision.number}",
            "test": test,
            "revision": revision,
            "frozen": frozen,
            "official": requirements(revision.official_form),
            "lines": lines,
            "in_force": test.current_revision_id == revision.pk,
            "revision_label": f"Revision {revision.number}",
            "test_url": reverse("catalog:test-detail", kwargs={"pk": test.pk}),
            "method_demo_label": METHOD_DEMO,
            **roles,
        }
    return render(request, "catalog/test_revision.html", context)


@login_required
def test_create(request):
    require_catalog_keeper(request.user)
    form = TestForm(request.POST if request.method == "POST" else None)
    list_url = reverse("catalog:test-list")
    if request.method == "POST" and form.is_valid():
        try:
            test = lab_tests.create_test(actor=request.user, **form.cleaned_data)
        except ValidationError as exc:
            _errors(form, exc)
        except DatabaseError as exc:
            answer_contention(form, exc)
        else:
            messages.success(request, f"{test.name} added. Add the components it reports.")
            return redirect("catalog:test-detail", pk=test.pk)
    return _render_kept(
        request,
        "catalog/record_form.html",
        {
            "page_title": "New test",
            "submit_label": "Create test",
            "form": form,
            "keep": "test-new",
            "crumbs": [("Tests", list_url), ("New test", None)],
            "cancel_url": list_url,
        },
    )


@login_required
def test_edit(request, pk):
    require_catalog_keeper(request.user)
    test = get_object_or_404(Test, pk=pk)
    # Read before validation, which copies the input onto the instance.
    name, code = test.name, test.code
    record_url = reverse("catalog:test-detail", kwargs={"pk": test.pk})
    form = TestEditForm(
        request.POST if request.method == "POST" else None,
        instance=test,
        initial={"expected_revision": test.revision},
    )
    if request.method == "POST" and form.is_valid():
        try:
            lab_tests.update_test(actor=request.user, test_id=test.pk, **form.cleaned_data)
        except ValidationError as exc:
            _errors(form, exc)
        except DatabaseError as exc:
            answer_contention(form, exc)
        else:
            messages.success(request, "Changes recorded with their reason.")
            return redirect(record_url)
    elif form.is_bound:
        _stale(form, Test, test.pk, lab_tests.TEST_CHANGED)
    return render(
        request,
        "catalog/record_form.html",
        {
            "page_title": f"Edit {name}",
            "submit_label": "Save changes",
            "form": form,
            "object": test,
            "code": code,
            "noun": "test",
            "inactive_notice": RETIRED_TEST,
            "crumbs": [
                ("Tests", reverse("catalog:test-list")),
                (name, record_url),
                ("Edit", None),
            ],
            "cancel_url": record_url,
        },
    )


@login_required
def component_edit(request, pk, component_pk=None):
    require_catalog_keeper(request.user)
    test = get_object_or_404(Test, pk=pk)
    component = (
        get_object_or_404(Component, pk=component_pk, test=test)
        if component_pk is not None
        else None
    )
    record_url = reverse("catalog:test-detail", kwargs={"pk": test.pk})
    data = request.POST if request.method == "POST" else None
    if component:
        name, code = component.name, component.code
        form = ComponentEditForm(
            data, instance=component, initial={"expected_revision": component.revision}
        )
    else:
        form = ComponentForm(
            data, instance=Component(test=test), initial={"order": lab_tests.next_order(test)}
        )
    if request.method == "POST" and form.is_valid():
        cleaned = form.cleaned_data
        try:
            if component:
                saved = lab_tests.update_component(
                    actor=request.user, component_id=component.pk, **cleaned
                )
            else:
                saved = lab_tests.add_component(actor=request.user, test_id=test.pk, **cleaned)
        except ValidationError as exc:
            _errors(form, exc)
        except DatabaseError as exc:
            answer_contention(form, exc)
        else:
            # What this save did, as the service reports it: a revision another change made
            # meanwhile is not this one's.
            made = saved.revision_made
            messages.success(
                request,
                "Component saved. The test's next revision is in force."
                if made is not None
                else "Component saved. No revision was made: what the test reports is unchanged.",
            )
            return redirect(record_url)
    elif component and form.is_bound:
        _stale(form, Component, component.pk, lab_tests.COMPONENT_CHANGED)
    title = f"Edit {name}" if component else "Add component"
    return render(
        request,
        "catalog/component_form.html",
        {
            "page_title": title,
            "submit_label": "Save changes" if component else "Add component",
            "form": form,
            "object": component,
            "code": code if component else "",
            "test": test,
            "test_retired": not test.is_active,
            "inactive_notice": RETIRED_COMPONENT,
            "crumbs": [
                ("Tests", reverse("catalog:test-list")),
                (test.name, record_url),
                (title, None),
            ],
            "cancel_url": record_url,
            "history": _record_history("catalog.component", component.pk) if component else [],
        },
    )


# Choice lists


@login_required
def choice_list_list(request):
    require_staff(request.user)
    return list_response(
        request,
        queryset=ChoiceList.objects.annotate(active_values=_count(ChoiceValue, "choice_list")),
        columns=LIST_COLUMNS,
        default_sort="name",
        form_class=StatusFilter,
        search_fields=("name", "code", "values__label"),
        filter_fields={},
        template="catalog/choice_list_list.html",
        title="Choice lists",
        placeholder="Name, code or value",
        inline=("active",),
        extra={"can_keep_catalog": can_keep_catalog(request.user)},
        refine=lambda queryset, cleaned: queryset.distinct(),
    )


@transaction.non_atomic_requests
@login_required
def choice_list_detail(request, pk):
    with one_reading():
        reader = reading_account(request)
        require_staff(reader)
        roles = menu_reading(request, reader)
        choice_list = get_object_or_404(ChoiceList, pk=pk)
        values = list(choice_list.values.order_by("-is_active", "order", "code", "pk"))
        components = list(
            Component.objects.filter(
                Q(choice_list=choice_list)
                | Q(amount_list=choice_list)
                | Q(identification_list=choice_list)
            )
            .select_related("test")
            .order_by("test__name", "order", "pk")
        )
        context = {
            "page_title": choice_list.name,
            "list_url": reverse(
                "catalog:choice-list-list", query=return_list_params(request, StatusFilter)
            ),
            "choice_list": choice_list,
            "values": values,
            "active_values": sum(1 for value in values if value.is_active),
            "components": components,
            "can_keep_catalog": bool(roles["user_roles"].intersection(KEEPER_ROLES)),
            "retired_notice": RETIRED_LIST,
            "history": _list_history(choice_list, values),
            **roles,
        }
    return render(request, "catalog/choice_list_detail.html", context)


@login_required
def choice_list_create(request):
    require_catalog_keeper(request.user)
    form = ChoiceListForm(request.POST if request.method == "POST" else None)
    list_url = reverse("catalog:choice-list-list")
    if request.method == "POST" and form.is_valid():
        try:
            choice_list = choice_lists.create_choice_list(actor=request.user, **form.cleaned_data)
        except ValidationError as exc:
            _errors(form, exc)
        except DatabaseError as exc:
            answer_contention(form, exc)
        else:
            messages.success(request, f"{choice_list.name} added. Add its values.")
            return redirect("catalog:choice-list-detail", pk=choice_list.pk)
    return _render_kept(
        request,
        "catalog/record_form.html",
        {
            "page_title": "New choice list",
            "submit_label": "Create choice list",
            "form": form,
            "keep": "choice-list-new",
            "crumbs": [("Choice lists", list_url), ("New choice list", None)],
            "cancel_url": list_url,
        },
    )


@login_required
def choice_list_edit(request, pk):
    require_catalog_keeper(request.user)
    choice_list = get_object_or_404(ChoiceList, pk=pk)
    name, code = choice_list.name, choice_list.code
    record_url = reverse("catalog:choice-list-detail", kwargs={"pk": choice_list.pk})
    form = ChoiceListEditForm(
        request.POST if request.method == "POST" else None,
        instance=choice_list,
        initial={"expected_revision": choice_list.revision},
    )
    if request.method == "POST" and form.is_valid():
        try:
            choice_lists.update_choice_list(
                actor=request.user, choice_list_id=choice_list.pk, **form.cleaned_data
            )
        except ValidationError as exc:
            _errors(form, exc)
        except DatabaseError as exc:
            answer_contention(form, exc)
        else:
            messages.success(request, "Changes recorded with their reason.")
            return redirect(record_url)
    elif form.is_bound:
        _stale(form, ChoiceList, choice_list.pk, choice_lists.LIST_CHANGED)
    return render(
        request,
        "catalog/record_form.html",
        {
            "page_title": f"Edit {name}",
            "submit_label": "Save changes",
            "form": form,
            "object": choice_list,
            "code": code,
            "noun": "choice list",
            "inactive_notice": RETIRED_LIST,
            "crumbs": [
                ("Choice lists", reverse("catalog:choice-list-list")),
                (name, record_url),
                ("Edit", None),
            ],
            "cancel_url": record_url,
        },
    )


@login_required
def choice_value_edit(request, pk, value_pk=None):
    require_catalog_keeper(request.user)
    choice_list = get_object_or_404(ChoiceList, pk=pk)
    value = (
        get_object_or_404(ChoiceValue, pk=value_pk, choice_list=choice_list)
        if value_pk is not None
        else None
    )
    record_url = reverse("catalog:choice-list-detail", kwargs={"pk": choice_list.pk})
    data = request.POST if request.method == "POST" else None
    if value:
        label = value.label
        form = ChoiceValueEditForm(
            data, instance=value, initial={"expected_revision": value.revision}
        )
    else:
        form = ChoiceValueForm(
            data,
            instance=ChoiceValue(choice_list=choice_list),
            initial={"order": choice_lists.next_value_order(choice_list)},
        )
    if request.method == "POST" and form.is_valid():
        cleaned = form.cleaned_data
        try:
            if value:
                choice_lists.update_choice_value(
                    actor=request.user, choice_value_id=value.pk, **cleaned
                )
            else:
                choice_lists.add_choice_value(
                    actor=request.user, choice_list_id=choice_list.pk, **cleaned
                )
        except ValidationError as exc:
            _errors(form, exc)
        except DatabaseError as exc:
            answer_contention(form, exc)
        else:
            messages.success(request, "Value saved.")
            return redirect(record_url)
    elif value and form.is_bound:
        _stale(form, ChoiceValue, value.pk, choice_lists.VALUE_CHANGED)
    title = f"Edit {label}" if value else "Add value"
    return render(
        request,
        "catalog/choice_value_form.html",
        {
            "page_title": title,
            "submit_label": "Save changes" if value else "Add value",
            "form": form,
            "object": value,
            "choice_list": choice_list,
            "list_retired": not choice_list.is_active,
            "inactive_notice": RETIRED_VALUE,
            "crumbs": [
                ("Choice lists", reverse("catalog:choice-list-list")),
                (choice_list.name, record_url),
                (title, None),
            ],
            "cancel_url": record_url,
            "history": _record_history("catalog.choicevalue", value.pk) if value else [],
        },
    )
