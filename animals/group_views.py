"""Staff pages for a client's groups. Portal accounts read only through their submissions."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import DecimalField
from django.db.models.functions import Cast, Substr
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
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
from core.templatetags.interface_language import in_order

from .animal_views import _errors, _offered, _stale
from .group_forms import GroupEditForm, GroupFilter, GroupForm
from .group_selectors import client_option, site_option
from .groups import (
    GROUP_CHANGED,
    DuplicateGroup,
    create_group,
    read_confirmation,
    update_group,
)
from .models import AnimalGroup, GroupKind
from .permissions import ANIMAL_ROLES, can_keep_animals, require_animal_keeper
from .vocabulary import INTERVAL_BASIS_FIELDS
from .wording import GROUP_INACTIVE, same_named

# The group's own page shows it in English, the form in the person's language.
INACTIVE = gettext_noop("This group stays on past accessions. Reactivate it to use it on new ones.")
COLUMNS = {
    "number": "number_sequence",
    "name": "name",
    "kind": "kind",
    "species": "species__common_name",
    "production_class": "production_class",
    "client": "client__name",
    "premises": "premises__name",
    "is_active": "is_active",
}


@login_required
def group_list(request):
    require_staff(request.user)
    return list_response(
        request,
        queryset=AnimalGroup.objects.select_related("client", "premises", "species").annotate(
            number_sequence=Cast(
                Substr("number", 4), DecimalField(max_digits=19, decimal_places=0)
            ),
        ),
        columns=COLUMNS,
        default_sort="-number",
        form_class=GroupFilter,
        search_fields=("number", "name", "production_class", "premises__name", "client__name"),
        filter_fields={"species": "species", "client": "client", "kind": "kind"},
        template="animals/group_list.html",
        title="Groups",
        placeholder="Group, number, class, premises or client",
        inline=("active", "kind"),
        more=("client", "species"),
        extra={"can_keep_groups": can_keep_animals(request.user)},
    )


def _history(group):
    events = (
        AuditEvent.objects.filter(object_type=group._meta.label_lower, object_id=str(group.pk))
        .select_related("actor")
        .order_by("occurred_at", "pk")
    )
    for event in events:
        before, after = event.before, event.after
        changes = []
        if event.action == "animal_group.updated":
            for field, label in (
                ("name", "Group name"),
                ("kind", "Group kind"),
                ("premises", "Premises"),
                ("species", "Species"),
                ("production_class", "Production class"),
                ("is_active", "Active"),
            ):
                if before[field] != after[field]:
                    changes.append((label, _shown(before, field), _shown(after, field)))
        detail = None
        if after.get("confirmed_duplicate_of"):
            detail = (
                "Confirmed as a different group from "
                f"{', '.join(after['confirmed_duplicate_of'])}, which had the same name at the "
                "same premises."
            )
        yield {
            "title": "Group changed" if changes else "Group created",
            "action": event.action,
            "at": event.occurred_at,
            "actor": event.actor,
            "reason": event.reason,
            "changes": changes,
            "detail": detail,
            "interval_basis": event.action == "animal_group.updated"
            and changes_basis(before, after, INTERVAL_BASIS_FIELDS),
        }


def _shown(state, field):
    if field == "kind":
        return GroupKind(state[field]).label
    if field == "is_active":
        return "Yes" if state[field] else "No"
    if field == "premises":
        code = state["premises_code"] or f"site #{state['premises']}"
        return f"{state['premises_label']} ({code})"
    return state["species_name" if field == "species" else field] or "—"


@transaction.non_atomic_requests
@login_required
def group_detail(request, pk):
    with one_reading():
        reader = reading_account(request)
        require_staff(reader)
        roles = menu_reading(request, reader)
        group = get_object_or_404(
            AnimalGroup.objects.select_related("client", "premises", "species"),
            pk=pk,
        )
        context = {
            "page_title": group.name,
            "group": group,
            "client_label": client_option(group.client),
            "site_label": site_option(group.premises),
            "list_url": reverse(
                "animal:group-list", query=return_list_params(request, GroupFilter)
            ),
            "can_keep_groups": bool(roles["user_roles"].intersection(ANIMAL_ROLES)),
            "history": list(_history(group)),
            "inactive_notice": INACTIVE,
            **roles,
        }
    return render(request, "animals/group_detail.html", context)


def _confirmation(form):
    """What a posted form sends the service: when the person ticked "save anyway" on a notice
    whose token this application signed for a group, the flag and the token, for the service to
    compare with what holds now under its lock. Otherwise nothing, and a same-named group shows
    the notice again."""
    token = form.data.get("confirm_duplicates_offered", "")
    if form.cleaned_data.get("confirm_duplicates") and read_confirmation(token) is not None:
        return {"confirm_duplicates": True, "confirmation": token}
    return {}


@login_required
def group_form(request, pk=None):
    """The form that adds a group or changes one, in the person's language (core.language). What
    is confirmed after a save stays in English, like the group's page that shows it."""
    require_animal_keeper(request.user)
    group = None
    client = None
    crumbs = [(gettext("Groups"), reverse("animal:group-list"))]
    title = heading = gettext("New group")
    if pk is not None:
        group = get_object_or_404(AnimalGroup.objects.select_related("client"), pk=pk)
        client = group.client
        title = gettext("Edit {group}")
        # The name is set apart in the heading, so that both keep their order right to left.
        heading = format_html(title, group=in_order(group.name))
        title = title.format(group=group.name)
        crumbs.append((in_order(group.name), reverse("animal:group-detail", args=[pk])))
    elif "client" in request.GET:
        client = get_object_or_404(Client, pk=whole_number(request.GET["client"]), is_active=True)
        crumbs = [
            (gettext("Client organizations"), reverse("clients:client-list")),
            (in_order(client.name), reverse("clients:client-detail", args=[client.pk])),
        ]
    form_class = GroupEditForm if group else GroupForm
    data = request.POST if request.method == "POST" else None
    initial = {"expected_revision": group.revision} if group else {}
    duplicates = data is not None and bool(data.get("confirm_duplicates_offered"))
    form = form_class(data, instance=group, client=client, initial=initial, duplicates=duplicates)
    holders = []
    if form.is_bound and form.is_valid():
        try:
            if group:
                saved = update_group(
                    actor=request.user, group_id=pk, **_confirmation(form), **form.details()
                )
            else:
                saved = create_group(
                    actor=request.user,
                    client_id=form.cleaned_data["premises"].client_id,
                    **_confirmation(form),
                    **form.details(),
                )
        except DuplicateGroup as exc:
            holders = exc.holders
            if group:
                # The form's checks copied what was posted onto the group: read it again.
                group = get_object_or_404(AnimalGroup.objects.select_related("client"), pk=pk)
            form = form_class(
                _offered(data, exc), instance=group, client=client, initial=initial, duplicates=True
            )
            form.is_valid()  # cleaned again; the notice above the form says why it waits
        except ValidationError as exc:
            _errors(form, exc)
        else:
            messages.success(
                request,
                "Changes recorded with their reason."
                if group
                else f"Group created as {saved.number}.",
            )
            return redirect("animal:group-detail", pk=saved.pk)
    elif form.is_bound and group:
        _stale(form, AnimalGroup, pk, GROUP_CHANGED)
    return render(
        request,
        "animals/group_form.html",
        {
            "page_title": title,
            "heading": heading,
            "submit_label": gettext("Save changes") if group else gettext("Create group"),
            "form": form,
            "object": group,
            "client": client,
            "same_named": same_named(holders),
            "inactive_label": GROUP_INACTIVE,
            "inactive_notice": gettext(INACTIVE),
            "crumbs": [*crumbs, (pgettext("breadcrumb", "Edit") if group else title, None)],
            "cancel_url": crumbs[-1][1],
        },
    )
