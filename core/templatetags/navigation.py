"""Application navigation: which sidebar or portal item each page marks, and the section tab sets.

This module is the one declaration of the route-to-item mapping (docs/ui-standards.md section 3,
rule 4). Every page beneath a list marks that list's item, so each item names the routes it owns
besides its own list. A route appears under one item at most; routes reached from the user menu
(account pages) mark none. tests/test_navigation.py checks that every HTML route is declared here
or in its own exemption lists, and that each item's label equals its list page's title.
Labels are marked for translation here (_, gettext_noop) and translated as the menu is drawn, in
the language the request is answered in (core.language).

Templates use:
  {% load navigation %}
  {% nav_item "clients" %}            one sidebar item (includes/nav_link.html)
  {% portal_nav_item "portal-home" %}  one client-portal item (same include, portal markup)
  {% section_tabs "<name>" %}          a declared tab set (includes/section_tabs.html)

Staff menu visibility follows work capabilities below; views still enforce record access.
"""

from dataclasses import dataclass

from django import template
from django.apps import apps
from django.core.exceptions import ImproperlyConfigured
from django.urls import NoReverseMatch, reverse
from django.utils.module_loading import import_string
from django.utils.translation import gettext
from django.utils.translation import gettext_noop as _

from accounts.roles import ROLES, roles_and_capabilities

register = template.Library()


@dataclass(frozen=True)
class NavItem:
    key: str
    label: str
    url_name: str  # the list or overview the item opens; it marks the item too
    icon: str = ""
    routes: tuple[str, ...] = ()  # further view names (record, form, action pages) it marks


@dataclass(frozen=True)
class Tab:
    label: str
    url_name: str


@dataclass(frozen=True)
class TabSet:
    label: str  # accessible name of the <nav>
    tabs: tuple[Tab, ...]


STAFF_NAV = (
    NavItem(
        "dashboard",
        _("Dashboard"),
        "dashboard",
        "house",
        (
            "indicators:overview",
            "indicators:records",
            "indicators:history",
            "indicators:revision",
            "indicators:recount",
        ),
    ),
    # Clients
    NavItem(
        "clients",
        _("Client organizations"),
        "clients:client-list",
        "building",
        (
            "clients:client-create",
            "clients:client-detail",
            "clients:client-edit",
            "clients:contact-create",
            "clients:contact-edit",
            "clients:portal-access-edit",
            "clients:site-create",
            "clients:site-edit",
            "clients:client-timeline",
        ),
    ),
    NavItem(
        "animals",
        _("Animals"),
        "animal:list",
        "journal-text",
        (
            "animal:create",
            "animal:detail",
            "animal:edit",
            "animal:identifier-add",
            "animal:identifier-edit",
        ),
    ),
    NavItem(
        "groups",
        _("Groups"),
        "animal:group-list",
        "collection",
        ("animal:group-create", "animal:group-detail", "animal:group-edit"),
    ),
    # Accessioning: submissions as they arrive
    NavItem(
        "submissions",
        _("Submission requests"),
        "submissions:list",
        "journal-text",
        ("submissions:detail", "submissions:receive"),
    ),
    NavItem(
        "accessions",
        _("Accessions"),
        "accessions:list",
        "inbox",
        (
            "accessions:receive",
            "accessions:bulk-receive",
            "accessions:detail",
            "results:call-log",
            "results:record-call",
            "results:correct-call",
            "accessions:correct",
            "accessions:official-form",
            "accessions:cancel",
            "accessions:numbering",
            "accessions:specimen-add",
            "accessions:pool-add",
            "accessions:pool-correct",
            "accessions:specimen-detail",
            "accessions:specimen-decide",
            "accessions:specimen-receipt",
            "accessions:specimen-correct",
            "accessions:derived-add",
            "accessions:derived-correct",
            "accessions:order-add",
            "accessions:order-panel",
            "accessions:order-detail",
            "accessions:order-cancel",
            "labels:accession",
            "reports:recipients",
            "reports:recipient-add",
            "reports:recipient-replace",
            "reports:recipient-revoke",
            "reports:release",
            "reports:amend",
            "reports:amend-withdraw",
            "reports:version",
            "custody:detail",
            "custody:mark",
            "custody:record",
            "custody:correct",
            "custody:handover",
        ),
    ),
    NavItem("specimens", _("Specimens"), "accessions:specimen-list", "droplet"),
    NavItem(
        "worklists", _("Worklists"), "accessions:worklists", "list-check", ("accessions:worklist",)
    ),
    NavItem(
        "result-entry",
        _("Result entry"),
        "results:worklists",
        "pencil-square",
        (
            "results:worklist",
            "results:order",
            "results:enter",
            "results:bulk-entry",
            "results:comment",
            "results:file-add",
            "results:image-edit",
            "results:file-withdraw",
            "results:complete",
            "results:case",
            "results:case-open",
            "results:case-summary",
            "results:case-disposition",
            "results:returned",
        ),
    ),
    NavItem(
        "runs",
        _("Runs"),
        "runs:list",
        "layout-three-columns",
        (
            "runs:create",
            "runs:detail",
            "runs:add-orders",
            "runs:add-control",
            "runs:remove",
            "runs:enter",
            "imports:import",
            "imports:file",
            "runs:record-controls",
            "runs:decide",
            "runs:materials",
            "runs:material-create",
            "runs:material-edit",
        ),
    ),
    NavItem(
        "pathology-cases",
        _("Pathology cases"),
        "results:pathology-cases",
        "collection",
        ("results:case-assign", "results:case-take", "results:preliminary-deadline"),
    ),
    NavItem(
        "my-snippets",
        _("My snippets"),
        "results:snippets",
        "journal-text",
        (
            "results:snippet",
            "results:snippet-create",
            "results:snippet-edit",
            "results:snippet-retire",
        ),
    ),
    NavItem(
        "critical-results",
        _("Critical results without a call"),
        "results:critical-results",
        "telephone",
    ),
    NavItem(
        "result-review",
        _("Review results"),
        "results:review-queue",
        "check2",
        ("results:review", "results:case-sign"),
    ),
    NavItem(
        "notification-records",
        _("Notification records"),
        "conditions:match-list",
        "clock-history",
        (
            "conditions:match-detail",
            "conditions:notification-record",
            "conditions:notification-correct",
            "conditions:notification-withdraw",
        ),
    ),
    NavItem(
        "report-deliveries",
        _("Report deliveries"),
        "reports:deliveries",
        "file-earmark-text",
        ("reports:delivery-record",),
    ),
    NavItem(
        "holds",
        _("Holds"),
        "holds:register",
        "x-octagon",
        (
            "holds:place",
            "holds:place-orders",
            "holds:place-run",
            "holds:detail",
            "holds:lift",
            "holds:affected",
            "holds:recipients",
        ),
    ),
    NavItem(
        "send-outs",
        _("Send-outs"),
        "referrals:list",
        "inbox",
        (
            "referrals:detail",
            "referrals:refer",
            "referrals:ship",
            "referrals:receive",
            "referrals:withdraw",
        ),
    ),
    NavItem(
        "external-identifiers",
        _("Find by identifier"),
        "external_ids:find",
        "search",
        (
            "external_ids:add",
            "external_ids:detail",
            "external_ids:correct",
            "external_ids:end",
        ),
    ),
    NavItem("scan", _("Scan a specimen"), "labels:scan", "upc-scan"),
    NavItem(
        "turnaround",
        _("Turnaround"),
        "turnaround:worklist",
        "calendar3",
        (
            "turnaround:monthly",
            "turnaround:settings",
            "turnaround:weekdays",
            "turnaround:holiday-create",
            "turnaround:holiday-edit",
            "turnaround:target-edit",
        ),
    ),
    NavItem(
        "specimen-retention",
        _("Specimen retention"),
        "retention:queue",
        "archive",
        (
            "retention:classes",
            "retention:class-detail",
            "retention:set-class",
            "retention:detail",
            "retention:location",
            "retention:correct-location",
            "retention:review",
            "retention:disposal",
            "retention:withdraw",
        ),
    ),
    NavItem(
        "charges",
        _("Charges"),
        "billing:charges",
        "list-check",
        ("billing:accession", "billing:add", "billing:resolve"),
    ),
    NavItem(
        "invoices",
        _("Invoices"),
        "billing:invoices",
        "file-earmark-text",
        (
            "billing:new-invoice",
            "billing:invoice-preview",
            "billing:invoice",
            "billing:credit",
            "billing:invoice-export",
        ),
    ),
    NavItem(
        "price-lists",
        _("Price lists"),
        "billing:prices",
        "tag",
        ("billing:price", "billing:publish"),
    ),
    # Reference data: the laboratory's own lists that records and tests point at
    NavItem(
        "species",
        _("Species"),
        "animals:species-list",
        "tag",
        (
            "animals:species-create",
            "animals:species-detail",
            "animals:species-edit",
            "animals:breed-create",
            "animals:breed-edit",
        ),
    ),
    NavItem(
        "sections",
        _("Sections"),
        "catalog:section-list",
        "diagram-3",
        ("catalog:section-create", "catalog:section-detail", "catalog:section-edit"),
    ),
    NavItem(
        "specimen-types",
        _("Specimen types"),
        "catalog:specimen-type-list",
        "droplet",
        (
            "catalog:specimen-type-create",
            "catalog:specimen-type-detail",
            "catalog:specimen-type-edit",
        ),
    ),
    NavItem(
        "units",
        _("Units"),
        "catalog:unit-list",
        "rulers",
        ("catalog:unit-create", "catalog:unit-detail", "catalog:unit-edit"),
    ),
    NavItem(
        "result-file-mappings",
        _("Result file mappings"),
        "imports:mappings",
        "file-earmark-text",
        ("imports:mapping-new", "imports:mapping", "imports:mapping-edit"),
    ),
    NavItem(
        "tests",
        _("Tests"),
        "catalog:test-list",
        "clipboard2-pulse",
        (
            "catalog:test-create",
            "catalog:test-detail",
            "catalog:test-edit",
            "catalog:test-revision",
            "catalog:component-create",
            "catalog:component-edit",
        ),
    ),
    NavItem(
        "methods",
        _("Method register"),
        "catalog:method-list",
        "file-earmark-text",
        (
            "catalog:method-create",
            "catalog:method-detail",
            "catalog:method-edit",
            "catalog:method-correct",
            "catalog:evidence-create",
            "catalog:evidence-withdraw",
            "catalog:method-approve",
            "catalog:method-retire",
            "catalog:method-file-withdraw",
        ),
    ),
    NavItem(
        "panels",
        _("Panels"),
        "catalog:panel-list",
        "collection",
        (
            "catalog:panel-create",
            "catalog:panel-detail",
            "catalog:panel-edit",
            "catalog:panel-revision",
        ),
    ),
    NavItem(
        "choice-lists",
        _("Choice lists"),
        "catalog:choice-list-list",
        "ui-radios",
        (
            "catalog:choice-list-create",
            "catalog:choice-list-detail",
            "catalog:choice-list-edit",
            "catalog:choice-value-create",
            "catalog:choice-value-edit",
        ),
    ),
    NavItem(
        "code-maps",
        _("Code maps"),
        "terminology:map-list",
        "link-45deg",
        (
            "terminology:map-create",
            "terminology:map-detail",
            "terminology:map-edit",
            "terminology:map-import",
            "terminology:unmapped",
        ),
    ),
    NavItem(
        "reference-intervals",
        _("Reference intervals"),
        "catalog:interval-list",
        "arrows-vertical",
        (
            "catalog:interval-create",
            "catalog:interval-detail",
            "catalog:interval-edit",
            "catalog:interval-preview",
        ),
    ),
    NavItem(
        "breakpoints",
        _("Breakpoints"),
        "catalog:breakpoint-list",
        "rulers",
        (
            "catalog:breakpoint-create",
            "catalog:breakpoint-detail",
            "catalog:breakpoint-end",
            "catalog:organism-group-list",
            "catalog:organism-group-create",
            "catalog:organism-group-detail",
            "catalog:organism-group-edit",
        ),
    ),
    NavItem(
        "reportable-conditions",
        _("Reportable conditions"),
        "conditions:condition-list",
        "list-check",
        (
            "conditions:component-list",
            "conditions:condition-detail",
            "conditions:condition-create",
            "conditions:condition-revise",
            "conditions:condition-retire",
        ),
    ),
    NavItem(
        "rejection-reasons",
        _("Rejection reasons"),
        "accessions:rejection-reason-list",
        "x-octagon",
        (
            "accessions:rejection-reason-create",
            "accessions:rejection-reason-detail",
            "accessions:rejection-reason-edit",
        ),
    ),
    NavItem(
        "referral-laboratories",
        _("Referral laboratories"),
        "referrals:laboratory-list",
        "building",
        ("referrals:laboratory-create", "referrals:laboratory-detail", "referrals:laboratory-edit"),
    ),
    NavItem(
        "external-systems",
        _("External systems"),
        "external_ids:system-list",
        "list-check",
        (
            "external_ids:system-create",
            "external_ids:system-detail",
            "external_ids:system-edit",
        ),
    ),
    NavItem(
        "catalog-csv", _("Catalog CSV files"), "catalog:csv", "download", ("catalog:csv-import",)
    ),
    # Setup: laboratory profile and the frame's own items
    NavItem(
        "lab-profile",
        _("Laboratory profile"),
        "lab-profile",
        "sliders",
        (
            "lab-profile-edit",
            "lab-logo-edit",
            "lab-certificate-create",
            "lab-certificate-edit",
            "lab-contact-edit",
        ),
    ),
    NavItem(
        "assistant-access",
        _("Assistant access"),
        "assistants:settings",
        "link-45deg",
        (
            "assistants:edit",
            "assistants:client-add",
            "assistants:client-edit",
            "assistants:all-connections",
            "assistants:end",
            "assistants:activity",
        ),
    ),
    NavItem(
        "security-settings",
        _("Security settings"),
        "security-settings",
        "shield-lock",
        ("session-limits-edit", "second-factor-edit"),
    ),
    NavItem("record-retention", _("Record retention"), "record-retention", "archive"),
    NavItem(
        "authorizations",
        _("Staff authorizations"),
        "authorizations:register",
        "people",
        (
            "authorizations:grant",
            "authorizations:detail",
            "authorizations:withdraw",
            "authorizations:notice",
        ),
    ),
    NavItem("label-size", _("Label size"), "labels:size", "printer"),
    NavItem(
        "export-outbox",
        _("Export outbox"),
        "exports:outbox",
        "file-earmark-arrow-up",
        (
            "exports:detail",
            "exports:resend",
            "exports:targets",
            "exports:target",
            "exports:target-create",
            "exports:target-edit",
        ),
    ),
    NavItem("scheduled-jobs", _("Scheduled jobs"), "jobs:overview", "arrow-counterclockwise"),
    NavItem(
        "announcements",
        _("Announcements"),
        "announcement-list",
        "megaphone",
        ("announcement-create", "announcement-edit"),
    ),
    # Django admin renders its own chrome, so no shell page marks this item.
    NavItem("accounts-roles", _("Accounts & roles"), "admin:index", "people"),
)

PORTAL_NAV = (
    NavItem("portal-home", _("Home"), "portal:home"),
    NavItem(
        "portal-requests",
        _("Requests"),
        "portal_submissions:list",
        "journal-text",
        ("portal_submissions:detail", "portal_submissions:new"),
    ),
    NavItem(
        "portal-reports",
        _("Reports"),
        "portal_reports:animals",
        "file-earmark-text",
        ("portal_reports:accessions", "portal_reports:accession"),
    ),
    NavItem("portal-invoices", _("Invoices"), "portal_billing:invoices", "file-earmark-text"),
    NavItem("portal-preferences", _("Preferences"), "portal_reports:preferences", "sliders"),
)

# A conditional portal destination uses its app's own check. The page may supply
# the decision it already made in the same reading, e.g. for its home panel.
PORTAL_CHECKS = {
    "portal-invoices": ("portal_billing_access", "billing.portal.has_invoice_access"),
}

# Work destinations, not a second authorization policy. Staff may still follow related-record
# links to readable pages outside their menu. Admin's operational roles are expanded by
# effective_roles. A section key is also its accent line (--vr-line-<key> in static/css/app.css).
# Feature work adds its sections (accessioning, testing, reporting) between home and setup.
STAFF_SECTIONS = (
    ("home", "", ("dashboard",)),
    ("clients", _("Clients"), ("clients", "animals", "groups")),
    (
        "desk",
        _("Accessioning"),
        (
            "submissions",
            "accessions",
            "specimens",
            "worklists",
            "result-entry",
            "runs",
            "pathology-cases",
            "my-snippets",
            "critical-results",
            "result-review",
            "notification-records",
            "report-deliveries",
            "holds",
            "send-outs",
            "external-identifiers",
            "scan",
            "turnaround",
            "specimen-retention",
            "charges",
            "invoices",
        ),
    ),
    (
        "reference",
        _("Reference data"),
        (
            "price-lists",
            "species",
            "sections",
            "specimen-types",
            "units",
            "tests",
            "methods",
            "panels",
            "choice-lists",
            "code-maps",
            "reference-intervals",
            "breakpoints",
            "result-file-mappings",
            "reportable-conditions",
            "rejection-reasons",
            "referral-laboratories",
            "external-systems",
            "catalog-csv",
        ),
    ),
    (
        "setup",
        _("Setup"),
        (
            "lab-profile",
            "assistant-access",
            "security-settings",
            "record-retention",
            "authorizations",
            "label-size",
            "export-outbox",
            "scheduled-jobs",
            "announcements",
            "accounts-roles",
        ),
    ),
)
STAFF_MENU_ROLES = {
    "dashboard": ROLES,
    "clients": ROLES,  # every staff role reads client organizations; CLIENT_ROLES change them
    "groups": ROLES,
    "animals": ROLES,  # every staff role reads animals; animals ANIMAL_ROLES change them
    "specimens": ROLES,  # every staff role reads the Specimens list (accessions.specimen_list)
    "submissions": ("client_services", "supervisor"),
    "accessions": ROLES,  # every staff role reads accessions; accessions RECEIVE_ROLES receive
    "worklists": ROLES,  # every staff role reads the worklists; accessions ORDER_ROLES order
    "turnaround": ROLES,
    "specimen-retention": ("technologist", "supervisor"),  # retention.permissions.RECORD_ROLES
    "critical-results": ROLES,
    "pathology-cases": ("supervisor", "pathologist"),
    "my-snippets": ("pathologist",),
    "result-entry": ROLES,  # every staff role reads results; results ENTRY_ROLES enter them
    "runs": ROLES,  # every staff role reads runs; results ENTRY_ROLES set them up
    "result-review": ROLES,  # with the capability below (results.permissions.require_reviewer)
    "charges": ("billing",),
    "invoices": ("billing",),
    "price-lists": ("billing",),
    "species": ROLES,  # every staff role reads species; animals KEEPER_ROLES change them
    # Every staff role reads these; catalog KEEPER_ROLES change them.
    "sections": ROLES,
    "specimen-types": ROLES,
    "units": ROLES,
    "tests": ROLES,
    "methods": ROLES,
    "panels": ROLES,
    "choice-lists": ROLES,
    "code-maps": ROLES,  # every staff role reads code maps; terminology KEEPER_ROLES change them
    "reference-intervals": ROLES,
    "breakpoints": ROLES,  # every staff role reads them; catalog KEEPER_ROLES change them
    "result-file-mappings": ROLES,  # every staff role reads them; catalog KEEPER_ROLES keep them
    "catalog-csv": ("supervisor",),
    "rejection-reasons": ROLES,  # every staff role reads them; accessions REASON_ROLES keep them
    "report-deliveries": ("supervisor", "client_services"),
    "holds": ("supervisor",),
    "send-outs": ROLES,
    "referral-laboratories": ROLES,
    "external-identifiers": ROLES,  # every staff role reads; external_ids CHANGE_ROLES change them
    "external-systems": ROLES,  # every staff role reads them; external_ids SYSTEM_ROLES keep them
    "lab-profile": ROLES,  # every staff role reads it; the admin role changes it
    "assistant-access": ("admin",),  # assistants.policy_views, connection and activity views
    "security-settings": ("admin",),  # core.security_settings.SECURITY_ROLES
    "record-retention": ("admin",),
    "scan": ROLES,  # every staff role scans a label and opens the specimen
    "authorizations": ("supervisor",),
    "label-size": ("supervisor",),  # labels.permissions.SIZE_ROLES
    "notification-records": ("supervisor",),
    "reportable-conditions": ("supervisor",),
    "export-outbox": ("admin",),
    "scheduled-jobs": ("admin",),
    "announcements": ("admin",),
    "accounts-roles": (),  # deployment-owner access is separate from lab roles
}

# Items that also need an explicit capability (accounts.roles.CAPABILITIES): shown only to an
# account that holds it, directly or through a group.
CAPABILITY_ITEMS = {"result-review": "review_results"}


def visible_staff_items(user, roles=None, request=None, capabilities=None):
    """Keys of the staff menu items this account's current work capabilities show. `roles` and
    `capabilities` as accounts.roles.roles_and_capabilities reads them, which this reads when
    either is not given. `request` is accepted for callers that pass it."""
    if roles is None or capabilities is None:
        roles, capabilities = roles_and_capabilities(user)
    visible = {key for key, allowed in STAFF_MENU_ROLES.items() if roles.intersection(allowed)}
    for key, codename in CAPABILITY_ITEMS.items():
        if codename not in capabilities:
            visible.discard(key)
    if (
        user.is_authenticated
        and user.is_active
        and user.client_id is None
        and user.is_staff
        and user.is_superuser
    ):
        visible.add("accounts-roles")
    return visible


@register.simple_tag(takes_context=True)
def staff_nav_sections(context):
    """Return nonempty menu sections for this account's current work capabilities."""
    request = context["request"]
    visible = visible_staff_items(
        request.user, context.get("user_roles"), request, context.get("user_capabilities")
    )
    return [
        {"key": key, "label": gettext(label) if label else "", "items": items}
        for key, label, keys in STAFF_SECTIONS
        if (items := [item for item in keys if item in visible])
    ]


# Pages reached from the user menu or the top bar (What's new): they render inside the user's
# shell and mark no item.
ACCOUNT_ROUTES = frozenset(
    {
        "whats-new",
        "account-sessions",
        "account-language",
        "account-sign-ins",
        "account-single-sign-on",
        "assistants:connections",
        "assistants:authorize",
        "account-second-factor",
        "account-new-password",
        "account_change_password",
        "account_set_password",
        "account_email",
        "account_logout",
        "mfa_index",
        "mfa_activate_totp",
        "mfa_deactivate_totp",
        "mfa_view_recovery_codes",
        "mfa_generate_recovery_codes",
    }
)

# Section tabs: one sidebar item whose content is two to six sibling lists (standard section 3,
# rule 2). Every list in a set marks the same sidebar item.
SECTION_TABS = {
    "retention": TabSet(
        _("Specimen retention"),
        (Tab(_("Specimens"), "retention:queue"), Tab(_("Retention classes"), "retention:classes")),
    ),
    "export-outbox": TabSet(
        _("Export outbox"),
        (Tab(_("Dispatches"), "exports:outbox"), Tab(_("Targets"), "exports:targets")),
    ),
    "holds": TabSet(
        _("Holds"),
        (Tab(_("Hold register"), "holds:register"), Tab(_("Affected reports"), "holds:affected")),
    ),
    # The client portal's Reports: by animal first, the accession table as a second view.
    "portal-reports": TabSet(
        _("Report views"),
        (
            Tab(_("By animal"), "portal_reports:animals"),
            Tab(_("By submission"), "portal_reports:accessions"),
        ),
    ),
}

# Routes whose page belongs to another item depending on the record it shows. The route is
# declared under its usual item above; its view may name one of the alternatives listed here as
# "nav_item" in the template context (a contact page that belongs to another item, say).
# Any other value is ignored.
SHARED_ROUTES = {}

ITEMS = {item.key: item for item in STAFF_NAV + PORTAL_NAV}


def _route_items():
    mapping = {}
    for item in STAFF_NAV + PORTAL_NAV:
        for route in (item.url_name, *item.routes):
            if route in mapping:
                raise ImproperlyConfigured(
                    f"Route {route!r} marks both {mapping[route]!r} and {item.key!r}."
                )
            mapping[route] = item.key
    if len(ITEMS) != len(STAFF_NAV) + len(PORTAL_NAV):
        raise ImproperlyConfigured("Navigation item keys must be unique.")
    return mapping


ROUTE_ITEMS = _route_items()


def current_item_key(request, chosen=None):
    """The key of the item the request's page marks, or None (account, error, unmapped).

    `chosen` is the view's "nav_item" context value; it counts only for a declared shared route.
    """
    match = getattr(request, "resolver_match", None)
    if not match:
        return None
    if chosen in SHARED_ROUTES.get(match.view_name, ()):
        return chosen
    return ROUTE_ITEMS.get(match.view_name)


def _url(url_name):
    try:
        return reverse(url_name)
    except NoReverseMatch:  # not mounted: the item renders as "Planned"
        return ""


def _item_context(context, key, portal):
    item = ITEMS[key]
    request = context.get("request")
    return {
        "url": _url(item.url_name),
        "label": gettext(item.label),
        "icon": item.icon,
        "current": request is not None
        and current_item_key(request, context.get("nav_item")) == key,
        "portal": portal,
    }


@register.inclusion_tag("includes/nav_link.html", takes_context=True)
def nav_item(context, key):
    """One staff sidebar item, marked current when the page belongs to it."""
    return _item_context(context, key, portal=False)


@register.inclusion_tag("includes/nav_link.html", takes_context=True)
def portal_nav_item(context, key):
    """One client-portal top-bar item, marked current when the page belongs to it."""
    if check := PORTAL_CHECKS.get(key):
        field, path = check
        if not apps.is_installed(path.partition(".")[0]):
            return {"portal": True}
        allowed = context.get(field)
        if allowed is None:
            allowed = import_string(path)(context["request"].user)
        if not allowed:
            return {"portal": True}
    return _item_context(context, key, portal=True)


@register.inclusion_tag("includes/section_tabs.html", takes_context=True)
def section_tabs(context, name):
    """A declared tab set rendered through includes/section_tabs.html."""
    tab_set = SECTION_TABS[name]
    match = getattr(context.get("request"), "resolver_match", None)
    view_name = match.view_name if match else None
    return {
        "label": gettext(tab_set.label),
        "tabs": [
            {
                "label": gettext(tab.label),
                "url": _url(tab.url_name),
                "current": tab.url_name == view_name,
            }
            for tab in tab_set.tabs
        ],
    }
