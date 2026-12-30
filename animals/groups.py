"""Client-owned groups. Lock the actor, the organization's group names (hold_group_names), the
client, premises, species, group and counter in order.

Changes here affect future choices. An accession keeps its own copy and its own counts.

Creating a group, and a change that leaves a group active under another name or at another
premises or makes it active again, checks for other active groups of the organization with the
same name (group_selectors.name_key) at the same premises. Every change to a group takes the
organization's group-name lock before it reads the group, so the groups it compares with are one
consistent state, and asks the person to confirm what it found (DuplicateGroup).
"""

from django.core import signing
from django.core.exceptions import ValidationError
from django.db import connection, transaction
from django.utils.translation import gettext_noop

from accounts.acting import INT4
from clients.models import Client, ClientSite
from core.audit import record_event, snapshot
from core.constraints import save_unique
from core.numbering import next_number
from core.preferences import WRITABLE_ISOLATION
from jobs.locks import share_lock

from .group_selectors import name_key, same_name_groups
from .models import AnimalGroup, GroupNumberCounter, Species
from .permissions import require_animal_keeper
from .services import NO_CHANGE, _flag, _held_animal_keeper

# What the group form may be refused for; it words them in the person's language
# (clients.forms.WordedRefusals).
GROUP_CHANGED = gettext_noop("This group changed. Reload and review the current record.")
CHOOSE_PREMISES = gettext_noop("Choose an active premises of this group’s client organization.")
CHOICE_GONE = gettext_noop("This choice is no longer available.")
CLIENT_INACTIVE = gettext_noop("Reactivate this client organization first.")
SPECIES_INACTIVE = gettext_noop("Choose an active species.")

# The advisory lock of one organization's group names (PostgreSQL's two-key form; the first key
# is this lock's own, beside animals.services.IDENTIFIERS_LOCK): the second key is the
# organization's id.
GROUP_NAMES_LOCK = 19568

# The salt of the duplicate-group confirmation tokens, so no other signed value of the
# application (an identifier's confirmation among them) can stand for one.
CONFIRMATION_SALT = "animals.duplicate-group-confirmation"


class DuplicateGroup(ValidationError):
    """Another active group of the same organization with the same name at the same premises:
    saved only when the person confirms what was shown. `holders` are those groups, by number;
    `confirmation` is the signed token of what the notice shows (_facts), which a confirmed save
    sends back."""

    def __init__(self, holders, confirmation=""):
        self.holders = holders
        self.confirmation = confirmation
        numbers = ", ".join(group.number for group in holders)
        super().__init__(
            "Another active group of this organization has this name at this premises "
            f"({numbers}). Use that group, or check this is a different group and confirm to save."
        )


def read_confirmation(token):
    """The facts a group confirmation token signs, or None when it is not one this application
    issued for a group (forged, altered, empty or another kind of token)."""
    if not isinstance(token, str):
        return None
    try:
        return signing.loads(token, salt=CONFIRMATION_SALT)
    except signing.BadSignature:
        return None


def hold_group_names(client_id):
    """Take organization `client_id`'s group-name lock until the transaction ends: whatever
    creates a group or changes one checks for same-named groups under it, so two changes cannot
    each miss the other's group. Taken right after the acting account, before any row lock."""
    if not connection.in_atomic_block:
        raise RuntimeError("The group-name lock is held for a transaction; open one first.")
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(%s, %s)", [GROUP_NAMES_LOCK, client_id % INT4])


def _facts(actor, group, holders):
    """What a duplicate notice shows, as a confirmation token signs it: who sees it, for which
    organization, premises, group and name (its matching key), and the sorted ids of the other
    active groups with that name there."""
    return {
        "actor": actor.pk,
        "organization": group.client_id,
        "premises": group.premises_id,
        "group": group.pk or "new",
        "name": name_key(group.name),
        "groups": sorted(holder.pk for holder in holders),
    }


def _check_duplicates(actor, group, *, confirm, token):
    """The other active groups of the organization with `group`'s name at its premises. When
    there are any, the save goes on only if the person confirmed (`confirm`) the notice `token`
    was issued with, and that notice showed exactly what holds now: the same person,
    organization, premises, group, name and groups. Anything else (another group with the name,
    one gone, a changed name or premises, another account's or group's token, a forged or missing
    one) raises DuplicateGroup with a token of what holds now, to be shown again. The caller holds
    the organization's group-name lock, so these groups cannot change before the save."""
    holders = same_name_groups(group.client_id, group.premises_id, group.name, exclude=group.pk)
    if not holders:
        return holders
    facts = _facts(actor, group, holders)
    if confirm and read_confirmation(token) == facts:
        return holders
    raise DuplicateGroup(holders, signing.dumps(facts, salt=CONFIRMATION_SALT))


def _confirmed(state, holders):
    """The audit state of a group saved after the person confirmed the same-named groups shown."""
    if holders:
        state["confirmed_duplicate_of"] = [holder.number for holder in holders]
    return state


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
            raise ValidationError({field: CHOICE_GONE})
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
        raise ValidationError(CLIENT_INACTIVE)
    if (
        site.client_id != client.pk
        or not site.is_premises
        or (
            (choosing or site.pk != group.premises_id) and not (client.is_active and site.is_active)
        )
    ):
        raise ValidationError({"premises": CHOOSE_PREMISES})
    if (choosing or species.pk != group.species_id) and not species.is_active:
        raise ValidationError({"species": SPECIES_INACTIVE})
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
def create_group(
    *,
    actor,
    client_id,
    premises_id,
    species_id,
    name,
    kind,
    production_class="",
    confirm_duplicates=False,
    confirmation="",
):
    """Record a new group and number it. Another active group of the organization with the same
    name at the same premises raises DuplicateGroup unless the person confirmed
    (`confirm_duplicates`) the notice `confirmation` was issued with (_check_duplicates)."""
    actor = _actor(actor)
    confirm_duplicates = _flag("confirm_duplicates", confirm_duplicates)
    hold_group_names(_id(client_id, "client"))  # before anything is read (module docstring)
    choices = _held_choices(client_id, premises_id, species_id)
    group = AnimalGroup(created_by=actor)
    _details(group, choices, name=name, kind=kind, production_class=production_class)
    holders = _check_duplicates(actor, group, confirm=confirm_duplicates, token=confirmation)
    group.number = f"GR-{next_number(GroupNumberCounter):06d}"
    save_unique(group)
    record_event(
        actor=actor,
        action="animal_group.created",
        obj=group,
        after=_confirmed(_state(group), holders),
    )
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
    confirm_duplicates=False,
    confirmation="",
):
    """Change a group's details or status with a reason. A change that leaves the group active
    with another name or premises, or makes it active again, raises DuplicateGroup when another
    active group of the organization has the same name at the same premises, unless the person
    confirmed the notice `confirmation` was issued with (_check_duplicates)."""
    actor = _actor(actor)
    reason = _text(reason, "reason")
    if not reason:
        raise ValidationError({"reason": "A reason is required."})
    confirm_duplicates = _flag("confirm_duplicates", confirm_duplicates)
    _id(group_id, "group")
    # The client cannot change, so this reading names the group-name lock, taken before the
    # group is read again. The revision is checked again after the other locks.
    hold_group_names(
        AnimalGroup.objects.filter(pk=group_id).values_list("client_id", flat=True).get()
    )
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
    holders = []
    if group.is_active and (
        not before["is_active"]
        or group.premises_id != before["premises"]
        or name_key(group.name) != name_key(before["name"])
    ):
        holders = _check_duplicates(actor, group, confirm=confirm_duplicates, token=confirmation)
    group.revision += 1
    save_unique(group)
    record_event(
        actor=actor,
        action="animal_group.updated",
        obj=group,
        before=before,
        after=_confirmed(_state(group), holders),
        reason=reason,
    )
    return group
