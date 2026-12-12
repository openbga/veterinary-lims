"""Client-owned groups. Lock the actor, client, premises, species, group and counter in order.

Changes here affect future choices. An accession keeps its own copy and its own counts.
"""

from django.core.exceptions import ValidationError
from django.db import connection, transaction

from clients.models import Client, ClientSite
from core.audit import record_event, snapshot
from core.constraints import save_unique
from core.numbering import next_number
from core.preferences import WRITABLE_ISOLATION
from jobs.locks import share_lock

from .models import AnimalGroup, GroupNumberCounter, Species
from .permissions import require_animal_keeper
from .services import NO_CHANGE, _held_animal_keeper

GROUP_CHANGED = "This group changed. Reload and review the current record."
CHOOSE_PREMISES = "Choose an active premises of this group’s client organization."


def _actor(actor):
    require_animal_keeper(actor)
    with connection.cursor() as cursor:
        cursor.execute("SELECT current_setting('transaction_isolation')")
        if cursor.fetchone()[0] not in WRITABLE_ISOLATION:
            raise ValidationError("Record groups only at READ COMMITTED isolation.")
    return _held_animal_keeper(actor)


def _id(value, field):
    if type(value) is not int or not 0 < value < 2**63:
        raise ValidationError({field: "Choose a valid record."})
    return value


def _held_choices(client_id, premises_id, species_id, current=None):
    for model, pk, field in (
        (Client, client_id, "client"),
        (ClientSite, premises_id, "premises"),
        (Species, species_id, "species"),
    ):
        old_id = getattr(current, f"{field}_id", None)
        if _id(pk, field) not in share_lock(model, [pk, old_id]):
            raise ValidationError({field: "This choice is no longer available."})
    return (
        Client.objects.get(pk=client_id),
        ClientSite.objects.get(pk=premises_id),
        Species.objects.get(pk=species_id),
    )


def _text(value, field):
    if not isinstance(value, str) or "\x00" in value:
        raise ValidationError({field: "Enter text."})
    return value.strip()


def _details(group, choices, *, name, kind, production_class, is_active=True):
    client, site, species = choices
    if type(is_active) is not bool:
        raise ValidationError({"is_active": "Give yes or no."})
    # Allow a group to be deactivated even after its client, site or species was retired.
    choosing = not group.pk or (is_active and not group.is_active)
    if choosing and not client.is_active:
        raise ValidationError("Reactivate this client organization first.")
    if (
        site.client_id != client.pk
        or not site.is_premises
        or (
            (choosing or site.pk != group.premises_id) and not (client.is_active and site.is_active)
        )
    ):
        raise ValidationError({"premises": CHOOSE_PREMISES})
    if (choosing or species.pk != group.species_id) and not species.is_active:
        raise ValidationError({"species": "Choose an active species."})
    group.client = client
    group.premises = site
    group.species = species
    group.name = _text(name, "name")
    group.kind = _text(kind, "kind")
    group.production_class = _text(production_class, "production_class")
    group.is_active = is_active
    group.full_clean(exclude=["number"])


def _state(group):
    return {
        **snapshot(group),
        "number": group.number,
        "premises_label": group.premises.premises_label,
        "premises_code": group.premises.code,
        "species_name": group.species.common_name,
    }


@transaction.atomic
def create_group(*, actor, client_id, premises_id, species_id, name, kind, production_class=""):
    actor = _actor(actor)
    choices = _held_choices(client_id, premises_id, species_id)
    group = AnimalGroup(created_by=actor)
    _details(group, choices, name=name, kind=kind, production_class=production_class)
    group.number = f"GR-{next_number(GroupNumberCounter):06d}"
    save_unique(group)
    record_event(actor=actor, action="animal_group.created", obj=group, after=_state(group))
    return group


@transaction.atomic
def update_group(
    *,
    actor,
    group_id,
    expected_revision,
    reason,
    name,
    kind,
    premises_id,
    species_id,
    production_class,
    is_active,
):
    actor = _actor(actor)
    reason = _text(reason, "reason")
    if not reason:
        raise ValidationError({"reason": "A reason is required."})
    _id(group_id, "group")
    # The client cannot change. The revision is checked again after the other locks.
    found = AnimalGroup.objects.get(pk=group_id)
    if type(expected_revision) is not int or found.revision != expected_revision:
        raise ValidationError(GROUP_CHANGED)
    choices = _held_choices(found.client_id, premises_id, species_id, found)
    group = AnimalGroup.objects.select_for_update().get(pk=group_id)
    if group.revision != expected_revision or (
        group.premises_id != found.premises_id or group.species_id != found.species_id
    ):
        raise ValidationError(GROUP_CHANGED)
    before = _state(group)
    _details(
        group,
        choices,
        name=name,
        kind=kind,
        production_class=production_class,
        is_active=is_active,
    )
    if _state(group) == before:
        raise ValidationError(NO_CHANGE)
    group.revision += 1
    save_unique(group)
    record_event(
        actor=actor,
        action="animal_group.updated",
        obj=group,
        before=before,
        after=_state(group),
        reason=reason,
    )
    return group
