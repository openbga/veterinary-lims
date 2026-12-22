"""Staff pages for animals: the Animals list, an animal's page with its identifiers and history,
and the forms that record and change them. Every staff role reads; ANIMAL_ROLES change
(animals.services checks again, on the account as it holds it)."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import BigIntegerField, Q, Value
from django.db.models.functions import Cast, Coalesce, Lower, NullIf, Substr
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone

from accounts.roles import require_staff
from clients.models import Client
from core.concurrency import one_reading, reading_account
from core.history import changes_basis
from core.ids import whole_number
from core.lab_profile_views import menu_reading
from core.lists import list_response, return_list_params
from core.models import AuditEvent
from core.panels import page_panels
from external_ids.views import identifier_panel

from .forms import AnimalEditForm, AnimalFilter, AnimalForm, IdentifierForm, IdentifierStatusForm
from .models import Animal, AnimalIdentifier, Breed, IdentifierScheme, Species
from .permissions import ANIMAL_ROLES, can_keep_animals, require_animal_keeper
from .selectors import search_animals, with_identifiers
from .services import (
    ANIMAL_CHANGED,
    IDENTIFIER_CHANGED,
    DuplicateIdentifier,
    add_identifier,
    create_animal,
    read_confirmation,
    update_animal,
    update_identifier,
)
from .vocabulary import INTERVAL_BASIS_FIELDS, AgeUnit, Sex

ANIMAL_COLUMNS = {
    "number": "number_sequence",
    "name": "name",
    "species": "species__common_name",
    "breed": "breed_sort",
    "sex": "sex",
    "client": "client__name",
    "is_active": "is_active",
}
INACTIVE_ANIMAL = (
    "This animal is inactive. It stays on the records that name it and is not offered for new ones."
)
INACTIVE_IDENTIFIER = (
    "This identifier is inactive. It stays in the animal's history and is still found by search."
)


# A service's field name, as the New animal form names it: the form's first identifier.
FORM_FIELDS = {"value": "identifier_value", "scheme": "identifier_scheme"}


def _errors(form, exc):
    if hasattr(exc, "message_dict"):
        for name, errors in exc.message_dict.items():
            if name not in form.fields:
                name = FORM_FIELDS.get(name, name)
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
    say so first (read now, after the form's checks)."""
    current = model.objects.filter(pk=pk).values_list("revision", flat=True).first()
    if _posted_revision(form) not in (None, current):
        form.add_error(None, message)


def _offered(data, exc):
    """The posted data, drawn again with the "save anyway" box (forms.offer_confirmation): the
    hidden field carries the signed token of what this notice shows (DuplicateIdentifier.
    confirmation), and the box is cleared, so the person confirms what this page shows."""
    data = data.copy()
    data["confirm_duplicates_offered"] = exc.confirmation
    data.pop("confirm_duplicates", None)
    return data


def _confirmation(form):
    """The confirmation a posted form sends the service: when the person ticked "save anyway" on
    a notice whose token this application signed, the flag and the token, for the service to
    compare with what holds now under its lock. Otherwise nothing, and a duplicate shows the
    notice again."""
    token = form.data.get("confirm_duplicates_offered", "")
    if form.cleaned_data.get("confirm_duplicates") and read_confirmation(token) is not None:
        return {"confirm_duplicates": True, "confirmation": token}
    return {}


def _duplicates(exc):
    """The animals holding the identifiers a DuplicateIdentifier names, for the page's notice."""
    return [
        {"scheme": IdentifierScheme(scheme).label, "value": value, "animals": animals}
        for (scheme, value), animals in exc.holders.items()
    ]


# --- History ------------------------------------------------------------------------------------

FIELD_LABELS = {
    "name": "Animal name",
    "species": "Species",
    "breed": "Breed",
    "breed_text": "Breed as written",
    "sex": "Sex",
    "birth_date": "Date of birth",
    "estimated_age_value": "Estimated age",
    "estimated_age_unit": "Age unit",
    "estimated_age_given_on": "Age given on",
    "markings": "Colour and markings",
    "is_active": "Active",
}


def _names(events):
    """Species and breed names by id, for the ids the events name."""
    ids = {"species": set(), "breed": set()}
    for event in events:
        for state in (event.before or {}, event.after or {}):
            for name in ids:
                if state.get(name) is not None:
                    ids[name].add(state[name])
    return {
        "species": dict(
            Species.objects.filter(pk__in=ids["species"]).values_list("pk", "common_name")
        ),
        "breed": dict(Breed.objects.filter(pk__in=ids["breed"]).values_list("pk", "name")),
    }


def _shown(name, value, names):
    if value is None or value == "":
        return "—"
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if name in names:
        return names[name].get(value, value)
    if name == "sex":
        return Sex(value).label if value in Sex.values else value
    if name == "estimated_age_unit":
        return AgeUnit(value).label if value in AgeUnit.values else value
    return value


def _entry(event, names):
    before, after = event.before or {}, event.after or {}
    scheme = after.get("scheme", "")
    if scheme in IdentifierScheme.values:
        scheme = IdentifierScheme(scheme).label
    identifier = f"{scheme} {after.get('value', '')}".strip()
    title = {
        "animal.created": "Animal recorded",
        "animal.updated": "Animal changed",
        "animal_identifier.added": f"Identifier added: {identifier}",
        "animal_identifier.updated": (
            f"Identifier {'reactivated' if after.get('is_active') else 'deactivated'}: {identifier}"
        ),
    }.get(event.action, event.action)
    changes = []
    if event.action == "animal.updated":
        changes = [
            (label, _shown(field, before.get(field), names), _shown(field, after.get(field), names))
            for field, label in FIELD_LABELS.items()
            if field in after and before.get(field) != after.get(field)
        ]
        if after.get("owner_name_changed"):
            changes.append(("Owner's name", "Not shown", "Changed"))
    detail = None
    if after.get("confirmed_duplicate_of"):
        detail = (
            "Confirmed as a different animal from "
            f"{', '.join(after['confirmed_duplicate_of'])}, which holds the same identifier."
        )
    return {
        "title": title,
        "action": event.action,
        "at": event.occurred_at,
        "actor": event.actor,
        "reason": event.reason,
        "changes": changes,
        "detail": detail,
        "interval_basis": event.action == "animal.updated"
        and changes_basis(before, after, INTERVAL_BASIS_FIELDS),
    }


def _animal_history(animal, identifiers):
    events = list(
        AuditEvent.objects.filter(
            Q(object_type="animals.animal", object_id=str(animal.pk))
            | Q(
                object_type="animals.animalidentifier",
                object_id__in=[str(identifier.pk) for identifier in identifiers],
            )
        )
        .select_related("actor")
        .order_by("occurred_at", "pk")
    )
    names = _names(events)
    return [_entry(event, names) for event in events]


# --- Pages --------------------------------------------------------------------------------------


@login_required
def animal_list(request):
    require_staff(request.user)
    return list_response(
        request,
        queryset=with_identifiers(Animal.objects.all()).annotate(
            # The number's sequence as a number, so AN-1000000 follows AN-999999.
            number_sequence=Cast(Substr("number", 4), BigIntegerField()),
            # The breed as the list shows it: the species' breed or the breed as written.
            breed_sort=Lower(Coalesce("breed__name", NullIf("breed_text", Value("")))),
        ),
        columns=ANIMAL_COLUMNS,
        default_sort="-number",
        form_class=AnimalFilter,
        search_fields=(),  # search_animals, in refine: names, numbers and identifiers
        filter_fields={"species": "species", "client": "client", "sex": "sex"},
        template="animals/animal_list.html",
        title="Animals",
        placeholder="Name, number or identifier",
        inline=("active", "species"),
        more=("client", "sex"),
        extra={"can_keep_animals": can_keep_animals(request.user)},
        refine=lambda queryset, cleaned: search_animals(queryset, cleaned.get("q")),
    )


@transaction.non_atomic_requests  # one_reading opens its own transaction
@login_required
def animal_detail(request, pk):
    # One reading for the access check and the whole page: facts, identifiers and history agree.
    with one_reading():
        reader = reading_account(request)
        require_staff(reader)
        roles = menu_reading(request, reader)
        animal = get_object_or_404(
            Animal.objects.select_related("client", "species", "breed", "created_by"), pk=pk
        )
        identifiers = list(
            animal.identifiers.select_related("created_by").order_by("-is_active", "pk")
        )
        today = timezone.localdate()
        age = animal.age_at(today)
        context = {
            "page_title": animal.label,
            "list_url": reverse("animal:list", query=return_list_params(request, AnimalFilter)),
            "animal": animal,
            "identifiers": identifiers,
            "active_identifiers": sum(1 for identifier in identifiers if identifier.is_active),
            "age": age.describe() if age else "",
            "today": today,
            "can_keep_animals": bool(roles["user_roles"].intersection(ANIMAL_ROLES)),
            "inactive_notice": INACTIVE_ANIMAL,
            "history": _animal_history(animal, identifiers),
            **identifier_panel(animal, roles),  # external_ids: identifiers of other systems
            **page_panels("animals.animal", (request, animal), roles),
            **roles,
        }
    return render(request, "animals/animal_detail.html", context)


def _preset_client(request):
    """The organization a New animal link came from (?client=<id>): an active one, or None."""
    client_id = whole_number(request.GET.get("client"))
    if client_id is None:
        return None
    return Client.objects.filter(pk=client_id, is_active=True).first()


@login_required
def animal_create(request):
    require_animal_keeper(request.user)
    client = _preset_client(request)
    data = request.POST if request.method == "POST" else None
    duplicates = data is not None and bool(data.get("confirm_duplicates_offered"))
    form = AnimalForm(data, client=client, duplicates=duplicates)
    holders = []
    if client is not None:
        back = reverse("clients:client-detail", kwargs={"pk": client.pk})
        crumbs = [("Client organizations", reverse("clients:client-list")), (client.name, back)]
    else:
        back = reverse("animal:list")
        crumbs = [("Animals", back)]
    if request.method == "POST" and form.is_valid():
        try:
            animal = create_animal(
                actor=request.user,
                client_id=form.cleaned_data["client"].pk,
                identifiers=form.identifiers(),
                **_confirmation(form),
                **form.details(),
            )
        except DuplicateIdentifier as exc:
            holders = _duplicates(exc)
            form = AnimalForm(_offered(data, exc), client=client, duplicates=True)
            form.is_valid()  # cleaned again; the notice above the form says why it waits
        except ValidationError as exc:
            _errors(form, exc)
        else:
            messages.success(request, f"{animal.label} recorded as {animal.number}.")
            return redirect("animal:detail", pk=animal.pk)
    return render(
        request,
        "animals/animal_form.html",
        {
            "page_title": "New animal",
            "submit_label": "Record animal",
            "form": form,
            "keep": "animal-new",
            "crumbs": [*crumbs, ("New animal", None)],
            "cancel_url": back,
            "holders": holders,
        },
    )


@login_required
def animal_edit(request, pk):
    require_animal_keeper(request.user)
    animal = get_object_or_404(Animal.objects.select_related("client"), pk=pk)
    label = animal.label  # a failed ModelForm validation copies the input onto the instance
    record_url = reverse("animal:detail", kwargs={"pk": animal.pk})
    data = request.POST if request.method == "POST" else None
    duplicates = data is not None and bool(data.get("confirm_duplicates_offered"))
    initial = {"expected_revision": animal.revision}
    form = AnimalEditForm(data, instance=animal, initial=initial, duplicates=duplicates)
    holders = []
    if request.method == "POST" and form.is_valid():
        try:
            update_animal(
                actor=request.user,
                animal_id=animal.pk,
                expected_revision=form.cleaned_data["expected_revision"],
                reason=form.cleaned_data["reason"],
                **_confirmation(form),
                **form.details(),
            )
        except DuplicateIdentifier as exc:
            holders = _duplicates(exc)
            animal = get_object_or_404(Animal.objects.select_related("client"), pk=pk)
            form = AnimalEditForm(
                _offered(data, exc), instance=animal, initial=initial, duplicates=True
            )
            form.is_valid()  # cleaned again; the notice above the form says why it waits
        except ValidationError as exc:
            _errors(form, exc)
        else:
            messages.success(request, "Changes recorded with their reason.")
            return redirect(record_url)
    elif form.is_bound:
        _stale(form, Animal, animal.pk, ANIMAL_CHANGED)
    return render(
        request,
        "animals/animal_form.html",
        {
            "page_title": f"Edit {label}",
            "submit_label": "Save changes",
            "form": form,
            "object": animal,
            "number": animal.number,
            "client": animal.client,
            "inactive_notice": INACTIVE_ANIMAL,
            "crumbs": [("Animals", reverse("animal:list")), (label, record_url), ("Edit", None)],
            "cancel_url": record_url,
            "holders": holders,
        },
    )


@login_required
def identifier_add(request, pk):
    require_animal_keeper(request.user)
    animal = get_object_or_404(Animal, pk=pk)
    record_url = reverse("animal:detail", kwargs={"pk": animal.pk})
    data = request.POST if request.method == "POST" else None
    duplicates = data is not None and bool(data.get("confirm_duplicates_offered"))
    form = IdentifierForm(data, duplicates=duplicates)
    holders = []
    if request.method == "POST" and form.is_valid():
        try:
            add_identifier(
                actor=request.user,
                animal_id=animal.pk,
                scheme=form.cleaned_data["scheme"],
                value=form.cleaned_data["value"],
                **_confirmation(form),
            )
        except DuplicateIdentifier as exc:
            holders = _duplicates(exc)
            form = IdentifierForm(_offered(data, exc), duplicates=True)
            form.is_valid()  # cleaned again; the notice above the form says why it waits
        except ValidationError as exc:
            _errors(form, exc)
        else:
            messages.success(request, "Identifier added.")
            return redirect(record_url)
    return render(
        request,
        "animals/identifier_form.html",
        {
            "page_title": "Add identifier",
            "submit_label": "Add identifier",
            "form": form,
            "animal": animal,
            "animal_inactive": not animal.is_active,
            "crumbs": [
                ("Animals", reverse("animal:list")),
                (animal.label, record_url),
                ("Add identifier", None),
            ],
            "cancel_url": record_url,
            "holders": holders,
        },
    )


@login_required
def identifier_edit(request, pk, identifier_pk):
    require_animal_keeper(request.user)
    animal = get_object_or_404(Animal, pk=pk)
    identifier = AnimalIdentifier.objects.filter(pk=identifier_pk, animal=animal).first()
    if identifier is None:
        raise Http404("No such identifier of this animal.")
    record_url = reverse("animal:detail", kwargs={"pk": animal.pk})
    data = request.POST if request.method == "POST" else None
    duplicates = data is not None and bool(data.get("confirm_duplicates_offered"))
    initial = {"is_active": identifier.is_active, "expected_revision": identifier.revision}
    form = IdentifierStatusForm(data, initial=initial, duplicates=duplicates)
    holders = []
    if request.method == "POST" and form.is_valid():
        try:
            update_identifier(
                actor=request.user,
                identifier_id=identifier.pk,
                expected_revision=form.cleaned_data["expected_revision"],
                reason=form.cleaned_data["reason"],
                is_active=form.cleaned_data["is_active"],
                **_confirmation(form),
            )
        except DuplicateIdentifier as exc:
            holders = _duplicates(exc)
            form = IdentifierStatusForm(_offered(data, exc), initial=initial, duplicates=True)
            form.is_valid()  # cleaned again; the notice above the form says why it waits
        except ValidationError as exc:
            _errors(form, exc)
        else:
            messages.success(request, "Changes recorded with their reason.")
            return redirect(record_url)
    elif form.is_bound:
        _stale(form, AnimalIdentifier, identifier.pk, IDENTIFIER_CHANGED)
    title = f"{identifier.get_scheme_display()} {identifier.value}"
    events = AuditEvent.objects.filter(
        object_type="animals.animalidentifier", object_id=str(identifier.pk)
    )
    return render(
        request,
        "animals/identifier_form.html",
        {
            "page_title": f"Edit {title}",
            "submit_label": "Save changes",
            "form": form,
            "animal": animal,
            "identifier": identifier,
            "object": identifier,
            "inactive_notice": INACTIVE_IDENTIFIER,
            "crumbs": [
                ("Animals", reverse("animal:list")),
                (animal.label, record_url),
                (title, None),
            ],
            "cancel_url": record_url,
            "holders": holders,
            "history": list(events.select_related("actor").order_by("-occurred_at")),
        },
    )
