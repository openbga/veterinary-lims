"""Staff pages for the laboratory's species and breeds: the Species list, a species' page with its
breeds, and the forms that add and change them, in the person's language (core.language,
animals.wording). Every staff role reads; KEEPER_ROLES change (animals.services checks again, on
the account as it holds it)."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Count, IntegerField, OuterRef, Subquery
from django.db.models.functions import Coalesce
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.html import format_html
from django.utils.translation import gettext, gettext_noop, pgettext

from accounts.roles import require_staff
from catalog.interval_views import DEMO_NOTICE
from catalog.selectors import tests_for_species
from core.concurrency import one_reading, reading_account
from core.lab_profile_views import menu_reading
from core.lists import list_response, return_list_params
from core.templatetags.interface_language import in_order

from .animal_views import _errors, _stale
from .forms import BreedEditForm, BreedForm, SpeciesEditForm, SpeciesFilter, SpeciesForm
from .models import Breed, Species
from .permissions import KEEPER_ROLES, can_keep_species, require_species_keeper
from .services import (
    BREED_CHANGED,
    SPECIES_CHANGED,
    add_breed,
    create_species,
    update_breed,
    update_species,
)
from .vocabulary import sex_choices
from .wording import (
    BREED_RETIRED,
    SEX_COLUMN_NAMES,
    SPECIES_RETIRED,
    linked_tests,
    species_history,
    worded_species,
)

SPECIES_COLUMNS = {
    "common_name": "common_name",
    "code": "code",
    "scientific_name": "scientific_name",
    "group": "group",
    "neutered_sex_values": "neutered_sex_values",
    "breeds": "active_breeds",
    "is_active": "is_active",
}
RETIRED_SPECIES = gettext_noop(
    "This species is retired. It stays on the records that use it and is not offered for new ones."
)
RETIRED_BREED = gettext_noop(
    "This breed is retired. It stays on the records that use it and is not offered for new ones."
)


def _active_breeds():
    """The number of a species' active breeds, counted apart from the list's own joins (a search
    by breed name joins the breeds too)."""
    count = (
        Breed.objects.filter(species=OuterRef("pk"), is_active=True)
        .order_by()
        .values("species")
        .annotate(total=Count("pk"))
        .values("total")
    )
    return Coalesce(Subquery(count, output_field=IntegerField()), 0)


@login_required
def species_list(request):
    require_staff(request.user)
    return list_response(
        request,
        queryset=Species.objects.annotate(active_breeds=_active_breeds()),
        columns=SPECIES_COLUMNS,
        default_sort="common_name",
        form_class=SpeciesFilter,
        search_fields=("common_name", "code", "scientific_name", "breeds__name"),
        filter_fields={"group": "group"},
        template="animals/species_list.html",
        title=gettext("Species"),
        placeholder=gettext("Common name, code, scientific name or breed"),
        page_rows=worded_species,
        inline=("active", "group"),
        extra={"can_keep_species": can_keep_species(request.user)},
        # A search that matches several breeds of one species lists the species once.
        refine=lambda queryset, cleaned: queryset.distinct(),
    )


@transaction.non_atomic_requests  # one_reading opens its own transaction
@login_required
def species_detail(request, pk):
    # One reading for the access check and the whole page: the facts, the tests offered for the
    # species with their reference intervals, the breeds, the counts and the history agree.
    with one_reading():
        reader = reading_account(request)
        require_staff(reader)
        roles = menu_reading(request, reader)
        species = get_object_or_404(Species, pk=pk)
        breeds = list(species.breeds.order_by("-is_active", "name", "pk"))
        species_tests = tests_for_species(species)
        context = {
            "page_title": species.common_name,
            "list_url": reverse(
                "animals:species-list", query=return_list_params(request, SpeciesFilter)
            ),
            "species": worded_species([species])[0],
            "breeds": breeds,
            "active_breeds": sum(1 for breed in breeds if breed.is_active),
            "sex_values": [str(SEX_COLUMN_NAMES[value]) for value, _label in sex_choices(species)],
            "species_tests": species_tests,
            "not_offered": linked_tests(species_tests.not_offered),
            "demo_notice": gettext(DEMO_NOTICE),
            "can_keep_species": bool(roles["user_roles"].intersection(KEEPER_ROLES)),
            "retired_notice": gettext(RETIRED_SPECIES),
            "history": species_history(species, breeds),
            **roles,
        }
    return render(request, "animals/species_detail.html", context)


@login_required
def species_create(request):
    require_species_keeper(request.user)
    form = SpeciesForm(request.POST if request.method == "POST" else None)
    list_url = reverse("animals:species-list")
    if request.method == "POST" and form.is_valid():
        try:
            species = create_species(actor=request.user, **form.cleaned_data)
        except ValidationError as exc:
            _errors(form, exc)
        else:
            messages.success(
                request,
                format_html(gettext("{species} added."), species=in_order(species.common_name)),
            )
            return redirect("animals:species-detail", pk=species.pk)
    return render(
        request,
        "animals/species_form.html",
        {
            "page_title": gettext("New species"),
            "submit_label": gettext("Create species"),
            "form": form,
            "keep": "species-new",
            "crumbs": [(gettext("Species"), list_url), (gettext("New species"), None)],
            "cancel_url": list_url,
        },
    )


@login_required
def species_edit(request, pk):
    require_species_keeper(request.user)
    species = get_object_or_404(Species, pk=pk)
    # Read before validation, which copies the input onto the instance.
    name, code = species.common_name, species.code
    record_url = reverse("animals:species-detail", kwargs={"pk": species.pk})
    form = SpeciesEditForm(
        request.POST if request.method == "POST" else None,
        instance=species,
        initial={"expected_revision": species.revision},
    )
    if request.method == "POST" and form.is_valid():
        try:
            update_species(actor=request.user, species_id=species.pk, **form.cleaned_data)
        except ValidationError as exc:
            _errors(form, exc)
        else:
            messages.success(request, gettext("Changes recorded with their reason."))
            return redirect(record_url)
    elif form.is_bound:
        _stale(form, Species, species.pk, SPECIES_CHANGED)
    title = gettext("Edit {species}")
    return render(
        request,
        "animals/species_form.html",
        {
            "page_title": title.format(species=name),
            # The name is set apart in the heading, so that both keep their order right to left.
            "heading": format_html(title, species=in_order(name)),
            "submit_label": gettext("Save changes"),
            "form": form,
            "object": species,
            "code": code,
            "inactive_label": SPECIES_RETIRED,
            "inactive_notice": gettext(RETIRED_SPECIES),
            "crumbs": [
                (gettext("Species"), reverse("animals:species-list")),
                (in_order(name), record_url),
                (pgettext("breadcrumb", "Edit"), None),
            ],
            "cancel_url": record_url,
            "history": species_history(species),
        },
    )


@login_required
def breed_edit(request, pk, breed_pk=None):
    require_species_keeper(request.user)
    species = get_object_or_404(Species, pk=pk)
    breed = get_object_or_404(Breed, pk=breed_pk, species=species) if breed_pk is not None else None
    record_url = reverse("animals:species-detail", kwargs={"pk": species.pk})
    data = request.POST if request.method == "POST" else None
    if breed:
        name = breed.name
        form = BreedEditForm(data, instance=breed, initial={"expected_revision": breed.revision})
    else:
        form = BreedForm(data, instance=Breed(species=species))
    if request.method == "POST" and form.is_valid():
        cleaned = form.cleaned_data
        try:
            if breed:
                update_breed(actor=request.user, breed_id=breed.pk, **cleaned)
            else:
                add_breed(
                    actor=request.user,
                    species_id=species.pk,
                    name=cleaned["name"],
                    code=cleaned["code"],
                )
        except ValidationError as exc:
            _errors(form, exc)
        else:
            messages.success(request, gettext("Breed saved."))
            return redirect(record_url)
    elif breed and form.is_bound:
        _stale(form, Breed, breed.pk, BREED_CHANGED)
    title = heading = gettext("Add breed")
    if breed:
        title = gettext("Edit {breed}")
        heading = format_html(title, breed=in_order(name))
        title = title.format(breed=name)
    return render(
        request,
        "animals/breed_form.html",
        {
            "page_title": title,
            "heading": heading,
            "submit_label": gettext("Save changes") if breed else gettext("Add breed"),
            "form": form,
            "object": breed,
            "species": species,
            "inactive_label": BREED_RETIRED,
            "inactive_notice": gettext(RETIRED_BREED),
            "species_retired": not species.is_active,
            "crumbs": [
                (gettext("Species"), reverse("animals:species-list")),
                (in_order(species.common_name), record_url),
                (heading, None),
            ],
            "cancel_url": record_url,
            "history": species_history(breeds=[breed]) if breed else [],
        },
    )
