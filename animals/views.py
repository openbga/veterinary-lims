"""Staff pages for the laboratory's species and breeds: the Species list, a species' page with its
breeds, and the forms that add and change them. Every staff role reads; KEEPER_ROLES change
(animals.services checks again, on the account as it holds it)."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Count, IntegerField, OuterRef, Q, Subquery
from django.db.models.functions import Coalesce
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse

from accounts.roles import require_staff
from catalog.interval_views import DEMO_NOTICE
from catalog.selectors import tests_for_species
from core.concurrency import one_reading, reading_account
from core.lab_profile_views import menu_reading
from core.lists import list_response, return_list_params
from core.models import AuditEvent

from .forms import BreedEditForm, BreedForm, SpeciesEditForm, SpeciesFilter, SpeciesForm
from .models import Breed, Species, TaxonomicGroup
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

SPECIES_COLUMNS = {
    "common_name": "common_name",
    "code": "code",
    "scientific_name": "scientific_name",
    "group": "group",
    "neutered_sex_values": "neutered_sex_values",
    "breeds": "active_breeds",
    "is_active": "is_active",
}
RETIRED_SPECIES = (
    "This species is retired. It stays on the records that use it and is not offered for new ones."
)
RETIRED_BREED = (
    "This breed is retired. It stays on the records that use it and is not offered for new ones."
)


def _errors(form, exc):
    if hasattr(exc, "message_dict"):
        for name, errors in exc.message_dict.items():
            form.add_error(name if name in form.fields else None, errors)
    else:
        form.add_error(None, exc)


def _history(model_label, pk):
    return list(
        AuditEvent.objects.filter(object_type=model_label, object_id=str(pk))
        .select_related("actor")
        .order_by("-occurred_at")
    )


# How the species page names a recorded field and shows its values (the history's changes).
FIELD_LABELS = {
    "common_name": "Common name",
    "scientific_name": "Scientific name",
    "group": "Taxonomic group",
    "neutered_sex_values": "Uses castrated and spayed",
    "is_active": "Active",
    "name": "Breed name",
    "code": "Code",
}


def _shown(name, value):
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if name == "group":
        return TaxonomicGroup(value).label if value in TaxonomicGroup.values else value
    return value


def _entry(event):
    """One history entry of the species page: what happened, to which breed, and each field's
    value before and after, as the audit event recorded them."""
    before, after = event.before or {}, event.after or {}
    name = after.get("name", "")
    title = {
        "species.created": "Species created",
        "species.updated": "Species changed",
        "breed.created": f"Breed added: {name}",
        "breed.updated": f"Breed changed: {name}",
    }.get(event.action, event.action)
    changes = []
    if event.action.endswith(".updated"):
        changes = [
            (label, _shown(field, before.get(field)), _shown(field, after.get(field)))
            for field, label in FIELD_LABELS.items()
            if field in after and before.get(field) != after.get(field)
        ]
    return {
        "title": title,
        "action": event.action,
        "at": event.occurred_at,
        "actor": event.actor,
        "reason": event.reason,
        "changes": changes,
    }


def _species_history(species, breeds):
    """The species' recorded changes and its breeds', oldest first, as history entries: a breed
    has no page of its own, so its changes are read here."""
    events = (
        AuditEvent.objects.filter(
            Q(object_type="animals.species", object_id=str(species.pk))
            | Q(object_type="animals.breed", object_id__in=[str(breed.pk) for breed in breeds])
        )
        .select_related("actor")
        .order_by("occurred_at")
    )
    return [_entry(event) for event in events]


def _posted_revision(form):
    """The revision a posted form was drawn with, read as the form's own field reads it; None
    when it is missing or unreadable."""
    field = form.fields["expected_revision"]
    try:
        return field.clean(
            field.widget.value_from_datadict(form.data, form.files, "expected_revision")
        )
    except ValidationError:
        return None


def _stale(form, model, pk, message):
    """A form refused by its own checks (a name another species took meanwhile, say), on a page
    drawn before another change to the record: say so first, read now, after the form's checks."""
    current = model.objects.filter(pk=pk).values_list("revision", flat=True).first()
    if _posted_revision(form) not in (None, current):
        form.add_error(None, message)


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
        title="Species",
        placeholder="Common name, code, scientific name or breed",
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
        context = {
            "page_title": species.common_name,
            "list_url": reverse(
                "animals:species-list", query=return_list_params(request, SpeciesFilter)
            ),
            "species": species,
            "breeds": breeds,
            "active_breeds": sum(1 for breed in breeds if breed.is_active),
            "sex_values": [label for _value, label in sex_choices(species)],
            "species_tests": tests_for_species(species),
            "demo_notice": DEMO_NOTICE,
            "can_keep_species": bool(roles["user_roles"].intersection(KEEPER_ROLES)),
            "retired_notice": RETIRED_SPECIES,
            "history": _species_history(species, breeds),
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
            messages.success(request, f"{species.common_name} added.")
            return redirect("animals:species-detail", pk=species.pk)
    return render(
        request,
        "animals/species_form.html",
        {
            "page_title": "New species",
            "submit_label": "Create species",
            "form": form,
            "keep": "species-new",
            "crumbs": [("Species", list_url), ("New species", None)],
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
            messages.success(request, "Changes recorded with their reason.")
            return redirect(record_url)
    elif form.is_bound:
        _stale(form, Species, species.pk, SPECIES_CHANGED)
    return render(
        request,
        "animals/species_form.html",
        {
            "page_title": f"Edit {name}",
            "submit_label": "Save changes",
            "form": form,
            "object": species,
            "code": code,
            "inactive_notice": RETIRED_SPECIES,
            "crumbs": [
                ("Species", reverse("animals:species-list")),
                (name, record_url),
                ("Edit", None),
            ],
            "cancel_url": record_url,
            "history": _history("animals.species", species.pk),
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
            messages.success(request, "Breed saved.")
            return redirect(record_url)
    elif breed and form.is_bound:
        _stale(form, Breed, breed.pk, BREED_CHANGED)
    title = f"Edit {name}" if breed else "Add breed"
    return render(
        request,
        "animals/breed_form.html",
        {
            "page_title": title,
            "submit_label": "Save changes" if breed else "Add breed",
            "form": form,
            "object": breed,
            "species": species,
            "inactive_notice": RETIRED_BREED,
            "species_retired": not species.is_active,
            "crumbs": [
                ("Species", reverse("animals:species-list")),
                (species.common_name, record_url),
                (title, None),
            ],
            "cancel_url": record_url,
            "history": _history("animals.breed", breed.pk) if breed else [],
        },
    )
