from urllib.parse import urlencode

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, connection, transaction
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.urls import NoReverseMatch, reverse
from django.utils.cache import add_never_cache_headers
from django.utils.translation import gettext

from accessions.days import laboratory_today
from accounts.roles import dashboard_roles, has_role, require_staff
from clients.models import Client
from turnaround.selectors import section_deadlines

from . import changelog, dashboards, preferences
from .concurrency import one_reading, reading_account
from .models import AuditEvent, Lab
from .templatetags.navigation import ITEMS, ROUTE_ITEMS, visible_staff_items

RECENT_CLIENTS = 8


def _dashboard_choice(request, roles):
    """The dashboard to show, whether the person chose it by its address now (to be kept once the
    page is built), and the links to the person's others. A choice that is not one of the
    person's dashboards is ignored (presentation only: it never widens what they see)."""
    requested = request.GET.get("view", "")
    saved = preferences.for_request(request).get(dashboards.DASHBOARD_PREFERENCE)
    current = dashboards.chosen(requested, saved, roles)
    keep = requested == current.key and saved != current.key
    path = reverse("dashboard")
    choices = [
        {
            "label": dashboard.title,
            "url": f"{path}?{urlencode({'view': dashboard.key})}",
            "current": dashboard == current,
        }
        for dashboard in dashboards.available(roles)
    ]
    return current, keep, choices


def _keep_choice(request, current):
    """Keep `current` as the person's dashboard choice: the one write this page makes, after the
    page has been built without error, so a failing dashboard is never the one kept."""
    try:
        preferences.save(request, dashboards.DASHBOARD_PREFERENCE, current.key)
    except ValueError:
        pass  # not kept this time (a stricter isolation, too many preferences); the page shows
    except IntegrityError as error:
        if not preferences.account_removed(error, request.user.pk):
            raise


@transaction.non_atomic_requests
@login_required
def dashboard(request):
    if request.user.client_id:
        return redirect("portal:home")
    current, keep, response = _dashboard_page(request, financial=False)
    if response is None:
        with one_reading():
            # The financial totals and the permission to read them share one snapshot.
            reading_account(request)
            if request.user.client_id:
                return redirect("portal:home")
            current, keep, response = _dashboard_page(request, financial=True)
    if keep:
        _keep_choice(request, current)
    add_never_cache_headers(response)  # counted on each request
    return response


def _dashboard_page(request, *, financial):
    """Choose and count a dashboard with the reader's roles read once. The Billing dashboard is
    left uncounted (None) outside the financial snapshot."""
    with dashboard_roles(request.user) as (roles, capabilities):
        require_staff(request.user)
        current, keep, choices = _dashboard_choice(request, roles)
        if current.key == "billing" and not financial:
            return current, keep, None
        return current, keep, _render_dashboard(request, current, choices, roles, capabilities)


def _render_dashboard(request, current, choices, roles, capabilities):
    board = dashboards.counted(current, request.user, roles, capabilities, laboratory_today())
    return render(
        request,
        "core/dashboard.html",
        {
            "page_title": gettext("Dashboard"),
            "dashboard": current,
            "dashboard_choices": choices if len(choices) > 1 else [],
            "figure_groups": board["groups"],
            "figures": board["figures"],
            "counted_at": board["counted_at"],
            # A panel another item put on the dashboard stays on every staff role's page until
            # a role's own dashboard item moves it (docs/roadmap.md).
            "turnaround": (section_deadlines(request.user) if current.turnaround_panel else None),
            "recent_clients": (
                Client.objects.order_by("-pk")[:RECENT_CLIENTS]
                if current.recent_organizations
                else None
            ),
        },
    )


def health(request):
    return JsonResponse({"status": "ok"})


def ready(request):
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
    except Exception:
        return JsonResponse({"status": "unavailable"}, status=503)
    return JsonResponse({"status": "ready"})


@login_required
def record_retention(request):
    require_staff(request.user)
    lab = Lab.objects.first()
    return render(
        request,
        "core/record_retention.html",
        {
            "page_title": "Record retention",
            "lab": lab,
            "statement": lab.record_retention_statement if lab else "",
            "can_manage_policy": request.user.is_staff
            and request.user.is_superuser
            and has_role(request.user, "admin"),
            "policy_events": AuditEvent.objects.filter(
                object_type="core.lab", object_id="1", action="lab.record_retention_changed"
            )
            .select_related("actor")
            .order_by("-occurred_at")[:20],
        },
    )


def _entry_link(entry, visible):
    """The page an entry points to, when it is a staff menu destination this user has."""
    key = ROUTE_ITEMS.get(entry.link)
    if not entry.link or key not in visible:
        return None
    try:
        return {"url": reverse(entry.link), "label": ITEMS[key].label}
    except NoReverseMatch:
        return None


def _whats_new_month(group, visible, new_ids):
    sections = [
        {
            "label": label,
            "entries": [
                {"entry": entry, "new": entry.id in new_ids, "link": _entry_link(entry, visible)}
                for entry in entries
            ],
        }
        for _, label, entries in group.sections
    ]
    rows = [row for section in sections for row in section["entries"]]
    # Ties retain the full list's impact and date order.
    rows.sort(key=lambda row: (row["new"], row["entry"].highlight), reverse=True)
    return {
        "key": group.start.strftime("%Y-%m"),
        "label": group.label,
        "sections": sections,
        "count": group.count,
        "new_count": sum(row["new"] for row in rows),
        "highlights": rows[:3],
    }


@login_required
def whats_new(request):
    """Every change in changelog.d/, grouped like CHANGELOG.md (core.changelog), for any staff
    account, with or without a lab role. Opening it marks every entry as seen for this user (the
    whats_new.seen preference), which clears the top bar's indicator. Entries that were unread
    when the user arrived are marked New on this visit; an account without a seen mark has
    nothing new (the top bar records one on its first page)."""
    if request.user.client_id is not None:
        raise PermissionDenied("What's new is part of the staff workspace.")
    entries = changelog.entries()
    marker = preferences.for_request(request).get(preferences.WHATS_NEW_KEY)
    new_ids = {entry.id for entry in changelog.unread(entries, marker)} if marker else set()
    seen = changelog.seen_marker(entries)
    if seen is not None and request.method != "HEAD":  # a HEAD response shows no entries
        try:
            # Combined with the mark as stored when saving, not as read: a visit in another tab,
            # or on a process of another release whose entries differ, keeps what it marked.
            preferences.save_combined(
                request,
                preferences.WHATS_NEW_KEY,
                lambda stored: changelog.combined_marker(stored, seen, entries),
            )
        except ValueError:
            pass  # too many saved preferences: the indicator stays, the list still shows
        except IntegrityError as error:
            # The account was removed while the page was drawn: nobody to record it for. Any
            # other failure, also of another reference, is raised. (Under ATOMIC_REQUESTS, not
            # used here, the reference is checked only when the request commits.)
            if not preferences.account_removed(error, request.user.pk):
                raise
    visible = visible_staff_items(request.user, request=request)
    return render(
        request,
        "core/whats_new.html",
        {
            "page_title": "What's new",
            "groups": [
                _whats_new_month(group, visible, new_ids)
                for group in changelog.group_entries(entries)
            ],
            "new_count": len(new_ids),
        },
    )


def csrf_failure(request, reason=""):
    """Use the normal error shell without echoing CSRF diagnostics or request values. Never
    stored: it answers a form post. A form from a page whose session ended by a limit, sent after
    the person signed in again in another tab (which renewed the CSRF secret), is kept first
    (accounts.kept), and the page says so."""
    from accounts.kept import keep_posted

    kept = keep_posted(request)
    response = render(request, "403.html", {"csrf_failure": True, "kept": kept}, status=403)
    add_never_cache_headers(response)
    return response
