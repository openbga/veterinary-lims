"""Staff pages for client organizations: the list, the record page, and create/edit forms for
organizations and their contacts. Every staff role reads; MANAGE_ROLES change (clients.services
checks again)."""

from string import whitespace

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.html import format_html
from django.utils.translation import gettext, gettext_noop, pgettext

from accounts import kept
from accounts.grant_ends import has_ended, last_day_of
from accounts.models import User
from accounts.roles import require_staff
from core.grids import active_filters
from core.lists import ListQuery, list_response, return_list_params, toolbar_context
from core.models import AuditEvent
from core.templatetags.interface_language import in_order

from .forms import (
    SCOPED_LIST_FILTERS,
    ClientEditForm,
    ClientFilter,
    ClientForm,
    ContactEditForm,
    ContactForm,
    PortalAccessForm,
    SiteEditForm,
    SiteForm,
    TimelineFilter,
)
from .models import Client, ClientContact, ClientSite, PortalAccess
from .permissions import require_client_manager
from .services import (
    CHANGED,
    ORGANIZATION_CHANGED,
    UNSHOWN,
    add_contact,
    create_client,
    create_site,
    set_portal_access,
    update_client,
    update_contact,
    update_site,
)
from .timeline import timeline_page
from .wording import (
    DEMO_NOTICES,
    INACTIVE,
    NUMBER_NAMES,
    SITE_INACTIVE,
    worded,
    worded_contacts,
    worded_history,
    worded_sites,
)

CLIENT_COLUMNS = {
    name: name
    for name in (
        "name",
        "account_number",
        "organization_type",
        "email",
        "phone",
        "city",
        "state",
        "is_active",
    )
}
# On the organization's page and its form, in the person's language.
INACTIVE_NOTICE = gettext_noop(
    "This organization is inactive. Its records and history stay readable."
)
RECENT = 8
ANIMALS_SHOWN = 10  # on the organization's page; the Animals list shows them all


def _errors(form, exc):
    if hasattr(exc, "error_dict"):  # with each refusal's parts, which a translated form words
        for name, errors in exc.error_dict.items():
            form.add_error(name if name in form.fields else None, errors)
    else:
        form.add_error(None, exc)


def _history(model_label, pk, limit=None):
    events = (
        AuditEvent.objects.filter(object_type=model_label, object_id=str(pk))
        .select_related("actor")
        .order_by("-occurred_at")
    )
    return events[:limit] if limit else events


def _refine(queryset, cleaned, *, actor):
    if cleaned.get("contacts") == "none":
        queryset = queryset.exclude(contacts__is_active=True)
    return SCOPED_LIST_FILTERS.refine(queryset, cleaned, actor)


# The Client organizations list's rows and filters, which its dashboard figures count
# (clients.dashboard). Every staff role reads it.
CLIENT_LIST = ListQuery(
    rows=lambda user: Client.objects.select_related("parent"),
    form_class=ClientFilter,
    search_fields=("name", "account_number", "email", "phone", "city"),
    filter_fields={"state": "state", "organization_type": "organization_type"},
    refine=_refine,
    actor_form=True,
)


@login_required
def client_list(request):
    require_staff(request.user)
    CLIENT_LIST.require_reader(request.user)
    return list_response(
        request,
        **CLIENT_LIST.list_kwargs(request.user),
        columns=CLIENT_COLUMNS,
        default_sort="name",
        template="clients/client_list.html",
        title=gettext("Client organizations"),
        placeholder=gettext("Organization, account code, email, phone or city"),
        page_rows=worded,
        inline=("active",),
        more=("organization_type", "state", "contacts"),
        optional_more=SCOPED_LIST_FILTERS.keys(),
    )


@login_required
def client_create(request):
    require_client_manager(request.user)
    # Bound for every POST, an empty one included, so it says what is missing.
    form = ClientForm(request.POST if request.method == "POST" else None)
    list_url = reverse("clients:client-list")
    if request.method == "POST" and form.is_valid():
        try:
            client = create_client(actor=request.user, **form.cleaned_data)
        except ValidationError as exc:
            _errors(form, exc)
        else:
            messages.success(
                request,
                format_html(
                    gettext("{organization} added."),
                    organization=format_html("<bdi>{}</bdi>", client.name),
                ),
            )
            return redirect("clients:client-detail", pk=client.pk)
    return render(
        request,
        "clients/client_form.html",
        {
            "page_title": gettext("New client organization"),
            "submit_label": gettext("Create organization"),
            "form": form,
            # What was typed is kept when a session limit signs the person out (accounts.kept).
            "keep": "client-new",
            "crumbs": [
                (gettext("Client organizations"), list_url),
                (gettext("New organization"), None),
            ],
            "cancel_url": list_url,
        },
    )


@login_required
def client_edit(request, pk):
    require_client_manager(request.user)
    client = get_object_or_404(Client, pk=pk)
    name = client.name  # a failed ModelForm validation copies the input onto the instance
    record_url = reverse("clients:client-detail", kwargs={"pk": client.pk})
    form = ClientEditForm(
        request.POST if request.method == "POST" else None,
        instance=client,
        initial={"expected_revision": client.revision},
    )
    if request.method == "POST" and form.is_valid():
        try:
            update_client(actor=request.user, client_id=client.pk, **form.cleaned_data)
        except ValidationError as exc:
            _errors(form, exc)
        else:
            messages.success(request, gettext("Changes recorded with their reason."))
            return redirect(record_url)
    elif form.is_bound and _posted_revision(form) not in (
        None,
        Client.objects.filter(pk=client.pk).values_list("revision", flat=True).first(),
    ):
        # Refused by the form itself (a choice no longer offered, such as an owner replaced and
        # deactivated meanwhile), on a page drawn before another change (read now, after the
        # form's checks): say so first.
        form.add_error(None, CHANGED)
    title = gettext("Edit {organization}")
    return render(
        request,
        "clients/client_form.html",
        {
            "page_title": title.format(organization=name),
            # The name is set apart, so that both keep their order right to left.
            "heading": format_html(title, organization=in_order(name)),
            "submit_label": gettext("Save changes"),
            "form": form,
            "object": client,
            "inactive_label": INACTIVE,
            "inactive_notice": gettext(INACTIVE_NOTICE),
            "crumbs": [
                (gettext("Client organizations"), reverse("clients:client-list")),
                (in_order(name), record_url),
                (pgettext("breadcrumb", "Edit"), None),
            ],
            "cancel_url": record_url,
        },
    )


def _posted_revision(form):
    """The revision a posted form was drawn with, read as the form's own field reads it; None
    when it is missing or unreadable (then nothing says another person changed the record)."""
    field = form.fields["expected_revision"]
    try:
        return field.clean(
            field.widget.value_from_datadict(form.data, form.files, "expected_revision")
        )
    except ValidationError:
        return None


def _portal_accounts(client):
    """Portal accounts of the organization, each with `current_access`: its PortalAccess when
    granted for this organization, else None (not set, or left from another organization). An
    access carries `last_day` (its end as a day, or None) and `ended` (its end has passed by the
    database's clock, read in the same statement: accounts.grant_ends)."""
    accounts = list(
        User.objects.filter(client=client)
        .select_related("portal_access__contact")
        .prefetch_related("portal_access__sites")
        .annotate(access_ended=has_ended("portal_access__ends_at"))
        .order_by("-is_active", "email")
    )
    for account in accounts:
        access = getattr(account, "portal_access", None)
        account.current_access = access if access and access.applies_to(account) else None
        if account.current_access is not None:
            access.last_day = last_day_of(access.ends_at)
            access.ended = account.access_ended
    return accounts


def _toc(**counts):
    """On-this-page anchors of the organization page, in page order, with counts, in the person's
    language."""
    items = [("organization-heading", gettext("Organization"))]
    for anchor, label, count in (
        ("animals-heading", gettext("Animals"), counts["animals"]),
        ("groups-heading", gettext("Groups"), counts["groups"]),
        ("sites-heading", gettext("Sites"), counts["sites"]),
        ("contacts-heading", gettext("Contacts"), counts["contacts"]),
        ("portal-heading", gettext("Portal accounts"), counts["portal"]),
    ):
        items.append((anchor, f"{label} ({count})"))
    items.append(("history-heading", gettext("History")))
    return items


@login_required
def client_detail(request, pk):
    """The organization's own page, in the person's language (core.language): what each row names
    comes from clients.wording and animals.wording."""
    require_staff(request.user)
    client = get_object_or_404(Client.objects.select_related("parent", "account_owner"), pk=pk)
    contacts = worded_contacts(list(client.contacts.prefetch_related("sites")))
    portal_users = list(_portal_accounts(client))
    sites = worded_sites(list(client.sites.order_by("-is_active", "name", "pk")))
    # The organization's animals (animals.selectors): the first few on this page, all in the
    # Animals list filtered to it.
    from animals.group_selectors import client_groups
    from animals.permissions import can_keep_animals
    from animals.selectors import client_animals
    from animals.wording import worded_animals, worded_groups

    animals = client_animals(client)
    animal_count = animals.count()
    groups = client_groups(client)
    group_count = groups.count()
    worded([client])
    return render(
        request,
        "clients/client_detail.html",
        {
            "page_title": client.name,
            "list_url": reverse(
                "clients:client-list", query=return_list_params(request, ClientFilter)
            ),
            "client": client,
            "children": client.children.order_by("-is_active", "name"),
            "contacts": contacts,
            "sites": sites,
            "portal_users": portal_users,
            "animals": worded_animals(list(animals[:ANIMALS_SHOWN])),
            "animal_count": animal_count,
            "animal_groups": worded_groups(list(groups[:ANIMALS_SHOWN])),
            "group_count": group_count,
            "has_premises": any(site.is_active and site.is_premises for site in sites),
            "can_keep_animals": can_keep_animals(request.user) and client.is_active,
            "can_invite": request.user.is_active and request.user.is_superuser,
            "inactive_notice": gettext(INACTIVE_NOTICE),
            "history": worded_history(list(_history("clients.client", client.pk, RECENT))),
            "toc": _toc(
                animals=animal_count,
                groups=group_count,
                sites=len(sites),
                contacts=len(contacts),
                portal=len(portal_users),
            ),
        },
    )


@login_required
def portal_access_edit(request, pk, user_pk):
    require_client_manager(request.user)
    client = get_object_or_404(Client, pk=pk)
    account = get_object_or_404(User, pk=user_pk, client=client)
    stored = (
        PortalAccess.objects.filter(user=account)
        .select_related("contact")
        .annotate(ended=has_ended())
        .first()
    )
    # Access granted for another organization (the account was moved) shows as not set; saving
    # replaces it, with a reason because a record exists.
    access = stored if stored and stored.applies_to(account) else None
    granted = bool(access and (access.whole_organization or access.sites.exists()))
    initial = {
        "contact": access.contact_id if access else None,
        "scope": "sites"
        if access and not access.whole_organization and granted
        else "organization",
        "last_day": last_day_of(access.ends_at) if access else None,
        "shown_last_day": last_day_of(access.ends_at) if access else None,
        "expected_revision": stored.revision if stored else 0,
    }
    data = request.POST if request.method == "POST" else None
    # A page that sent back no shown day is read as showing the stored end's day as the service
    # holds it (UNSHOWN), not as read here.
    unshown = data is not None and "shown_last_day" not in data
    if unshown:
        # Drawn again (after a refusal) with the stored end's day as read here.
        data = data.copy()
        shown = initial["shown_last_day"]
        data["shown_last_day"] = shown.isoformat() if shown else ""
    form = PortalAccessForm(data, account=account, access=stored, initial=initial)
    record_url = reverse("clients:client-detail", kwargs={"pk": client.pk})
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        try:
            set_portal_access(
                actor=request.user,
                user_id=account.pk,
                contact=data["contact"],
                whole_organization=data["whole_organization"],
                sites=data.get("sites") or (),
                last_day=data.get("last_day"),
                # As the page showed it.
                shown_last_day=UNSHOWN if unshown else data.get("shown_last_day"),
                expected_client_id=client.pk,  # the organization this form was decided for
                expected_revision=data.get("expected_revision"),
                reason=data.get("reason", ""),
            )
        except ValidationError as exc:
            _errors(form, exc)
        else:
            messages.success(request, gettext("Portal access saved."))
            return redirect(record_url)
    name = account.get_full_name() or account.get_username()
    title = gettext("Portal access of {account}")
    # The name is set apart, so that both keep their order right to left.
    heading = format_html(title, account=in_order(name))
    return render(
        request,
        "clients/portal_access_form.html",
        {
            "page_title": title.format(account=name),
            "heading": heading,
            "account": account,
            "access": access,
            "granted": granted,
            "form": form,
            "crumbs": [
                (gettext("Client organizations"), reverse("clients:client-list")),
                (in_order(client.name), record_url),
                (heading, None),
            ],
            "cancel_url": record_url,
            "history": _access_history(stored) if stored else [],
        },
    )


def _access_history(access):
    """The history of a portal account's access in the person's language, with the reason a reset
    records by itself worded too: nobody typed it."""
    events = worded_history(list(_history("clients.portalaccess", access.pk)))
    for event in events:
        event.said_reason = (
            gettext(ORGANIZATION_CHANGED)
            if event.action == "portal_access.reset" and event.reason == ORGANIZATION_CHANGED
            else event.reason
        )
    return events


@login_required
def contact_edit(request, pk, contact_pk=None):
    require_client_manager(request.user)
    client = get_object_or_404(Client, pk=pk)
    contact = get_object_or_404(ClientContact, pk=contact_pk, client=client) if contact_pk else None
    name = contact.name if contact else ""  # a refused form copies the input onto the instance
    record_url = reverse("clients:client-detail", kwargs={"pk": client.pk})
    if contact:
        form = ContactEditForm(
            request.POST or None,
            instance=contact,
            client=client,
            initial={"expected_revision": contact.revision},
        )
    else:
        form = ContactForm(request.POST or None, client=client)
    if request.method == "POST" and form.is_valid():
        try:
            if contact:
                update_contact(actor=request.user, contact_id=contact.pk, **form.cleaned_data)
            else:
                add_contact(actor=request.user, client_id=client.pk, **form.cleaned_data)
        except ValidationError as exc:
            _errors(form, exc)
        else:
            messages.success(request, gettext("Contact saved."))
            return redirect(record_url)
    title = gettext("Edit {contact}") if contact else gettext("Add contact")
    heading = format_html(title, contact=in_order(name))
    return render(
        request,
        "clients/contact_form.html",
        {
            "page_title": title.format(contact=name),
            # The name is set apart, so that both keep their order right to left.
            "heading": heading,
            "submit_label": gettext("Save changes") if contact else gettext("Add contact"),
            "form": form,
            "contact": contact,
            "crumbs": [
                (gettext("Client organizations"), reverse("clients:client-list")),
                (in_order(client.name), record_url),
                (heading, None),
            ],
            "cancel_url": record_url,
            "history": worded_history(list(_history("clients.clientcontact", contact.pk)))
            if contact
            else [],
        },
    )


@login_required
def site_edit(request, pk, site_pk=None):
    require_client_manager(request.user)
    client = get_object_or_404(Client, pk=pk)
    site = get_object_or_404(ClientSite, pk=site_pk, client=client) if site_pk else None
    record_url = reverse("clients:client-detail", kwargs={"pk": client.pk})
    # ModelForm validation copies posted values onto its instance. Keep the stored provenance
    # before validation so the notice can describe the values the operator actually sees.
    seeded = {
        field: getattr(site, field)
        for field in NUMBER_NAMES
        if site and getattr(site, f"{field}_demo")
    }
    name = site.name if site else ""
    if site:
        form = SiteEditForm(
            request.POST or None, instance=site, initial={"expected_revision": site.revision}
        )
    else:
        form = SiteForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            if site:
                update_site(actor=request.user, site_id=site.pk, **form.cleaned_data)
            else:
                create_site(actor=request.user, client_id=client.pk, **form.cleaned_data)
        except ValidationError as exc:
            _errors(form, exc)
        else:
            messages.success(request, gettext("Site saved."))
            return redirect(record_url)
    # What was typed in a site's edit form is kept when a session limit signs the person out
    # (accounts.kept), with the revision it was typed against (SiteEditForm.kept_revision); a
    # copy given back is taken and the page drawn in one transaction.
    with transaction.atomic():
        marker = kept.prepare(request, form, f"site-edit-{site.pk}") if site else None
        if site and form.is_bound:
            # Only the redisplay fills absent legacy controls. An explicit blank stays blank.
            form.data = form.data.copy()
            for field in NUMBER_NAMES:
                form.data.setdefault(field, form.initial[field])
        invented = []
        for field, number in seeded.items():
            shown = (form[field].value() or "").strip(whitespace)
            if shown.isascii() and shown.upper() == number:
                invented.append(field)
        title = gettext("Edit {site}") if site else gettext("Add site")
        heading = format_html(title, site=in_order(name))
        return render(
            request,
            "clients/site_form.html",
            {
                "page_title": title.format(site=name),
                # The name is set apart, so that both keep their order right to left.
                "heading": heading,
                "submit_label": gettext("Save changes") if site else gettext("Add site"),
                "form": form,
                "object": site,
                "kept": marker,
                "demo_notice": DEMO_NOTICES.get(tuple(invented)),
                "inactive_label": SITE_INACTIVE,
                "inactive_notice": gettext(
                    "This site is inactive. Its records and history are kept."
                ),
                "crumbs": [
                    (gettext("Client organizations"), reverse("clients:client-list")),
                    (in_order(client.name), record_url),
                    (heading, None),
                ],
                "cancel_url": record_url,
                "history": _site_history(site) if site else [],
            },
        )


def _historical_number(state, name):
    value = state.get(name) or ""
    if value and state.get("premises_demo") and not state.get(f"{name}_replaced"):
        return format_html("{} {}", value, gettext("(demonstration value)"))
    return value


def _site_history(site):
    """The site's history in the person's language, with the premises numbers each event changed,
    as (label, before, after), read from the event (what it recorded, whatever the site holds
    now)."""
    events = worded_history(list(_history("clients.clientsite", site.pk)))
    for event in events:
        before, after = event.before or {}, event.after or {}
        event.changes = [
            (label, _historical_number(before, name), _historical_number(after, name))
            for name, label in NUMBER_NAMES.items()
            if event.action == "site.updated"
            and name in after
            and (before.get(name) or "") != (after.get(name) or "")
        ]
    return events


@login_required
def client_timeline(request, pk):
    require_staff(request.user)
    client = get_object_or_404(Client, pk=pk)
    form = TimelineFilter(request.GET, client=client)
    valid = form.is_valid()
    kind = form.cleaned_data["kind"] if valid else ""
    site = form.cleaned_data["site"] if valid else None
    page_obj = timeline_page(
        request.user,
        client,
        kinds=[kind] if kind else None,
        site=site,
        page=request.GET.get("page"),
    )
    if not valid:
        page_obj.object_list = []
    chips = active_filters(request, form) if valid else []
    record_url = reverse("clients:client-detail", kwargs={"pk": client.pk})
    return render(
        request,
        "clients/client_timeline.html",
        {
            "page_title": f"Timeline of {client.name}",
            "client": client,
            "filter_form": form,
            "active_filters": chips,
            **toolbar_context(form, chips, inline=("kind", "site")),
            "page_obj": page_obj,
            "record_url": record_url,
        },
    )
