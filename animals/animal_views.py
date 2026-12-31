"""Staff pages for animals: the Animals list, an animal's page with its identifiers and history,
and the forms that record and change them. Every staff role reads; ANIMAL_ROLES change
(animals.services checks again, on the account as it holds it). The forms are in the person's
language (core.language, animals.wording); the list, the animal's page and what it confirms after a
save are in English."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core import signing
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import BigIntegerField, Q, Value
from django.db.models.functions import Cast, Coalesce, Lower, NullIf, Substr
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.cache import add_never_cache_headers
from django.utils.html import format_html
from django.utils.translation import gettext, gettext_noop, pgettext

from accounts.roles import require_staff
from clients.models import Client
from core.concurrency import one_reading, reading_account
from core.history import changes_basis
from core.ids import whole_number
from core.lab_profile_views import menu_reading
from core.lists import list_response, return_list_params
from core.models import AuditEvent
from core.panels import page_panels
from core.templatetags.interface_language import in_order
from external_ids.views import identifier_panel

from .forms import AnimalEditForm, AnimalFilter, AnimalForm, IdentifierForm, IdentifierStatusForm
from .models import (
    KEY_MAX,
    Animal,
    AnimalIdentifier,
    Breed,
    IdentifierScheme,
    Species,
    identifier_key,
)
from .permissions import ANIMAL_ROLES, can_keep_animals, require_animal_keeper
from .selectors import (
    compared,
    identifier_holders,
    namesakes,
    search_animals,
    with_identifiers,
)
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
from .wording import (
    ANIMAL_INACTIVE,
    IDENTIFIER_INACTIVE,
    SCHEME_NAMES,
    about_animal,
    about_identifier,
    worded_compared,
    worded_identifier_history,
)

ANIMAL_COLUMNS = {
    "number": "number_sequence",
    "name": "name",
    "species": "species__common_name",
    "breed": "breed_sort",
    "sex": "sex",
    "client": "client__name",
    "is_active": "is_active",
}
# The animal's own page shows it in English, the form in the person's language.
INACTIVE_ANIMAL = gettext_noop(
    "This animal is inactive. It stays on the records that name it and is not offered for new ones."
)
INACTIVE_IDENTIFIER = gettext_noop(
    "This identifier is inactive. It stays in the animal's history and is still found by search."
)


# A service's field name, as the New animal form names it: the form's first identifier.
FORM_FIELDS = {"value": "identifier_value", "scheme": "identifier_scheme"}


def _errors(form, exc):
    if hasattr(exc, "error_dict"):  # with each refusal's parts, which a translated form words
        for name, errors in exc.error_dict.items():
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
        {"scheme": SCHEME_NAMES[scheme], "value": value, "animals": animals}
        for (scheme, value), animals in exc.holders.items()
    ]


def _compared(holders):
    """The animals a duplicate notice names (from _duplicates), read again to be set side by
    side with the one being saved: each once, the first selectors.COMPARED, worded."""
    seen = []
    for holder in holders:
        for animal in holder["animals"]:
            if animal.pk not in seen:
                seen.append(animal.pk)
    return worded_compared(compared(seen))


def _form_entry(form):
    """The animal being saved, as the comparison shows it beside the others: what the New animal
    and Edit forms hold (cleaned; nothing for a field that did not clean). Unsaved: no number,
    nothing stored. The identifier pages show the stored animal instead."""
    data = getattr(form, "cleaned_data", {}) or {}
    entry = Animal(
        name=data.get("name") or "",
        species=data.get("species"),
        breed=data.get("breed"),
        breed_text=data.get("breed_text") or "",
        sex=data.get("sex") or "",
        birth_date=data.get("birth_date"),
        estimated_age_value=data.get("estimated_age_value"),
        estimated_age_unit=data.get("estimated_age_unit") or "",
        estimated_age_given_on=data.get("estimated_age_given_on"),
        markings=data.get("markings") or "",
        owner_name=data.get("owner_name") or "",
    )
    return worded_compared([entry])[0]


# The salt of the namesake confirmations, so no other signed value stands for one.
NAMESAKES_SALT = "animals.namesake-confirmation"


def _namesakes_facts(request, client_id, found):
    """What the namesake notice shows: who sees it, for which organization, and the animals
    named."""
    return {
        "actor": request.user.pk,
        "organization": client_id,
        "animals": sorted(animal.pk for animal in found),
    }


def _namesakes_confirmed(request, form, client_id, found):
    """Whether the person ticked "save anyway" on a notice whose signed facts are exactly what
    holds now (`found`); anything else shows the notice again."""
    if not form.cleaned_data.get("confirm_namesakes"):
        return False
    try:
        shown = signing.loads(form.data.get("confirm_namesakes_offered", ""), salt=NAMESAKES_SALT)
    except signing.BadSignature:
        return False
    return shown == _namesakes_facts(request, client_id, found)


def _form_namesakes(form):
    """The namesakes of the animal a valid New animal form records (selectors.namesakes)."""
    data = form.cleaned_data
    return namesakes(
        data["client"].pk,
        data["species"].pk,
        data.get("name"),
        data.get("owner_name"),
        identified=bool(form.identifiers()),
    )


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
    offered = data is not None and bool(data.get("confirm_namesakes_offered"))
    form = AnimalForm(data, client=client, duplicates=duplicates, namesakes=offered)
    holders = []
    alike = []
    alike_count = 0
    if client is not None:
        back = reverse("clients:client-detail", kwargs={"pk": client.pk})
        crumbs = [
            (gettext("Client organizations"), reverse("clients:client-list")),
            (in_order(client.name), back),
        ]
    else:
        back = reverse("animal:list")
        crumbs = [(gettext("Animals"), back)]
    if request.method == "POST" and form.is_valid():
        # A warning, read outside the save's transaction: two people recording the same animal
        # at the same moment may both pass it. The identifier check under its lock still holds.
        organization = form.cleaned_data["client"].pk
        found = _form_namesakes(form)
        if found and not _namesakes_confirmed(request, form, organization, found):
            # Shown first, with its own box: no identifier tells these animals apart.
            alike = worded_compared(compared(found))
            alike_count = len(found)
            posted = data.copy()
            posted["confirm_namesakes_offered"] = signing.dumps(
                _namesakes_facts(request, organization, found), salt=NAMESAKES_SALT
            )
            posted.pop("confirm_namesakes", None)
            form = AnimalForm(posted, client=client, duplicates=duplicates, namesakes=True)
            form.is_valid()  # cleaned again; the notice above the form says why it waits
    if request.method == "POST" and form.is_valid() and not alike:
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
            form = AnimalForm(
                _offered(data, exc), client=client, duplicates=True, namesakes=offered
            )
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
            "page_title": gettext("New animal"),
            "submit_label": gettext("Record animal"),
            "form": form,
            "keep": "animal-new",
            "crumbs": [*crumbs, (gettext("New animal"), None)],
            "cancel_url": back,
            "holders": holders,
            "compared": _compared(holders),
            "namesakes": alike,
            "namesake_count": alike_count,
            "entry": _form_entry(form) if holders or alike else None,
            "use_existing": True,
        },
    )


@login_required
def animal_edit(request, pk):
    require_animal_keeper(request.user)
    animal = get_object_or_404(Animal.objects.select_related("client"), pk=pk)
    label = animal.label  # a failed ModelForm validation copies the input onto the instance
    title = gettext("Edit {animal}")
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
            "page_title": title.format(animal=label),
            # The name is set apart in the heading, so that both keep their order right to left.
            "heading": format_html(title, animal=in_order(label)),
            "submit_label": gettext("Save changes"),
            "form": form,
            "object": animal,
            "about": about_animal(animal),
            "inactive_label": ANIMAL_INACTIVE,
            "inactive_notice": gettext(INACTIVE_ANIMAL),
            "crumbs": [
                (gettext("Animals"), reverse("animal:list")),
                (in_order(label), record_url),
                (pgettext("breadcrumb", "Edit"), None),
            ],
            "cancel_url": record_url,
            "holders": holders,
            "compared": _compared(holders),
            "entry": _form_entry(form) if holders else None,
        },
    )


@login_required
def identifier_add(request, pk):
    require_animal_keeper(request.user)
    animal = get_object_or_404(Animal.objects.select_related("species", "breed"), pk=pk)
    record_url = reverse("animal:detail", kwargs={"pk": animal.pk})
    data = request.POST if request.method == "POST" else None
    duplicates = data is not None and bool(data.get("confirm_duplicates_offered"))
    form = IdentifierForm(data, duplicates=duplicates, animal=animal)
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
            form = IdentifierForm(_offered(data, exc), duplicates=True, animal=animal)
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
            "page_title": gettext("Add identifier"),
            "submit_label": gettext("Add identifier"),
            "form": form,
            "about": about_identifier(animal),
            "animal_inactive": not animal.is_active,
            "named": in_order(animal.label),
            "crumbs": [
                (gettext("Animals"), reverse("animal:list")),
                (in_order(animal.label), record_url),
                (gettext("Add identifier"), None),
            ],
            "cancel_url": record_url,
            "holders": holders,
            "compared": _compared(holders),
            "entry": worded_compared(compared([animal]))[0] if holders else None,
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
    title = gettext("Edit {identifier}")
    scheme = SCHEME_NAMES[identifier.scheme]
    named = format_html("{} {}", scheme, in_order(identifier.value))
    events = AuditEvent.objects.filter(
        object_type="animals.animalidentifier", object_id=str(identifier.pk)
    )
    return render(
        request,
        "animals/identifier_form.html",
        {
            "page_title": title.format(identifier=f"{scheme} {identifier.value}"),
            "heading": format_html(title, identifier=named),
            "submit_label": gettext("Save changes"),
            "form": form,
            "about": about_identifier(animal, identifier),
            "object": identifier,
            "inactive_label": IDENTIFIER_INACTIVE,
            "inactive_notice": gettext(INACTIVE_IDENTIFIER),
            "crumbs": [
                (gettext("Animals"), reverse("animal:list")),
                (in_order(animal.label), record_url),
                (named, None),
            ],
            "cancel_url": record_url,
            "holders": holders,
            "compared": _compared(holders),
            "entry": worded_compared(compared([animal]))[0] if holders else None,
            "history": worded_identifier_history(
                list(events.select_related("actor").order_by("-occurred_at", "-pk"))
            ),
        },
    )


# At most this many characters are checked as typed: an identifier's longest key.
CHECK_MAX = KEY_MAX


@login_required
def identifier_check(request):
    """The as-typed check of an identifier on the New animal and Add identifier forms (static/js/
    animal-form.js): which active animals of the organization (`client`, or the organization of
    `animal`, the one being given it) already hold it under `scheme`, set side by side. Only
    that organization's animals; read-only, nothing recorded. A preview: the save checks again
    (animals.services) and asks to confirm. Empty when nothing is held or the input is not one. In
    the person's language, like the forms."""
    require_animal_keeper(request.user)
    scheme = request.GET.get("scheme", "")
    value = request.GET.get("value", "")
    found = []
    animal = None
    if scheme in IdentifierScheme.values and len(value) <= CHECK_MAX and identifier_key(value):
        animal_id = whole_number(request.GET.get("animal"))
        if animal_id is not None:
            animal = Animal.objects.filter(pk=animal_id).first()
            client_id = animal.client_id if animal is not None else None
        else:
            client_id = whole_number(request.GET.get("client"))
        if client_id is not None:
            found = identifier_holders(client_id, scheme, value, exclude_animal=animal)
    response = render(
        request,
        "animals/_identifier_check.html",
        {
            "scheme": SCHEME_NAMES[scheme] if found else "",
            "value": format_html('<span class="vr-id">{}</span>', value.strip()),
            "count": len(found),
            "compared": worded_compared(compared(found)),
            "use_existing": animal is None,
        },
    )
    add_never_cache_headers(response)
    return response
