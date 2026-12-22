"""Server-rendered list pages: one filtered, sorted, paginated grid per call (core.grids).

A list whose rows something else counts (a dashboard figure, core.dashboards) declares its rows and
filters once as a ListQuery: the page and the count both build their rows through it, so the
number on the dashboard is the number of rows the list shows for the same filters.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from functools import partial
from typing import NamedTuple

from django.apps import apps
from django.core.exceptions import PermissionDenied
from django.db.models import Q
from django.http import HttpResponseBadRequest, QueryDict
from django.shortcuts import render

from accounts.roles import ROLES, effective_roles
from core.grids import GridRequest, active_filters, shown


def return_list_params(request, form_class):
    """Only the list's filters, sorting, and pagination may travel back from a record."""
    params = QueryDict(request.GET.get("list", ""))
    allowed = {*form_class.base_fields, "page", "per_page", "sort"}
    return {key: value for key, value in params.items() if key in allowed}


def toolbar_context(form, chips, *, inline=(), more=(), placeholder=""):
    """Context for includes/grid_toolbar.html: fields by role, whether More filters is open."""
    data = form.data if form.is_bound else {}
    return {
        "inline": [form[name] for name in inline],
        "more": [form[name] for name in more],
        "more_open": bool(form.errors) or any(data.get(name) for name in more),
        "active": bool(chips) or bool(form.errors),
        "placeholder": placeholder,
    }


def apply_filters(
    queryset, cleaned, *, search_fields=(), filter_fields=None, date_fields=(), refine=None
):
    """`queryset` narrowed by a list's valid filter form data (`cleaned`): what list_response
    shows, and what a ListQuery counts."""
    if cleaned.get("q"):
        condition = Q()
        for name in search_fields:
            condition |= Q(**{f"{name}__icontains": cleaned["q"]})
        queryset = queryset.filter(condition)
    for param, path in (filter_fields or {}).items():
        if cleaned.get(param):
            queryset = queryset.filter(**{path: cleaned[param]})
    if cleaned.get("active") in {"yes", "no"}:
        queryset = queryset.filter(is_active=cleaned["active"] == "yes")
    for prefix, path in date_fields:
        for suffix, lookup in (("from", "gte"), ("to", "lte")):
            if value := cleaned.get(f"{prefix}_{suffix}"):
                queryset = queryset.filter(**{f"{path}__date__{lookup}": value})
    if refine:
        queryset = refine(queryset, cleaned)
    return queryset


class ScopedFilters:
    """Filters added by an installed app for staff holding specified roles."""

    def __init__(self):
        self._registered = {}

    def register(self, form_class, name, field, apply, *, app, roles):
        self._registered[name] = (field, apply, app, roles)
        form_class.base_fields[name] = field  # keep the field in links back to the list

    def keys(self):
        return tuple(self._registered)

    def form_fields(self, user, base_fields, requested=None):
        fields = {
            name: field for name, field in base_fields.items() if name not in self._registered
        }
        available = self._registered.keys()
        if requested is not None:
            available = available & requested
        if user is None or not available:
            return fields
        roles = effective_roles(user)
        for name, (form_field, _apply, app, readers) in self._registered.items():
            if name in available and roles.intersection(readers) and apps.is_installed(app):
                fields[name] = form_field
        return fields

    def refine(self, queryset, cleaned, actor):
        for name, (_field, apply, _app, _readers) in self._registered.items():
            if value := cleaned.get(name):
                queryset = apply(queryset, value, actor)
        return queryset


@dataclass(frozen=True)
class ListQuery:
    """One list's rows and filters, declared once for its page and for anything that counts it.

    `rows(user)` is the base queryset the list reads for that person (its scope); the filters
    are list_response's. Who may open the list is `roles` (any of them) and, when given,
    `capability` (an accounts.roles capability, required as well): the page checks it with
    require_reader, and a dashboard figure is counted only for a reader (readable)."""

    rows: Callable
    form_class: type
    search_fields: tuple = ()
    filter_fields: Mapping = field(default_factory=dict)
    date_fields: tuple = ()
    refine: Callable | None = None
    roles: tuple = ROLES
    capability: str = ""
    actor_form: bool = False  # the form needs the reader to offer its permitted filters

    def readable(self, roles, capabilities):
        """Whether a person holding `roles` (accounts.roles.effective_roles) and `capabilities`
        (codenames) may open the list."""
        if not set(roles).intersection(self.roles):
            return False
        return not self.capability or self.capability in capabilities

    def require_reader(self, user):
        from accounts.roles import effective_roles, has_capability

        capabilities = set()
        if self.capability and has_capability(user, self.capability):
            capabilities.add(self.capability)
        if not self.readable(effective_roles(user), capabilities):
            raise PermissionDenied("Your role does not permit this list.")

    def form_for(self, user, *, requested=None):
        return (
            partial(self.form_class, actor=user, requested=requested)
            if self.actor_form
            else self.form_class
        )

    def refine_for(self, user):
        return partial(self.refine, actor=user) if self.actor_form else self.refine

    def list_kwargs(self, user):
        """list_response's arguments for this list's rows and filters."""
        return {
            "queryset": self.rows(user),
            "form_class": self.form_for(user),
            "search_fields": self.search_fields,
            "filter_fields": self.filter_fields,
            "date_fields": self.date_fields,
            "refine": self.refine_for(user),
        }

    def filtered(self, user, params):
        """The rows the list shows `user` for the filters `params` (a mapping of query
        parameters, as the list's address carries them). Raises ValueError when the filters are
        not valid: the list would show no rows, and a declaration that links to such a list is
        wrong."""
        return self.filtered_sets(user, [params])[1][0]

    def filtered_sets(self, user, filters):
        """The accessible base rows and their subsets for several sets of list filters."""
        forms = [
            self.form_for(user, requested=params.keys())(_as_query(params)) for params in filters
        ]
        for form in forms:
            if not form.is_valid():
                raise ValueError(f"Not valid list filters: {form.errors.as_json()}")
        rows = self.rows(user)
        refinement = self.refine_for(user)
        return rows, [
            apply_filters(
                rows,
                form.cleaned_data,
                search_fields=self.search_fields,
                filter_fields=self.filter_fields,
                date_fields=self.date_fields,
                refine=refinement,
            )
            for form in forms
        ]


def _as_query(params):
    query = QueryDict(mutable=True)
    for key, value in params.items():
        query[key] = str(value)
    return query


class CountChip(NamedTuple):
    """One linked count above a list (includes/count_chips.html): the list with `param` set to
    `value`, one of the filter form's own choices, and nothing else."""

    param: str
    value: str
    label: str
    tone: str


def _count_chips(request, queryset, form, form_class, chips, filtering, noun):
    """Each chip's count is the rows its link shows: the same form, filters and refine applied to
    the whole list with that one filter, so a chip and its list never disagree."""
    applied = form.cleaned_data if form.is_valid() else {}
    built = []
    for chip in chips:
        alone = form_class({chip.param: chip.value})
        if not alone.is_valid():  # a chip names a value its form does not offer
            raise ValueError(f"Count chip {chip.param}={chip.value} is not a filter choice.")
        built.append(
            {
                "label": chip.label,
                "tone": chip.tone,
                "noun": noun,
                "count": apply_filters(queryset, alone.cleaned_data, **filtering).count(),
                "url": request.path + "?" + _as_query({chip.param: chip.value}).urlencode(),
                "current": applied.get(chip.param) == chip.value,
            }
        )
    return built


def list_response(
    request,
    *,
    queryset,
    columns,
    default_sort,
    form_class,
    search_fields,
    filter_fields,
    date_fields=(),
    template,
    title,
    inline=(),
    more=(),
    optional_more=(),
    placeholder="",
    extra=None,
    refine=None,
    count_chips=(),
    noun="records",
    page_rows=None,
):
    """Render `template` with one page of `queryset`, filtered by `form_class` from the query
    string. `filter_fields` maps a filter field to the ORM path it must equal; `date_fields` holds
    (prefix, path) pairs for `<prefix>_from` / `<prefix>_to`; `refine(queryset, cleaned_data)`
    applies any filter that is not a plain match. An invalid filter shows no rows, never all.
    `count_chips` (CountChip, ...) puts linked counts of `noun` above the list in the page's
    count_chips (includes/count_chips.html), each counted over the whole of `queryset`.
    `page_rows(rows)`, when given, returns the shown page's rows with what is read for that page
    alone (one query for the page, never one per row)."""
    try:
        grid = GridRequest.parse(request.GET, columns, default_sort)
    except ValueError as exc:
        return HttpResponseBadRequest(str(exc))
    data = request.GET.copy()
    data["q"] = grid.query
    form = form_class(data)
    filtering = {
        "search_fields": search_fields,
        "filter_fields": filter_fields,
        "date_fields": date_fields,
        "refine": refine,
    }
    counts = _count_chips(request, queryset, form, form_class, count_chips, filtering, noun)
    if form.is_valid():
        queryset = apply_filters(queryset, form.cleaned_data, **filtering)
        shown(request, grid)  # applied with valid filters: this page size and sort may be saved
    else:
        queryset = queryset.none()
    chips = active_filters(request, form)
    more = (*more, *(name for name in optional_more if name in form.fields))
    page = grid.page(queryset, columns)
    if page_rows:
        page.object_list = page_rows(list(page.object_list))
    return render(
        request,
        template,
        {
            "page_title": title,
            "page_obj": page,
            "filter_form": form,
            "q": grid.query,
            "sort": grid.sort,
            "per_page": grid.per_page,
            "active_filters": chips,
            "count_chips": counts,
            **toolbar_context(form, chips, inline=inline, more=more, placeholder=placeholder),
            **(extra or {}),
        },
    )
